from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from clipfinder.core.config import workspace_path
from clipfinder.storage.disk import DEFAULT_MIN_FREE_BYTES, has_space

JOB_STATES = {
    "queued", "preparing", "transcribing", "indexing", "searching", "evaluating",
    "inspecting_visuals", "finalizing", "completed", "paused", "cancelling",
    "cancelled", "failed", "waiting_for_disk", "interrupted",
}
ACTIVE_STATES = {"preparing", "transcribing", "indexing", "searching", "evaluating", "inspecting_visuals", "finalizing"}
DEMO_STAGES = ("preparing", "transcribing", "indexing", "finalizing")


def now() -> str:
    return datetime.now(UTC).isoformat()


class JobQueue:
    def __init__(self, db: sqlite3.Connection, events: queue.Queue[dict[str, Any]], stage_delay: float = 1.0, db_lock: Any | None = None) -> None:
        self.db = db
        self.events = events
        self.stage_delay = stage_delay
        self.pending: queue.Queue[str | None] = queue.Queue()
        self.lock = db_lock or threading.RLock()
        self.controls: dict[str, threading.Event] = {}
        self.worker = threading.Thread(target=self._run, name="clipfinder-worker", daemon=True)
        self.recover_interrupted()
        self.worker.start()
        for row in self.db.execute("SELECT id FROM jobs WHERE state IN ('queued','interrupted')"):
            self.pending.put(str(row[0]))

    def recover_interrupted(self) -> None:
        with self.db:
            self.db.execute("UPDATE jobs SET state='interrupted', updated_at=? WHERE state IN ('preparing','transcribing','indexing','searching','evaluating','inspecting_visuals','finalizing')", (now(),))

    def create_demo(self, profile: str = "Balanced") -> dict[str, Any]:
        job_id = str(uuid.uuid4())
        stamp = now()
        with self.lock, self.db:
            self.db.execute("INSERT INTO jobs(id,type,profile,state,progress,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (job_id, "demo", profile, "queued", 0.0, json.dumps({"completed_stages": []}), stamp, stamp))
        self.controls[job_id] = threading.Event()
        self.pending.put(job_id)
        self._publish(job_id)
        return self.get(job_id) or {}

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(row) for row in self.db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100")]

    def control(self, job_id: str, action: str) -> dict[str, Any] | None:
        job = self.get(job_id)
        if job is None:
            return None
        if action == "pause" and job["state"] in ACTIVE_STATES | {"queued"}:
            self._update(job_id, state="paused")
            self.controls.setdefault(job_id, threading.Event()).set()
        elif action == "resume" and job["state"] in {"paused", "interrupted", "waiting_for_disk"}:
            self.controls[job_id] = threading.Event()
            self._update(job_id, state="queued")
            self.pending.put(job_id)
        elif action == "cancel" and job["state"] not in {"completed", "cancelled", "failed"}:
            if job["state"] in {"queued", "paused", "interrupted", "waiting_for_disk"}:
                self._update(job_id, state="cancelled")
            else:
                self._update(job_id, state="cancelling")
                self.controls.setdefault(job_id, threading.Event()).set()
        return self.get(job_id)

    def stop(self) -> None:
        for control in self.controls.values():
            control.set()
        while True:
            try:
                self.pending.get_nowait()
            except queue.Empty:
                break
        self.pending.put(None)
        if self.worker.is_alive():
            self.worker.join(timeout=5)

    def _run(self) -> None:
        while True:
            job_id = self.pending.get()
            if job_id is None:
                return
            job = self.get(job_id)
            if not job or job["state"] not in {"queued", "interrupted"}:
                continue
            try:
                self._run_demo(job_id)
            except Exception as exc:  # Keep failures visible and persisted.
                self._update(job_id, state="failed", error=f"worker: {type(exc).__name__}: {exc}")

    def _run_demo(self, job_id: str) -> None:
        with self.lock:
            row = self.db.execute("SELECT checkpoint FROM jobs WHERE id=?", (job_id,)).fetchone()
        checkpoint = json.loads(row[0] or "{}")
        completed = set(checkpoint.get("completed_stages", []))
        stages = [stage for stage in DEMO_STAGES if stage not in completed]
        control = self.controls.setdefault(job_id, threading.Event())
        if not stages:
            self._update(job_id, state="completed", progress=1.0)
            return
        for stage in stages:
            current = self.get(job_id)
            if not current or current["state"] == "cancelling":
                self._update(job_id, state="cancelled")
                return
            if control.is_set():
                return
            required = int(os.environ.get("CLIPFINDER_MIN_FREE_BYTES", str(DEFAULT_MIN_FREE_BYTES)))
            if not has_space(workspace_path(), required):
                self._update(job_id, state="waiting_for_disk")
                return
            self._update(job_id, state=stage, progress=len(completed) / len(DEMO_STAGES))
            deadline = time.monotonic() + self.stage_delay
            while time.monotonic() < deadline:
                if control.wait(min(0.05, max(0.0, deadline - time.monotonic()))):
                    current = self.get(job_id)
                    if current and current["state"] == "cancelling":
                        self._update(job_id, state="cancelled")
                    return
            completed.add(stage)
            checkpoint = {"completed_stages": [s for s in DEMO_STAGES if s in completed]}
            with self.lock, self.db:
                self.db.execute("UPDATE jobs SET checkpoint=?, progress=?, updated_at=? WHERE id=?", (json.dumps(checkpoint), len(completed) / len(DEMO_STAGES), now(), job_id))
            self._publish(job_id)
        self._update(job_id, state="completed", progress=1.0)

    def _update(self, job_id: str, **values: Any) -> None:
        if "state" in values and values["state"] not in JOB_STATES:
            raise ValueError("Unknown job state")
        assignments = ", ".join(f"{key}=?" for key in values)
        with self.lock, self.db:
            self.db.execute(f"UPDATE jobs SET {assignments}, updated_at=? WHERE id=?", (*values.values(), now(), job_id))
        self._publish(job_id)

    def _publish(self, job_id: str) -> None:
        job = self.get(job_id)
        if job:
            event = {"type": "job.updated", "job": job}
            try:
                self.events.put_nowait(event)
            except queue.Full:
                pass
