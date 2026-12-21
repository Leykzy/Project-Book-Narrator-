"""Loudness: measurement, and the one constant gain. Phase 6.

The rule under test is small but the reasoning behind it is not, so each case
below names the real situation it stands for rather than only its arithmetic.
"""
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from book_narrator_engine import loudness as L

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH"
)


def _tone(path: Path, seconds=4.0, rate=24000, amplitude=0.2, freq=220.0):
    """Speech-ish enough for BS.1770: continuous, band-limited, steady."""
    t = np.arange(int(seconds * rate), dtype=np.float64) / rate
    wave = amplitude * np.sin(2 * np.pi * freq * t)
    sf.write(str(path), wave.astype(np.float32), rate)
    return path


# ---- the gain rule -------------------------------------------------------


def test_quiet_audio_is_brought_up_to_target():
    measured = L.Loudness(lufs=L.TARGET_LUFS - 12.0, true_peak_dbtp=-20.0)
    assert L.gain_db(measured) == pytest.approx(12.0)
    assert not L.is_peak_limited(measured)


def test_loud_audio_is_brought_down_to_target():
    measured = L.Loudness(lufs=L.TARGET_LUFS + 6.0, true_peak_dbtp=-2.0)
    assert L.gain_db(measured) == pytest.approx(-6.0)


def test_the_ceiling_wins_when_the_peaks_are_already_high():
    """The real case: Chatterbox Nano normalises each sentence upward and
    touched 1.000 on one sample, so there is no headroom left to spend on
    reaching the loudness target."""
    measured = L.Loudness(lufs=L.TARGET_LUFS - 12.0, true_peak_dbtp=-0.5)
    assert L.gain_db(measured) == pytest.approx(-1.0)
    assert L.is_peak_limited(measured)


def test_the_gain_never_puts_a_peak_over_the_ceiling():
    for lufs in np.arange(-45.0, -5.0, 2.5):
        for peak in np.arange(-40.0, 0.0, 2.5):
            measured = L.Loudness(float(lufs), float(peak))
            assert (
                peak + L.gain_db(measured) <= L.TRUE_PEAK_CEILING_DBTP + 1e-9
            ), (lufs, peak)


def test_silence_is_left_alone():
    measured = L.Loudness(lufs=-91.0, true_peak_dbtp=-85.0)
    assert L.gain_db(measured) == 0.0
    assert not L.is_peak_limited(measured)


def test_peak_to_loudness_ratio_is_reported():
    """20.8 LU is what the benchmark clip measured, and it is the number that
    explains why a -16 target would have been unreachable."""
    measured = L.Loudness(lufs=-32.7, true_peak_dbtp=-11.9)
    assert measured.peak_to_loudness == pytest.approx(20.8)


def test_the_target_is_inside_the_acx_audiobook_range():
    """-20, not the -16 podcast convention. If someone retunes this, the
    reason it was chosen should fail loudly rather than silently."""
    assert -23.0 <= L.TARGET_LUFS <= -18.0
    assert L.TRUE_PEAK_CEILING_DBTP < 0.0


# ---- measurement ---------------------------------------------------------


@needs_ffmpeg
def test_a_quiet_file_measures_quiet_and_a_loud_one_loud(tmp_path):
    quiet = L.measure(_tone(tmp_path / "quiet.wav", amplitude=0.02))
    loud = L.measure(_tone(tmp_path / "loud.wav", amplitude=0.5))
    assert quiet is not None and loud is not None
    assert loud.lufs > quiet.lufs + 15.0
    assert loud.true_peak_dbtp > quiet.true_peak_dbtp + 15.0


@needs_ffmpeg
def test_raw_float32_and_wav_measure_the_same(tmp_path):
    """Stage 5 measures a headerless scratch file; the voice store measures a
    decoded clip. Both paths must agree or the two halves disagree on level."""
    wav = _tone(tmp_path / "t.wav", amplitude=0.25)
    data, rate = sf.read(str(wav), dtype="float32")
    raw = tmp_path / "t.f32"
    data.tofile(str(raw))

    from_wav = L.measure(wav)
    from_raw = L.measure(raw, raw_rate=rate)
    assert from_wav is not None and from_raw is not None
    assert from_raw.lufs == pytest.approx(from_wav.lufs, abs=0.5)


