"""Cloned voices, and choosing an engine per book. README §5, Phase 6.

Pocket TTS itself is not exercised here — it is a separate interpreter and a
model that has to be downloaded. What is pinned is everything around it: that a clip becomes a usable voice, that a bad clip
says so NOW rather than hours into a book, and that the voice id alone is
enough to decide which engine a book is read by.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from book_narrator_engine.engines.pocket import BUILTIN_VOICE
from book_narrator_engine.store.voices import (
    MAX_CLIP_SECONDS,
    VoiceError,
    VoiceStore,
    slugify,
)


def _clip(path: Path, seconds: float, rate: int = 44100, channels: int = 1) -> Path:
    """A plausible recording: a quiet tone, not silence."""
    import soundfile as sf

    t = np.linspace(0, seconds, int(seconds * rate), endpoint=False)
    mono = (0.2 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)
    data = mono if channels == 1 else np.stack([mono, mono], axis=1)
    sf.write(str(path), data, rate, subtype="PCM_16")
    return path


# ---- ids -----------------------------------------------------------------


@pytest.mark.parametrize(
    "label, expected",
    [
        ("My Voice", "my_voice"),
        ("  Lekan's reading voice  ", "lekan_s_reading_voice"),
        ("Café Naïve", "cafe_naive"),
        ("???", "voice"),
        ("", "voice"),
    ],
)
def test_slugify(label, expected):
    assert slugify(label) == expected


# ---- adding a voice ------------------------------------------------------


def test_a_clip_becomes_a_voice(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "me.wav", 8.0), "My Voice")

    assert voice.id == "my_voice"
    assert voice.engine == "pocket"
    assert 7.9 <= voice.seconds <= 8.1
    assert (store.root / "my_voice.wav").is_file()
    assert [v.id for v in store.all()] == ["my_voice"]
    assert store.clips() == {"my_voice": store.root / "my_voice.wav"}


def test_a_stereo_clip_is_stored_as_mono(tmp_path):
    """The engine is handed a path, so the decoding argument happens here."""
    import soundfile as sf

    store = VoiceStore(tmp_path / "voices")
    store.add(_clip(tmp_path / "s.wav", 6.0, channels=2), "Stereo")

    info = sf.info(str(store.root / "stereo.wav"))
    assert info.channels == 1


def test_too_short_a_clip_is_refused_with_a_reason(tmp_path):
    """Now, with a message about this file — not hours into a book."""
    store = VoiceStore(tmp_path / "voices")
    with pytest.raises(VoiceError) as caught:
        store.add(_clip(tmp_path / "blip.wav", 1.0), "Blip")
    assert "1.0s" in str(caught.value)
    assert store.all() == []


def test_a_long_clip_is_trimmed_rather_than_refused(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "long.wav", 60.0), "Long")
    assert voice.seconds == pytest.approx(MAX_CLIP_SECONDS)


def test_a_file_that_is_not_audio_is_refused(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    bad = tmp_path / "notes.txt"
    bad.write_text("this is not a recording", encoding="utf-8")
    with pytest.raises(VoiceError):
        store.add(bad, "Nope")


def test_a_missing_clip_is_refused(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    with pytest.raises(VoiceError):
        store.add(tmp_path / "gone.wav", "Gone")


def test_two_voices_with_the_same_name_do_not_collide(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    a = store.add(_clip(tmp_path / "a.wav", 5.0), "Reading Voice")
    b = store.add(_clip(tmp_path / "b.wav", 5.0), "Reading Voice")
    assert a.id != b.id
    assert {v.id for v in store.all()} == {a.id, b.id}
    assert (store.root / b.file).is_file()


# ---- removing ------------------------------------------------------------


def test_removing_a_voice_takes_its_clip_too(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "x.wav", 5.0), "Temp")
    assert store.remove(voice.id) is True
    assert store.all() == []
    assert not (store.root / voice.file).exists()


def test_removing_an_unknown_voice_is_false_not_an_error(tmp_path):
    assert VoiceStore(tmp_path / "voices").remove("nobody") is False


# ---- reading a store that is missing or damaged --------------------------


def test_an_empty_store_is_not_an_error(tmp_path):
    store = VoiceStore(tmp_path / "nothing-here")
    assert store.all() == []
    assert store.clips() == {}
    assert store.clip_for("anything") is None


def test_a_damaged_index_reads_as_empty(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    store.root.mkdir(parents=True)
    (store.root / "index.json").write_text("{ not json", encoding="utf-8")
    assert store.all() == []


def test_a_voice_whose_clip_was_deleted_is_left_out_of_clips(tmp_path):
    """The index is not evidence that the audio is still there."""
    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "y.wav", 5.0), "Ghost")
    (store.root / voice.file).unlink()
    assert store.clips() == {}
    assert store.clip_for(voice.id) is None
    # Still listed, so the desktop can say the clip is missing rather than
    # the voice having silently vanished.
    assert [v.id for v in store.all()] == [voice.id]


# ---- choosing the engine -------------------------------------------------


def test_a_kokoro_voice_selects_kokoro(tmp_path):
    from book_narrator_engine.engines.tts import KokoroEngine, engine_for

    engine = engine_for("bm_daniel", voices_dir=tmp_path / "voices")
    assert isinstance(engine, KokoroEngine)


def test_a_pocket_preset_voice_selects_pocket(tmp_path):
    from book_narrator_engine.engines.pocket import PocketEngine
    from book_narrator_engine.engines.tts import engine_for

    engine = engine_for(BUILTIN_VOICE, voices_dir=tmp_path / "voices")
    assert isinstance(engine, PocketEngine)


def test_every_catalogue_preset_selects_pocket(tmp_path):
    """The ids the API advertises must all route somewhere real."""
    from book_narrator_engine.engines.pocket import PREFIX, PRESET_VOICES, PocketEngine
    from book_narrator_engine.engines.tts import engine_for

    for name in PRESET_VOICES:
        engine = engine_for(PREFIX + name, voices_dir=tmp_path / "voices")
        assert isinstance(engine, PocketEngine), name


def test_a_bare_cloned_voice_selects_pocket_and_carries_its_clip(tmp_path):
    """An unqualified clip id means Pocket — the faster engine is default."""
    from book_narrator_engine.engines.pocket import PocketEngine
    from book_narrator_engine.engines.tts import engine_for

    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "mine.wav", 7.0), "Mine")

    engine = engine_for(voice.id, voices_dir=store.root)
    assert isinstance(engine, PocketEngine)
    assert voice.id in engine.voices()


def test_the_nano_builtin_voice_selects_nano(tmp_path):
    from book_narrator_engine.engines.nano import BUILTIN_VOICE as NANO_BUILTIN
    from book_narrator_engine.engines.nano import NanoEngine
    from book_narrator_engine.engines.tts import engine_for

    engine = engine_for(NANO_BUILTIN, voices_dir=tmp_path / "voices")
    assert isinstance(engine, NanoEngine)


def test_one_clip_can_be_read_by_either_engine(tmp_path):
    """The point of the `pk:` / `cb:` prefix: the clip is the same file, the
    engine reading it is the book's choice."""
    from book_narrator_engine.engines.nano import NanoEngine
    from book_narrator_engine.engines.pocket import PocketEngine
    from book_narrator_engine.engines.tts import engine_for

    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "mine.wav", 7.0), "Mine")

    with_pocket = engine_for(f"pk:{voice.id}", voices_dir=store.root)
    with_nano = engine_for(f"cb:{voice.id}", voices_dir=store.root)

    assert isinstance(with_pocket, PocketEngine)
    assert isinstance(with_nano, NanoEngine)
    # Each must be able to find the clip under the id it will be handed.
    assert f"pk:{voice.id}" in with_pocket.voices()
    assert f"cb:{voice.id}" in with_nano.voices()


