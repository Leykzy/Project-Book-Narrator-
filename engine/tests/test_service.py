"""Running the engine without a terminal: one engine, findable, stoppable."""
import json
import socket

from book_narrator_engine import service


def test_only_one_engine_can_claim_the_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    first = service.claim_port(port)
    assert first is not None
    try:
        assert service.claim_port(port) is None
    finally:
        first.close()
    again = service.claim_port(port)
    assert again is not None
    again.close()


def test_the_engine_leaves_a_note_saying_where_it_lives(tmp_path):
    note = tmp_path / "deep" / "engine.json"
    service.register(tmp_path, note)
    assert json.loads(note.read_text(encoding="utf-8"))["root"] == str(tmp_path.resolve())


def test_starting_twice_does_not_start_two(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    monkeypatch.setattr(service, "_answering", lambda port: True)
    assert service.start(tmp_path) == "already running"
    assert spawned == []
    monkeypatch.setattr(service, "_answering", lambda port: False)
    assert service.start(tmp_path) == "started"
    assert len(spawned) == 1


def _client(tmp_path, **kw):
    from fastapi.testclient import TestClient

    from book_narrator_engine.jobs import JobRunner, JobStore, create_app
    from book_narrator_engine.sync.store import SyncStore

    (tmp_path / "packages").mkdir()
    jobs = JobStore(tmp_path / "jobs.db")
    sync = SyncStore(db_path=tmp_path / "sync.db", packages_dir=tmp_path / "packages")
    app = create_app(jobs=jobs, runner=JobRunner(jobs, None), sync_store=sync,
                     originals=tmp_path / "originals", **kw)
    return TestClient(app)


def test_the_app_can_stop_it_and_a_web_page_cannot(tmp_path):
    stopped = []
    client = _client(tmp_path, on_shutdown=lambda: stopped.append(1))
    assert client.post("/api/v1/shutdown").status_code == 403
    assert stopped == []
    ok = client.post("/api/v1/shutdown", headers={"X-Book-Narrator": "1"})
    assert ok.status_code == 202 and stopped == [1]
