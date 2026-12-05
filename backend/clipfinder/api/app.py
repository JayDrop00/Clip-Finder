from __future__ import annotations

import asyncio
import json
import os
import queue
import secrets
import shutil
import subprocess
import threading
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from clipfinder.captions.ass_builder import CaptionPreset
from clipfinder.core.config import database_path, workspace_path
from clipfinder.db.database import connect
from clipfinder.framing.detector import LayoutType
from clipfinder.ingest.media_ingest import (
    LiveStreamNotSupportedError,
    detect_platform,
    probe_url,
)
from clipfinder.jobs.queue import JobQueue
from clipfinder.media.toolchain import detect_toolchain, ensure_ffmpeg_on_path
from clipfinder.providers.registry import ProviderRegistry


class DemoJobRequest(BaseModel):
    type: str = "demo"
    profile: str = "Balanced"
    video_id: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)


class ProviderCredentialRequest(BaseModel):
    api_key: str = ""
    base_url: str | None = None


class ProbeRequest(BaseModel):
    url: str


class CreateCampaignRequest(BaseModel):
    url: str
    prompt: str = "funny and unbelievable moments"
    provider: str = "ollama"
    model_id: str = "qwen2.5:3b"
    clip_duration_preset: str = "standard_30_60"
    default_layout: str = "auto"
    default_caption_style: CaptionPreset = "hormozi_pop"


class UpdateClipRequest(BaseModel):
    active_layout: LayoutType
    caption_style: CaptionPreset
    caption_chunk_size: int = Field(default=2, ge=1, le=6)
    transcript_text: str | None = None
    trim_start_delta: float = Field(default=0.0, ge=-2.0, le=2.0)
    trim_end_delta: float = Field(default=0.0, ge=-2.0, le=2.0)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    ensure_ffmpeg_on_path()
    db = connect(database_path())
    events: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
    db_lock = threading.RLock()
    worker = JobQueue(
        db, events, float(os.environ.get("CLIPFINDER_DEMO_STAGE_SECONDS", "1")), db_lock
    )
    app.state.db, app.state.db_lock, app.state.events, app.state.jobs = (
        db,
        db_lock,
        events,
        worker,
    )
    app.state.providers = ProviderRegistry(db, db_lock)
    workspace_path()
    yield
    worker.stop()
    db.close()


app = FastAPI(
    title="ClipFinder Studio API",
    version="0.2.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://tauri.localhost",
        "http://127.0.0.1:1420",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8765",
        "http://localhost:8765",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Range"],
)


async def require_session(
    request: Request, authorization: str | None = Header(default=None)
) -> None:
    expected = os.environ.get("CLIPFINDER_SESSION_TOKEN", "")
    if not expected:
        if os.environ.get("CLIPFINDER_WEB_MODE") == "1":
            return
        raise HTTPException(
            status_code=503,
            detail={"code": "sidecar_not_configured", "message": "Session token is missing"},
        )
    scheme, _, supplied = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthorized", "message": "Valid session token required"},
        )


def _dir_size_bytes(root: Path) -> int:
    total = 0
    if not root.exists():
        return 0
    for entry in root.rglob("*"):
        if entry.is_file():
            try:
                total += entry.stat().st_size
            except OSError:
                pass
    return total


@app.get("/health", dependencies=[Depends(require_session)])
def health(request: Request) -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "clipfinder-studio",
        "worker_alive": request.app.state.jobs.worker.is_alive(),
    }


@app.get("/system/toolchain", dependencies=[Depends(require_session)])
def get_toolchain() -> dict[str, Any]:
    return detect_toolchain(check_filters=True).to_dict()


@app.post("/system/toolchain/install-ffmpeg", dependencies=[Depends(require_session)])
def install_ffmpeg() -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[3]
    script = repo_root / "scripts" / "setup-ffmpeg.ps1"
    if not script.exists():
        raise HTTPException(status_code=404, detail={"message": "setup-ffmpeg.ps1 not found"})
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0:
        raise HTTPException(
            status_code=500,
            detail={"message": proc.stderr.strip() or proc.stdout.strip() or "FFmpeg install failed"},
        )
    return detect_toolchain(check_filters=True).to_dict()


@app.get("/settings", dependencies=[Depends(require_session)])
def get_settings(request: Request) -> dict[str, str]:
    with request.app.state.db_lock:
        return {
            str(row[0]): str(row[1])
            for row in request.app.state.db.execute("SELECT key,value FROM settings")
        }


@app.put("/settings", dependencies=[Depends(require_session)])
def put_setting(values: dict[str, str], request: Request) -> dict[str, str]:
    with request.app.state.db_lock, request.app.state.db:
        request.app.state.db.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            values.items(),
        )
    return values


