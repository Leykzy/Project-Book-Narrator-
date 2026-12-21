"""The LAN sync server — component E, README §7.1.

The one API the phone is allowed to talk to. The engine's own API stays on
localhost; this is a small, separate, token-protected surface serving packages
and exchanging progress over the home network.

Three rules it enforces, in order, before anything else happens:

1. **Private networks only.** A request whose client address is not in an
   RFC1918 / loopback / link-local range is refused outright. This server is
   never meant to be reachable from the internet, and saying so in code is
   worth more than saying so in a comment.
2. **Pairing is deliberate.** A device gets a token only by quoting a 6-digit
   code that the PC is showing right now. Codes are single use and expire.
3. **Everything else needs the token.**
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..contracts import Progress
from .store import SyncStore

if TYPE_CHECKING:
    # Type-only. A real import here is circular: `jobs/__init__` pulls in
    # `jobs.api`, which imports PairingWindow from this module. `from
    # __future__ import annotations` makes the hints strings, so this is
    # enough for the signature and costs nothing at runtime.
    from ..jobs.store import JobStore

API = "/api/v1"
SERVER_VERSION = "1.0.0"

#: What "Send to PC" will accept. The engine can also read images, but a
#: phone sending a folder of page scans is not a flow that exists.
UPLOAD_SUFFIXES = {".epub", ".pdf"}

#: Big enough for a scanned textbook, small enough that a bug or a bad actor
#: on the home network cannot fill the disk in one request.
MAX_UPLOAD_BYTES = 500 * 1024 * 1024

#: Read size while receiving. Also the hashing block size.
UPLOAD_CHUNK = 1024 * 1024

#: How long a pairing code stays valid. Long enough to walk to the phone,
#: short enough that a code left on screen is not a standing invitation.
PAIRING_TTL_SECONDS = 180


class PairRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")
    device_name: str = Field(min_length=1, max_length=64)


@dataclass
class _Pairing:
    code: str
    expires_at: float


class PairingWindow:
    """The 6-digit code the desktop app displays while pairing.

    Held in memory on purpose: a code that survived a restart would be a
    password, and this is meant to be a moment, not a secret.
    """

    def __init__(self) -> None:
        self._open: _Pairing | None = None

    def open(self, ttl: int = PAIRING_TTL_SECONDS) -> str:
        code = f"{secrets.randbelow(1_000_000):06d}"
        self._open = _Pairing(code=code, expires_at=time.monotonic() + ttl)
        return code

    def close(self) -> None:
        self._open = None

    @property
    def active_code(self) -> str | None:
        p = self._open
        if p is None:
            return None
        if time.monotonic() > p.expires_at:
            self._open = None
            return None
        return p.code

    def consume(self, code: str) -> bool:
        """Check a code and burn it. Single use, constant-time comparison."""
        current = self.active_code
        if current is None:
            return False
        ok = secrets.compare_digest(current, code)
        if ok:
            self._open = None
        return ok


def _is_private(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
    )


def _safe_filename(name: str) -> str:
    """Reduce a phone-supplied filename to something safe to write.

    The name arrives from the network, so it is never trusted as a path: only
    the final component is kept, anything outside a conservative set is
    replaced, and the result cannot be empty, a dot entry, or a Windows
    reserved device name.
    """
    base = Path(name.replace("\\", "/")).name
    base = re.sub(r"[^A-Za-z0-9 ._()\-]", "_", base).strip(" .")
    if not base:
        return "book"

    stem, suffix = Path(base).stem, Path(base).suffix
    if re.fullmatch(r"(?i)CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", stem):
        stem = f"_{stem}"

    # The STEM is truncated, never the suffix. Chopping a long name to a
    # fixed width took the ".pdf" off the end, and the extension check then
    # rejected a perfectly good PDF as the wrong type.
    return f"{stem[:110] or 'book'}{suffix[:10]}"


def create_app(
    store: SyncStore,
    pairing: PairingWindow | None = None,
    *,
    jobs: JobStore | None = None,
    originals: Path | None = None,
    on_queued: Callable[[], None] | None = None,
) -> FastAPI:
    """The phone-facing server.

    [jobs], [originals] and [on_queued] are optional because the server is also
    run on its own by `book-narrator serve`, which has no processing queue
    behind it. Without them the upload endpoints answer 503 rather than
    pretending: a phone that cannot be told "this PC does not process books"
    would sit watching a status that never changes.
    """
    pairing = pairing or PairingWindow()
    uploads_enabled = jobs is not None and originals is not None
    app = FastAPI(title="Book Narrator sync", version=SERVER_VERSION)
    app.state.store = store
    app.state.pairing = pairing
    app.state.jobs = jobs

    @app.middleware("http")
    async def private_network_only(request: Request, call_next):
        client = request.client
        if client is None or not _is_private(client.host):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "This server only answers the home network."},
            )
        return await call_next(request)

    def device(authorization: str | None = Header(default=None)) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Pair this device first.")
        name = store.device_for(authorization.removeprefix("Bearer ").strip())
        if name is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown device token.")
        return name

    # ---- open ------------------------------------------------------------

    @app.get(f"{API}/info")
    def info() -> dict[str, object]:
        """Unauthenticated so the phone can confirm what it found over mDNS."""
        return {
            "name": "Book Narrator",
            "version": SERVER_VERSION,
            "books": len(store.books()),
            "pairing_open": pairing.active_code is not None,
        }

    @app.post(f"{API}/pair")
    def pair(body: PairRequest) -> dict[str, str]:
        if not pairing.consume(body.code):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "That code is wrong or has expired. Open pairing on the PC again.",
            )
        return {"token": store.pair(body.device_name), "device_name": body.device_name}

    # ---- paired ----------------------------------------------------------

    @app.get(f"{API}/books")
    def books(_: str = Depends(device)) -> dict[str, object]:
        return {
            "books": [
                {
                    "book_id": b.book_id,
                    "title": b.title,
                    "author": b.author,
                    "package_version": b.package_version,
                    "segmenter_version": b.segmenter_version,
                    "chapters": b.chapters,
                    "chapters_with_audio": b.chapters_with_audio,
                    "size_bytes": b.size_bytes,
                }
                for b in store.books()
            ]
        }

    @app.get(f"{API}/books/{{book_id}}/package")
    def package(book_id: str, _: str = Depends(device)) -> FileResponse:
        path = store.package_path(book_id)
        if path is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such book.")
        # FileResponse handles Range itself, which is what makes a dropped
        # download resumable rather than restarted - packages are large.
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=f"{book_id}.narr",
        )

    @app.get(f"{API}/books/{{book_id}}/progress")
    def get_progress(book_id: str, _: str = Depends(device)) -> dict[str, object]:
        record = store.progress(book_id)
        if record is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No progress for that book.")
        return record.model_dump(mode="json", exclude_none=True)

    @app.put(f"{API}/books/{{book_id}}/progress")
    def put_progress(
        book_id: str, body: Progress, _: str = Depends(device)
    ) -> dict[str, object]:
        if body.book_id != book_id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "The progress record is for a different book.",
            )
        winner = store.put_progress(body)
        return {
            # False means the PC was already ahead and [progress] is its copy,
            # so the phone can correct itself without a second request.
            "accepted": winner.updated_at == body.updated_at,
            "progress": winner.model_dump(mode="json", exclude_none=True),
        }

    @app.get(f"{API}/progress")
    def all_progress(_: str = Depends(device)) -> dict[str, object]:
        """Every record at once, so a sync is one request rather than N."""
        return {
            "progress": [
                p.model_dump(mode="json", exclude_none=True)
                for p in store.all_progress()
            ]
        }

    # ---- send to PC ------------------------------------------------------

    def _require_uploads() -> tuple[JobStore, Path]:
        if not uploads_enabled:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "This PC is only serving finished books. Start the engine to "
                "send it new ones.",
            )
        assert jobs is not None and originals is not None
        return jobs, originals

    def _status_payload(book_id: str) -> dict[str, object]:
        """What the phone needs to draw a progress row, from either source.

        A finished book is described by its package, not by the job that
        produced it: packages outlive jobs, and a job deleted from the queue
        must not make a book that is sitting on disk look like it vanished.
        """
        ready = store.book(book_id)
        if ready is not None:
            return {
                "book_id": book_id,
                "status": "ready",
                "title": ready.title,
                "chapters": ready.chapters,
                "chapters_with_audio": ready.chapters_with_audio,
                "size_bytes": ready.size_bytes,
                "package_version": ready.package_version,
            }

        job = jobs.by_book_id(book_id) if jobs is not None else None
        if job is None:
            return {}

        return {
            "book_id": book_id,
            "status": job.status.value,
            "title": job.title,
            "stage": job.stage.value,
            "stage_number": job.stage.number,
            "stage_label": job.stage.label,
            "stage_detail": job.stage_detail,
            "done_units": job.done_units,
            "total_units": job.total_units,
            "error": job.error or None,
        }

    @app.post(f"{API}/books", status_code=status.HTTP_202_ACCEPTED)
    async def send_book(
        file: UploadFile = File(...),
        voice: str = Form(default="bm_daniel"),
        _: str = Depends(device),
    ) -> dict[str, object]:
        """Accept a raw EPUB or PDF from the phone and queue it. README §7.1.

        The response is 202, not 201: nothing has been made yet. What comes
        back is the `book_id` to poll, which is known immediately because
        `book_id` IS the SHA-256 of the file and it is computed from the
        bytes as they arrive.
        """
        queue, landing = _require_uploads()

        name = _safe_filename(file.filename or "book")
        if Path(name).suffix.lower() not in UPLOAD_SUFFIXES:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                "Only EPUB and PDF files can be processed.",
            )

        landing.mkdir(parents=True, exist_ok=True)
        # Written under a temporary name and renamed only once it is whole
        # and accepted. A half-received upload must never look like a book,
        # because the originals is somewhere a watch folder will later look.
        staging = landing / f".incoming-{secrets.token_hex(8)}"
        digest = hashlib.sha256()
        received = 0

        try:
            with open(staging, "wb") as out:
                while chunk := await file.read(UPLOAD_CHUNK):
                    received += len(chunk)
                    if received > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status.HTTP_413_CONTENT_TOO_LARGE,
                            f"That file is larger than "
                            f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
                        )
                    digest.update(chunk)
                    out.write(chunk)

            if received == 0:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, "That file is empty."
                )

            book_id = digest.hexdigest()

            # Already finished, or already queued. Both are answered with the
            # current state rather than a second copy: book_id is the hash of
            # the file, so "the same book sent twice is the same book" is not
            # a guess. This is what makes the phone safe to retry.
            existing = _status_payload(book_id)
            if existing:
                return {"duplicate": True, **existing}

            final = landing / f"{book_id[:16]}-{name}"
            staging.replace(final)
            staging = None  # handed over; do not clean up below

        finally:
            if staging is not None and staging.exists():
                staging.unlink(missing_ok=True)

        title = Path(name).stem.replace("_", " ").strip() or "Untitled"
        job = queue.add(final, title, voice, book_id=book_id)
        if on_queued is not None:
            on_queued()

        return {
            "duplicate": False,
            "book_id": book_id,
            "job_id": job.id,
            "title": job.title,
            "status": job.status.value,
            "size_bytes": received,
        }

    @app.get(f"{API}/books/{{book_id}}/status")
    def book_status(book_id: str, _: str = Depends(device)) -> dict[str, object]:
        """How an uploaded book is getting on. README §7.1."""
        payload = _status_payload(book_id)
        if not payload:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, "This PC has never seen that book."
            )
        return payload

    return app


def build(packages_dir: Path, db_path: Path) -> tuple[FastAPI, SyncStore, PairingWindow]:
    store = SyncStore(db_path=db_path, packages_dir=packages_dir)
    pairing = PairingWindow()
    return create_app(store, pairing), store, pairing
