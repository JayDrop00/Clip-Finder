# ClipFinder Studio — Localhost Viral Shorts Clipper Design

## 1. Intent and Why

ClipFinder Studio is a personal, single-user web application running on `localhost` for turning long YouTube and Twitch gaming streams and podcasts into ready-to-post 9:16 vertical clips for **Content Rewards campaigns** (Whop / TikTok / YouTube Shorts / Instagram Reels).

Content Rewards rewards speed, volume, strong 0.5–1.5 second hooks, and native vertical formatting. Downloading full multi-hour 1080p60 VODs (8–15 GB per stream), manually scrubbing for highlights, and hand-framing facecams in an editor is too slow and eats SSD space—especially on Windows laptops without a discrete GPU. ClipFinder Studio automates ingestion, moment discovery, 9:16 framing, and viral caption rendering in the background while keeping both **Edited 9:16 Shorts** and **Raw Cuts** one click away.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Paste a YouTube or Twitch VOD URL, describe desired moments (e.g., `"funny moments"`, `"unbelievable clutches"`, `"hot takes"`), choose an AI model, and let the app run end-to-end in the background.
- Keep temporary per-stream disk usage around **~150–400 MB** instead of 8–15 GB by fetching captions/compressed audio first, slicing only the winning 30–90s 1080p segments, and auto-deleting temporary stream audio.
- Run smoothly on **CPU-only Windows 10/11 machines** (no discrete GPU required) as well as GPU machines.
- Automatically detect streamer facecams and podcast speakers on CPU and pre-render the user's Campaign Default 9:16 Short (**Option C — Hybrid Studio**), while keeping the Raw cut alongside it and allowing fast per-clip style/layout swaps.
- Support both **local Ollama models** and **paid API keys** from **Google Gemini**, **Anthropic Claude**, and **OpenAI ChatGPT**, dynamically listing models available to each saved key.

### Non-Goals (v1)
- Multi-user cloud hosting, authentication, billing, or team collaboration (this runs strictly on `127.0.0.1` for personal use).
- Aspect ratios other than **9:16 (1080×1920)** for edited Shorts (1:1 and 16:9 styled exports are out of scope for v1, aside from downloading the untouched source slice as a Raw option).
- Clipping active, still-running live streams in real time (v1 targets completed VODs and uploaded videos).
- Direct social media auto-publishing APIs (user downloads MP4s to post to Content Rewards / TikTok / Shorts).

### Anti-Goals (Failure Conditions Even If Technically Working)
- **Silent disk bloat:** Leaving multi-gigabyte VODs or orphaned temp audio behind in `%LOCALAPPDATA%`.
- **Unusable CPU-only waits:** Requiring frame-by-frame browser video rendering or unquantized 8B+ local models that stall a no-GPU laptop for hours.
- **Misframed game characters:** Locking the "facecam" crop onto an in-game character's face instead of the streamer's static webcam overlay.
- **Clipped UI safe zones:** Placing captions low or far-right where TikTok, Reels, or Shorts overlay descriptions and action buttons cover them.
- **Dead/muted Twitch clips:** Exporting segments where Twitch muted VOD audio due to DMCA.
- **Billing/cost-estimator clutter:** Adding token-price calculators, monthly USD caps, or spend trackers to the UI.

---

## 3. Constraints

- **Platform & Runtime:** Windows 10/11 (64-bit), Node.js 22/24+, Python 3.11+ (Python 3.12 present), bound exclusively to `127.0.0.1` and opened in standard desktop browsers—no Rust/Tauri toolchain required to run.
- **Hardware Floor:** Must work on CPU-only machines with 8–16 GB RAM (`faster-whisper` INT8, `OpenCV YuNet` ONNX face detection, FFmpeg `libx264 -preset veryfast` + `libass` subtitle burn-in).
- **Disk Transparency:** Live workspace usage, free disk space, and pre-job estimated temporary space must be visible in the UI; existing 512 MiB minimum free-space guard (`waiting_for_disk`) remains enforced.
- **UI Craft Floor (`impeccable` Operate mode + `ui-ux-pro-max`):** Dark olive-obsidian + chartreuse broadcast workbench (`#10120f` / `#151813` / `#cdfb69`), ≥14px typography floor with ≥1.25× heading hierarchy, WCAG AA contrast (≥4.5:1), `tabular-nums` for timecodes/disk stats, authored inline SVG icons (zero emoji/Unicode icons), structural hairline panes (zero nested cards, zero heading kickers/eyebrows).