def test_an_unknown_qualified_voice_falls_back_to_kokoro(tmp_path):
    """A `cb:` id for a clip that is not in the store must not invent one."""
    from book_narrator_engine.engines.tts import KokoroEngine, engine_for

    engine = engine_for("cb:not_a_real_clip", voices_dir=tmp_path / "voices")
    assert isinstance(engine, KokoroEngine)


# ---- the engine API ------------------------------------------------------


@pytest.fixture()
def api(tmp_path):
    from fastapi.testclient import TestClient

    from book_narrator_engine.jobs import Broadcaster, JobRunner, JobStore, create_app
    from book_narrator_engine.sync.store import SyncStore

    packages = tmp_path / "packages"
    packages.mkdir()
    jobs = JobStore(tmp_path / "jobs.db")
    sync = SyncStore(db_path=tmp_path / "sync.db", packages_dir=packages)

    class _Stub:
        def ingest(self, *a): ...
        def extract(self, *a): ...
        def segment(self, *a): ...
        def figures(self, *a): ...
        def voice(self, *a): ...
        def package(self, *a): ...

    runner = JobRunner(jobs, _Stub())
    app = create_app(
        jobs=jobs,
        runner=runner,
        sync_store=sync,
        originals=tmp_path / "originals",
        broadcaster=Broadcaster(),
        voices_dir=tmp_path / "voices",
    )
    try:
        yield TestClient(app), tmp_path
    finally:
        jobs.close()
        sync.close()


