"""Benchmark worker for Kyutai Pocket TTS. Phase 6.

Same pipe protocol as `worker_chatterbox.py`, so the driver measures both the
same way and the comparison is like for like.

Pocket TTS splits cloning into two steps of its own accord: building a voice
state from a clip (its model card calls this "relatively slow") and then
synthesising with that state. That is the same shape as the hoisted
conditioning in the Chatterbox worker, so `voice` and `synth` map onto it
directly.

Lives in its own virtualenv: pocket-tts needs numpy >= 2 and chatterbox-tts
needs numpy < 2.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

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
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", default=None, help="preset voice name, if no clip")
    args = parser.parse_args()

    out = sys.stdout.buffer
    sys.stdout = sys.stderr

    try:
        import numpy as np
        import torch  # noqa: F401 - imported for parity and thread control
        from pocket_tts import TTSModel
    except Exception as e:  # noqa: BLE001
        _reply(out, {"ok": False, "fatal": True, "error": f"import failed: {e}"})
        return 1

    model = None
    rate = 0
    state = None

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

        if op == "load":
            try:
                started = time.perf_counter()
                _log("loading pocket-tts ...")
                model = TTSModel.load_model()
                rate = int(model.sample_rate)
                elapsed = time.perf_counter() - started
                _log(f"ready at {rate} Hz in {elapsed:.1f}s")
                _reply(out, {"ok": True, "rate": rate, "seconds": elapsed})
            except Exception as e:  # noqa: BLE001
                _reply(
                    out,
                    {"ok": False, "fatal": True, "error": f"{type(e).__name__}: {e}"},
                )
                return 1
            continue

        if model is None:
            _reply(out, {"ok": False, "error": "send load first"})
            continue

        if op == "voice":
            clip = request.get("clip") or args.voice or "alba"
            try:
                started = time.perf_counter()
                state = model.get_state_for_audio_prompt(clip)
                elapsed = time.perf_counter() - started
                _reply(out, {"ok": True, "seconds": elapsed})
            except Exception as e:  # noqa: BLE001
                _reply(
                    out,
                    {"ok": False, "fatal": True, "error": f"{type(e).__name__}: {e}"},
                )
            continue

        if op != "synth":
            _reply(out, {"ok": False, "error": f"unknown op {op!r}"})
            continue

        text = (request.get("text") or "").strip()
        if not text:
            _reply(out, {"ok": True, "rate": rate}, b"")
            continue

        if state is None:
            _reply(out, {"ok": False, "error": "send voice first"})
            continue

        try:
            # The voice state is consumed/advanced by generation in streaming
            # models, so hand each sentence its own copy if the object
            # supports it. Without this a second sentence can continue the
            # first one's context instead of starting clean.
            per_call = state
            for cloner in ("deepcopy_for_generation", "clone", "copy"):
                fn = getattr(state, cloner, None)
                if callable(fn):
                    try:
                        per_call = fn()
                        break
                    except Exception:  # noqa: BLE001
                        per_call = state

            started = time.perf_counter()
            audio = model.generate_audio(per_call, text)
            elapsed = time.perf_counter() - started

            samples = np.asarray(
                audio.detach().cpu().numpy() if hasattr(audio, "detach") else audio,
                dtype=np.float32,
            ).squeeze()
            _reply(
                out,
                {"ok": True, "rate": rate, "seconds": elapsed},
                samples.tobytes(),
            )
        except Exception as e:  # noqa: BLE001
            _reply(out, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
