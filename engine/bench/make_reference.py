"""Produce the reference clip every model clones from. Phase 6.

Cloning has to be compared against *the same* reference or the comparison is
meaningless, and we have no human recording on this machine. So the reference
is synthesised with Kokoro, which README section 5 already anticipates: "a
Kokoro sample can be used as the clip".

It is also the neutral choice. None of the three models under test produced
it, so none of them starts with an advantage.

**The limit, stated rather than discovered later:** cloning a clean synthetic
voice is an easier problem than cloning a real room-recorded human one. These
numbers say which model clones *this* clip best, not how each would handle a
phone recording. Re-run with `--clip` pointing at a real recording to answer
that, which is a different and more demanding question.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from passage import REFERENCE_TEXT  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", default="bm_daniel",
                        help="Kokoro voice to read the reference in")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    from book_narrator_engine.engines.tts import KokoroEngine

    out = Path(args.out) if args.out else (
        Path(__file__).resolve().parent / "results" / "reference.wav"
    )
    out.parent.mkdir(parents=True, exist_ok=True)

    engine = KokoroEngine()
    if args.voice not in engine.voices():
        print(f"unknown voice {args.voice!r}; have: {engine.voices()}",
              file=sys.stderr)
        return 2

    samples = engine.synth(REFERENCE_TEXT, args.voice)
    sf.write(str(out), samples, engine.sample_rate)

    seconds = len(samples) / engine.sample_rate
    print(f"wrote {out}")
    print(f"  voice   : {args.voice}")
    print(f"  length  : {seconds:.1f}s")
    print(f"  rate    : {engine.sample_rate} Hz")
    if seconds < 5:
        print("  WARNING: shorter than the 5-10s these models ask for")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
