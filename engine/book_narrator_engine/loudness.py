"""Loudness measurement and a single constant gain. Phase 6.

Shared by Stage 5, which levels a finished chapter, and the voice store,
which levels a reference clip on the way in. Both want the same thing: ONE
multiply for a whole piece of audio, chosen so the result sits at a known
loudness and never clips.

**Why not a filter that does this for us.** ffmpeg's `loudnorm` has a
two-pass mode that would be a one-liner, but with `linear=true` it silently
reverts to DYNAMIC mode whenever the linear gain would not fit under the peak
ceiling — and dynamic mode drags loud and quiet passages toward each other,
which is the pumping this module exists to avoid. So only `loudnorm`'s
measurement is used, and the gain is computed here where the fallback is
visible and deliberate.

**Why one gain and not per-sentence.** Normalising each sentence makes a
whisper and a shout equally loud, destroying the expressiveness an expressive
engine was chosen for. The level is a property of the recording; the dynamics
are the performance. Only the level gets fixed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

#: Loudness target for a finished CHAPTER, in LUFS (ITU-R BS.1770 integrated).
#:
#: -23, chosen by measurement on the first ten chapters of a real book
#: (CONTEXT §33). Every chapter is now brought to exactly this level and a
#: limiter trims the few peaks that would cross the ceiling. How hard that
#: limiter works is the price of the target:
#:
#:     target   spread across chapters   limiter takes off peaks by
#:     -20             0.20 LU                up to 7.0 dB  (audible)
#:     -23             0.05 LU                up to 4.0 dB  (normal mastering)
#:     -26             0.02 LU                up to 1.0 dB
#:
#: Before the limiter, -20 was "reachable" only in the sense that the gain
#: stopped at the peak ceiling - so every chapter of a peaky voice stopped
#: somewhere different and the book came out with a 2.2 LU spread. -23 is
#: the bottom of Audible's ACX range (-18 to -23), the spec written for
#: audiobooks.
TARGET_LUFS = -23.0

#: Where the limiter holds SAMPLE peaks. Half a dB under the true-peak ceiling
#: because a limiter works on samples while Opus decodes with inter-sample
#: overshoot; measured worst case after encoding: -1.7 dBTP.
LIMIT_CEILING_DB = -2.0

#: The most the limiter is ever allowed to take off. Past this a chapter is
#: brought to whatever level fits instead, and reported as short of target,
#: because crushing a voice's consonants to hit a number is the wrong trade.
MAX_LIMIT_DB = 6.0

#: How far a finished chapter may sit from target before Stage 5 corrects
#: the gain and encodes once more. Below ~1 LU a difference between two
#: chapters is hard to hear; 0.3 keeps the whole book well inside that.
SETTLE_TOLERANCE_LU = 0.3

#: True-peak ceiling in dBTP. Lossy encoders overshoot the sample peak, so
#: headroom below 0 is what keeps Opus from clipping on decode.
TRUE_PEAK_CEILING_DBTP = -1.5

#: Below this, BS.1770's gate makes the measurement meaningless. Leave it be.
SILENCE_LUFS = -70.0

#: A gain smaller than this is not worth an extra filter in the graph.
MIN_GAIN_DB = 0.1


@dataclass(frozen=True)
class Loudness:
    """What a piece of audio measured."""

    lufs: float
    true_peak_dbtp: float

    @property
    def peak_to_loudness(self) -> float:
        """How much headroom this material needs above its average level.

        Speech is usually 10-15 LU. Much more than that means the loudness
        target cannot be reached without a limiter, which is worth knowing
        before blaming the normalisation.
        """
        return self.true_peak_dbtp - self.lufs


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg is not on PATH; loudness needs it to measure")
    return exe


def measure(
    path: Path, *, raw_rate: int | None = None, raw_channels: int = 1
) -> Loudness | None:
    """Integrated loudness and true peak of an audio file.

    `raw_rate` says the file is headerless float32 and gives its sample rate;
    without it the file is decoded normally, so wav/mp3/flac all work.

    Returns None when ffmpeg could not measure it, which lets a caller leave
    the audio alone rather than fail outright.
    """
    command = [ffmpeg(), "-hide_banner", "-nostats"]
    if raw_rate is not None:
        command += ["-f", "f32le", "-ar", str(raw_rate), "-ac", str(raw_channels)]
    command += ["-i", str(path), "-af", "loudnorm=print_format=json", "-f", "null", "-"]

    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None

    # The JSON block is the last thing on stderr, after the filter's own log.
    text = done.stderr
    start, end = text.rfind("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start : end + 1])
        return Loudness(float(data["input_i"]), float(data["input_tp"]))
    except (ValueError, KeyError, TypeError):
        return None


def gain_db(
    measured: Loudness,
    target_lufs: float = TARGET_LUFS,
    ceiling_dbtp: float = TRUE_PEAK_CEILING_DBTP,
) -> float:
    """The single constant gain, in dB.

    Whichever is smaller: the gain that hits the loudness target, or the gain
    that puts the loudest true peak on the ceiling. So audio reaches target
    when it can, and is peak-limited instead when its peaks are unusually high
    for its loudness — which is what an engine that normalises its own
    sentences upward produces. Never clips, never compresses, one multiply.
    """
    if measured.lufs <= SILENCE_LUFS:
        return 0.0
    return min(target_lufs - measured.lufs, ceiling_dbtp - measured.true_peak_dbtp)


def is_peak_limited(
    measured: Loudness,
    target_lufs: float = TARGET_LUFS,
    ceiling_dbtp: float = TRUE_PEAK_CEILING_DBTP,
) -> bool:
    """Did the ceiling stop this reaching the loudness target?"""
    if measured.lufs <= SILENCE_LUFS:
        return False
    return (ceiling_dbtp - measured.true_peak_dbtp) < (target_lufs - measured.lufs)


@dataclass(frozen=True)
class Master:
    """What to do to one chapter: a gain, and how much limiting it implies.

    `limit_db` is how far the loudest peak would sit over `LIMIT_CEILING_DB`
    after the gain - the amount the limiter has to remove. Zero means the
    limiter never engages and the chapter is a plain multiply.
    """

    gain_db: float
    limit_db: float

    @property
    def limited(self) -> bool:
        return self.limit_db > MIN_GAIN_DB


def master_plan(
    measured: Loudness,
    target_lufs: float = TARGET_LUFS,
    ceiling_db: float = LIMIT_CEILING_DB,
    max_limit_db: float = MAX_LIMIT_DB,
) -> Master:
    """Gain a CHAPTER to the target, leaving the peaks to the limiter.

    Unlike `gain_db`, this does not stop at the peak ceiling - stopping there
    is what made chapters of the same book land at different levels, since
    each stopped wherever its own peaks were. Instead every chapter reaches
    the target and a limiter trims what crosses the ceiling, which is a few
    transients per sentence, not the sentence.

    Capped: the limiter never removes more than `max_limit_db`. A chapter
    whose peaks would need more is brought only as far as that allows, and
    its `limit_db` says so.

    `gain_db` remains the rule for REFERENCE CLIPS, which must never be
    limited: a limiter shapes the very transients a voice clone copies.
    """
    if measured.lufs <= SILENCE_LUFS:
        return Master(0.0, 0.0)
    gain = target_lufs - measured.lufs
    over = (measured.true_peak_dbtp + gain) - ceiling_db
    if over > max_limit_db:
        gain -= over - max_limit_db
        over = max_limit_db
    return Master(gain, max(0.0, over))


def limiter_filter(ceiling_db: float = LIMIT_CEILING_DB) -> str:
    """The ffmpeg limiter: brickwall at the ceiling, 5 ms look-ahead.

    `level=disabled` matters: alimiter's default auto-level would make up the
    gain it removed, quietly undoing the target. Attack 5 ms catches a
    plosive without smearing it; release 50 ms recovers between syllables,
    which is what keeps it from pumping across a sentence.
    """
    limit = 10 ** (ceiling_db / 20)
    return f"alimiter=limit={limit:.4f}:attack=5:release=50:level=disabled"
