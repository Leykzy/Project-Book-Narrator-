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


class KokoroEngine:
    """Kokoro-82M via ONNX Runtime on CPU.

    fp32 by default, deliberately. The int8 build is 4.7x SLOWER on this hardware
    (42.5s against 9.1s for one sentence) because without VNNI the quantise and
    dequantise steps cost more than the narrower arithmetic saves. fp32 is both
    faster and better here, so there is no trade to make.
    """

    def __init__(
        self,
        model_path: str | Path = "models/kokoro/kokoro-v1.0.onnx",
        voices_path: str | Path = "models/kokoro/voices-v1.0.bin",
    ) -> None:
        from kokoro_onnx import Kokoro

        self._model_path = str(model_path)
        self._voices_path = str(voices_path)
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
