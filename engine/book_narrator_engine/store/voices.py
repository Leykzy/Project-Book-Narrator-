"""Voices the user made, as README §2's component D lists them.

Kokoro's voices are baked into its weights file and need no store. A
Chatterbox voice IS a recording — README §5: "every other voice comes from a
reference clip, and a Kokoro sample can be used as the clip" — so cloning a
voice means keeping about ten seconds of audio somewhere and giving it a
name.

    voices/
      index.json        what each voice is called, and which clip it uses
      <id>.wav          the reference clip, mono, as given

The clip is normalised to mono WAV on the way in. Chatterbox is handed a
path, and a path to a stereo MP3 is a path to an argument about decoders at
the least convenient moment — three hours into a book.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

#: Chatterbox is trained for a short prompt. Much less than this and the
#: clone is poor; much more and it is wasted memory.
MIN_CLIP_SECONDS = 3.0
MAX_CLIP_SECONDS = 30.0

#: What the reference clip is stored as.
CLIP_RATE = 24_000


class VoiceError(ValueError):
    """The clip cannot be used as a voice."""


@dataclass(frozen=True)
class StoredVoice:
    id: str
    label: str
    #: The engine this clip defaults to. EITHER expressive engine can read
    #: it — `engine_for` takes the choice from a `pk:` or `cb:` prefix on
    #: the voice id, not from here. Kokoro voices do not live here at all;
    #: they are fixed inside its weights.
    engine: str = "pocket"
    seconds: float = 0.0

    @property
    def file(self) -> str:
        return f"{self.id}.wav"


def slugify(label: str) -> str:
    """A filesystem- and id-safe name, which is also the voice id."""
    text = unicodedata.normalize("NFKD", label)
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text or "voice"


class VoiceStore:
    """The cloned voices on this PC."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._index = self.root / "index.json"

    # ---- reading ---------------------------------------------------------

    def all(self) -> list[StoredVoice]:
        if not self._index.is_file():
            return []
        try:
            raw = json.loads(self._index.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return []
        out = []
        for item in raw.get("voices", []):
            try:
                out.append(StoredVoice(**item))
            except TypeError:
                continue  # an entry from a future version
        return out

    def get(self, voice_id: str) -> StoredVoice | None:
        return next((v for v in self.all() if v.id == voice_id), None)

    def clip_for(self, voice_id: str) -> Path | None:
        """The reference recording, or None if it is not on this machine."""
        voice = self.get(voice_id)
        if voice is None:
            return None
        path = self.root / voice.file
        return path if path.is_file() else None

    def clips(self) -> dict[str, Path]:
        """voice id -> clip, ready for `PocketEngine(clips=...)`."""
        out: dict[str, Path] = {}
        for voice in self.all():
            path = self.root / voice.file
            if path.is_file():
                out[voice.id] = path
        return out

    # ---- writing ---------------------------------------------------------

    def add(self, clip: Path, label: str) -> StoredVoice:
        """Take a recording and make it a voice.

        The clip is decoded here rather than at synthesis time so that a
        file Chatterbox cannot read fails now, with a message about this
        file, instead of hours into a book.
        """
        clip = Path(clip)
        if not clip.is_file():
            raise VoiceError(f"No such clip: {clip}")

        samples, rate = _read_mono(clip)
        samples = _levelled(samples, rate)
        seconds = len(samples) / rate if rate else 0.0
        if seconds < MIN_CLIP_SECONDS:
            raise VoiceError(
                f"That clip is {seconds:.1f}s. Chatterbox needs at least "
                f"{MIN_CLIP_SECONDS:.0f}s of clear speech to copy a voice."
            )
        if seconds > MAX_CLIP_SECONDS:
            samples = samples[: int(MAX_CLIP_SECONDS * rate)]
            seconds = MAX_CLIP_SECONDS

        voice_id = self._free_id(slugify(label))
        self.root.mkdir(parents=True, exist_ok=True)
        _write_wav(self.root / f"{voice_id}.wav", samples, rate)

        voice = StoredVoice(
            id=voice_id, label=label.strip() or voice_id, seconds=round(seconds, 2)
        )
        self._save([*self.all(), voice])
        return voice

    def relevel(self, voice_id: str | None = None) -> list[tuple[str, float]]:
        """Re-apply the level rule to clips already in the store.

        Clips imported before levelling existed sit at whatever level they
        arrived at, and Pocket TTS reproduces that level - so an old voice
        reads quieter than a new one for no reason the listener can see.
        This brings them into line without re-importing.

        **Idempotent.** A clip already at target measures a gain below
        `MIN_GAIN_DB` and is left untouched, so this is safe to run as often
        as you like and reports only what it actually changed.

        **Re-importing the original recording is still better**, and the
        reason is quantisation: clips are stored as 16-bit, so boosting one
        in place raises its quantisation noise along with the voice. For a
        clip that needs a few dB this is inaudible; for one that needs
        fifteen, go back to the source file. The returned gain says which
        case you are in.

        Returns (voice_id, gain_db) for each clip it changed.
        """
        import numpy as np

        targets = self.all()
        if voice_id is not None:
            targets = [v for v in targets if v.id == voice_id]
            if not targets:
                raise VoiceError(f"No such voice: {voice_id}")

        changed: list[tuple[str, float]] = []
        for voice in targets:
            path = self.root / voice.file
            if not path.is_file():
                continue  # listed but its clip is gone; `clips()` already hides it
            try:
                samples, rate = _read_mono(path)
            except VoiceError:
                continue  # unreadable now; leave it rather than destroy it
            levelled = _levelled(samples, rate)
            moved = float(
                np.max(np.abs(np.asarray(levelled) - np.asarray(samples)))
            ) if len(samples) else 0.0
            if moved == 0.0:
                continue  # `_levelled` declined to touch it
            before = float(np.sqrt(np.mean(np.asarray(samples, dtype=np.float64) ** 2)))
            after = float(np.sqrt(np.mean(np.asarray(levelled, dtype=np.float64) ** 2)))
            gain = 20.0 * float(np.log10(after / before)) if before > 0 else 0.0
            _write_wav(path, levelled, rate)
            changed.append((voice.id, gain))
        return changed

    def remove(self, voice_id: str) -> bool:
        remaining = [v for v in self.all() if v.id != voice_id]
        if len(remaining) == len(self.all()):
            return False
        (self.root / f"{voice_id}.wav").unlink(missing_ok=True)
        self._save(remaining)
        return True

    def _free_id(self, base: str) -> str:
        taken = {v.id for v in self.all()}
        if base not in taken:
            return base
        n = 2
        while f"{base}_{n}" in taken:
            n += 1
        return f"{base}_{n}"

    def _save(self, voices: list[StoredVoice]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._index.write_text(
            json.dumps({"voices": [asdict(v) for v in voices]}, indent=1),
            encoding="utf-8",
        )


def _read_mono(path: Path):
    """Decode a clip to mono float32, whatever it arrived as."""
    import numpy as np

    try:
        import soundfile as sf

        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as e:  # noqa: BLE001
        raise VoiceError(
            f"Could not read {path.name}: {e}. A WAV, FLAC or OGG of someone "
            f"speaking clearly works best."
        ) from e
    mono = np.asarray(data, dtype=np.float32).mean(axis=1)
    return mono, int(rate)


def _levelled(samples, rate: int):
    """Bring a clip to the standard level with ONE constant gain.

    This is the upstream half of chapter normalisation, and the measurement
    that justifies it is specific: Pocket TTS reproduces the LEVEL of its
    reference clip, so a quiet recording yields a quiet audiobook. The
    LibriVox clip used for the benchmark measured -32.7 LUFS through a
    chapter, with a peak-to-loudness ratio of 20.8 LU — so even Stage 5's
    full gain could not reach target, and the chapter came out peak-limited.
    Levelling the clip instead fixes it at the source: the same clip, loudness
    normalised, produced output 10.7 dB hotter.

    Only the level changes. The dynamics inside the clip are the speaker's
    performance and are left exactly as they were — see `loudness.py`.

    Nano is indifferent to this: its `prepare_conditionals` normalises the
    reference itself. Pocket TTS is not, which is the whole point.

    Best effort. A clip that cannot be measured is stored as it arrived,
    because a voice that works unevenly beats a clone that refuses to import.
    """
    import numpy as np

    from .. import loudness

    samples = np.asarray(samples, dtype=np.float32)
    if samples.size == 0:
        return samples

    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="bn_clip_")) / "probe.f32"
    try:
        samples.tofile(str(tmp))
        measured = loudness.measure(tmp, raw_rate=rate)
    except OSError:
        return samples
    finally:
        try:
            tmp.unlink(missing_ok=True)
            tmp.parent.rmdir()
        except OSError:
            pass

    if measured is None:
        return samples
    gain = loudness.gain_db(measured)
    if abs(gain) < loudness.MIN_GAIN_DB:
        return samples
    scaled = samples * float(10.0 ** (gain / 20.0))
    return np.clip(scaled, -1.0, 1.0).astype(np.float32)


def _write_wav(path: Path, samples, rate: int) -> None:
    import numpy as np
    import soundfile as sf

    sf.write(
        str(path),
        np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0),
        rate,
        subtype="PCM_16",
    )
