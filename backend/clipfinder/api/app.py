from __future__ import annotations

import asyncio
import json
import os
import queue
import secrets
import shutil
import threading
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from clipfinder.core.config import database_path, workspace_path
from clipfinder.db.database import connect
from clipfinder.jobs.queue import JobQueue


class DemoJobRequest(BaseModel):
    type: str = "demo"
    profile: str = "Balanced"
    video_id: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db = connect(database_path())
    events: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
    db_lock = threading.RLock()
    worker = JobQueue(db, events, float(os.environ.get("CLIPFINDER_DEMO_STAGE_SECONDS", "1")), db_lock)
    app.state.db, app.state.db_lock, app.state.events, app.state.jobs = db, db_lock, events, worker
    workspace_path()
    yield
    worker.stop()
    db.close()


app = FastAPI(title="ClipFinder Sidecar", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://tauri.localhost", "http://127.0.0.1:1420"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


async def require_session(request: Request, authorization: str | None = Header(default=None)) -> None:
    expected = os.environ.get("CLIPFINDER_SESSION_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail={"code": "sidecar_not_configured", "message": "Session token is missing"})
    scheme, _, supplied = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "Valid session token required"})


@app.get("/health", dependencies=[Depends(require_session)])
def health(request: Request) -> dict[str, Any]:
    return {"status": "ok", "service": "clipfinder-sidecar", "worker_alive": request.app.state.jobs.worker.is_alive()}


@app.get("/settings", dependencies=[Depends(require_session)])
def get_settings(request: Request) -> dict[str, str]:
    with request.app.state.db_lock:
        return {str(row[0]): str(row[1]) for row in request.app.state.db.execute("SELECT key,value FROM settings")}


@app.put("/settings", dependencies=[Depends(require_session)])
def put_setting(values: dict[str, str], request: Request) -> dict[str, str]:
    with request.app.state.db_lock, request.app.state.db:
        request.app.state.db.executemany("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", values.items())
    return values


@app.get("/storage", dependencies=[Depends(require_session)])
def get_storage() -> dict[str, Any]:
    path = workspace_path()
    usage = shutil.disk_usage(path)
    return {"workspace": str(path), "free_bytes": usage.free, "total_bytes": usage.total}


@app.get("/jobs", dependencies=[Depends(require_session)])
def list_jobs(request: Request) -> list[dict[str, Any]]:
    return request.app.state.jobs.list()


@app.post("/jobs", status_code=202, dependencies=[Depends(require_session)])
def start_demo(body: DemoJobRequest, request: Request) -> dict[str, Any]:
    if body.type != "demo":
        raise HTTPException(status_code=422, detail={"code": "unsupported_job_type", "message": "Only demo jobs are available in Phase 1"})
    if body.profile not in {"Efficiency", "Balanced", "Quality"}:
        raise HTTPException(status_code=422, detail={"code": "invalid_profile", "message": "Unknown profile"})
    return request.app.state.jobs.create_demo(body.profile)


@app.get("/jobs/{job_id}", dependencies=[Depends(require_session)])
def get_job(job_id: str, request: Request) -> dict[str, Any]:
    job = request.app.state.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Job not found"})
    return job


@app.post("/jobs/{job_id}/{action}", dependencies=[Depends(require_session)])
def control_job(job_id: str, action: str, request: Request) -> dict[str, Any]:
    if action not in {"pause", "resume", "cancel"}:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Unknown job action"})
    result = request.app.state.jobs.control(job_id, action)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Job not found"})
    return result


@app.get("/events", dependencies=[Depends(require_session)])
async def event_stream(request: Request) -> StreamingResponse:
    events: queue.Queue[dict[str, Any]] = request.app.state.events

    async def generate() -> AsyncIterator[str]:
        while not await request.is_disconnected():
            try:
                event = await asyncio.to_thread(events.get, True, 15.0)
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except queue.Empty:
                yield ": keep-alive\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def run() -> None:
    import uvicorn

    host = os.environ.get("CLIPFINDER_HOST", "127.0.0.1")
    port = int(os.environ.get("CLIPFINDER_PORT", "0"))
    if host != "127.0.0.1":
        raise RuntimeError("ClipFinder sidecar must bind to 127.0.0.1")
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    run()
