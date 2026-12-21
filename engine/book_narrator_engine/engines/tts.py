"""Text-to-speech engines.

Every model sits behind this interface so it can be swapped without touching the
pipeline, exactly as README section 5 asks. Kokoro is the default; Chatterbox will
arrive in Phase 6 behind the same interface, driven across a process boundary
because its dependencies cannot share an environment with Kokoro's.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol

import numpy as np

from ..paths import require_model

# Kokoro's native rate. Everything downstream works in samples at this rate, and
# only the final encode cares about anything else.
SAMPLE_RATE = 24_000


class TtsEngine(Protocol):
    """Turn a line of text into audio samples."""

    @property
    def sample_rate(self) -> int: ...

    def voices(self) -> list[str]: ...

    def synth(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        """Return mono float32 samples in [-1, 1]."""
        ...


def engine_for(voice: str, *, voices_dir=None):
    """The engine that owns this voice. README §5: the choice is per book.

    The voice id alone says which engine, so a book never has to carry the
    answer separately and `jobs.voice` stays one TEXT column.

    There are four shapes of id:

    ======================  ====================================================
    ``bm_daniel``           a Kokoro voice — a fixed string inside its weights
    ``pk_alba``             a Pocket TTS catalogue preset (21 of them)
    ``cb_default``          Chatterbox Nano's own built-in voice
    ``pk:mine`` ``cb:mine`` a cloned clip, read by the engine named before the
                            colon
    ======================  ====================================================

    The colon form exists because **a cloned clip can be read by either
    expressive engine**, so for clips the id has to carry the choice. A bare
    clip id means Pocket TTS, which keeps every id that already existed
    working and makes the faster engine the default.

    Pocket TTS is the default expressive engine as of Phase 6 — ~6x faster on
    a third of the memory, and it won the blind listening test. Nano is kept
    beside it as the more theatrical reader. CONTEXT §30 has both.

    Returns a `TtsEngine`. The caller closes it if it has a `close`.
    """
    from ..store.voices import VoiceStore
    from .nano import BUILTIN_VOICE as NANO_BUILTIN
    from .nano import NanoEngine
    from .pocket import PocketEngine, is_preset

    store = VoiceStore(voices_dir) if voices_dir is not None else None
    cloned = store.clips() if store else {}

    qualifier, _, bare = voice.partition(":")
    if not _:  # no colon at all
        qualifier, bare = "", voice

    def clips_for(tag: str) -> dict[str, Path]:
        # Keyed under both spellings, because `synth` is handed whichever id
        # the book was queued with and must find the clip either way.
        out: dict[str, Path] = dict(cloned)
        out.update({f"{tag}:{vid}": path for vid, path in cloned.items()})
        return out

    if voice == NANO_BUILTIN or (qualifier == "cb" and bare in cloned):
        return NanoEngine(clips=clips_for("cb"))
    if is_preset(voice) or (qualifier == "pk" and bare in cloned) or voice in cloned:
        return PocketEngine(clips=clips_for("pk"))
    return KokoroEngine()


def engine_name(voice: str, *, voices_dir=None) -> tuple[str, str]:
    """(engine, exact model) for a voice id, as the manifest records them.

    Same four shapes of id as `engine_for`, read without building an engine:
    Kokoro loads its model on construction, and a clone deleted since the
    recording must still be credited to the engine that read it.
    """
    from ..store.voices import VoiceStore
    from .nano import BUILTIN_VOICE as NANO_BUILTIN
    from .pocket import is_preset

    if voice == NANO_BUILTIN or voice.startswith("cb:"):
        return "nano", "chatterbox-nano"
    if voice.startswith("pk:") or is_preset(voice):
        return "pocket", "kyutai-pocket-tts"
    if voices_dir is not None and voice in VoiceStore(voices_dir).clips():
        return "pocket", "kyutai-pocket-tts"
    return "kokoro", "kokoro-82m"


def voice_label(voice: str, *, voices_dir=None) -> str:
    """The name the phone shows for a voice: "Karen Savage", not "pk:karen_savage".

    A clone's name comes from the voice store; if the clone has been deleted
    since, its id is tidied instead. Presets and Kokoro voices are their own
    names title-cased, which is what `GET /voices` shows for them too.
    """
    from ..store.voices import VoiceStore
    from .nano import BUILTIN_VOICE as NANO_BUILTIN
    from .pocket import PREFIX as POCKET_PREFIX

    if voice == NANO_BUILTIN:
        return "Nano"
    if voice.startswith(("pk:", "cb:")):
        name = voice[3:]
    elif voice.startswith(POCKET_PREFIX):
        name = voice[len(POCKET_PREFIX):]
    elif voice[:3] in {"af_", "am_", "bf_", "bm_"}:
        name = voice[3:]
    else:
        name = voice
    if voices_dir is not None:
        stored = VoiceStore(voices_dir).get(name)
        if stored is not None:
            return stored.label
    return name.replace("_", " ").title()


class KokoroEngine:
    """Kokoro-82M via ONNX Runtime on CPU.

    fp32 by default, deliberately. The int8 build is 4.7x SLOWER on this hardware
    (42.5s against 9.1s for one sentence) because without VNNI the quantise and
    dequantise steps cost more than the narrower arithmetic saves. fp32 is both
    faster and better here, so there is no trade to make.
    """

    def __init__(
        self,
        model_path: str | Path | None = None,
        voices_path: str | Path | None = None,
    ) -> None:
        from kokoro_onnx import Kokoro

        # Found, not assumed. These were relative strings, which meant the
        # engine only worked when launched from the repository root — see
        # paths.py. None means "work out where the models are"; an explicit
        # path is still honoured, and is what the tests use.
        self._model_path = str(
            model_path
            if model_path is not None
            else require_model("kokoro", "kokoro-v1.0.onnx")
        )
        self._voices_path = str(
            voices_path
            if voices_path is not None
            else require_model("kokoro", "voices-v1.0.bin")
        )
        self._kokoro = Kokoro(self._model_path, self._voices_path)

    @property
    def sample_rate(self) -> int:
        return SAMPLE_RATE

    def voices(self) -> list[str]:
        return sorted(self._kokoro.get_voices())

    def synth(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        text = (text or "").strip()
        if not text:
            return np.zeros(0, dtype=np.float32)
        samples, rate = self._kokoro.create(text, voice=voice, speed=speed)
        samples = np.asarray(samples, dtype=np.float32)
        if rate != SAMPLE_RATE:  # never seen in practice, but do not silently desync
            raise ValueError(f"expected {SAMPLE_RATE} Hz from Kokoro, got {rate}")
        return samples


def silence(seconds: float, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    return np.zeros(int(seconds * sample_rate), dtype=np.float32)