@needs_ffmpeg
def test_applying_the_gain_lands_on_target(tmp_path):
    """End to end: measure, apply, re-measure. The whole contract in one."""
    quiet = _tone(tmp_path / "quiet.wav", seconds=6.0, amplitude=0.02)
    measured = L.measure(quiet)
    assert measured is not None
    gain = L.gain_db(measured)
    assert gain > 10.0, "a very quiet tone should need a large boost"

    out = tmp_path / "levelled.wav"
    subprocess.run(
        [shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(quiet), "-af", f"volume={gain:.2f}dB", str(out)],
        check=True, capture_output=True,
    )
    after = L.measure(out)
    assert after is not None
    assert after.lufs == pytest.approx(L.TARGET_LUFS, abs=1.0)
    assert after.true_peak_dbtp <= L.TRUE_PEAK_CEILING_DBTP + 0.5


@needs_ffmpeg
def test_an_unreadable_file_measures_as_none(tmp_path):
    """Measurement failing must not raise; the caller leaves audio alone."""
    junk = tmp_path / "not_audio.wav"
    junk.write_bytes(b"this is not a wav file at all")
    assert L.measure(junk) is None


# ---- mastering a chapter: gain to target, limiter on the peaks ------------


def test_a_chapter_is_always_gained_to_the_target():
    """The §31 rule stopped at the peak ceiling, so every chapter of a peaky
    voice stopped somewhere different. Now the gain reaches target and the
    limiter takes what crosses the ceiling."""
    peaky = L.Loudness(lufs=-27.0, true_peak_dbtp=-3.0)   # PLR 24, like Karen
    plan = L.master_plan(peaky)
    assert plan.gain_db == pytest.approx(L.TARGET_LUFS + 27.0)
    assert plan.limited
    # Peak after gain would be -3 + 4 = +1.0; the limiter holds it at -2.0.
    assert plan.limit_db == pytest.approx(3.0)


def test_a_tame_chapter_is_never_limited():
    tame = L.Loudness(lufs=-28.0, true_peak_dbtp=-16.0)
    plan = L.master_plan(tame)
    assert not plan.limited
    assert plan.limit_db == 0.0


def test_the_limiter_is_capped_and_the_chapter_falls_short_instead():
    """Crushing consonants to hit a number is the wrong trade. Past the cap,
    the chapter is brought only as far as the cap allows."""
    savage = L.Loudness(lufs=-40.0, true_peak_dbtp=-2.0)  # PLR 38: pathological
    plan = L.master_plan(savage)
    assert plan.limit_db == pytest.approx(L.MAX_LIMIT_DB)
    assert plan.gain_db < L.TARGET_LUFS + 40.0
    # And the arithmetic still holds: peak + gain - ceiling == limit.
    assert (-2.0 + plan.gain_db) - L.LIMIT_CEILING_DB == pytest.approx(plan.limit_db)


def test_silence_is_left_alone_by_mastering_too():
    plan = L.master_plan(L.Loudness(lufs=-90.0, true_peak_dbtp=-80.0))
    assert plan == L.Master(0.0, 0.0)


def test_reference_clips_still_use_the_peak_safe_rule():
    """Clips must never be limited: a limiter shapes the transients a voice
    clone copies. `gain_db` keeps stopping at the ceiling for them."""
    peaky = L.Loudness(lufs=-27.0, true_peak_dbtp=-3.0)
    assert peaky.true_peak_dbtp + L.gain_db(peaky) <= L.TRUE_PEAK_CEILING_DBTP + 1e-9


def test_the_limiter_does_not_make_up_its_own_gain():
    """alimiter's default auto-level would quietly undo the target."""
    assert "level=disabled" in L.limiter_filter()
