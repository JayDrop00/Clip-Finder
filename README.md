# ClipFinder Studio

ClipFinder Studio is a personal, single-user web app running on `localhost` (`127.0.0.1`) that turns YouTube and Twitch gaming VODs and podcasts into ready-to-post **9:16 vertical Shorts** for Content Rewards campaigns.

## Key Capabilities

- **Audio-First Background Pipeline (~200–400 MB / stream instead of 8–15 GB):** Fetches existing YouTube captions or lightweight compressed audio first (~45 MB/hr), detects loudness peaks + Twitch DMCA-muted spans, ranks moments with your chosen AI provider, slices *only* the winning 30–90s 1080p clips via `yt-dlp`, and auto-deletes temp stream audio.
- **CPU-Only Ready (No GPU Required):** Runs smoothly on Windows laptops without a discrete GPU using `faster-whisper` (INT8 CPU), `OpenCV` sample-frame face clustering, and `FFmpeg` (`libx264 -preset veryfast` + `libass` subtitle burning).
- **Auto-Detected 9:16 Viral Formats:** Automatically classifies and frames **Gaming Split-Cam** (top 36% facecam + bottom 64% gameplay), **Podcast Dual-Stack**, **Cinema Blur (No Cam)**, and **Full 9:16 Speaker Focus**, with instant per-clip override.
- **Hybrid Output (Edited + Raw):** Pre-renders your Campaign Default **Edited 9:16 Short** (with `-14 LUFS` audio leveling and safe-zone kinetic `.ass` captions: *Hormozi Pop*, *Submagic Neon*, *Clean Karaoke Fill*, *Minimal Punch Box*, or *Off*) alongside the **Raw Cut** (uncaptioned 9:16 + untouched 16:9 slice).
- **Local & Cloud AI Providers:** Auto-discovers installed **Ollama** models on `127.0.0.1:11434` (highlighting CPU-friendly 3B models) and supports your own **Google Gemini**, **Anthropic Claude**, and **OpenAI ChatGPT** API keys with live model listing.

## Quick Start (Windows)

Requirements:
- Windows 10 or 11 (64-bit)
- Node.js 22+ and Python 3.11+ (no Rust/Tauri required for localhost web mode)
- Portable FFmpeg with `libass` (install automatically via `npm.cmd run setup:ffmpeg` or from **Models & Disk** inside the app)

Launch ClipFinder Studio on `localhost`:

```powershell
npm.cmd run setup:ffmpeg   # One-time portable FFmpeg + FFprobe install to %LOCALAPPDATA%\ClipFinder\bin
npm.cmd run dev            # Starts FastAPI (127.0.0.1:8765) + Studio Web UI (127.0.0.1:5173)
```

## Development & Verification Commands

```powershell
npm.cmd test               # pytest (backend) + Vitest (frontend)
npm.cmd run lint           # Ruff + ESLint
npm.cmd run typecheck      # Pyright (strict) + TypeScript (tsc -b)
```
