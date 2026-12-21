"""The engine's own API — component B, README §3.

Bound to **127.0.0.1:8765 only**. This is the interface the desktop app uses
to do everything: the rule from README §3 is that the desktop app never
touches models or files directly, so that the UI stays responsive and the
engine can run with no UI open at all. The phone never sees this API; it gets
the separate, token-protected sync server on 8766.

No authentication, deliberately. It listens on loopback, so anything that
could call it is already running as you on your own machine.
"""

from __future__ import annotations

import asyncio
import secrets
import shutil
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import (
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from ..sync.server import PairingWindow
from ..sync.store import SyncStore
from ..sync.server import PAIRING_TTL_SECONDS
from .runner import JobRunner
from .store import Job, JobStore, Stage, Status

API = "/api/v1"

#: Kokoro voices the engine can use today. Chatterbox and cloning are Phase 6,
#: so the picker shows what is real rather than what is planned.
VOICES = [
    {"id": "bm_daniel", "label": "Daniel", "accent": "British", "engine": "kokoro"},
    {"id": "bm_lewis", "label": "Lewis", "accent": "British", "engine": "kokoro"},
    {"id": "bf_emma", "label": "Emma", "accent": "British", "engine": "kokoro"},
    {"id": "bf_isabella", "label": "Isabella", "accent": "British", "engine": "kokoro"},
    {"id": "af_heart", "label": "Heart", "accent": "American", "engine": "kokoro"},
    {"id": "af_bella", "label": "Bella", "accent": "American", "engine": "kokoro"},
    {"id": "am_michael", "label": "Michael", "accent": "American", "engine": "kokoro"},
]

#: Pocket TTS's catalogue, built from the engine's own list so the two cannot
#: drift. Every other Pocket voice is a recording in the voice store - README
#: §5: "every other voice comes from a reference clip, and a Kokoro sample can
#: be used as the clip".
#:
#: Labels are the preset names title-cased, because that is all Kyutai gives
#: us; the four LibriVox donations keep their full names, which happen to be
#: the narrators'.
def _pocket_catalogue() -> list[dict]:
    from ..engines.pocket import PREFIX, PRESET_VOICES

    return [
        {
            "id": PREFIX + name,
            "label": name.replace("_", " ").title(),
            "accent": "Other",
            "engine": "pocket",
        }
        for name in PRESET_VOICES
    ]

SOURCE_SUFFIXES = {".epub", ".pdf"}

#: What a cloned voice may arrive as. Decoded on upload, so a file that
#: cannot be read is refused now rather than hours into a book.
CLIP_SUFFIXES = {".wav", ".flac", ".ogg", ".mp3", ".m4a"}


class AddBook(BaseModel):
    """Adding a book by path, which is what a desktop drop target gives you."""

    path: str = Field(min_length=1)
    voice: str = "bm_daniel"
    title: str | None = None


class Broadcaster:
    """Fans job changes out to every open desktop window.

    A set rather than a list because a window that closed mid-send must not
    wedge the runner thread, and the runner is not allowed to care how many
    listeners there are.
    """

    def __init__(self) -> None:
        self._sockets: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def join(self, ws: WebSocket) -> None:
        await ws.accept()
        self._sockets.add(ws)

    def leave(self, ws: WebSocket) -> None:
        self._sockets.discard(ws)

    def publish(self, job: Job) -> None:
        """Called from the RUNNER THREAD, not the event loop.

        Hence call_soon_threadsafe: touching asyncio objects from another
        thread is the classic way to get a hang that only happens on a long
        book.
        """
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self._send({"job": job.to_json()}))
            )

    async def _send(self, payload: dict) -> None:
        for ws in list(self._sockets):
            try:
                await ws.send_json(payload)
            except Exception:  # noqa: BLE001 - a dead socket is not an error
                self._sockets.discard(ws)


