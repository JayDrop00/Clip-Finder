# ClipFinder Studio — Localhost Viral Shorts Clipper Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline) or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the existing Phase 1 ClipFinder FastAPI + React/Vite repo into a complete `localhost` viral 9:16 Shorts clipper for YouTube & Twitch gaming streams and podcasts with automated audio-first background processing, CPU-only support, auto facecam/speaker framing, 4 viral caption presets, and unified Ollama + Gemini/Claude/ChatGPT provider support.

**Architecture:** Evolve `backend/clipfinder` (FastAPI, SQLite WAL+FTS5, checkpointed `JobQueue`, SSE `/events`) with modular pipeline packages (`media/`, `providers/`, `ingest/`, `framing/`, `captions/`, `render/`) and upgrade `apps/desktop` into a pure localhost React/Vite 3-pane NLE Studio UI (no Tauri/Rust required to launch). Background workers download captions or lightweight audio first, rank moments via chunked LLM prompts + loudness spikes, slice only winning 1080p segments via `yt-dlp`, auto-classify framing via CPU OpenCV face detection, burn `.ass` kinetic captions via FFmpeg `libass`, and auto-delete temporary full-stream audio.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLite (WAL + FTS5), `httpx`, `yt-dlp`, `faster-whisper` (INT8 CPU), `opencv-python-headless`, `ffmpeg`/`ffprobe` (`libass` + `libx264`), React 19, TypeScript 6, Vite 8, Zustand, pytest, Vitest, Ruff, Pyright, ESLint.

**Spec:** `docs/superpowers/specs/2026-12-04-localhost-shorts-clipper-design.md`

## Global Constraints

- Runs on Windows 10/11 (64-bit) strictly on `127.0.0.1` (`localhost`) with zero Rust/Tauri requirement to run.
- Must work cleanly on CPU-only machines (INT8 Whisper, CPU OpenCV face detection, FFmpeg `libx264 -preset veryfast` + `libass`).
- Aspect ratio for edited Shorts is strictly `9:16` (`1080x1920`); Raw cuts offer uncaptioned 9:16 + untouched 16:9 source slice.
- No API token cost estimator, USD budget cap, or spend tracker anywhere in UI or API.
- Preserve all existing Phase 1 foundation tests (`test_foundation.py`) passing alongside new tests.
- UI follows `impeccable` `Operate` mode + `craft-floor.md` (olive-obsidian `#10120f` / `#151813` + chartreuse `#cdfb69`, >=14px text, >=4.5:1 contrast, authored inline SVGs, zero nested cards, zero heading kickers/eyebrows, `tabular-nums`, 0 `impeccable detect` findings).

## Review Focus

- Live stream URLs pasted instead of completed VODs must fail fast with a clear user-facing error instead of hanging `yt-dlp`.
- Twitch DMCA-muted audio spans must be detected and excluded from candidate moment scoring so dead-air clips are never produced.
- 4–8 hour transcripts must be split into overlapping context windows so small-context local Ollama 3B models never truncate the end of a VOD.
- Captions burned into 1080x1920 output must keep all text inside TikTok/Shorts/Reels safe zones (`MarginL>=90`, `MarginR>=150`, `MarginV>=420` or seam band).
- HTTP media streaming (`GET /clips/{id}/file/{variant}`) must support `Range` requests (`206 Partial Content`) and prevent path traversal outside workspace.

---

### Task 1: Environment Setup, Toolchain Doctor, & SQLite Migration v2

**Files:**
- Modify: `backend/pyproject.toml`
- Create: `backend/clipfinder/media/__init__.py`
- Create: `backend/clipfinder/media/toolchain.py`
- Modify: `backend/clipfinder/db/migrations.py`
- Create: `backend/tests/test_toolchain_and_migrations.py`

**Interfaces:**
- Produces:
  - `ToolchainStatus(ffmpeg_path: str | None, ffprobe_path: str | None, yt_dlp_available: bool, libass_supported: bool, faster_whisper_available: bool, opencv_available: bool, gpu_detected: bool)`
  - `detect_toolchain() -> ToolchainStatus`
  - `resolve_ffmpeg() -> str` and `resolve_ffprobe() -> str`
  - SQLite migration v2 adding `campaigns` table (`id, url, source_platform, title, duration, prompt, provider, model_id, clip_duration_preset, default_layout, default_caption_style, estimated_bytes, status, created_at`), `clips` table (`id, campaign_id, job_id, title, start, end, hook_score, reason, transcript_text, word_timings_json, detected_layout, active_layout, crop_boxes_json, caption_style, caption_chunk_size, source_slice_path, raw_vertical_path, edited_vertical_path, status, created_at, updated_at`), and `provider_credentials` table (`provider PRIMARY KEY, api_key, base_url, updated_at`).

