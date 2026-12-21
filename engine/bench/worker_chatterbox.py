"""Benchmark worker for Chatterbox full / turbo / nano. Phase 6.

Runs inside a Chatterbox virtualenv, driven over the same pipe protocol the
production worker uses, with two additions the benchmark needs:

* a `load` op, so model-load time is measured on its own rather than hidden
  inside the first sentence, and
* a `voice` op, because **both Chatterbox classes re-run voice conditioning
  on every `generate` call** when handed an `audio_prompt_path`. Paying that
  once per sentence would be measuring the wrong thing, and would also be
  the wrong way to run a book. Conditioning is hoisted here and the per
  sentence calls pass no clip at all.

Selected with `--variant {full,turbo,nano}`. `nano` needs a chatterbox built
from the repository's master branch; the published 0.1.7 has no `nano=` flag.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

# Our production `chatterbox.py` client is NOT in this directory, but keep the
# same guard as the production worker: running a script puts its own directory
# first on sys.path, and a stray `chatterbox.py` beside it would shadow the
# real package. Nothing here is imported from alongside this file.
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


def _load(variant: str):
    """Return (model, sample_rate). Raises on failure."""
    if variant == "full":
        from chatterbox.tts import ChatterboxTTS

        model = ChatterboxTTS.from_pretrained(device="cpu")
    else:
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        if variant == "nano":
            model = ChatterboxTurboTTS.from_pretrained(device="cpu", nano=True)
        else:
            model = ChatterboxTurboTTS.from_pretrained(device="cpu")
    return model, int(getattr(model, "sr", 24000))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=["full", "turbo", "nano"], required=True)
    parser.add_argument("--exaggeration", type=float, default=0.5)
    parser.add_argument("--cfg-weight", type=float, default=0.5)
    args = parser.parse_args()

    out = sys.stdout.buffer
    # torch and the model print a great deal. stdout carries the protocol only.
    sys.stdout = sys.stderr

    try:
        import numpy as np
        import torch
    except Exception as e:  # noqa: BLE001
        _reply(out, {"ok": False, "fatal": True, "error": f"import failed: {e}"})
        return 1

    # Turbo's own defaults are exaggeration=0.0, cfg_weight=0.0 — it does not
    # use classifier-free guidance, which is most of why it is quicker. Honour
    # each variant's intended defaults rather than forcing the full model's.
    if args.variant in ("turbo", "nano"):
        exaggeration, cfg_weight = 0.0, 0.0
    else:
        exaggeration, cfg_weight = args.exaggeration, args.cfg_weight

    model = None
    rate = 0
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

        if op == "load":
            try:
                started = time.perf_counter()
                _log(f"loading chatterbox {args.variant} ...")
                model, rate = _load(args.variant)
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
            # Hoisted conditioning. After this, generate() is called with no
            # audio_prompt_path, so each sentence pays for synthesis only.
            clip = request.get("clip")
            try:
                started = time.perf_counter()
                if clip:
                    model.prepare_conditionals(clip, exaggeration=exaggeration)
                    conditioned_on = clip
                else:
                    conditioned_on = None  # the model's built-in voice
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

        try:
            kwargs = {"temperature": 0.8}
            # Only the full model treats these as live knobs; passing the
            # turbo defaults explicitly keeps the call identical across runs.
            kwargs["exaggeration"] = exaggeration
            kwargs["cfg_weight"] = cfg_weight
            if conditioned_on is None and request.get("clip"):
                # Conditioning was not hoisted (shouldn't happen) — fall back
                # rather than silently reading in the wrong voice.
                kwargs["audio_prompt_path"] = request["clip"]

            started = time.perf_counter()
            with torch.inference_mode():
                wav = model.generate(text, **kwargs)
            elapsed = time.perf_counter() - started

            samples = np.asarray(
                wav.squeeze().detach().cpu().numpy(), dtype=np.float32
            )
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