def create_app(
    *,
    jobs: JobStore,
    runner: JobRunner,
    sync_store: SyncStore,
    originals: Path,
    broadcaster: Broadcaster | None = None,
    pairing: "PairingWindow | None" = None,
    watch_folder: Path | None = None,
    voices_dir: Path | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    bus = broadcaster or Broadcaster()

    def _voice_store():
        """The cloned-voice store, or None when the engine has no folder."""
        from ..store.voices import VoiceStore

        return VoiceStore(voices_dir) if voices_dir is not None else None
    window = pairing or PairingWindow()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # The broadcaster is called from the runner THREAD and needs the loop
        # it should hand work back to. There is no loop until startup.
        bus.bind(asyncio.get_running_loop())
        yield

    app = FastAPI(title="Book Narrator engine", version="1.0.0", lifespan=lifespan)

    # ---- engine ----------------------------------------------------------

    @app.post(f"{API}/shutdown", status_code=status.HTTP_202_ACCEPTED)
    def shutdown(x_book_narrator: str | None = Header(default=None)) -> dict:
        """Stop the engine. It runs hidden now, so something has to be able to.

        The header is the point: a web page open in a browser can POST to
        127.0.0.1, but not with a custom header unless the engine agrees.
        """
        if x_book_narrator is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not from the app.")
        if on_shutdown is None:
            raise HTTPException(
                status.HTTP_501_NOT_IMPLEMENTED, "This engine cannot be stopped here."
            )
        on_shutdown()
        return {"stopping": True}

    @app.get(f"{API}/status")
    def engine_status() -> dict:
        """What the desktop sidebar's "Engine running" box shows."""
        active = jobs.active()
        return {
            "running": True,
            "queued": sum(1 for j in active if j.status is Status.QUEUED),
            "processing": sum(
                1 for j in active if j.status in (Status.RUNNING, Status.PAUSING)
            ),
            "paused": sum(1 for j in active if j.status is Status.PAUSED),
            "ready": len(sync_store.books()),
            "devices": sync_store.devices(),
            "originals": str(originals),
            # None when started with --no-watch. The desktop shows the path
            # so the folder is findable: a feature whose whole value is
            # being invisible still has to tell you where it is listening.
            "watch_folder": str(watch_folder) if watch_folder else None,
        }

    def _voice_rows() -> tuple[list[dict], bool, bool]:
        """Every voice a book can be read in, with whether it can be used.

        ONE source of truth, because two readers need it: `GET /voices`
        reports it, and `POST /jobs` validates against it. They were allowed
        to drift once and the result was that the queue accepted only the
        seven hardcoded Kokoro ids — so no cloned voice could ever be
        queued, through any client, for the whole of Phase 6.
        """
        from ..engines.nano import BUILTIN_VOICE as NANO_BUILTIN
        from ..engines.nano import MIN_CLIP_SECONDS, NanoEngine
        from ..engines.pocket import PocketEngine

        store = _voice_store()
        pocket_ready = PocketEngine().available()
        nano_ready = NanoEngine().available()

        out = [{**v, "available": True} for v in VOICES]
        out.extend({**v, "available": pocket_ready} for v in _pocket_catalogue())
        out.append(
            {
                "id": NANO_BUILTIN,
                "label": "Nano",
                "accent": "Other",
                "engine": "nano",
                "available": nano_ready,
            }
        )
        for voice in store.all() if store else []:
            # A listed voice whose clip was deleted is shown, and shown as
            # unusable, rather than silently disappearing.
            has_clip = store.clip_for(voice.id) is not None
            out.append(
                {
                    "id": f"pk:{voice.id}",
                    "label": voice.label,
                    "accent": "Cloned",
                    "engine": "pocket",
                    "seconds": voice.seconds,
                    "available": pocket_ready and has_clip,
                }
            )
            out.append(
                {
                    "id": f"cb:{voice.id}",
                    "label": voice.label,
                    "accent": "Cloned",
                    "engine": "nano",
                    "seconds": voice.seconds,
                    "available": (
                        nano_ready and has_clip
                        and voice.seconds > MIN_CLIP_SECONDS
                    ),
                }
            )
        return out, pocket_ready, nano_ready

    @app.get(f"{API}/voices")
    def voices() -> dict:
        """Every voice a book can be read in. README §5: the choice is per book.

        Kokoro's are fixed. There are then TWO expressive engines, and a
        cloned clip can be read by either, so each clone is listed once per
        engine with the `pk:` / `cb:` id that selects it — see `engine_for`.

        Everything is reported with `available` so the desktop can grey a
        voice out rather than offer one that fails at stage 5: both
        expressive engines live in separate virtualenvs that may simply not
        be installed. Nano additionally needs a clip longer than 5s, so a
        short clip is listed as available for Pocket and not for Nano.
        """
        rows, pocket_ready, nano_ready = _voice_rows()
        return {
            "voices": rows,
            "pocket_ready": pocket_ready,
            "nano_ready": nano_ready,
        }

    @app.post(f"{API}/voices", status_code=status.HTTP_201_CREATED)
    async def clone_voice(
        file: UploadFile = File(...), label: str = Form(...)
    ) -> dict:
        """Make a voice from a recording — README §5's voice cloning."""
        from ..store.voices import VoiceError

        store = _voice_store()
        if store is None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "This engine was started without a voices folder.",
            )

        name = Path(file.filename or "clip.wav").name
        if Path(name).suffix.lower() not in CLIP_SUFFIXES:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                f"Record a clip as one of: {', '.join(sorted(CLIP_SUFFIXES))}.",
            )

        store.root.mkdir(parents=True, exist_ok=True)
        staging = store.root / f".incoming-{secrets.token_hex(8)}{Path(name).suffix}"
        try:
            staging.write_bytes(await file.read())
            voice = store.add(staging, label)
        except VoiceError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
        finally:
            staging.unlink(missing_ok=True)

        return {
            "id": voice.id,
            "label": voice.label,
            "engine": voice.engine,
            "seconds": voice.seconds,
        }

    @app.delete(f"{API}/voices/{{voice_id}}")
    def forget_voice(voice_id: str) -> dict:
        store = _voice_store()
        if store is None or not store.remove(voice_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such voice.")
        return {"removed": voice_id}

    # ---- library ---------------------------------------------------------

    @app.get(f"{API}/books")
    def books() -> dict:
        """Finished books, read from the packages themselves.

        Same source of truth as the sync server: the manifest inside the
        `.narr`, never a second row in a database that could disagree.
        """
        out = []
        for b in sync_store.books():
            progress = sync_store.progress(b.book_id)
            out.append(
                {
                    "book_id": b.book_id,
                    "title": b.title,
                    "author": b.author,
                    "chapters": b.chapters,
                    "chapters_with_audio": b.chapters_with_audio,
                    "size_bytes": b.size_bytes,
                    "package_version": b.package_version,
                    "progress": None
                    if progress is None
                    else progress.model_dump(mode="json", exclude_none=True),
                }
            )
        return {"books": out}

    @app.delete(f"{API}/books/{{book_id}}")
    def delete_book(book_id: str) -> dict:
        path = sync_store.package_path(book_id)
        if path is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such book.")
        path.unlink()
        return {"deleted": book_id}

    # ---- jobs ------------------------------------------------------------

    @app.get(f"{API}/jobs")
    def list_jobs() -> dict:
        return {"jobs": [j.to_json() for j in jobs.all()]}

    @app.post(f"{API}/jobs", status_code=status.HTTP_201_CREATED)
    def add_job(body: AddBook) -> dict:
        source = Path(body.path).expanduser()
        if not source.is_file():
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"No file at {source}"
            )
        if source.suffix.lower() not in SOURCE_SUFFIXES:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"{source.suffix or 'That file'} is not an EPUB or PDF.",
            )
        # Against every voice the engine actually offers, not just the seven
        # hardcoded Kokoro ones. A voice that is listed but UNAVAILABLE is
        # refused here with the reason, rather than being accepted and then
        # failing at stage 5 after stages 1-4 have already run.
        rows, _, _ = _voice_rows()
        chosen = next((v for v in rows if v["id"] == body.voice), None)
        if chosen is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"No voice called {body.voice}."
            )
        if not chosen.get("available", True):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"{chosen['label']} cannot be used on this PC right now. "
                f"Its engine ({chosen['engine']}) is not installed, or the "
                f"recording behind it is missing or too short.",
            )

        # Copied into the originals so the queue does not depend on a file that
        # lives on a USB stick someone is about to unplug.
        originals.mkdir(parents=True, exist_ok=True)
        landed = originals / source.name
        if source.resolve() != landed.resolve():
            shutil.copy2(source, landed)

        job = jobs.add(
            source_path=landed, title=body.title or source.stem, voice=body.voice
        )
        runner.nudge()
        return job.to_json()

    @app.get(f"{API}/jobs/{{job_id}}")
    def job_detail(job_id: int) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
        return job.to_json()

    @app.post(f"{API}/jobs/{{job_id}}/pause")
    def pause(job_id: int) -> dict:
        job = runner.pause(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
        return job.to_json()

    @app.post(f"{API}/jobs/{{job_id}}/resume")
    def resume(job_id: int) -> dict:
        job = runner.resume(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
        return job.to_json()

    @app.post(f"{API}/jobs/{{job_id}}/retry")
    def retry(job_id: int) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
        if job.status in (Status.RUNNING, Status.PAUSING):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "That job is running. Pause it first."
            )
        again = jobs.requeue(job_id)
        runner.nudge()
        assert again is not None
        return again.to_json()

    @app.delete(f"{API}/jobs/{{job_id}}")
    def remove(job_id: int) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
        if job.status in (Status.RUNNING, Status.PAUSING):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "That job is running. Pause it first."
            )
        jobs.delete(job_id)
        return {"deleted": job_id}

    # ---- phones ----------------------------------------------------------
    #
    # The desktop app is where a pairing code is shown (design page 25). The
    # code lives in the SYNC server's memory and is handed to the phone there;
    # this is only the window that displays it.

    @app.get(f"{API}/pairing")
    def pairing_state() -> dict:
        return {"code": window.active_code}

    @app.post(f"{API}/pairing")
    def open_pairing() -> dict:
        return {"code": window.open(), "seconds": PAIRING_TTL_SECONDS}

    @app.delete(f"{API}/pairing")
    def close_pairing() -> dict:
        window.close()
        return {"code": None}

    @app.get(f"{API}/devices")
    def devices() -> dict:
        return {"devices": sync_store.devices()}

    @app.delete(f"{API}/devices")
    def unpair_all() -> dict:
        """Unpair every phone.

        All of them rather than one: tokens are the identity here and the
        device name is only a label, so "unpair that one" would be a guess.
        Re-pairing is six digits.
        """
        return {"unpaired": sync_store.unpair_all()}

    # ---- live ------------------------------------------------------------

    @app.websocket("/ws/jobs")
    async def jobs_socket(ws: WebSocket) -> None:
        """Live job progress, so the desktop never has to poll.

        The first message is the whole board, so a window that opens midway
        through a book does not have to wait for the next progress tick to
        show anything.
        """
        await bus.join(ws)
        try:
            await ws.send_json({"jobs": [j.to_json() for j in jobs.all()]})
            while True:
                await ws.receive_text()  # keepalive; content ignored
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            bus.leave(ws)

    return app