@app.get("/storage", dependencies=[Depends(require_session)])
def get_storage() -> dict[str, Any]:
    path = workspace_path()
    usage = shutil.disk_usage(path)
    return {
        "workspace": str(path),
        "workspace_used_bytes": _dir_size_bytes(path),
        "free_bytes": usage.free,
        "total_bytes": usage.total,
    }


@app.get("/providers", dependencies=[Depends(require_session)])
def list_providers(request: Request) -> list[dict[str, Any]]:
    return request.app.state.providers.masked_status()


@app.put("/providers/{provider}", dependencies=[Depends(require_session)])
def save_provider(
    provider: str, body: ProviderCredentialRequest, request: Request
) -> dict[str, Any]:
    try:
        return request.app.state.providers.save_credential(
            provider, api_key=body.api_key, base_url=body.base_url
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc)}) from exc


@app.get("/providers/{provider}/models", dependencies=[Depends(require_session)])
def list_provider_models(provider: str, request: Request) -> list[dict[str, Any]]:
    try:
        return [m.to_dict() for m in request.app.state.providers.list_models(provider)]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc)}) from exc


@app.post("/campaigns/probe", dependencies=[Depends(require_session)])
def probe_campaign_url(body: ProbeRequest, request: Request) -> dict[str, Any]:
    settings = get_settings(request)
    cookies = settings.get("cookies_browser", "none")
    try:
        return probe_url(body.url.strip(), cookies_browser=cookies).to_dict()
    except LiveStreamNotSupportedError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc)}) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"message": f"Probe failed: {exc}"}) from exc