---

## 4. Approaches Considered

### Approach 1: Evolve Existing FastAPI + React/Vite Repo + FFmpeg `libass` CPU Pipeline *(Selected)*
Reuse the existing `backend/clipfinder` (FastAPI, SQLite WAL + FTS5, persisted checkpointed `JobQueue`, SSE `/events`) and `apps/desktop` React/Vite frontend as a pure `localhost` web app, adding `yt-dlp` audio/section ingestion, unified LLM providers, `OpenCV YuNet` CPU framing detection, and FFmpeg `libass` `.ass` caption rendering.
- **Why chosen:** Preserves tested queue/database/SSE plumbing, keeps everything backgrounded independent of browser tab state, minimizes disk usage, and renders 9:16 captioned video 5–10× faster than realtime on pure CPU.

### Approach 2: Clean-Slate Next.js Full-Stack Monolith *(Rejected)*
Rebuild from scratch in Next.js with Node API routes and CLI subprocesses.
- **Why rejected:** Discards existing tested Python queue/SQLite recovery code and makes Python-native `faster-whisper` INT8 + `OpenCV` framing detection awkward to package on Windows.

### Approach 3: FastAPI Backend + Browser `WebCodecs` / `ffmpeg.wasm` Rendering *(Rejected)*
Render 9:16 layouts and CSS captions client-side in the browser tab.
- **Why rejected:** Requires keeping the browser tab open and active, runs slowly with high RAM pressure on CPU-only laptops, and breaks hands-off background pre-rendering.

---

## 5. Architecture & Confirmed Product Design

### 5.1 Localhost Web Shell & API
- A single `npm run dev` (or `scripts/start-web.ps1`) starts FastAPI on `127.0.0.1:8765` and Vite on `127.0.0.1:5173` (or serves the built static SPA directly from FastAPI in production mode on a single `localhost` port) and opens the browser.
- Since Tauri is bypassed in web mode, FastAPI disables the Tauri-only bearer-token requirement when started in local web mode while keeping strict `127.0.0.1` socket binding and `localhost`-only CORS origins so external websites cannot call local endpoints.
- FastAPI serves media slices and exported MP4s with **HTTP `Range` byte-serving** so `<video>` playback and timeline scrubbing work smoothly in Chrome/Edge/Firefox.

### 5.2 Four-Stage Background Pipeline (`Option C — Hybrid Studio`)
Each campaign run executes asynchronously in the persisted SQLite `JobQueue` with SSE stage updates and crash-checkpoint recovery:

1. **Stage 1 — Probe, Caption/Audio Fetch, & Loudness Map (`preparing` → `transcribing`)**
   - `yt-dlp --dump-single-json` validates the URL (rejecting active live streams with a clear message), extracts title, duration, chapters, and YouTube heatmap ("Most Replayed") if present, and computes the estimated disk budget.
   - If clean YouTube subtitles exist, download them immediately; otherwise download compressed mono audio (`opus`/`m4a`, ~16 kHz / ~45 MB per hour) to a job temp directory.
   - Run FFmpeg `astats` / `ebur128` over the audio stream to record per-second loudness peaks (catching laughter/screams) AND muted-audio spans (flagging Twitch DMCA-muted segments so they are excluded from candidates).
   - When transcripts weren't available from captions, transcribe audio using `faster-whisper` (`base` INT8 on CPU by default; `tiny` INT8 in fast CPU profile) or OpenAI Whisper API if explicitly enabled.