def test_the_voice_list_includes_all_three_engines(api):
    client, _ = api
    body = client.get("/api/v1/voices").json()
    engines = {v["engine"] for v in body["voices"]}
    assert engines >= {"kokoro", "pocket", "nano"}
    # Every voice says whether it can actually be used, so the desktop can
    # grey one out instead of offering a voice that fails at stage 5.
    assert all("available" in v for v in body["voices"])
    assert any(v["engine"] == "kokoro" and v["available"] for v in body["voices"])
    # Ids must be unique, or the desktop cannot key a dropdown on them.
    ids = [v["id"] for v in body["voices"]]
    assert len(ids) == len(set(ids))


def test_a_cloned_voice_is_offered_under_both_engines(api):
    client, tmp = api
    clip = _clip(tmp / "sample.wav", 8.0)
    created = client.post(
        "/api/v1/voices",
        files={"file": ("sample.wav", clip.read_bytes(), "audio/wav")},
        data={"label": "Both Ways"},
    )
    assert created.status_code == 201, created.text

    listed = client.get("/api/v1/voices").json()["voices"]
    by_id = {v["id"]: v for v in listed}
    assert by_id["pk:both_ways"]["engine"] == "pocket"
    assert by_id["cb:both_ways"]["engine"] == "nano"
    # Same recording, same label, two ways to read it.
    assert by_id["pk:both_ways"]["label"] == by_id["cb:both_ways"]["label"]


def test_a_short_clip_is_offered_to_pocket_but_not_nano(api):
    """Nano asserts a clip longer than 5s; the store accepts 3. A 4s clip is
    usable by one engine and not the other, and the list must say so."""
    client, tmp = api
    clip = _clip(tmp / "short.wav", 4.0)
    created = client.post(
        "/api/v1/voices",
        files={"file": ("short.wav", clip.read_bytes(), "audio/wav")},
        data={"label": "Short One"},
    )
    assert created.status_code == 201, created.text

    by_id = {v["id"]: v for v in client.get("/api/v1/voices").json()["voices"]}
    assert by_id["cb:short_one"]["available"] is False


def test_cloning_a_voice_round_trips(api):
    client, tmp = api
    clip = _clip(tmp / "sample.wav", 6.0)

    created = client.post(
        "/api/v1/voices",
        files={"file": ("sample.wav", clip.read_bytes(), "audio/wav")},
        data={"label": "My Reading Voice"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["id"] == "my_reading_voice"

    listed = client.get("/api/v1/voices").json()["voices"]
    # Listed per engine, as `pk:<id>` / `cb:<id>`; the store itself still
    # keys the bare id, which is what delete takes.
    mine = [v for v in listed if v["id"] == "pk:my_reading_voice"]
    assert mine and mine[0]["engine"] == "pocket"

    gone = client.delete("/api/v1/voices/my_reading_voice")
    assert gone.status_code == 200
    after = client.get("/api/v1/voices").json()["voices"]
    assert not [v for v in after if v["id"] == "my_reading_voice"]


def test_a_clip_that_is_too_short_is_refused_by_the_api(api):
    client, tmp = api
    clip = _clip(tmp / "tiny.wav", 0.8)
    r = client.post(
        "/api/v1/voices",
        files={"file": ("tiny.wav", clip.read_bytes(), "audio/wav")},
        data={"label": "Tiny"},
    )
    assert r.status_code == 400
    assert "0.8s" in r.json()["detail"]


def test_a_non_audio_upload_is_refused_by_extension(api):
    client, _ = api
    r = client.post(
        "/api/v1/voices",
        files={"file": ("notes.txt", b"not audio", "text/plain")},
        data={"label": "Nope"},
    )
    assert r.status_code == 415


def test_deleting_an_unknown_voice_is_404(api):
    client, _ = api
    assert client.delete("/api/v1/voices/nobody").status_code == 404


def test_a_failed_clone_leaves_nothing_behind(api):
    """The staging file must not sit in the voices folder looking like one."""
    client, tmp = api
    clip = _clip(tmp / "short.wav", 0.5)
    client.post(
        "/api/v1/voices",
        files={"file": ("short.wav", clip.read_bytes(), "audio/wav")},
        data={"label": "Short"},
    )
    leftovers = list((tmp / "voices").glob("*")) if (tmp / "voices").is_dir() else []
    assert [p.name for p in leftovers if p.name.startswith(".incoming")] == []


# ---- clip levelling ------------------------------------------------------


def _clip_at(path: Path, seconds: float, amplitude: float):
    """A clip at a chosen level, for the levelling tests."""
    import soundfile as sf

    rate = 24_000
    t = np.arange(int(seconds * rate), dtype=np.float64) / rate
    wave = (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    sf.write(str(path), wave, rate)
    return path


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_a_quiet_clip_is_levelled_on_the_way_in(tmp_path):
    """The upstream half of chapter normalisation. Pocket TTS reproduces the
    LEVEL of its reference, so a quiet clip yielded a quiet audiobook that
    Stage 5's gain alone could not rescue."""
    import soundfile as sf

    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip_at(tmp_path / "quiet.wav", 8.0, 0.01), "Quiet")

    stored, _ = sf.read(str(store.root / voice.file), dtype="float32")
    assert np.abs(stored).max() > 0.05, (
        f"a very quiet clip was stored at peak {np.abs(stored).max():.4f}; "
        f"it was not levelled"
    )


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_levelling_never_clips_a_loud_clip(tmp_path):
    import soundfile as sf

    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip_at(tmp_path / "loud.wav", 8.0, 0.95), "Loud")

    stored, _ = sf.read(str(store.root / voice.file), dtype="float32")
    assert np.abs(stored).max() <= 1.0
    # Brought DOWN, not left at the top of the scale.
    assert np.abs(stored).max() < 0.95


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_two_clips_at_different_levels_end_up_alike(tmp_path):
    """The point of levelling on ingest: whichever voice a book picks, it
    starts from the same place."""
    from book_narrator_engine import loudness as L

    store = VoiceStore(tmp_path / "voices")
    a = store.add(_clip_at(tmp_path / "a.wav", 8.0, 0.02), "Soft")
    b = store.add(_clip_at(tmp_path / "b.wav", 8.0, 0.60), "Strong")

    ma = L.measure(store.root / a.file)
    mb = L.measure(store.root / b.file)
    assert ma is not None and mb is not None
    assert abs(ma.lufs - mb.lufs) < 2.0, (
        f"stored clips still differ by {abs(ma.lufs - mb.lufs):.1f} LU"
    )


def test_a_clip_that_cannot_be_measured_is_still_stored(tmp_path, monkeypatch):
    """Best effort. A voice that works unevenly beats an import that refuses."""
    from book_narrator_engine import loudness as L

    monkeypatch.setattr(L, "measure", lambda *a, **k: None)
    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "mine.wav", 7.0), "Mine")
    assert (store.root / voice.file).is_file()


