"""Benchmark worker for Kokoro — the control. Phase 6.

Kokoro cannot clone a voice, so it is not a candidate to replace Chatterbox.
It is in the benchmark for two reasons:

* **A speed and resource floor.** Every other number means more next to what
  the engine already does on this machine every day.
* **A blind control on the premise.** The whole reason for this exercise is
  that Kokoro "is not very good at expressing emotions". That is very
  probably true, but it is a claim about audio, and the only way to hold the
  other models to a standard is to have the thing they must beat in the same
  listening test, unlabelled.

Runs in the engine's own virtualenv — no separate environment needed, since
Kokoro is a first-class dependency. `voice` is a no-op: the reference clip is
ignored, because there is nothing here that can use it.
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
    # The same voice the reference clip was read in, so the control is the
    # nearest thing to "what we ship today" rather than an arbitrary pick.
    parser.add_argument("--voice", default="bm_daniel")
    args = parser.parse_args()

    out = sys.stdout.buffer
    sys.stdout = sys.stderr

    try:
        import numpy as np

        from book_narrator_engine.engines.tts import KokoroEngine
    except Exception as e:  # noqa: BLE001
        _reply(out, {"ok": False, "fatal": True, "error": f"import failed: {e}"})
        return 1

    engine = None
    rate = 0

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
                _log("loading kokoro ...")
                engine = KokoroEngine()
                rate = int(engine.sample_rate)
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

        if engine is None:
            _reply(out, {"ok": False, "error": "send load first"})
            continue

        if op == "voice":
            # Nothing to condition. Reported as 0s rather than refused, so the
            # table shows a real zero instead of a gap.
            _reply(out, {"ok": True, "seconds": 0.0})
            continue

        if op != "synth":
            _reply(out, {"ok": False, "error": f"unknown op {op!r}"})
            continue

        text = (request.get("text") or "").strip()
        if not text:
            _reply(out, {"ok": True, "rate": rate}, b"")
            continue

        try:
            started = time.perf_counter()
            samples = engine.synth(text, args.voice)
            elapsed = time.perf_counter() - started
            samples = np.asarray(samples, dtype=np.float32)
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
