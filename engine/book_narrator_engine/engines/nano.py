"""Chatterbox Nano as a `TtsEngine`, driven over a pipe. README §5, Phase 6.

The second expressive engine, beside `pocket.py`. Pocket TTS is the default
one — faster, lighter, and it won the blind listening test — but Nano is the
more theatrical reader, and which of the two suits a book is a judgement
rather than a measurement. So a book chooses.

Nano lives in `engine/.venv-cbmaster` and is spoken to through
`nano_worker.py`, for the same reason Pocket does: its stack cannot share an
environment with Kokoro's. To Stage 5 this is an ordinary engine with the
same three members as `KokoroEngine`.

**Replaces `chatterbox.py`, which is gone.** Full Chatterbox (~20x realtime)
and Turbo (2.2x slower than Nano for more memory) were measured, rejected,
and their weights deleted. Only Nano survived, and `nano=True` exists on
chatterbox-tts git master only — hence `.venv-cbmaster` rather than the
retired `.venv-chatterbox`. See `requirements-nano.txt`.

**Cost, honestly.** RTF 2.97 against Pocket's 0.49 on the benchmark passage,
4232 MB against 1544, ~21s to load against ~1. On sustained prose expect
Nano to be worse than that, the way Pocket's 0.49 became ~1.1 — a book read
by Nano is a long night, not an evening.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np

from . import completeness, memory

log = logging.getLogger(__name__)

#: The interpreter that has Chatterbox Nano, relative to the repository root.
#: NOT `.venv-chatterbox`, which held full Chatterbox and was deleted.
DEFAULT_VENV = Path("engine/.venv-cbmaster")

#: Nano's own voice, from the `conds.pt` in its weights, used when no
#: reference clip is given.
BUILTIN_VOICE = "cb_default"

#: Nano's `prepare_conditionals` asserts a clip longer than this. The voice
#: store accepts clips from 3s, so a clip can be valid for Pocket TTS and
#: too short for Nano; `nano_worker.py` says so by name and duration rather
#: than letting an assert fire inside librosa.
MIN_CLIP_SECONDS = 5.0


class NanoUnavailable(RuntimeError):
    """The separate environment is missing or will not start."""


def venv_python(venv: Path | None = None) -> Path:
    """The interpreter inside the Nano environment."""
    base = Path(venv) if venv else _repo_root() / DEFAULT_VENV
    candidate = base / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    return candidate


def _repo_root() -> Path:
    # <root>/engine/book_narrator_engine/engines/nano.py
    return Path(__file__).resolve().parents[3]


class NanoEngine:
    """Implements the same protocol as `KokoroEngine`."""

    def __init__(
        self,
        venv: Path | None = None,
        *,
        clips: dict[str, Path] | None = None,
        exaggeration: float = 0.0,
        cfg_weight: float = 0.0,
        norm_loudness: bool = False,
    ) -> None:
        self._python = venv_python(venv)
        #: voice id -> reference clip, bare ids as the voice store holds them.
        self._clips = dict(clips or {})
        # Nano's own shipped defaults. It does not use classifier-free
        # guidance, and that is most of why it is quicker than full
        # Chatterbox; forcing the full model's 0.5/0.5 onto it would be both
        # slower and a configuration nobody ships.
        self._exaggeration = exaggeration
        self._cfg_weight = cfg_weight
        #: OFF, against Nano's own default. Its `norm_loudness` drags every
        #: SENTENCE to -27 LUFS individually, so a whisper and a shout come
        #: out the same loudness — which destroys exactly the expressiveness
        #: Nano is kept for — and it pumps across sentence boundaries. On the
        #: benchmark passage it also touched clipping, peak 1.000 on one
        #: sample of the long sentence. Stage 5 normalises once per CHAPTER
        #: with a single constant gain instead, which fixes the level and
        #: leaves the dynamics inside the chapter alone. See
        #: `pipeline/synthesize.py`.
        self._norm_loudness = norm_loudness
        self._proc: subprocess.Popen | None = None
        self._rate = 24_000
        # Stage 5 synthesises a batch through a ThreadPoolExecutor, which is
        # right for Kokoro — in-process, and ONNX Runtime releases the GIL.
        # It is wrong for anything behind a pipe, twice over:
        #
        #   * `_start` was a check-then-act race. Six threads each saw
        #     `_proc is None` and each spawned its OWN worker, so a large
        #     model was loaded once per thread and the machine ran out of
        #     memory. A real run of Art of War loaded Pocket 24 times.
        #   * The protocol is one JSON line and one audio block at a time.
        #     Two threads writing to that pipe interleave their requests and
        #     then read each other's replies, which would hand chapter 3's
        #     audio back for chapter 7's text.
        #
        # So the exchange is serialised here rather than the caller being
        # asked to remember. RLock, because `synth` holds it and calls
        # `_start`, which takes it again.
        self._lock = threading.RLock()

    # ---- availability ----------------------------------------------------

    def available(self) -> bool:
        """Is the separate environment there, with Nano in it?

        Checked without loading the model, so the desktop can show whether
        the option is real before anyone commits a book to it. `tts_turbo`
        specifically, because that is the module `nano=True` lives on and a
        PyPI install of chatterbox-tts would import `chatterbox` fine and
        still be unable to make Nano.
        """
        if not self._python.is_file():
            return False
        try:
            done = subprocess.run(
                [str(self._python), "-c",
                 "import inspect; from chatterbox.tts_turbo import "
                 "ChatterboxTurboTTS as C; "
                 "assert 'nano' in inspect.signature(C.from_pretrained).parameters"],
                capture_output=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode == 0

    @property
    def sample_rate(self) -> int:
        return self._rate

    def voices(self) -> list[str]:
        return [BUILTIN_VOICE, *sorted(self._clips)]

    # ---- the worker ------------------------------------------------------

    def _start(self) -> subprocess.Popen:
        with self._lock:
            return self._start_locked()

    def _start_locked(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self._python.is_file():
            raise NanoUnavailable(
                f"No Chatterbox Nano environment at {self._python}. It is a "
                f"separate virtualenv on purpose — see nano_worker.py."
            )
        # By PATH, not by `-m`. That environment holds chatterbox and torch
        # and nothing else — importing this as part of the
        # `book_narrator_engine` package would drag in pydantic, typer and
        # the rest, none of which are installed there.
        shortfall = memory.shortfall("nano")
        if shortfall:
            raise NanoUnavailable(shortfall)
        worker = Path(__file__).resolve().parent / "nano_worker.py"
        self._proc = subprocess.Popen(
            [str(self._python), "-u", str(worker)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Inherited, so the model's loading chatter lands in the engine's
            # log where it is useful rather than being swallowed.
            stderr=None,
            # The repository root, so a relative clip path means the same
            # thing to the worker as it does to the caller.
            cwd=str(_repo_root()),
        )
        return self._proc

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            if proc.stdin:
                proc.stdin.write(b'{"op": "quit"}\n')
                proc.stdin.flush()
            proc.wait(timeout=30)
        except (OSError, subprocess.SubprocessError):
            proc.kill()

    def __enter__(self) -> NanoEngine:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- synthesis -------------------------------------------------------

    def synth(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        text = (text or "").strip()
        if not text:
            return np.zeros(0, dtype=np.float32)
        # The WHOLE exchange, not just the spawn: write, read the header,
        # read exactly `bytes` of audio. Releasing between those lets another
        # thread read this one's audio as its own reply. See `_lock`.
        with self._lock:
            return completeness.say_all(
                lambda part: self._synth_locked(part, voice), text,
                lambda: self._rate,
            )

    def _synth_locked(self, text: str, voice: str) -> np.ndarray:
        proc = self._start()
        clip = self._clips.get(voice)
        request = {
            "op": "synth",
            "text": text,
            "clip": str(clip) if clip else None,
            "exaggeration": self._exaggeration,
            "cfg_weight": self._cfg_weight,
            "norm_loudness": self._norm_loudness,
        }

        try:
            assert proc.stdin and proc.stdout
            proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            proc.stdin.flush()
            header = proc.stdout.readline()
        except (OSError, BrokenPipeError) as e:
            self._proc = None
            raise NanoUnavailable(f"The worker stopped: {e}") from e

        if not header:
            self._proc = None
            raise NanoUnavailable(
                "The worker exited without replying. Its error is on stderr."
            )

        reply = json.loads(header.decode("utf-8"))
        if not reply.get("ok"):
            if reply.get("fatal"):
                self.close()
                raise NanoUnavailable(
                    memory.explain("nano", reply.get("error", "unknown error"))
                )
            # Out of memory is the MACHINE failing, not the sentence, and
            # the next sentence will fail too. A real run dropped eleven in
            # a row this way before it crashed. Stop, so the chapter is
            # recorded again whole rather than kept with holes in it.
            error = str(reply.get("error") or "")
            if memory.looks_like_oom(error) or memory.looks_like_commit_limit(error):
                self.close()
                raise NanoUnavailable(memory.explain("nano", error))
            # One sentence the model cannot say. Silence for that line is
            # better than losing the chapter, and Stage 5 reports it.
            log.warning("nano could not say %r: %s", text[:60], reply.get("error"))
            return np.zeros(0, dtype=np.float32)

        self._rate = int(reply.get("rate") or self._rate)
        count = int(reply.get("bytes") or 0)
        if count == 0:
            return np.zeros(0, dtype=np.float32)

        raw = _read_exactly(proc.stdout, count)
        # Speed is applied by the pipeline the same way it is for Kokoro:
        # this engine returns samples at its own rate and nothing else.
        return np.frombuffer(raw, dtype="<f4").astype(np.float32, copy=True)


def _read_exactly(stream, count: int) -> bytes:
    """A pipe returns what it has, not what was asked for."""
    chunks: list[bytes] = []
    remaining = count
    while remaining > 0:
        block = stream.read(remaining)
        if not block:
            raise NanoUnavailable(
                f"The worker sent {count - remaining} of {count} bytes."
            )
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)
