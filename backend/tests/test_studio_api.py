from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from clipfinder.api.app import app


def test_web_mode_allows_localhost_requests_and_masks_provider_keys(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPFINDER_DB", str(tmp_path / "studio.sqlite"))
    monkeypatch.setenv("CLIPFINDER_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("CLIPFINDER_WEB_MODE", "1")
    monkeypatch.delenv("CLIPFINDER_SESSION_TOKEN", raising=False)

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        tc = client.get("/system/toolchain").json()
        assert "yt_dlp_available" in tc
        assert "libass_supported" in tc

        save_resp = client.put("/providers/gemini", json={"api_key": "AIzaSecret1234567890"})
        assert save_resp.status_code == 200
        body = save_resp.json()
        assert body["configured"] is True
        assert "AIzaSecret1234567890" not in body["masked_key"]
        assert body["masked_key"].endswith("7890")

        storage = client.get("/storage").json()
        assert "workspace_used_bytes" in storage
        assert "free_bytes" in storage


def test_queue_pause_all_delete_job_and_clear_history(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPFINDER_DB", str(tmp_path / "queue.sqlite"))
    monkeypatch.setenv("CLIPFINDER_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("CLIPFINDER_WEB_MODE", "1")
    monkeypatch.delenv("CLIPFINDER_SESSION_TOKEN", raising=False)

    with TestClient(app) as client:
        db = app.state.db
        with app.state.db_lock, db:
            for jid, state in (("j-done", "completed"), ("j-fail", "failed"), ("j-pause", "paused")):
                db.execute(
                    "INSERT INTO jobs(id,type,profile,state,progress,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (jid, "demo", "Balanced", state, 0.5, "2026-12-04T00:00:00Z", "2026-12-04T00:00:00Z"),
                )

        assert client.post("/jobs/pause-all").status_code == 200

        assert client.delete("/jobs/j-done").json() == {"deleted": "j-done"}
        assert client.delete("/jobs/nope").status_code == 404

        cleared = client.delete("/jobs/history").json()
        assert cleared["cleared"] == 1
        remaining = {job["id"] for job in cleared["jobs"]}
        assert remaining == {"j-pause"}


def test_clip_file_streaming_supports_http_range_and_blocks_traversal(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPFINDER_DB", str(tmp_path / "range.sqlite"))
    workspace = tmp_path / "workspace"
    monkeypatch.setenv("CLIPFINDER_WORKSPACE", str(workspace))
    monkeypatch.setenv("CLIPFINDER_WEB_MODE", "1")
    monkeypatch.delenv("CLIPFINDER_SESSION_TOKEN", raising=False)

    with TestClient(app) as client:
        exports = workspace / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        mp4 = exports / "clip-demo.mp4"
        mp4.write_bytes(b"0123456789abcdefghijklmnopqrstuvwxyz")

        outside = tmp_path / "secret.txt"
        outside.write_text("top-secret", encoding="utf-8")

        db = app.state.db
        with app.state.db_lock, db:
            db.execute(
                """
                INSERT INTO campaigns(
                    id, url, source_platform, title, duration, prompt, provider, model_id,
                    clip_duration_preset, default_layout, default_caption_style, estimated_bytes,
                    status, created_at
                ) VALUES('c1','https://youtu.be/abc','youtube','Demo',600,'funny','gemini','gemini-2.5-flash',
                'standard_30_60','auto','hormozi_pop',100000,'completed','2026-12-04T00:00:00Z')
                """
            )
            db.execute(
                """
                INSERT INTO clips(
                    id, campaign_id, title, start, end, hook_score, reason, transcript_text,
                    word_timings_json, detected_layout, active_layout, crop_boxes_json,
                    caption_style, caption_chunk_size, source_slice_path, raw_vertical_path,
                    edited_vertical_path, status, created_at, updated_at
                ) VALUES('clip-ok','c1','Great Moment',10,50,95,'Fun','Hello','[]','gaming_split_cam',
                'gaming_split_cam','{}','hormozi_pop',2,?,?,?,'ready','2026-12-04T00:00:00Z','2026-12-04T00:00:00Z')
                """,
                (str(outside), str(mp4), str(mp4)),
            )

        # Range request returns 206 Partial Content
        r = client.get("/clips/clip-ok/file/edited", headers={"Range": "bytes=0-9"})
        assert r.status_code == 206
        assert r.content == b"0123456789"
        assert r.headers["content-range"] == "bytes 0-9/36"

        # Path outside workspace is rejected with 403
        blocked = client.get("/clips/clip-ok/file/raw_16_9")
        assert blocked.status_code == 403