2. **Stage 2 — AI Moment Discovery (`searching` → `evaluating`)**
   - Combines transcript segments, loudness-spike markers, and optional YouTube replay-heatmap peaks into overlapping **10-minute context chunks** (so 3B local Ollama models with 4k–8k context windows handle 4–8 hour VODs reliably without truncation, while Gemini/Claude/OpenAI process larger windows).
   - Prompts the selected AI provider with the user's query (e.g., `"funny moments"`, `"unbelievable moments"`) and target clip duration (`15–35s`, `30–60s` default, or `60–90s`), scoring each candidate (`0–100 Hook Score`), selecting a punchy 0.5–1.5s opening hook timestamp, and returning a short explanation.
   - Deduplicates overlapping windows and keeps the top `N` moments (default 8, configurable 3–15).

3. **Stage 3 — Targeted 1080p Slicing, Precision Word Timings, & Auto-Framing (`inspecting_visuals`)**
   - Uses `yt-dlp --download-sections "*start-end"` (with a ±2s keyframe buffer trimmed cleanly via FFmpeg) to download **only** the 1080p H.264/AAC slices for the top candidates (~20–50 MB each).
   - **Temp Cleanup:** Immediately deletes the temporary full-stream audio file once candidate slices are saved.
   - **Precision Word Timings:** Runs `faster-whisper` word-timestamp alignment on each short 30–90s slice (~2–5s per clip on CPU) whenever source captions lacked exact word-level timings, guaranteeing frame-accurate kinetic captions.
   - **CPU Auto-Framing (`OpenCV YuNet`):** Samples 10 evenly spaced frames across each clip slice at 640×360:
     - *Gaming Split-Cam:* Detects a small face bounding box persisting in ≥60% of sampled frames inside a corner/edge region (<28% frame width) while the rest of the frame has high motion/detail → crops webcam box into top 36% (`1080×692`) and center gameplay into bottom 64% (`1080×1228`).
     - *Podcast Dual-Stack:* Detects two persistent face clusters in left and right halves → stacks Speaker 1 (`1080×960` top) and Speaker 2 (`1080×960` bottom).
     - *Full 9:16 Speaker Focus:* Detects one dominant mid/large face (>25% frame height, e.g., solo podcast or "Just Chatting" full-cam) → centers a full `1080×1920` crop on the speaker.
     - *Cinema Blur (No Cam):* Detects zero persistent faces → scales full 16:9 gameplay/video width to `1080px` centered over a darkened Gaussian-blurred 9:16 background so game HUDs stay completely visible.

4. **Stage 4 — Campaign Default Pre-Render (`finalizing` → `completed`)**
   - Generates both:
     1. **Raw Cut:** Uncaptioned 9:16 auto-framed MP4 (plus preserves the clean 16:9 source slice for optional raw download).
     2. **Edited 9:16 Short:** 1080×1920 H.264/AAC MP4 with `-14 LUFS` loudness normalization (`loudnorm`) and burned-in `.ass` kinetic captions using the active Campaign Default preset (`libx264 -preset veryfast -crf 21`, `libass`).
   - Publishes each finished candidate over SSE as soon as it finishes so the user can download early winners while lower-ranked clips finish rendering.

### 5.3 Viral Caption Formats & Safe Zones
All caption presets are generated as `.ass` (Advanced SubStation Alpha) scripts burned via FFmpeg `subtitles`/`ass` filter, kept strictly inside the **9:16 Safe Zone** (horizontally padded 90px left / 150px right to clear right-rail buttons; vertically placed on the split seam `Y=690–1150` or above bottom `420px` to clear creator handle and caption overlays):
1. **Hormozi Pop:** 1–3 words per chunk, heavy uppercase sans, thick dark stroke, active word pops scale (`\t` 100%→112%) and switches between white, signal yellow (`#FDE047`), and chartreuse (`#CDFB69`).
2. **Submagic Neon:** 2–4 words per chunk, high-contrast dark pill/outline with cyan (`#7DD3FC`) or emerald emphasis on power words.
3. **Clean Karaoke Fill:** Single short line (4–6 words) with smooth `\kf` word-by-word highlight fill.
4. **Minimal Punch Box:** High-contrast solid amber/lime pill background with dark bold ink, 1–3 words at a time.
5. **Captions Off:** Framing + audio normalization only.

