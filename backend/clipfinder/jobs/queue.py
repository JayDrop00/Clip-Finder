from __future__ import annotations

import json
import os
import queue
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from clipfinder.captions.ass_builder import (
    CaptionPreset,
    approximate_words_from_text,
    build_ass_subtitles,
    words_from_json,
)
from clipfinder.core.config import workspace_path
from clipfinder.framing.detector import FramingPlan, LayoutType, detect_framing
from clipfinder.ingest.media_ingest import (
    download_clip_slice,
    fetch_captions_or_audio,
    probe_url,
    transcribe_clip_words,
)
from clipfinder.providers.moment_ranker import chunk_transcript, rank_moments
from clipfinder.providers.registry import ProviderRegistry
from clipfinder.render.ffmpeg_renderer import render_vertical_clip
from clipfinder.storage.disk import DEFAULT_MIN_FREE_BYTES, has_space

JOB_STATES = {
    "queued", "preparing", "transcribing", "indexing", "searching", "evaluating",
    "inspecting_visuals", "finalizing", "completed", "paused", "cancelling",
    "cancelled", "failed", "waiting_for_disk", "interrupted",
}
ACTIVE_STATES = {
    "preparing", "transcribing", "indexing", "searching",
    "evaluating", "inspecting_visuals", "finalizing",
}
DEMO_STAGES = ("preparing", "transcribing", "indexing", "finalizing")


def now() -> str:
    return datetime.now(UTC).isoformat()


