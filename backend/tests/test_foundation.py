from __future__ import annotations

import os
import queue
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipfinder.api.app import app
from clipfinder.db.database import connect
from clipfinder.jobs.queue import JobQueue


def test_migrations_create_wal_fts_and_all_tables(tmp_path: Path) -> None:
    db = connect(tmp_path / "db.sqlite")
    names = {str(row[0]) for row in db.execute("SELECT name FROM sqlite_master")}
    assert {"videos", "jobs", "settings", "transcript_fts", "visual_fts"} <= names
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with db:
        db.execute("INSERT INTO videos(id,path) VALUES('video-1','C:/example.mp4')")
        db.execute("INSERT INTO transcript_segments(id,video_id,start,end,text) VALUES('transcript-1','video-1',0,1,'hello clipfinder')")
    assert db.execute("SELECT rowid FROM transcript_fts WHERE transcript_fts MATCH 'clipfinder'").fetchone() is not None
    connect(tmp_path / "db.sqlite").close()
    db.close()


def test_session_auth_and_demo_job(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPFINDER_DB", str(tmp_path / "api.sqlite"))
    monkeypatch.setenv("CLIPFINDER_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("CLIPFINDER_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("CLIPFINDER_DEMO_STAGE_SECONDS", "0.01")
    monkeypatch.setenv("CLIPFINDER_MIN_FREE_BYTES", "0")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 401
        headers = {"Authorization": "Bearer test-token"}
        assert client.get("/health", headers=headers).json()["status"] == "ok"
        assert client.put("/settings", headers=headers, json={"profile": "Quality"}).json() == {"profile": "Quality"}
        assert client.get("/settings", headers=headers).json()["profile"] == "Quality"
        job = client.post("/jobs", headers=headers, json={"type": "demo", "profile": "Balanced", "options": {}}).json()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = client.get(f"/jobs/{job['id']}", headers=headers).json()
            if result["state"] == "completed":
                break
            time.sleep(0.02)
        assert result["state"] == "completed"
        assert result["progress"] == 1


def test_worker_recovers_and_resumes_after_process_kill(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "queue.sqlite"
    workspace = tmp_path / "workspace"
    monkeypatch.setenv("CLIPFINDER_WORKSPACE", str(workspace))
    env = os.environ.copy()
    env["CLIPFINDER_DB"] = str(path)
    env["CLIPFINDER_WORKSPACE"] = str(workspace)
    process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("crash_worker.py")), str(path)], cwd=Path(__file__).parents[1], env=env)
    assert process.wait(timeout=15) == 0

    db = connect(path)
    job_id = str(db.execute("SELECT id FROM jobs").fetchone()[0])
    assert db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == "transcribing"
    events: queue.Queue[dict[str, object]] = queue.Queue()
    worker = JobQueue(db, events, stage_delay=0.01)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        result = worker.get(job_id)
        if result and result["state"] == "completed":
            break
        time.sleep(0.01)
    assert result is not None
    assert result["state"] == "completed"
    assert '"preparing"' in result["checkpoint"]
    assert '"finalizing"' in result["checkpoint"]
    worker.stop()
    db.close()


def test_low_disk_pauses_job_until_resumed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPFINDER_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("CLIPFINDER_MIN_FREE_BYTES", "100")
    monkeypatch.setattr("clipfinder.jobs.queue.has_space", lambda _path, _required: False)
    db = connect(tmp_path / "disk.sqlite")
    worker = JobQueue(db, queue.Queue(), stage_delay=0.01)
    job = worker.create_demo()
    job_id = str(job["id"])
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        result = worker.get(job_id)
        if result and result["state"] == "waiting_for_disk":
            break
        time.sleep(0.01)
    assert result is not None and result["state"] == "waiting_for_disk"
    monkeypatch.setattr("clipfinder.jobs.queue.has_space", lambda _path, _required: True)
    worker.control(job_id, "resume")
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        result = worker.get(job_id)
        if result and result["state"] == "completed":
            break
        time.sleep(0.01)
    assert result is not None and result["state"] == "completed"
    worker.stop()
    db.close()
