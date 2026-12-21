"""Chatterbox Nano, running in its OWN interpreter. README §5, Phase 6.

This file is never imported by the engine. It is executed by
`engine/.venv-cbmaster/Scripts/python.exe`. See `nano.py` for the other end.

**Why a second expressive engine.** Pocket TTS is the default one: ~6x
faster, a third of the memory, and it won the listening test. Nano is kept
beside it because it is the more *theatrical* reader — it leans harder into
emphasis and dialogue, which some books want and which Pocket delivers more
evenly. CONTEXT §30 has the measurements; which one suits a given book is a
judgement, so both are offered.

**Nano, not Turbo, and not full Chatterbox.** Turbo was 2.2x slower than
Nano for MORE memory, and full Chatterbox was ~20x realtime; both were
deleted. Nano lives in `.venv-cbmaster` rather than the retired
`.venv-chatterbox` because `nano=True` exists only on chatterbox-tts git
master — PyPI's latest, 0.1.7, has `chatterbox.tts_turbo` without it.

**Conditioning is hoisted, and this is the whole ballgame.**
`ChatterboxTurboTTS.generate` re-runs `prepare_conditionals` on EVERY call
that is handed an `audio_prompt_path`. Measured on one short sentence that
is the difference between RTF 10.9 and RTF 2.97 — paid again for every
sentence of every chapter, for a voice that never changes. So this worker
calls `prepare_conditionals` once per clip, caches it, and then generates
with no clip at all. §29's original 13.0x figure was partly this.

**The protocol** is `pocket_worker.py`'s, so the engine side is the same
shape:

    -> {"op": "synth", "text": "Hello.", "clip": "voices/me.wav"}
    <- {"ok": true, "rate": 24000, "bytes": 96000}\n<96000 bytes>

    -> {"op": "ready"}
    -> {"op": "quit"}

Anything the model prints while loading — and it prints a great deal,
including progress bars — goes to stderr. stdout carries the protocol and
nothing else.
"""

from __future__ import annotations

import json
import os
import sys

# Our own `nano.py` — the other end of this pipe — sits in this very
# directory, and running a script puts its directory on sys.path first. The
# collision that made `from chatterbox.tts import ...` resolve to a sibling
# module and report "'chatterbox' is not a package" would happen here too,
# so the directory simply comes off the path.
_here = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != _here]

#: Nano's own `prepare_conditionals` asserts this, and an AssertionError
#: carries no message a person could act on. Checked here so the reply names
#: the file and the actual duration instead.
MIN_CLIP_SECONDS = 5.0


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _reply(out, payload: dict, audio: bytes = b"") -> None:
    if audio:
        payload["bytes"] = len(audio)
    out.write((json.dumps(payload) + "\n").encode("utf-8"))
    if audio:
        out.write(audio)
    out.flush()


def main() -> int:
    out = sys.stdout.buffer
    # Everything that follows imports torch and diffusers, which chatter and
    # draw progress bars. Nothing but the protocol may reach the real stdout.
    sys.stdout = sys.stderr

    try:
        import numpy as np
        import soundfile as sf
        import torch
        from chatterbox.tts_turbo import ChatterboxTurboTTS
    except Exception as e:  # noqa: BLE001
        _reply(out, {"ok": False, "fatal": True, "error": f"import failed: {e}"})
        return 1

    model = None
    rate = 0
    #: The clip this model is currently conditioned on. One book is one
    #: voice, so this almost never changes — but it is keyed rather than
    #: assumed, so a caller that does switch gets correct audio.
    conditioned_on: str | None = None

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            request = json.loads(raw)
        except json.JSONDecodeError as e:
            _reply(out, {"ok": False, "error": f"bad request: {e}"})
            continue

        op = request.get("op")
        if op == "quit":
            return 0

        if model is None:
            # Loaded on the first request rather than at startup, so a
            # handshake can confirm the worker is alive without paying ~20s
            # for a model load that may never be used.
            try:
                _log("loading chatterbox nano ...")
                model = ChatterboxTurboTTS.from_pretrained(device="cpu", nano=True)
                rate = int(getattr(model, "sr", 24000))
                _log(f"nano ready at {rate} Hz")
            except Exception as e:  # noqa: BLE001
                _reply(
                    out, {"ok": False, "fatal": True, "error": f"load failed: {e}"}
                )
                return 1

        if op == "ready":
            _reply(out, {"ok": True, "rate": rate})
            continue

        if op != "synth":
            _reply(out, {"ok": False, "error": f"unknown op {op!r}"})
            continue

        text = (request.get("text") or "").strip()
        if not text:
            _reply(out, {"ok": True, "rate": rate}, b"")
            continue

        clip = request.get("clip") or None
        exaggeration = float(request.get("exaggeration", 0.0))

        # ---- hoisted conditioning, once per clip -------------------------
        if clip and clip != conditioned_on:
            try:
                info = sf.info(clip)
                seconds = info.frames / float(info.samplerate or 1)
            except Exception as e:  # noqa: BLE001
                _reply(
                    out,
                    {"ok": False, "fatal": True,
                     "error": f"cannot read clip {clip!r}: {type(e).__name__}: {e}"},
                )
                return 1
            if seconds <= MIN_CLIP_SECONDS:
                # The store accepts clips from 3s; Nano does not. Saying so
                # here, with the number, beats an bare AssertionError from
                # inside librosa hours into a book.
                _reply(
                    out,
                    {"ok": False, "fatal": True,
                     "error": (f"Chatterbox Nano needs a reference clip longer "
                               f"than {MIN_CLIP_SECONDS:.0f}s; {clip!r} is "
                               f"{seconds:.1f}s. Pocket TTS will take it as is.")},
                )
                return 1
            try:
                _log(f"conditioning on {clip} ({seconds:.1f}s) ...")
                model.prepare_conditionals(clip, exaggeration=exaggeration)
                conditioned_on = clip
                _log("conditioned")
            except Exception as e:  # noqa: BLE001
                _reply(
                    out,
                    {"ok": False, "fatal": True,
                     "error": f"could not use clip {clip!r}: {type(e).__name__}: {e}"},
                )
                return 1

        try:
            with torch.inference_mode():
                # No `audio_prompt_path` here, deliberately — see the module
                # docstring. Passing it would re-run the conditioning above
                # for every sentence in the book.
                wav = model.generate(
                    text,
                    exaggeration=exaggeration,
                    cfg_weight=float(request.get("cfg_weight", 0.0)),
                    temperature=float(request.get("temperature", 0.8)),
                    norm_loudness=bool(request.get("norm_loudness", True)),
                )
            samples = np.asarray(
                wav.squeeze().detach().cpu().numpy(), dtype=np.float32
            )
            _reply(out, {"ok": True, "rate": rate}, samples.tobytes())
        except Exception as e:  # noqa: BLE001
            # One bad sentence must not kill the worker; the book has more.
            _reply(out, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