- [ ] **Step 1:** Update `backend/pyproject.toml` with runtime deps (`httpx`, `yt-dlp`, `opencv-python-headless`, `faster-whisper`) and bootstrap `backend/.venv`.
- [ ] **Step 2:** Write failing tests in `backend/tests/test_toolchain_and_migrations.py` verifying migration v2 tables and `detect_toolchain()` resolution order.
- [ ] **Step 3:** Implement `toolchain.py` and migration v2 in `migrations.py`.
- [ ] **Step 4:** Run pytest on foundation + new tests and verify PASS.

---

### Task 2: Unified AI Provider Layer (Ollama + Gemini + Claude + ChatGPT)

**Files:**
- Modify: `backend/clipfinder/providers/interfaces.py`
- Create: `backend/clipfinder/providers/registry.py`
- Create: `backend/clipfinder/providers/moment_ranker.py`
- Create: `backend/tests/test_providers_and_ranker.py`

**Interfaces:**
- Produces:
  - `ModelInfo(id: str, label: str, provider: str, cpu_friendly: bool = False)`
  - `ProviderRegistry(db, db_lock)` with `save_key(provider, api_key, base_url=None)`, `get_key(provider)`, `masked_status()`, `list_models(provider) -> list[ModelInfo]`, `generate_json(provider, model_id, system_prompt, user_prompt) -> str`
  - `chunk_transcript(segments, peak_times, muted_spans, window_seconds=600, overlap_seconds=60) -> list[TranscriptWindow]`
  - `rank_moments(provider_fn, prompt, windows, duration_preset, max_clips=8) -> list[MomentCandidate]`

- [ ] **Step 1:** Write failing tests for Ollama/Gemini/Claude/OpenAI model listing (via `httpx.MockTransport`), key masking, sliding-window chunking across a 4-hour transcript, and muted-span exclusion.
- [ ] **Step 2:** Run pytest to verify FAIL.
- [ ] **Step 3:** Implement `registry.py` and `moment_ranker.py`.
- [ ] **Step 4:** Run pytest to verify PASS.

---

### Task 3: Audio-First Ingestion, Loudness/Silence Analysis, & CPU Framing Detection

**Files:**
- Create: `backend/clipfinder/ingest/__init__.py`
- Create: `backend/clipfinder/ingest/media_ingest.py`
- Create: `backend/clipfinder/framing/__init__.py`
- Create: `backend/clipfinder/framing/detector.py`
- Create: `backend/tests/test_ingest_and_framing.py`

**Interfaces:**
- Produces:
  - `StreamMetadata(url, platform, title, duration, is_live, has_subtitles, estimated_temp_bytes, heatmap_peaks)`
  - `probe_url(url, cookies_browser=None) -> StreamMetadata` (raises `LiveStreamNotSupportedError` when `is_live=True`)
  - `fetch_captions_or_audio(url, work_dir, cookies_browser=None) -> IngestedAudioOrText`
  - `analyze_audio_dynamics(audio_path) -> AudioDynamics(loud_peaks: list[float], muted_spans: list[tuple[float, float]])`
  - `download_clip_slice(url, start, end, out_path, cookies_browser=None, buffer_seconds=2.0) -> Path`
  - `FramingPlan(layout: Literal["gaming_split_cam","podcast_dual_stack","cinema_blur","full_9_16"], cam_box: tuple[int,int,int,int] | None, primary_box: tuple[int,int,int,int] | None, secondary_box: tuple[int,int,int,int] | None, summary: str)`
  - `detect_framing(video_path: Path, sample_count: int = 10) -> FramingPlan`

- [ ] **Step 1:** Write failing tests for live-stream rejection, disk-budget estimation, loudness peak & muted-span parsing, and framing classification on synthetic frames (corner webcam -> `gaming_split_cam`, dual left/right faces -> `podcast_dual_stack`, single center face -> `full_9_16`, no faces -> `cinema_blur`).
- [ ] **Step 2:** Run pytest to verify FAIL.
- [ ] **Step 3:** Implement `media_ingest.py` and `detector.py` (with OpenCV YuNet + built-in Haar fallback for zero-network offline CPU detection).
- [ ] **Step 4:** Run pytest to verify PASS.

---

### Task 4: Viral `.ass` Caption Engine, FFmpeg 9:16 Renderer, & 4-Stage Background Queue

**Files:**
- Create: `backend/clipfinder/captions/__init__.py`
- Create: `backend/clipfinder/captions/ass_builder.py`
- Create: `backend/clipfinder/render/__init__.py`
- Create: `backend/clipfinder/render/ffmpeg_renderer.py`
- Modify: `backend/clipfinder/jobs/queue.py`
- Create: `backend/tests/test_captions_and_renderer.py`

