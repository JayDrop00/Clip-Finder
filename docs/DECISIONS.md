# Decisions and implementation plan

## Phase 1 plan

1. Scaffold `apps/desktop`, `backend`, `scripts`, `docs`, and `fixtures`; use npm scripts and a pinned Python requirements set.
2. Implement the loopback FastAPI sidecar, random session token authentication, settings/storage utilities, and numbered SQLite migrations with WAL and FTS5.
3. Implement the persisted single-worker queue, full job states, demo checkpoints, interruption recovery, and SSE events; cover checkpoint recovery and API behavior with pytest.
4. Add the minimal Tauri 2 shell that owns/restarts the sidecar and hands its URL/token to React; add navigation, placeholder screens, and a live Queue panel.
5. Document Windows prerequisites, commands, limitations, and the Phase 1 boundary in README.

## Decisions

- Repository was empty except for `sample.txt`; no architecture document was present. This plan follows the supplied Phase 1 specification.
- The workspace has no `.git` directory, so there is no repository history in which to create the requested small commits.
- Use npm, Vite 8, React 19.3, TypeScript 6.0, and ESLint 10. Current Tauri documentation recommends Vite for React single-page apps; Tauri 2 templates include React. `typescript-eslint` 8.73 currently declares TypeScript `<6.1`, so TypeScript 6.0 is pinned despite TypeScript 7 being available.
- Use Python 3.11+, FastAPI 0.165, Pydantic 2.14, SQLite stdlib, pytest 9.2, and Ruff 0.17. Pin runtime/development dependencies in `backend/pyproject.toml`.
- Tauri owns the Python child process. A dedicated Rust supervisor chooses an ephemeral loopback port and per-launch token, restarts the sidecar after exit, and exposes the active connection details through a Tauri command.
- The worker stores checkpoints before moving to the next demo stage. Startup converts running jobs to `interrupted`; the demo resumes from the next incomplete stage.
- The current machine has Node 24 but no discoverable Rust toolchain or working Python launcher. Native Tauri launch and Python execution may therefore be unavailable here; README will state the prerequisites and validation will be run where the available toolchain allows.
- Phase 2 pipeline and all model/video inference remain out of scope. The Phase 1 demo job is an explicit sleep/checkpoint simulation.

## Source checks

- Tauri project creation and frontend docs: https://v2.tauri.app/start/create-project/ and https://v2.tauri.app/start/frontend/
- Tauri Windows prerequisites: https://v2.tauri.app/start/prerequisites/
- React version docs: https://react.dev/versions
- FastAPI release notes: https://fastapi.tiangolo.com/release-notes/
- Current npm package releases: https://www.npmjs.com/package/react, https://www.npmjs.com/package/vite, https://www.npmjs.com/package/%40tauri-apps/cli, https://www.npmjs.com/package/typescript-eslint
- Current Python package releases: https://pypi.org/project/fastapi/, https://pypi.org/project/pydantic/, https://pypi.org/project/uvicorn/, https://pypi.org/project/pytest/, https://pypi.org/project/ruff/
- Current Tauri and UUID Rust APIs: https://tauri.app/release/tauri-build/, https://docs.rs/uuid/latest/uuid/