class JobQueue:
    def __init__(
        self,
        db: sqlite3.Connection,
        events: queue.Queue[dict[str, Any]],
        stage_delay: float = 1.0,
        db_lock: Any | None = None,
    ) -> None:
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
            self.db.execute(
                "UPDATE jobs SET state='interrupted', updated_at=? "
                "WHERE state IN ('preparing','transcribing','indexing','searching','evaluating','inspecting_visuals','finalizing')",
                (now(),),
            )

    def create_demo(self, profile: str = "Balanced") -> dict[str, Any]:
        job_id = str(uuid.uuid4())
        stamp = now()
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO jobs(id,type,profile,state,progress,checkpoint,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (job_id, "demo", profile, "queued", 0.0, json.dumps({"completed_stages": []}), stamp, stamp),
            )
        self.controls[job_id] = threading.Event()
        self.pending.put(job_id)
        self._publish_job(job_id)
        return self.get(job_id) or {}

    def create_campaign_job(self, campaign_id: str, profile: str = "Balanced") -> dict[str, Any]:
        job_id = str(uuid.uuid4())
        stamp = now()
        checkpoint: dict[str, Any] = {"completed_stages": [], "campaign_id": campaign_id}
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO jobs(id,type,profile,state,progress,checkpoint,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (job_id, "campaign", profile, "queued", 0.0, json.dumps(checkpoint), stamp, stamp),
            )
        self.controls[job_id] = threading.Event()
        self.pending.put(job_id)
        self._publish_job(job_id)
        return self.get(job_id) or {}

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list(self) -> list[dict[str, Any]]:
        with self.lock:
            return [
                dict(row)
                for row in self.db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100")
            ]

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
                if job["type"] == "campaign":
                    self._run_campaign(job_id)
                else:
                    self._run_demo(job_id)
            except Exception as exc:  # noqa: BLE001 - Keep failures visible and persisted.
                self._update(job_id, state="failed", error=f"{type(exc).__name__}: {exc}")
                if job["type"] == "campaign":
                    failed_campaign = self._campaign_id_for(job)
                    if failed_campaign:
                        with self.lock, self.db:
                            self.db.execute(
                                "UPDATE campaigns SET status='failed' WHERE id=?",
                                (failed_campaign,),
                            )
                        self._publish_campaign(failed_campaign)

    @staticmethod
    def _campaign_id_for(job: dict[str, Any]) -> str:
        try:
            cp: Any = json.loads(job.get("checkpoint") or "{}")
        except (json.JSONDecodeError, TypeError):
            return ""
        if isinstance(cp, dict):
            return str(cast(dict[str, Any], cp).get("campaign_id") or "")
        return ""

    def pause_active(self) -> list[dict[str, Any]]:
        for job in self.list():
            if job["state"] in ACTIVE_STATES | {"queued"}:
                self.control(str(job["id"]), "pause")
        return self.list()

    def resume_paused(self) -> list[dict[str, Any]]:
        for job in self.list():
            if job["state"] in {"paused", "interrupted", "waiting_for_disk"}:
                self.control(str(job["id"]), "resume")
        return self.list()

    def delete_job(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None:
            return False
        if job["state"] not in {"completed", "cancelled", "failed"}:
            self.control(job_id, "cancel")
        campaign_id = self._campaign_id_for(job)
        with self.lock, self.db:
            self.db.execute("DELETE FROM usage_log WHERE job_id=?", (job_id,))
            self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            if campaign_id:
                clip_count = self.db.execute(
                    "SELECT COUNT(*) FROM clips WHERE campaign_id=?", (campaign_id,)
                ).fetchone()[0]
                if int(clip_count) == 0:
                    self.db.execute("DELETE FROM campaigns WHERE id=?", (campaign_id,))
                    shutil.rmtree(workspace_path() / "jobs" / campaign_id, ignore_errors=True)
                    shutil.rmtree(workspace_path() / "exports" / campaign_id, ignore_errors=True)
        self.controls.pop(job_id, None)
        return True

    def clear_history(self) -> int:
        with self.lock:
            ids = [
                str(row[0])
                for row in self.db.execute(
                    "SELECT id FROM jobs WHERE state IN ('completed','cancelled','failed')"
                )
            ]
        for job_id in ids:
            self.delete_job(job_id)
        return len(ids)

    def _check_control(self, job_id: str) -> bool:
        current = self.get(job_id)
        control = self.controls.setdefault(job_id, threading.Event())
        if not current or current["state"] == "cancelling":
            self._update(job_id, state="cancelled")
            return False
        if control.is_set():
            return False
        required = int(os.environ.get("CLIPFINDER_MIN_FREE_BYTES", str(DEFAULT_MIN_FREE_BYTES)))
        if not has_space(workspace_path(), required):
            self._update(job_id, state="waiting_for_disk")
            return False
        return True

    def _run_campaign(self, job_id: str) -> None:
        job = self.get(job_id)
        if not job:
            return
        checkpoint = json.loads(job.get("checkpoint") or "{}")
        campaign_id = str(checkpoint.get("campaign_id") or "")
        with self.lock:
            camp_row = self.db.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
            cookie_row = self.db.execute(
                "SELECT value FROM settings WHERE key='cookies_browser'"
            ).fetchone()
        if not camp_row:
            self._update(job_id, state="failed", error="Campaign record not found")
            return

        campaign = dict(camp_row)
        cookies_browser = str(cookie_row[0]) if cookie_row else "none"
        work_dir = workspace_path() / "jobs" / campaign_id
        export_dir = workspace_path() / "exports" / campaign_id
        work_dir.mkdir(parents=True, exist_ok=True)
        export_dir.mkdir(parents=True, exist_ok=True)

        info_json_path = work_dir / "stream_info.json"
        temp_audio: Path | None = None
        completed: list[str] = list(checkpoint.get("completed_stages", []))

        def _mark_stage(stage: str, progress: float) -> None:
            if stage not in completed:
                completed.append(stage)
            cp = {"completed_stages": completed, "campaign_id": campaign_id}
            with self.lock, self.db:
                self.db.execute(
                    "UPDATE jobs SET checkpoint=?, progress=?, updated_at=? WHERE id=?",
                    (json.dumps(cp), progress, now(), job_id),
                )
            self._publish_job(job_id)

        try:
            # Stage 1: Probe + Captions/Audio-First Ingest
            if not self._check_control(job_id):
                return
            self._update(job_id, state="preparing", progress=0.08)
            meta = probe_url(
                str(campaign["url"]),
                cookies_browser=cookies_browser,
                info_json_out=info_json_path,
            )
            with self.lock, self.db:
                self.db.execute(
                    "UPDATE campaigns SET source_platform=?, title=?, duration=?, estimated_bytes=?, status='running' WHERE id=?",
                    (meta.platform, meta.title, meta.duration, meta.estimated_temp_bytes, campaign_id),
                )
            self._publish_campaign(campaign_id)

            self._update(job_id, state="transcribing", progress=0.18)
            whisper_model = os.environ.get("CLIPFINDER_WHISPER_MODEL", "base")
            ingested = fetch_captions_or_audio(
                str(campaign["url"]),
                work_dir,
                cookies_browser=cookies_browser,
                has_subtitles=meta.has_subtitles,
                whisper_model=whisper_model,
                info_json_path=info_json_path,
            )
            temp_audio = ingested.temp_audio_path
            _mark_stage("preparing", 0.32)

            # Stage 2: Chunked AI Moment Discovery
            if not self._check_control(job_id):
                return
            self._update(job_id, state="evaluating", progress=0.40)
            all_peaks = sorted({*meta.heatmap_peaks, *ingested.dynamics.loud_peaks})
            window_sec = 600.0 if campaign["provider"] == "ollama" else 3600.0
            windows = chunk_transcript(
                ingested.segments,
                peak_times=all_peaks,
                muted_spans=ingested.dynamics.muted_spans,
                window_seconds=window_sec,
            )
            registry = ProviderRegistry(self.db, self.lock)
            candidates = rank_moments(
                lambda sys_p, usr_p: registry.generate_json(
                    str(campaign["provider"]),
                    str(campaign["model_id"]),
                    system_prompt=sys_p,
                    user_prompt=usr_p,
                ),
                prompt=str(campaign["prompt"]),
                windows=windows,
                duration_preset=str(campaign["clip_duration_preset"]),
                muted_spans=ingested.dynamics.muted_spans,
                max_clips=6,
                max_windows=5 if campaign["provider"] == "ollama" else 8,
                max_window_chars=3800 if campaign["provider"] == "ollama" else 14000,
                should_stop=lambda: not self._check_control(job_id),
                on_window_done=lambda done, total: self._update(
                    job_id,
                    state="evaluating",
                    progress=round(0.35 + 0.20 * (done / max(1, total)), 2),
                ),
            )
            if not self._check_control(job_id):
                return
            if not candidates:
                raise RuntimeError(
                    "No matching moments were found for that prompt. Try broadening your prompt."
                )
            _mark_stage("evaluating", 0.55)

            # Stage 3 & 4: Slice 1080p clips, Auto-detect framing, Render Edited + Raw
            self._update(job_id, state="inspecting_visuals", progress=0.60)
            default_caption = str(campaign["default_caption_style"])
            default_layout = str(campaign["default_layout"])

            for idx, cand in enumerate(candidates):
                if not self._check_control(job_id):
                    return
                clip_id = str(uuid.uuid4())
                stamp = now()
                with self.lock, self.db:
                    self.db.execute(
                        """
                        INSERT INTO clips(
                            id, campaign_id, job_id, title, start, end, hook_score, reason,
                            transcript_text, word_timings_json, detected_layout, active_layout,
                            crop_boxes_json, caption_style, caption_chunk_size, status, created_at, updated_at
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            clip_id,
                            campaign_id,
                            job_id,
                            cand.title,
                            cand.start,
                            cand.end,
                            cand.hook_score,
                            cand.reason,
                            cand.transcript_text,
                            "[]",
                            "cinema_blur",
                            "cinema_blur",
                            "{}",
                            default_caption,
                            2,
                            "slicing",
                            stamp,
                            stamp,
                        ),
                    )
                self._publish_clip(clip_id)

                raw_16_9 = export_dir / f"{clip_id}_source.mp4"
                sliced = download_clip_slice(
                    str(campaign["url"]),
                    start=cand.start,
                    end=cand.end,
                    out_path=raw_16_9,
                    cookies_browser=cookies_browser,
                    buffer_seconds=2.0,
                    info_json_path=info_json_path,
                )

                framing = detect_framing(sliced, sample_count=10)
                active_layout: LayoutType = (
                    framing.layout
                    if default_layout == "auto"
                    else default_layout  # type: ignore[assignment]
                )
                active_plan = FramingPlan(
                    layout=active_layout,
                    cam_box=framing.cam_box,
                    primary_box=framing.primary_box,
                    secondary_box=framing.secondary_box,
                    summary=framing.summary,
                )

                try:
                    words = transcribe_clip_words(sliced, model_size=whisper_model)
                except Exception:  # noqa: BLE001
                    words = approximate_words_from_text(
                        cand.transcript_text, max(5.0, cand.end - cand.start)
                    )

                raw_9_16 = export_dir / f"{clip_id}_raw_9x16.mp4"
                edited_9_16 = export_dir / f"{clip_id}_edited_9x16.mp4"
                render_vertical_clip(
                    source_path=sliced,
                    out_path=raw_9_16,
                    framing=active_plan,
                    ass_path=None,
                    normalize_audio=True,
                )

                ass_text = build_ass_subtitles(
                    words,
                    preset=default_caption,  # type: ignore[arg-type]
                    layout=active_layout,
                    chunk_size=2,
                )
                ass_path: Path | None = None
                if ass_text:
                    ass_path = work_dir / f"{clip_id}.ass"
                    ass_path.write_text(ass_text, encoding="utf-8")

                render_vertical_clip(
                    source_path=sliced,
                    out_path=edited_9_16,
                    framing=active_plan,
                    ass_path=ass_path,
                    normalize_audio=True,
                )

                transcript_clean = " ".join(w.word for w in words) or cand.transcript_text
                with self.lock, self.db:
                    self.db.execute(
                        """
                        UPDATE clips SET
                            transcript_text=?, word_timings_json=?, detected_layout=?, active_layout=?,
                            crop_boxes_json=?, source_slice_path=?, raw_vertical_path=?,
                            edited_vertical_path=?, status='ready', updated_at=?
                        WHERE id=?
                        """,
                        (
                            transcript_clean,
                            json.dumps([w.to_dict() for w in words]),
                            framing.layout,
                            active_layout,
                            framing.to_json(),
                            str(sliced),
                            str(raw_9_16),
                            str(edited_9_16),
                            now(),
                            clip_id,
                        ),
                    )
                self._publish_clip(clip_id)
                progress = 0.60 + 0.35 * ((idx + 1) / len(candidates))
                self._update(job_id, state="finalizing", progress=round(progress, 2))

            _mark_stage("inspecting_visuals", 0.96)
            _mark_stage("finalizing", 1.0)
            with self.lock, self.db:
                self.db.execute("UPDATE campaigns SET status='completed' WHERE id=?", (campaign_id,))
            self._publish_campaign(campaign_id)
            self._update(job_id, state="completed", progress=1.0)
        finally:
            # Always auto-clean heavy temporary stream audio and cached info.json
            if temp_audio and temp_audio.exists():
                temp_audio.unlink(missing_ok=True)
            if info_json_path.exists():
                info_json_path.unlink(missing_ok=True)
            for leftover in work_dir.glob("*.ass"):
                leftover.unlink(missing_ok=True)

    def rerender_clip(
        self,
        clip_id: str,
        *,
        active_layout: LayoutType,
        caption_style: CaptionPreset,
        caption_chunk_size: int = 2,
        transcript_text: str | None = None,
        trim_start_delta: float = 0.0,
        trim_end_delta: float = 0.0,
    ) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        if not row:
            raise KeyError("Clip not found")
        clip = dict(row)
        source_path = Path(str(clip.get("source_slice_path") or ""))
        if not source_path.exists():
            raise FileNotFoundError("Source clip slice file is missing on disk")

        base_plan = FramingPlan.from_json(
            str(clip.get("crop_boxes_json") or "{}"), fallback_layout=active_layout
        )
        plan = FramingPlan(
            layout=active_layout,
            cam_box=base_plan.cam_box,
            primary_box=base_plan.primary_box,
            secondary_box=base_plan.secondary_box,
            summary=base_plan.summary,
        )

        duration = max(4.0, float(clip["end"]) - float(clip["start"]) + trim_end_delta - trim_start_delta)
        words = words_from_json(str(clip.get("word_timings_json") or "[]"))
        if transcript_text is not None and transcript_text.strip() != str(clip.get("transcript_text") or "").strip():
            words = approximate_words_from_text(transcript_text, duration)

        work_dir = workspace_path() / "jobs" / str(clip["campaign_id"])
        work_dir.mkdir(parents=True, exist_ok=True)
        export_dir = source_path.parent

        raw_out = Path(str(clip.get("raw_vertical_path") or (export_dir / f"{clip_id}_raw_9x16.mp4")))
        edited_out = Path(str(clip.get("edited_vertical_path") or (export_dir / f"{clip_id}_edited_9x16.mp4")))

        trim_start = max(0.0, 2.0 + trim_start_delta) if trim_start_delta != 0.0 else 0.0
        trim_dur = duration if (trim_start_delta != 0.0 or trim_end_delta != 0.0) else None

        render_vertical_clip(
            source_path=source_path,
            out_path=raw_out,
            framing=plan,
            ass_path=None,
            trim_start=trim_start,
            trim_duration=trim_dur,
            normalize_audio=True,
        )

        ass_text = build_ass_subtitles(
            words, preset=caption_style, layout=active_layout, chunk_size=caption_chunk_size
        )
        ass_path: Path | None = None
        if ass_text:
            ass_path = work_dir / f"{clip_id}_rerender.ass"
            ass_path.write_text(ass_text, encoding="utf-8")

        try:
            render_vertical_clip(
                source_path=source_path,
                out_path=edited_out,
                framing=plan,
                ass_path=ass_path,
                trim_start=trim_start,
                trim_duration=trim_dur,
                normalize_audio=True,
            )
        finally:
            if ass_path and ass_path.exists():
                ass_path.unlink(missing_ok=True)

        next_start = max(0.0, float(clip["start"]) + trim_start_delta)
        next_end = max(next_start + 3.0, float(clip["end"]) + trim_end_delta)
        next_text = transcript_text.strip() if transcript_text is not None else str(clip["transcript_text"])

        with self.lock, self.db:
            self.db.execute(
                """
                UPDATE clips SET
                    start=?, end=?, active_layout=?, caption_style=?, caption_chunk_size=?,
                    transcript_text=?, word_timings_json=?, raw_vertical_path=?,
                    edited_vertical_path=?, status='ready', updated_at=?
                WHERE id=?
                """,
                (
                    round(next_start, 2),
                    round(next_end, 2),
                    active_layout,
                    caption_style,
                    caption_chunk_size,
                    next_text,
                    json.dumps([w.to_dict() for w in words]),
                    str(raw_out),
                    str(edited_out),
                    now(),
                    clip_id,
                ),
            )
        self._publish_clip(clip_id)
        with self.lock:
            updated = self.db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        return dict(updated)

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
            if not self._check_control(job_id):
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
                self.db.execute(
                    "UPDATE jobs SET checkpoint=?, progress=?, updated_at=? WHERE id=?",
                    (json.dumps(checkpoint), len(completed) / len(DEMO_STAGES), now(), job_id),
                )
            self._publish_job(job_id)
        self._update(job_id, state="completed", progress=1.0)

    def _update(self, job_id: str, **values: Any) -> None:
        if "state" in values and values["state"] not in JOB_STATES:
            raise ValueError("Unknown job state")
        assignments = ", ".join(f"{key}=?" for key in values)
        with self.lock, self.db:
            self.db.execute(
                f"UPDATE jobs SET {assignments}, updated_at=? WHERE id=?",
                (*values.values(), now(), job_id),
            )
        self._publish_job(job_id)

    def _emit(self, event: dict[str, Any]) -> None:
        try:
            self.events.put_nowait(event)
        except queue.Full:
            pass

    def _publish_job(self, job_id: str) -> None:
        job = self.get(job_id)
        if job:
            self._emit({"type": "job.updated", "job": job})

    def _publish_clip(self, clip_id: str) -> None:
        with self.lock:
            row = self.db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        if row:
            self._emit({"type": "clip.updated", "clip": dict(row)})

    def _publish_campaign(self, campaign_id: str) -> None:
        with self.lock:
            row = self.db.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        if row:
            self._emit({"type": "campaign.updated", "campaign": dict(row)})
