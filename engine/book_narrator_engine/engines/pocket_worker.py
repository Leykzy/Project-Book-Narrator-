"""Kyutai Pocket TTS, running in its OWN interpreter. README §5, Phase 6.

This file is never imported by the engine. It is executed by
`engine/.venv-pocket/Scripts/python.exe`, for the same reason Chatterbox had
its own interpreter: Pocket TTS wants torch and numpy >= 2 and a stack the
engine's own environment does not carry, and the engine must not be made to
resolve against it. See `pocket.py` for the other end of this pipe.

**Why this engine and not Chatterbox.** Measured on this machine against the
same human reference clip, synthesising the same five sentences:

    Pocket TTS (100M)    RTF 0.49   1.5 GB peak   0.9s load
    Chatterbox Nano      RTF 2.97   4.2 GB peak  21.2s load
    Chatterbox (full)    RTF ~20    3.1 GB peak

RTF is compute seconds per audio second, so 0.49 means a chapter is written
faster than it can be listened to. For a 23-chapter book that is 2.3 hours
instead of 90. CONTEXT §30 records the whole comparison.

**The protocol.** One JSON request per line on stdin. Each reply is one JSON
line, and when it carries audio that line is followed by exactly `bytes` of
raw little-endian float32:

    -> {"op": "synth", "text": "Hello.", "voice": "alba"}
    <- {"ok": true, "rate": 24000, "bytes": 96000}<newline><96000 bytes>

    -> {"op": "synth", "text": "Hello.", "clip": "voices/me.wav"}
    -> {"op": "ready"}
    -> {"op": "quit"}

**Voice states are built once and kept.** Conditioning on a clip costs about
six seconds — the model card calls it "relatively slow" — and a chapter has
hundreds of sentences. `generate_audio` takes `copy_state=True` by default
and deep-copies internally, so one cached state is safe to reuse for a whole
book without each sentence inheriting the last one's context. This is the
mistake the Chatterbox path made: both of its classes re-run
`prepare_conditionals` on every `generate` call that is handed a clip, which
is why the first Chatterbox measurement was slower than the model really is.

Anything the model prints while loading goes to stderr. stdout carries the
protocol and nothing else, or the first progress bar would be read as a
reply.
"""

from __future__ import annotations

import json
import os
import sys

# Our own `pocket.py` — the other end of this pipe — sits in this very
# directory, and running a script puts its directory on sys.path first. The
# same collision that made `from chatterbox.tts import ...` resolve to the
# client module would happen here, so the directory simply comes off the
# path. Nothing here is imported from alongside this file.
_here = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != _here]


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
    # Everything that follows imports torch, which chatters. Nothing but the
    # protocol may reach the real stdout.
    sys.stdout = sys.stderr

    try:
        import numpy as np
        from pocket_tts import TTSModel
    except Exception as e:  # noqa: BLE001
        _reply(out, {"ok": False, "fatal": True, "error": f"import failed: {e}"})
        return 1

    model = None
    rate = 0
    #: voice spec -> conditioning state. See the module docstring: built once.
    states: dict[str, object] = {}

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
            # handshake can confirm the worker is alive without paying for a
            # model load that may never be used. Here that load is under a
            # second, but the shape matches the Chatterbox worker.
            try:
                _log("loading pocket-tts ...")
                model = TTSModel.load_model()
                rate = int(model.sample_rate)
                _log(f"pocket-tts ready at {rate} Hz")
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

        # A recorded clip wins over a preset name, so a cloned voice is never
        # silently served by a stranger with the same id.
        spec = request.get("clip") or request.get("voice") or "alba"

        try:
            if spec not in states:
                _log(f"conditioning on {spec} ...")
                states[spec] = model.get_state_for_audio_prompt(spec)
                _log("conditioned")
        except Exception as e:  # noqa: BLE001
            # A missing clip or an unknown preset is not recoverable by
            # retrying the next sentence in the same voice, so say so loudly
            # rather than returning silence for every line of the book.
            _reply(
                out,
                {
                    "ok": False,
                    "fatal": True,
                    "error": f"could not use voice {spec!r}: {type(e).__name__}: {e}",
                },
            )
            return 1

        try:
            # No copy here on purpose: `copy_state` defaults to True and the
            # library deep-copies the state itself, so the cached state is
            # left intact for the next sentence. Copying it again outside
            # would only cost memory.
            audio = model.generate_audio(states[spec], text)
            samples = np.asarray(
                audio.detach().cpu().numpy() if hasattr(audio, "detach") else audio,
                dtype=np.float32,
            ).squeeze()
            _reply(out, {"ok": True, "rate": rate}, samples.tobytes())
        except Exception as e:  # noqa: BLE001
            # One bad sentence must not kill the worker; the book has more.
            _reply(out, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