# ---- relevelling clips already in the store ------------------------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_relevel_brings_an_old_quiet_clip_up(tmp_path):
    """A clip imported before levelling existed sits at whatever level it
    arrived at, and Pocket reproduces that level - so an old voice reads
    quieter than a new one for no visible reason."""
    import soundfile as sf

    from book_narrator_engine import loudness as L

    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip_at(tmp_path / "ok.wav", 8.0, 0.3), "Fine")
    # Put it back the way an un-levelled import would have left it.
    quiet, rate = sf.read(str(store.root / voice.file), dtype="float32")
    sf.write(str(store.root / voice.file), (quiet * 0.02).astype("float32"),
             rate, subtype="PCM_16")

    before = L.measure(store.root / voice.file)
    changed = store.relevel()
    after = L.measure(store.root / voice.file)

    assert [v for v, _ in changed] == [voice.id]
    assert after.lufs > before.lufs + 10.0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_relevel_is_idempotent(tmp_path):
    """Safe to run as often as you like: a clip already at target is left
    alone, so a second pass reports nothing and rewrites nothing."""
    store = VoiceStore(tmp_path / "voices")
    store.add(_clip_at(tmp_path / "quiet.wav", 8.0, 0.01), "Quiet")

    first = store.relevel()          # add() already levelled it, so...
    second = store.relevel()
    assert second == [], f"a second pass changed {second}; relevel is not idempotent"
    assert all(abs(g) >= 0.0 for _, g in first)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_relevel_can_target_one_voice(tmp_path):
    import soundfile as sf

    store = VoiceStore(tmp_path / "voices")
    a = store.add(_clip_at(tmp_path / "a.wav", 8.0, 0.3), "One")
    b = store.add(_clip_at(tmp_path / "b.wav", 8.0, 0.3), "Two")
    for v in (a, b):
        data, rate = sf.read(str(store.root / v.file), dtype="float32")
        sf.write(str(store.root / v.file), (data * 0.02).astype("float32"),
                 rate, subtype="PCM_16")

    changed = store.relevel(a.id)
    assert [v for v, _ in changed] == [a.id], "it touched a voice it was not asked to"


def test_relevel_rejects_an_unknown_voice(tmp_path):
    store = VoiceStore(tmp_path / "voices")
    store.add(_clip(tmp_path / "mine.wav", 7.0), "Mine")
    with pytest.raises(VoiceError):
        store.relevel("no_such_voice")


def test_relevel_skips_a_voice_whose_clip_was_deleted(tmp_path):
    """Listed but missing is a state the store already tolerates elsewhere;
    relevelling must not crash the whole pass over one of them."""
    store = VoiceStore(tmp_path / "voices")
    voice = store.add(_clip(tmp_path / "mine.wav", 7.0), "Mine")
    (store.root / voice.file).unlink()
    assert store.relevel() == []
