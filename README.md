# ClipFinder Offline

ClipFinder Offline is a Windows desktop foundation for searching long videos locally. Phase 1 includes the Tauri/React shell, authenticated Python sidecar, SQLite foundation, resumable single-worker demo queue, SSE progress, and workspace settings. It does not yet index or search video: those are later phases.

## Windows setup

Requirements:

- Windows 10 or 11, 64-bit
- Node.js 22.13+ or 24+, npm, Python 3.11+, and Rust stable
- Microsoft C++ Build Tools and the WebView2 runtime (Tauri prerequisites)

Install the prerequisites using the current [Tauri Windows guide](https://v2.tauri.app/start/prerequisites/). From a PowerShell prompt in the repository, run:

```powershell
npm.cmd run dev
```

The first run creates `backend/.venv`, installs the pinned Python and frontend dependencies, then starts the Tauri app. Later runs reuse those environments. The app opens a random loopback port and gives a per-session bearer token to the sidecar and UI. The Python process binds only to `127.0.0.1`; Tauri supervises and restarts it if it exits.

If Python is not available as `python`, install Python 3.11+ and make it available on PATH, or set `CLIPFINDER_PYTHON` to its executable before starting. Rust and the Windows native dependencies must be installed separately before the Tauri window can launch.

## Development commands

```powershell
npm.cmd run dev        # Tauri + Vite + local Python sidecar
npm.cmd test           # pytest and Vitest
npm.cmd run lint       # Ruff and ESLint
npm.cmd run typecheck  # Pyright and TypeScript strict type checks
```

Equivalent backend commands use the environment at `backend/.venv`:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend\tests
backend\.venv\Scripts\python.exe -m ruff check backend\clipfinder backend\tests
backend\.venv\Scripts\python.exe -m pyright backend\clipfinder
```

## Foundation behavior

- Click **Run demo job** on Library or **Start demo job** in Queue. Four sleep-based stages publish progress through `/events` and save completed stages in SQLite.
- Pause, resume, and cancel controls operate at stage checkpoints. On sidecar startup, any persisted active state is marked `interrupted` and queued from its last checkpoint.
- SQLite lives under `%LOCALAPPDATA%\ClipFinder\database`; default workspace folders are under `%LOCALAPPDATA%\ClipFinder\workspace`. `CLIPFINDER_DB` and `CLIPFINDER_WORKSPACE` can override these locations for development.
- A 512 MiB free-space preflight moves a job to `waiting_for_disk`; resume retries the check. Set `CLIPFINDER_MIN_FREE_BYTES` to adjust the threshold.
- Database schema is installed through numbered migrations with WAL, foreign keys, and empty transcript and visual FTS5 indexes. Settings, free-space reporting, and a demo queue are wired to the UI.

## Phase boundary and known limits

This is Phase 1 only. Import, FFmpeg probing, transcription, models, prompt search, candidate review, and export are not implemented. The “Network access OFF” settings display represents the local-only design target; no outbound app service is implemented, though setup installs dependencies from package registries. The current supervisor is a development sidecar launcher; an installer-bundled Python sidecar and production packaging are later hardening work. The backend crash test abruptly terminates a separate worker process and resumes its persisted job; native Windows app lifecycle testing and launching this app require the Windows Rust/Python toolchains.

## Repository layout

- `apps/desktop`: React + TypeScript UI and minimal Tauri 2 Rust shell
- `backend/clipfinder`: FastAPI sidecar, SQLite migration runner, queue, and disk utility
- `backend/tests`: foundation tests
- `docs/DECISIONS.md`: Phase 1 plan, assumptions, and dependency source checks
