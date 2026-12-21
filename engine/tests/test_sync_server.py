"""The LAN sync server, end to end over HTTP.

Uses a real `.narr` built in a temp directory rather than a mock, so the
listing, the download and the manifest parsing are exercised against the same
zip layout the phone actually receives.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from book_narrator_engine.jobs.store import JobStore, Stage, Status
from book_narrator_engine.sync import build
from book_narrator_engine.sync.server import PairingWindow
from book_narrator_engine.sync.server import create_app as create_sync_app
from book_narrator_engine.sync.store import SyncStore

BOOK_ID = "a" * 64
OTHER_ID = "b" * 64
API = "/api/v1"


EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "shared" / "schemas" / "examples" / "manifest.example.json"
)


def _manifest(book_id: str = BOOK_ID, package_version: int = 1) -> dict:
    """Built from the canonical example, so the fixture cannot drift from the
    schema the way a hand-written dict silently does."""
    m = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    m["book_id"] = book_id
    m["package_version"] = package_version
    m["chapters"] = [
        {"n": 1, "id": "ch_001", "title": "Laying Plans",
         "kind": "body", "duration_ms": 1000, "sentence_count": 2},
        {"n": 2, "id": "ch_002", "title": "Waging War",
         "kind": "body", "duration_ms": 2000, "sentence_count": 3},
    ]
    return m


def _write_narr(path: Path, *, manifest: dict, audio_chapters=("ch_001",)) -> None:
    """A minimal but structurally real package."""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        for ch in manifest["chapters"]:
            zf.writestr(
                f"content/{ch['id']}.json",
                json.dumps({"chapter": ch["n"], "id": ch["id"],
                            "title": ch["title"], "blocks": []}),
            )
        for cid in audio_chapters:
            zf.writestr(f"audio/{cid}.opus", b"OggS-not-really-audio")
            zf.writestr(f"audio/{cid}.timings.json", json.dumps([]))


def _progress(book_id: str = BOOK_ID, *, minutes: int = 0, sid: str = "s2") -> dict:
    return {
        "book_id": book_id,
        "chapter_id": "ch_001",
        "sid": sid,
        "position_ms": 6820,
        "segmenter_version": "1.0.0",
        "finished": False,
        "updated_at": (
            datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
            + timedelta(minutes=minutes)
        ).isoformat(),
        "device": "phone",
    }


@pytest.fixture()
def server(tmp_path: Path):
    packages = tmp_path / "packages"
    packages.mkdir()
    _write_narr(packages / f"{BOOK_ID}.narr", manifest=_manifest())
    app, store, pairing = build(packages_dir=packages, db_path=tmp_path / "sync.db")
    # A real loopback address, so the private-network guard is exercised
    # rather than bypassed. TestClient otherwise presents the host as
    # "testclient", which is not an IP and is correctly refused.
    with TestClient(app, client=("127.0.0.1", 51000)) as client:
        yield client, store, pairing, packages
    store.close()


def _pair(client, pairing, name="Pixel") -> str:
    code = pairing.open()
    r = client.post(f"{API}/pair", json={"code": code, "device_name": name})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---- discovery and pairing ----------------------------------------------


def test_info_needs_no_token(server):
    client, _, _, _ = server
    body = client.get(f"{API}/info").json()
    assert body["name"] == "Book Narrator"
    assert body["books"] == 1
    assert body["pairing_open"] is False


def test_pairing_requires_an_open_code(server):
    client, _, _, _ = server
    r = client.post(f"{API}/pair", json={"code": "000000", "device_name": "Pixel"})
    assert r.status_code == 403


def test_a_code_works_once_only(server):
    client, store, pairing, _ = server
    code = pairing.open()
    first = client.post(f"{API}/pair", json={"code": code, "device_name": "Pixel"})
    assert first.status_code == 200
    again = client.post(f"{API}/pair", json={"code": code, "device_name": "Thief"})
    assert again.status_code == 403, "a pairing code must not be reusable"
    assert [d["name"] for d in store.devices()] == ["Pixel"]


def test_an_expired_code_is_refused(server):
    client, _, pairing, _ = server
    code = pairing.open(ttl=-1)
    r = client.post(f"{API}/pair", json={"code": code, "device_name": "Pixel"})
    assert r.status_code == 403


def test_wrong_code_does_not_burn_the_real_one(server):
    client, _, pairing, _ = server
    code = pairing.open()
    assert client.post(
        f"{API}/pair", json={"code": "999999", "device_name": "Thief"}
    ).status_code == 403
    assert client.post(
        f"{API}/pair", json={"code": code, "device_name": "Pixel"}
    ).status_code == 200


# ---- authorisation -------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [f"{API}/books", f"{API}/progress", f"{API}/books/{BOOK_ID}/package"],
)
def test_everything_else_needs_a_token(server, path):
    client, _, _, _ = server
    assert client.get(path).status_code == 401


def test_a_made_up_token_is_refused(server):
    client, _, _, _ = server
    r = client.get(f"{API}/books", headers=_auth("not-a-real-token"))
    assert r.status_code == 401


# ---- books ---------------------------------------------------------------


def test_books_are_described_from_the_package_itself(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    books = client.get(f"{API}/books", headers=_auth(token)).json()["books"]
    assert len(books) == 1
    b = books[0]
    assert b["book_id"] == BOOK_ID
    assert b["title"] == "The Art of War"
    assert b["chapters"] == 2
    # Only ch_001 has audio: the phone needs to know a package can be partial.
    assert b["chapters_with_audio"] == 1
    assert b["size_bytes"] > 0


def test_a_corrupt_package_is_skipped_not_fatal(server):
    client, _, pairing, packages = server
    (packages / f"{OTHER_ID}.narr").write_bytes(b"this is not a zip")
    token = _pair(client, pairing)
    books = client.get(f"{API}/books", headers=_auth(token)).json()["books"]
    assert [b["book_id"] for b in books] == [BOOK_ID]


def test_package_downloads_whole(server):
    client, _, pairing, packages = server
    token = _pair(client, pairing)
    r = client.get(f"{API}/books/{BOOK_ID}/package", headers=_auth(token))
    assert r.status_code == 200
    assert r.content == (packages / f"{BOOK_ID}.narr").read_bytes()
    # It must still be a readable package at the far end.
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert json.loads(zf.read("manifest.json"))["book_id"] == BOOK_ID


def test_package_supports_range_so_a_download_can_resume(server):
    client, _, pairing, packages = server
    token = _pair(client, pairing)
    whole = (packages / f"{BOOK_ID}.narr").read_bytes()
    r = client.get(
        f"{API}/books/{BOOK_ID}/package",
        headers={**_auth(token), "Range": "bytes=10-19"},
    )
    assert r.status_code == 206, "a dropped download must resume, not restart"
    assert r.content == whole[10:20]


def test_unknown_book_is_404_not_500(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    r = client.get(f"{API}/books/{OTHER_ID}/package", headers=_auth(token))
    assert r.status_code == 404


def test_a_book_id_cannot_walk_out_of_the_packages_directory(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    for nasty in ["../../secret", "..%2f..%2fsecret", "a" * 63, "A" * 64, "z" * 64]:
        r = client.get(f"{API}/books/{nasty}/package", headers=_auth(token))
        assert r.status_code in (404, 400), f"{nasty} returned {r.status_code}"


# ---- progress ------------------------------------------------------------


def test_progress_round_trips(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    sent = _progress()
    put = client.put(
        f"{API}/books/{BOOK_ID}/progress", json=sent, headers=_auth(token)
    )
    assert put.status_code == 200, put.text
    assert put.json()["accepted"] is True

    got = client.get(f"{API}/books/{BOOK_ID}/progress", headers=_auth(token)).json()
    assert got["sid"] == "s2"
    assert got["chapter_id"] == "ch_001"


def test_newest_wins_and_the_loser_is_told(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    newer = _progress(minutes=10, sid="s9")
    client.put(f"{API}/books/{BOOK_ID}/progress", json=newer, headers=_auth(token))

    stale = _progress(minutes=0, sid="s2")
    r = client.put(
        f"{API}/books/{BOOK_ID}/progress", json=stale, headers=_auth(token)
    ).json()
    assert r["accepted"] is False
    # The response carries the winner, so the phone corrects itself at once.
    assert r["progress"]["sid"] == "s9"


def test_progress_for_the_wrong_book_is_refused(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    r = client.put(
        f"{API}/books/{OTHER_ID}/progress", json=_progress(), headers=_auth(token)
    )
    assert r.status_code == 400


def test_progress_must_match_the_schema(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    # chapter as an integer was the old contract; it must now be rejected.
    bad = _progress()
    del bad["chapter_id"]
    bad["chapter"] = 1
    r = client.put(f"{API}/books/{BOOK_ID}/progress", json=bad, headers=_auth(token))
    assert r.status_code == 422


def test_all_progress_is_one_request(server):
    client, _, pairing, packages = server
    _write_narr(packages / f"{OTHER_ID}.narr", manifest=_manifest(OTHER_ID))
    token = _pair(client, pairing)
    for bid in (BOOK_ID, OTHER_ID):
        client.put(
            f"{API}/books/{bid}/progress",
            json=_progress(bid),
            headers=_auth(token),
        )
    body = client.get(f"{API}/progress", headers=_auth(token)).json()
    assert {p["book_id"] for p in body["progress"]} == {BOOK_ID, OTHER_ID}


def test_no_progress_yet_is_404(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    r = client.get(f"{API}/books/{BOOK_ID}/progress", headers=_auth(token))
    assert r.status_code == 404


# ---- per-book speed ------------------------------------------------------
#
# Speed rides inside the progress record rather than having an endpoint of its
# own: it is per-book, so it needs the same key, and it has no timestamp, so it
# resolves newest-wins on the record's updated_at. These pin that it survives
# the trip and that the bounds in progress.schema.json are enforced.


def test_speed_rides_along_with_progress(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    sent = _progress() | {"speed": 1.15}
    client.put(f"{API}/books/{BOOK_ID}/progress", json=sent, headers=_auth(token))

    got = client.get(f"{API}/books/{BOOK_ID}/progress", headers=_auth(token)).json()
    assert got["speed"] == 1.15


def test_a_record_without_speed_reports_none(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    client.put(
        f"{API}/books/{BOOK_ID}/progress", json=_progress(), headers=_auth(token)
    )
    got = client.get(f"{API}/books/{BOOK_ID}/progress", headers=_auth(token)).json()
    # Absent, not null. The schema types speed as a number and forbids extra
    # properties, so a null would be an invalid document on the way back out.
    assert "speed" not in got


def test_an_impossible_speed_is_refused(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    for bad in (0.1, 4, "1.5x"):
        r = client.put(
            f"{API}/books/{BOOK_ID}/progress",
            json=_progress() | {"speed": bad},
            headers=_auth(token),
        )
        assert r.status_code == 422, f"{bad!r} was accepted"


def test_a_speed_change_alone_is_newer_and_wins(server):
    client, _, pairing, _ = server
    token = _pair(client, pairing)
    client.put(
        f"{API}/books/{BOOK_ID}/progress",
        json=_progress(minutes=0) | {"speed": 1.0},
        headers=_auth(token),
    )
    # The phone changed speed without moving: same position, later timestamp.
    # This is why speed borrows updated_at - a speed change has to be able to
    # win on its own.
    r = client.put(
        f"{API}/books/{BOOK_ID}/progress",
        json=_progress(minutes=5) | {"speed": 0.9},
        headers=_auth(token),
    ).json()
    assert r["accepted"] is True
    assert r["progress"]["speed"] == 0.9
    assert r["progress"]["position_ms"] == 6820


# ---- the home-network rule ----------------------------------------------


@pytest.mark.parametrize(
    "host,allowed",
    [
        ("127.0.0.1", True),
        ("192.168.1.40", True),
        ("10.0.0.7", True),
        ("172.16.3.9", True),
        ("169.254.4.4", True),
        ("8.8.8.8", False),
        ("1.1.1.1", False),
        ("testclient", False),
    ],
)
def test_only_the_home_network_is_answered(tmp_path: Path, host, allowed):
    """README §7.1: "Requests from outside private IP ranges are rejected."

    Checked on /info, which needs no token - so a refusal can only be the
    network rule, never authorisation.
    """
    packages = tmp_path / "packages"
    packages.mkdir()
    app, store, _ = build(packages_dir=packages, db_path=tmp_path / "sync.db")
    with TestClient(app, client=(host, 51000)) as client:
        assert (client.get(f"{API}/info").status_code == 200) is allowed
    store.close()


# ---- send to PC (README 7.1: POST /books, GET /books/{id}/status) --------
#
# book_id IS the SHA-256 of the source file, so the server knows it while the
# bytes are still arriving and the phone can poll immediately. That identity
# is also what makes re-sending safe: the same book twice is the same book.


EPUB_BYTES = b"PK\x03\x04" + b"pretend epub" * 64


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture()
def uploading(tmp_path: Path):
    """A sync server wired to a real queue, as `book-narrator engine` wires it."""
    packages = tmp_path / "packages"
    packages.mkdir()
    originals = tmp_path / "originals"
    jobs = JobStore(tmp_path / "jobs.db")
    store = SyncStore(db_path=tmp_path / "sync.db", packages_dir=packages)
    pairing = PairingWindow()
    nudges: list[int] = []
    app = create_sync_app(
        store,
        pairing,
        jobs=jobs,
        originals=originals,
        on_queued=lambda: nudges.append(1),
    )
    client = TestClient(app, client=("127.0.0.1", 51000))
    try:
        yield client, pairing, jobs, originals, nudges, packages
    finally:
        jobs.close()
        store.close()


def _token(client, pairing) -> str:
    code = pairing.open()
    r = client.post(f"{API}/pair", json={"code": code, "device_name": "Phone"})
    return r.json()["token"]


def _send(client, token, data=EPUB_BYTES, name="book.epub", **kw):
    return client.post(
        f"{API}/books",
        files={"file": (name, data, "application/octet-stream")},
        headers={"Authorization": f"Bearer {token}"},
        **kw,
    )


def test_a_sent_book_is_queued_and_its_id_is_the_file_hash(uploading):
    client, pairing, jobs, originals, nudges, _ = uploading
    token = _token(client, pairing)

    r = _send(client, token)
    assert r.status_code == 202, r.text
    body = r.json()

    # Known immediately, without waiting for stage 1 to hash the file.
    assert body["book_id"] == _sha(EPUB_BYTES)
    assert body["duplicate"] is False
    assert body["status"] == "queued"

    job = jobs.by_book_id(body["book_id"])
    assert job is not None and job.title == "book"
    assert Path(job.source_path).read_bytes() == EPUB_BYTES
    # The runner is told there is work rather than waiting for its poll.
    assert nudges == [1]


def test_sending_the_same_book_twice_does_not_queue_it_twice(uploading):
    client, pairing, jobs, originals, _, _ = uploading
    token = _token(client, pairing)

    first = _send(client, token).json()
    second = _send(client, token, name="renamed-copy.epub")

    assert second.status_code == 202
    assert second.json()["duplicate"] is True
    assert second.json()["book_id"] == first["book_id"]
    assert len(jobs.all()) == 1
    # And no second copy of the bytes on disk.
    assert len([p for p in originals.iterdir() if p.is_file()]) == 1


def test_status_follows_the_job(uploading):
    client, pairing, jobs, _, _, _ = uploading
    token = _token(client, pairing)
    book_id = _send(client, token).json()["book_id"]

    job = jobs.by_book_id(book_id)
    jobs.update(job.id, status=Status.RUNNING, stage=Stage.VOICE,
                done_units=3, total_units=9, stage_detail="chapter 3 of 9")

    body = client.get(
        f"{API}/books/{book_id}/status", headers={"Authorization": f"Bearer {token}"}
    ).json()
    assert body["status"] == "running"
    assert body["stage"] == "voice"
    assert body["stage_number"] == 5
    assert body["done_units"] == 3 and body["total_units"] == 9
    assert body["stage_detail"] == "chapter 3 of 9"


def test_a_finished_book_is_described_by_its_package_not_its_job(uploading):
    client, pairing, jobs, _, _, packages = uploading
    token = _token(client, pairing)
    book_id = _send(client, token).json()["book_id"]

    # The package exists and the job is gone - deleting a finished job from
    # the queue must not make a book on disk look like it vanished.
    _write_narr(packages / f"{book_id}.narr", manifest=_manifest(book_id))
    jobs.delete(jobs.by_book_id(book_id).id)

    body = client.get(
        f"{API}/books/{book_id}/status", headers={"Authorization": f"Bearer {token}"}
    ).json()
    assert body["status"] == "ready"
    assert body["chapters"] >= 1


def test_status_for_an_unknown_book_is_404(uploading):
    client, pairing, _, _, _, _ = uploading
    token = _token(client, pairing)
    r = client.get(
        f"{API}/books/{'f' * 64}/status", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 404


def test_only_epub_and_pdf_are_accepted(uploading):
    client, pairing, jobs, _, _, _ = uploading
    token = _token(client, pairing)
    for name in ("notes.txt", "payload.exe", "archive.zip", "noextension"):
        r = _send(client, token, name=name)
        assert r.status_code == 415, f"{name} was accepted"
    assert jobs.all() == []


def test_an_empty_file_is_refused(uploading):
    client, pairing, jobs, _, _, _ = uploading
    token = _token(client, pairing)
    assert _send(client, token, data=b"").status_code == 400
    assert jobs.all() == []


def test_upload_needs_a_token(uploading):
    client, _, jobs, _, _, _ = uploading
    r = client.post(
        f"{API}/books", files={"file": ("book.epub", EPUB_BYTES, "application/octet-stream")}
    )
    assert r.status_code == 401
    assert jobs.all() == []


def test_a_crafted_filename_cannot_escape_originals(uploading):
    client, pairing, _, originals, _, _ = uploading
    token = _token(client, pairing)

    r = _send(client, token, data=EPUB_BYTES, name="../../../../evil.epub")
    assert r.status_code == 202, r.text

    written = [p for p in originals.rglob("*") if p.is_file()]
    assert len(written) == 1
    # Inside the originals, and nowhere near the directory the name asked for.
    assert written[0].parent == originals
    assert not (originals.parent.parent / "evil.epub").exists()


def test_a_long_filename_keeps_its_extension(uploading):
    """Truncating to a fixed width used to chop ".pdf" off the end, and the
    type check then rejected a perfectly good PDF."""
    client, pairing, _, _, _, _ = uploading
    token = _token(client, pairing)
    r = _send(client, token, data=b"%PDF-1.7 pretend", name="x" * 300 + ".pdf")
    assert r.status_code == 202, r.text


def test_a_half_received_upload_leaves_nothing_behind(uploading, monkeypatch):
    """The originals is where a watch folder will look, so a partial file must
    never be sitting in it looking like a book."""
    client, pairing, jobs, originals, _, _ = uploading
    token = _token(client, pairing)

    import book_narrator_engine.sync.server as server

    monkeypatch.setattr(server, "MAX_UPLOAD_BYTES", 16)
    r = _send(client, token, data=b"x" * 4096)
    assert r.status_code == 413

    assert [p for p in originals.iterdir() if p.is_file()] == []
    assert jobs.all() == []


def test_uploads_are_503_when_the_server_has_no_queue(tmp_path):
    """`book-narrator serve` runs the sync server alone. Saying so is better
    than accepting a book nothing will ever process."""
    packages = tmp_path / "packages"
    packages.mkdir()
    store = SyncStore(db_path=tmp_path / "s.db", packages_dir=packages)
    pairing = PairingWindow()
    client = TestClient(create_sync_app(store, pairing), client=("127.0.0.1", 51000))
    try:
        token = _token(client, pairing)
        r = _send(client, token)
        assert r.status_code == 503
    finally:
        store.close()