@app.get("/campaigns", dependencies=[Depends(require_session)])
def list_campaigns(request: Request) -> list[dict[str, Any]]:
    with request.app.state.db_lock:
        rows = request.app.state.db.execute(
            "SELECT * FROM campaigns ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
        campaigns = [dict(r) for r in rows]
        for camp in campaigns:
            clip_rows = request.app.state.db.execute(
                "SELECT * FROM clips WHERE campaign_id=? ORDER BY hook_score DESC",
                (camp["id"],),
            ).fetchall()
            camp["clips"] = [dict(c) for c in clip_rows]
    return campaigns


@app.post("/campaigns", status_code=202, dependencies=[Depends(require_session)])
def create_campaign(body: CreateCampaignRequest, request: Request) -> dict[str, Any]:
    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail={"message": "Enter a valid YouTube or Twitch URL"})

    campaign_id = str(uuid.uuid4())
    stamp = datetime.now(UTC).isoformat()
    platform = detect_platform(url)

    with request.app.state.db_lock, request.app.state.db:
        request.app.state.db.execute(
            """
            INSERT INTO campaigns(
                id, url, source_platform, title, duration, prompt, provider, model_id,
                clip_duration_preset, default_layout, default_caption_style, estimated_bytes,
                status, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                campaign_id,
                url,
                platform,
                url,
                0.0,
                body.prompt.strip(),
                body.provider,
                body.model_id,
                body.clip_duration_preset,
                body.default_layout,
                body.default_caption_style,
                0,
                "queued",
                stamp,
            ),
        )
        row = request.app.state.db.execute(
            "SELECT * FROM campaigns WHERE id=?", (campaign_id,)
        ).fetchone()

    request.app.state.jobs.create_campaign_job(campaign_id)
    result = dict(row)
    result["clips"] = []
    return result


@app.delete("/campaigns/{campaign_id}", dependencies=[Depends(require_session)])
def delete_campaign(campaign_id: str, request: Request) -> dict[str, str]:
    with request.app.state.db_lock, request.app.state.db:
        request.app.state.db.execute("DELETE FROM campaigns WHERE id=?", (campaign_id,))
    for folder in (workspace_path() / "jobs" / campaign_id, workspace_path() / "exports" / campaign_id):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    return {"deleted": campaign_id}


@app.patch("/clips/{clip_id}", dependencies=[Depends(require_session)])
def update_and_rerender_clip(
    clip_id: str, body: UpdateClipRequest, request: Request
) -> dict[str, Any]:
    try:
        return request.app.state.jobs.rerender_clip(
            clip_id,
            active_layout=body.active_layout,
            caption_style=body.caption_style,
            caption_chunk_size=body.caption_chunk_size,
            transcript_text=body.transcript_text,
            trim_start_delta=body.trim_start_delta,
            trim_end_delta=body.trim_end_delta,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"message": "Clip not found"}) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"message": str(exc)}) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"message": str(exc)}) from exc


@app.get("/clips/{clip_id}/file/{variant}", dependencies=[Depends(require_session)])
def stream_clip_file(
    clip_id: str,
    variant: str,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
) -> Response:
    column_map = {
        "edited": "edited_vertical_path",
        "raw_9_16": "raw_vertical_path",
        "raw_16_9": "source_slice_path",
    }
    col = column_map.get(variant)
    if not col:
        raise HTTPException(status_code=404, detail={"message": "Unknown file variant"})

    with request.app.state.db_lock:
        row = request.app.state.db.execute(
            f"SELECT {col}, title FROM clips WHERE id=?", (clip_id,)
        ).fetchone()
    if not row or not row[0]:
        raise HTTPException(status_code=404, detail={"message": "Clip file not ready"})

    target = Path(str(row[0])).resolve()
    ws_root = workspace_path().resolve()
    try:
        target.relative_to(ws_root)
    except ValueError as exc:
        raise HTTPException(
            status_code=403, detail={"message": "Access outside workspace is forbidden"}
        ) from exc

    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail={"message": "Clip file missing on disk"})

    file_size = target.stat().st_size
    if not range_header:
        return FileResponse(
            target,
            media_type="video/mp4",
            filename=f"{clip_id}_{variant}.mp4",
            headers={"Accept-Ranges": "bytes"},
        )

    # Parse HTTP Range: bytes=start-end
    unit, _, spec = range_header.partition("=")
    if unit.strip().lower() != "bytes" or "-" not in spec:
        raise HTTPException(status_code=416, detail={"message": "Invalid Range header"})
    start_s, _, end_s = spec.partition("-")
    start = int(start_s) if start_s.strip().isdigit() else 0
    end = int(end_s) if end_s.strip().isdigit() else file_size - 1
    end = min(end, file_size - 1)
    if start > end or start >= file_size:
        raise HTTPException(status_code=416, detail={"message": "Requested range not satisfiable"})

    length = end - start + 1
    with target.open("rb") as fh:
        fh.seek(start)
        data = fh.read(length)

    return Response(
        content=data,
        status_code=206,
        media_type="video/mp4",
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        },
    )


@app.get("/jobs", dependencies=[Depends(require_session)])
def list_jobs(request: Request) -> list[dict[str, Any]]:
    return request.app.state.jobs.list()


@app.post("/jobs", status_code=202, dependencies=[Depends(require_session)])
def start_demo(body: DemoJobRequest, request: Request) -> dict[str, Any]:
    if body.type != "demo":
        raise HTTPException(
            status_code=422,
            detail={"code": "unsupported_job_type", "message": "Use /campaigns for clip runs"},
        )
    if body.profile not in {"Efficiency", "Balanced", "Quality"}:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_profile", "message": "Unknown profile"}
        )
    return request.app.state.jobs.create_demo(body.profile)


@app.post("/jobs/pause-all", dependencies=[Depends(require_session)])
def pause_all_jobs(request: Request) -> list[dict[str, Any]]:
    return request.app.state.jobs.pause_active()


@app.post("/jobs/resume-all", dependencies=[Depends(require_session)])
def resume_all_jobs(request: Request) -> list[dict[str, Any]]:
    return request.app.state.jobs.resume_paused()


@app.delete("/jobs/history", dependencies=[Depends(require_session)])
def clear_job_history(request: Request) -> dict[str, Any]:
    cleared = request.app.state.jobs.clear_history()
    return {"cleared": cleared, "jobs": request.app.state.jobs.list()}


@app.delete("/jobs/{job_id}", dependencies=[Depends(require_session)])
def delete_job(job_id: str, request: Request) -> dict[str, str]:
    if not request.app.state.jobs.delete_job(job_id):
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Job not found"})
    return {"deleted": job_id}


@app.get("/jobs/{job_id}", dependencies=[Depends(require_session)])
def get_job(job_id: str, request: Request) -> dict[str, Any]:
    job = request.app.state.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Job not found"})
    return job


@app.post("/jobs/{job_id}/{action}", dependencies=[Depends(require_session)])
def control_job(job_id: str, action: str, request: Request) -> dict[str, Any]:
    if action not in {"pause", "resume", "cancel"}:
        raise HTTPException(
            status_code=404, detail={"code": "not_found", "message": "Unknown job action"}
        )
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

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def run() -> None:
    import uvicorn

    host = os.environ.get("CLIPFINDER_HOST", "127.0.0.1")
    port = int(os.environ.get("CLIPFINDER_PORT", "8765"))
    if host != "127.0.0.1":
        raise RuntimeError("ClipFinder sidecar must bind to 127.0.0.1")
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    run()
