"""Kyutai Pocket TTS as a `TtsEngine`, driven over a pipe. README §5, Phase 6.

This is the expressive engine: the one used when a book wants a particular
voice rather than one of Kokoro's fixed ones. Kokoro stays the default, and
nothing below changes that.

Pocket TTS cannot be imported here — it wants its own torch and numpy stack —
so it lives in `engine/.venv-pocket` and is spoken to through
`pocket_worker.py`. From the pipeline's point of view this is an ordinary
engine with the same three members as `KokoroEngine`, which is what lets
Stage 5 choose between them per book without knowing any of this.

**One worker, not one per sentence.** The model load is under a second, but
conditioning on a voice clip costs about six, and a chapter has hundreds of
sentences. The process starts on the first sentence and stays up until
`close()`, keeping its voice states — see `pocket_worker.py`.

**Why this replaced Chatterbox.** Against the same human reference clip on
this machine: RTF 0.49 against Chatterbox Nano's 2.97 and full Chatterbox's
~20, on 1.5 GB instead of 4.2. A 23-chapter book takes 2.3 hours rather than
90. CONTEXT §30 has the measurements and the listening test that settled it.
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

#: The interpreter that has Pocket TTS, relative to the repository root.
DEFAULT_VENV = Path("engine/.venv-pocket")

#: Voice ids carry this prefix so that `engine_for` can tell a Pocket preset
#: from a Kokoro voice by the id alone, the way `cb_default` used to. Kokoro's
#: own ids are `af_`/`am_`/`bf_`/`bm_`-prefixed, so nothing collides.
PREFIX = "pk_"

#: Pocket TTS's English catalogue, as voice ids. Twenty-one of them, against
#: Kokoro's handful — this is the "not enough variation" complaint answered.
#: The last four are LibriVox narrators, which is to say people who read
#: audiobooks for a living, which is exactly the job here.
PRESET_VOICES: tuple[str, ...] = (
    "alba",
    "anna",
    "azelma",
    "charles",
    "cosette",
    "eponine",
    "eve",
    "fantine",
    "george",
    "jane",
    "javert",
    "jean",
    "marius",
    "mary",
    "michael",
    "paul",
    "vera",
    # LibriVox voice donations.
    "bill_boerst",
    "caro_davy",
    "peter_yearsley",
    "stuart_bell",
)

#: The catalogue also carries `giovanni` (Italian), `lola` (Spanish),
#: `juergen` (German), `rafael` (Portuguese), `daan` (Dutch) and `estelle`
#: (French). They are deliberately absent above: a preset is a state
#: precomputed for one language's weights, and the worker loads the English
#: config. Reaching them means loading a second model, which is a feature
#: nobody has asked for yet.
OTHER_LANGUAGE_VOICES: tuple[str, ...] = (
    "daan", "estelle", "giovanni", "juergen", "lola", "rafael",
)

#: Used when a book asks for this engine without naming a voice.
BUILTIN_VOICE = PREFIX + "alba"


class PocketUnavailable(RuntimeError):
    """The separate environment is missing or will not start."""


def venv_python(venv: Path | None = None) -> Path:
    """The interpreter inside the Pocket TTS environment."""
    base = Path(venv) if venv else _repo_root() / DEFAULT_VENV
    candidate = base / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    return candidate


def _repo_root() -> Path:
    # <root>/engine/book_narrator_engine/engines/pocket.py
    return Path(__file__).resolve().parents[3]


def is_preset(voice: str) -> bool:
    """Is this one of the catalogue voices, by id?"""
    return voice.startswith(PREFIX) and voice[len(PREFIX):] in PRESET_VOICES


class PocketEngine:
    """Implements the same protocol as `KokoroEngine`."""

    def __init__(
        self,
        venv: Path | None = None,
        *,
        clips: dict[str, Path] | None = None,
    ) -> None:
        self._python = venv_python(venv)
        #: voice id -> reference clip. Every voice that is not a preset is a
        #: recording someone made; README §5 covers where those come from.
        self._clips = dict(clips or {})
        self._proc: subprocess.Popen | None = None
        self._rate = 24_000
        # Stage 5 synthesises a batch through a ThreadPoolExecutor, which is
        # right for Kokoro — in-process, and ONNX Runtime releases the GIL.
        # It is wrong for anything behind a pipe, twice over:
        #
        #   * `_start` was a check-then-act race. Six threads each saw
        #     `_proc is None` and each spawned its OWN worker, so a 1.5 GB
        #     model was loaded six times and the machine ran out of memory.
        #     A real run of Art of War loaded it 24 times before failing.
        #   * The protocol is one JSON line and one audio block at a time.
        #     Two threads writing to that pipe interleave their requests and
        #     then read each other's replies, which would hand chapter 3's
        #     audio back for chapter 7's text.
        #
        # So the exchange is serialised here rather than the caller being
        # asked to remember. RLock, because `synth` holds it and calls
        # `_start`, which takes it again. Pocket TTS agrees, for its own
        # reasons: `generate_audio` is documented "NOT thread-safe".
        self._lock = threading.RLock()

    # ---- availability ----------------------------------------------------

    def available(self) -> bool:
        """Is the separate environment there, with Pocket TTS in it?

        Checked without loading the model, so the desktop can show whether
        the option is real before anyone commits a book to it.
        """
        if not self._python.is_file():
            return False
        try:
            done = subprocess.run(
                [str(self._python), "-c", "import pocket_tts"],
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
        return [*(PREFIX + name for name in PRESET_VOICES), *sorted(self._clips)]

    # ---- the worker ------------------------------------------------------

    def _start(self) -> subprocess.Popen:
        with self._lock:
            return self._start_locked()

    def _start_locked(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self._python.is_file():
            raise PocketUnavailable(
                f"No Pocket TTS environment at {self._python}. It is a "
                f"separate virtualenv on purpose — see pocket_worker.py."
            )
        # By PATH, not by `-m`. The Pocket environment holds Pocket TTS and
        # torch and nothing else — importing this as part of the
        # `book_narrator_engine` package would drag in pydantic, typer and
        # the rest, none of which are installed there and none of which the
        # worker needs.
        # Asked before the model load rather than after it fails, so a book
        # does not reach stage 5 and die there with stages 1-4 already paid
        # for. Returns None when there is room, or psutil is unavailable.
        shortfall = memory.shortfall("pocket")
        if shortfall:
            raise PocketUnavailable(shortfall)
        worker = Path(__file__).resolve().parent / "pocket_worker.py"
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

    def __enter__(self) -> PocketEngine:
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
            # A preset id reaches the worker without its prefix, because the
            # prefix is ours and the catalogue has never heard of it.
            "voice": voice[len(PREFIX):] if voice.startswith(PREFIX) else None,
        }

        try:
            assert proc.stdin and proc.stdout
            proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            proc.stdin.flush()
            header = proc.stdout.readline()
        except (OSError, BrokenPipeError) as e:
            self._proc = None
            raise PocketUnavailable(f"The worker stopped: {e}") from e

        if not header:
            self._proc = None
            raise PocketUnavailable(
                "The worker exited without replying. Its error is on stderr."
            )

        reply = json.loads(header.decode("utf-8"))
        if not reply.get("ok"):
            if reply.get("fatal"):
                self.close()
                # Translated, because PyTorch's allocator reports the 16 MB
                # that happened to fail rather than the gigabyte that was
                # missing. See engines/memory.py.
                raise PocketUnavailable(
                    memory.explain("pocket", reply.get("error", "unknown error"))
                )
            # Out of memory is the MACHINE failing, not the sentence, and
            # the next sentence will fail too. A real run dropped eleven in
            # a row this way before it crashed. Stop, so the chapter is
            # recorded again whole rather than kept with holes in it.
            error = str(reply.get("error") or "")
            if memory.looks_like_oom(error) or memory.looks_like_commit_limit(error):
                self.close()
                raise PocketUnavailable(memory.explain("pocket", error))
            # One sentence the model cannot say. Silence for that line is
            # better than losing the chapter, and Stage 5 reports it.
            log.warning("pocket-tts could not say %r: %s", text[:60],
                        reply.get("error"))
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
            raise PocketUnavailable(
                f"The worker sent {count - remaining} of {count} bytes."
            )
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)