**Interfaces:**
- Produces:
  - `WordTiming(word: str, start: float, end: float)`
  - `CaptionPreset = Literal["hormozi_pop", "submagic_neon", "clean_karaoke", "minimal_box", "off"]`
  - `build_ass_subtitles(words: list[WordTiming], preset: CaptionPreset, layout: str, chunk_size: int = 2) -> str`
  - `render_vertical_clip(source_path: Path, out_path: Path, framing: FramingPlan, ass_path: Path | None, trim_start: float = 0.0, trim_end: float | None = None, normalize_audio: bool = True) -> Path`
  - `JobQueue.create_campaign_job(...)` and `JobQueue.rerender_clip(...)` publishing live SSE `job.updated` and `clip.updated` events, auto-deleting temp stream audio after Stage 3.

- [ ] **Step 1:** Write failing tests verifying all 4 `.ass` caption presets + safe-zone margins (`MarginL>=90`, `MarginR>=150`, `MarginV>=420`), FFmpeg filtergraph construction for all 4 layouts, and real FFmpeg 1080x1920 render output when `ffmpeg` is available.
- [ ] **Step 2:** Run pytest to verify FAIL.
- [ ] **Step 3:** Implement `ass_builder.py`, `ffmpeg_renderer.py`, and extend `queue.py`.
- [ ] **Step 4:** Run pytest to verify PASS.

---

### Task 5: FastAPI Endpoints, Range Video Streaming, & Localhost Web Runner

**Files:**
- Modify: `backend/clipfinder/api/app.py`
- Create: `scripts/start-web.ps1`
- Create: `scripts/setup-ffmpeg.ps1`
- Modify: `package.json`
- Modify: `apps/desktop/vite.config.ts`
- Create: `backend/tests/test_studio_api.py`

**Interfaces:**
- Produces REST endpoints on `127.0.0.1`:
  - `GET /system/toolchain`, `POST /system/toolchain/install-ffmpeg`
  - `GET /providers`, `PUT /providers/{provider}`, `GET /providers/{provider}/models`
  - `POST /campaigns/probe`, `POST /campaigns`, `GET /campaigns`, `GET /campaigns/{id}`, `DELETE /campaigns/{id}`
  - `GET /clips/{clip_id}`, `PATCH /clips/{clip_id}` (trim, caption text edit, layout/caption style swap + CPU re-render), `GET /clips/{clip_id}/file/{variant}` (`edited` | `raw_9_16` | `raw_16_9` with HTTP `Range` support + safe path containment)
  - `GET /storage` (workspace used bytes, free bytes, total bytes, auto-clean setting)
  - Supports both Phase 1 Bearer token mode (`CLIPFINDER_SESSION_TOKEN` set) and localhost web mode (`CLIPFINDER_WEB_MODE=1`).

- [ ] **Step 1:** Write failing API tests in `backend/tests/test_studio_api.py` covering web mode, provider key save/mask, campaign creation, clip re-render, and HTTP `Range` (`206 Partial Content`) + path traversal rejection.
- [ ] **Step 2:** Run pytest to verify FAIL.
- [ ] **Step 3:** Implement endpoints in `app.py`, update `vite.config.ts` proxy/localhost settings, and add `scripts/start-web.ps1` + `scripts/setup-ffmpeg.ps1`.
- [ ] **Step 4:** Run full backend test suite + Ruff + Pyright.

---

### Task 6: Clipper Studio React UI (Approved Final Mockup) & Full Verification

**Files:**
- Modify: `apps/desktop/src/api.ts`
- Modify: `apps/desktop/src/store.ts`
- Create: `apps/desktop/src/components/Icons.tsx`
- Create: `apps/desktop/src/components/StudioView.tsx`
- Create: `apps/desktop/src/components/QueueView.tsx`
- Create: `apps/desktop/src/components/ModelsDiskView.tsx`
- Modify: `apps/desktop/src/App.tsx`
- Modify: `apps/desktop/src/styles.css`
- Modify: `apps/desktop/src/store.test.ts`

**Interfaces:**
- Matches approved `final-studio-mockup-v4.html`: 3-pane dark olive-obsidian + chartreuse NLE workbench, live `<video>` 9:16 monitor stage with interactive safe-zone overlay, Raw vs Edited switcher, 4 framing modes, 4 caption presets + inline text/trim editor, 4-stage Background Queue, Models & Disk (Ollama + Gemini/Claude/ChatGPT API keys, live model list, toolchain doctor, zero cost estimator).

- [ ] **Step 1:** Write failing Vitest tests for updated store & API web-mode client.
- [ ] **Step 2:** Implement `api.ts`, `store.ts`, `Icons.tsx`, `StudioView.tsx`, `QueueView.tsx`, `ModelsDiskView.tsx`, `App.tsx`, and `styles.css` strictly adhering to `craft-floor.md` (0 `impeccable detect` findings).
- [ ] **Step 3:** Run Vitest, ESLint, TypeScript `tsc -b`, Vite production build, pytest, Ruff, Pyright, and `impeccable detect` over all React/CSS files.
- [ ] **Step 4:** Start the real localhost app (`FastAPI` + `Vite`) and smoke-test live endpoints + UI rendering.