### 5.4 Per-Clip Inspector & Quick Re-Render
In the 3-pane **Clipper Studio** UI:
- Selecting any candidate loads its live video preview into the center 9:16 monitor stage.
- Right-hand **Output & Style** inspector lets the user:
  - Toggle **Edited 9:16 Short** vs. **Raw Cut** (9:16 uncaptioned or 16:9 untouched slice).
  - Override the auto-detected framing (`Gaming Split-Cam`, `Podcast Dual-Stack`, `Cinema Blur`, `Full 9:16 Speaker`).
  - Switch caption preset, words-per-chunk (`1–2`, `3–4`, `Line`), or edit a misheard word in the clip's caption transcript, plus nudge clip start/end by `±1s` within the buffered slice.
  - Click **Re-render Clip** to re-run just Stage 4 on that single 45s slice (~3–6 seconds on CPU).

### 5.5 AI Provider Layer (`Ollama` + `Gemini`, `Claude`, `ChatGPT`)
- Extends `backend/clipfinder/providers/interfaces.py` into a unified `ModelProvider` registry:
  - **Ollama (Local):** Connects to `http://127.0.0.1:11434`, calls `GET /api/tags` to list installed local models automatically, and highlights CPU-friendly 3B models (`qwen2.5:3b`, `llama3.2:3b`) when no GPU is detected.
  - **Google Gemini API:** Uses saved API key, lists accessible `generateContent` models via `GET /v1beta/models`, supports Flash and Pro families.
  - **Anthropic Claude API:** Uses saved API key, lists accessible models via `GET /v1/models`, supports Haiku, Sonnet, and Opus families.
  - **OpenAI ChatGPT API:** Uses saved API key, lists accessible chat models via `GET /v1/models`, supports mini and flagship GPT families.
  - **Custom Model ID:** Allows typing any explicit model string supported by the selected provider key.
- API keys are stored locally in `%LOCALAPPDATA%\ClipFinder` (never in repository files, masked in API responses to the UI), with no token-billing or spending-cap clutter.

### 5.6 Disk Management, Cookie Access, & Toolchain Doctor (Builder Safeguards)
- **Toolchain Doctor:** On startup and in **Models & Disk**, checks for `yt-dlp` and `ffmpeg`/`ffprobe` (verifying `libass` filter availability) and provides a one-click/scripted local binary bootstrap into `%LOCALAPPDATA%\ClipFinder\bin` if `ffmpeg` is missing from Windows `PATH`.
- **Optional Browser Cookies for VODs:** Setting in **Models & Disk** to optionally pass `--cookies-from-browser` (`edge`, `chrome`, `firefox`, or `none`) to `yt-dlp` when YouTube bot gates or Twitch subscriber/mature VODs require the user's logged-in browser session.
- **Workspace Cleanup:** Displays live workspace disk size + free drive space in the left rail, auto-removes temporary stream audio after Stage 3, and provides a "Delete Campaign Clips" action per completed stream run.

---

## 6. What Is Left to the Builder

- Exact SQLite migration v2 table/column layout extending `migrations.py` (for campaign URLs, detected crop boxes, per-clip raw/edited file paths, and masked provider credentials).
- Internal Python module organization under `backend/clipfinder/{ingest,framing,captions,providers,render}` and React component split under `apps/desktop/src/`.
- Exact FFmpeg filtergraph strings, `.ass` font metrics (using standard Windows `Segoe UI` / `Arial Black` / bundled open-license bold sans), and `YuNet` ONNX model caching under `%LOCALAPPDATA%\ClipFinder\models`.
- Test fixtures (synthetic short gameplay-with-corner-facecam MP4 + dual-speaker MP4 generated in pytest via FFmpeg/OpenCV) to verify end-to-end slicing, framing classification, `.ass` burning, and SSE updates offline in automated tests.
