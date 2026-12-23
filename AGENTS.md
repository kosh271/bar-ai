# BAR AI Studio — Agent Context

**BAR AI Studio** is a local web workshop, headless test/experiment harness, C++ DLL builder, and MCP server for creating, editing, installing, and benchmarking computer opponents (**BARbarIAn / CircuitAI** profiles and native DLLs) for **Beyond All Reason (BAR)**.

## Repository Map

- `app/` — Python 3.10+ backend (`python -m app` launches `studio_server.main`; `python -m app.legacy_gui` runs the retained Tkinter UI; `python -m app.studio_mcp --port <port>` runs the stdio MCP bridge).
- `web/studio/` — Vanilla HTML/CSS/JS frontend served statically by `app/studio_server.py`, plus dynamically generated `/session.js`.
- `tests/` — Python `unittest` suite (`test_*.py`), Node.js `node:test` unit suite (`studio_*.test.js`), and optional Playwright Chromium suite (`studio.browser.cjs`).
- `docs/` — User guides for BARbarIAn recipes, AngelScript capabilities/limits (`docs/circuitai-angelscript-limits.md`), MCP setup (`docs/mcp.md`), and profile strategy notes.
- `projects/` — *(gitignored)* User's editable BAR AI projects. Each project has its own Studio-managed local Git repo (`.git`), `project.json`, `profiles/<profile>/`, and optional `cpp/` and `runtime/`. **Do not modify or delete user projects unless explicitly asked.**
- `data/` — *(gitignored)* Local `settings.json`, `studio-preferences.json`, content/archive caches, match/experiment runs (`data/studio-matches/`), and native Docker build artifacts (`data/native-builds/`). **Do not modify or delete unless explicitly asked.**

## Stack & Dependency Constraints

- **Target OS:** Windows-first (PowerShell, Windows paths, BAR Recoil engine `.exe`/`.dll`, Windows job objects in `app/native_build.py`).
- **Python backend:** Standard library only for core functionality. Only two optional dependencies exist:
  - `requirements.txt`: `Pillow>=10.1` (optional; only for on-demand unit icons).
  - `requirements-mcp.txt`: `mcp>=1.28,<2` (optional; only for `app/studio_mcp.py`).
  - Do not add third-party web frameworks or heavy Python dependencies without explicit user approval.
- **Frontend:** Zero npm runtime dependencies and no build/bundler step. `web/studio/index.html` loads classic `<script defer>` files in strict dependency order, exposing `window.Studio*` namespaces tested directly in Node.js via `global.window = {}; require(...)`.
- **Native AI DLL builds:** Optional Docker Desktop (Linux containers) compiling pinned BARbarIAn sources against pinned Recoil (`recoil_2026.09.03` in `app/native_build.py`) using a digest-pinned compiler image.

## Architecture At a Glance

| Area | Primary Modules |
| --- | --- |
| HTTP server, auth, lifecycle | `app/studio_server.py`, `app/settings.py`, `app/studio_storage.py` |
| Projects, profiles, history, ZIPs | `app/projects.py`, `app/profile_text.py`, `app/profile_exchange.py`, `app/project_archive.py`, `app/project_history.py` |
| BAR discovery, game sources, icons, units | `app/discovery.py`, `app/game_sources.py`, `app/content_scan.py`, `app/unit_catalog.py`, `app/unit_icons.py` |
| Safe AI install / remove into BAR engine | `app/installation.py` |
| Headless matches, series, tournaments, sweeps | `app/headless.py`, `app/studio_matches.py`, `app/studio_experiments.py`, `app/studio_sweeps.py`, `app/system_capacity.py`, `app/headless.cfg`, `app/match_stats.lua` |
| Played-game replay inspection | `app/studio_replays.py` |
| Editable AI C++ & Docker DLL build | `app/cpp_workspace.py`, `app/native_runtime.py`, `app/native_build.py`, `app/studio_runtime.py`, `app/templates/barbarian-cpp.zip` |
| MCP stdio bridge | `app/studio_mcp.py` |
| Web Studio UI | `web/studio/index.html`, `config.js`, `scripts.js`, `editors.js`, `openings.js`, `grids.js`, `experiments.js`, `guides.js`, `logs.js`, `defense-templates.js`, `replays.js`, `telemetry.js`, `match-history.js`, `tooltips.js`, `studio.js`, `style.css` |
| Legacy desktop GUI | `app/legacy_gui.py`, `app/project_editor.py`, `app/match_editor.py`, `app/control_help.py` |

## Critical Invariants & Safety Rules

1. **Loopback & token security:** `StudioServer` must bind strictly to `127.0.0.1`. All `/api/*` routes require exact `Host` / same-origin `Origin` validation and `X-Workshop-Token` (matching the per-process `session_token` injected via `/session.js` as `window.WORKSHOP_TOKEN`). Never weaken origin, host, `Sec-Fetch-Site`, or token checks.
2. **Safe filesystem boundaries:** `projects.py`, `installation.py`, `cpp_workspace.py`, and archive modules reject symlinks/junctions, path traversal, private/staging names (`.git`, `.staging-*`, `*.tmp`), reserved Windows device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9`), and oversized payloads. Preserve these checks on every new file path or archive endpoint.
3. **Optimistic concurrency & locking:** Server-side project/profile writes acquire `StudioServer.write_lock`. Profile and C++ file saves verify the client's last-read SHA-256 revision (`app/profile_text.py`, `app/cpp_workspace.py`) to prevent clobbering concurrent edits.
4. **Source-preserving edits:** BARbarIAn configs use JSONC (comments + trailing commas) and AngelScript (`.as`). `web/studio/config.js`, `scripts.js`, and `openings.js` edit targeted spans in the original text so comments, formatting, and unrecognized constructs are never silently discarded.
5. **Single engine operation slot:** `MatchService` coordinates scans, test-match queues, tournaments, and parameter sweeps through a shared operation lock and resource-capped parallelism (`app/system_capacity.py`). Respect cooperative cancellation and artifact cleanup leases (`app/studio_storage.py`).
6. **MCP & HTTP parity:** `app/studio_mcp.py` is a thin client over a running Studio server's HTTP API (fetching `WORKSHOP_TOKEN` from `/session.js` and maintaining a heartbeat). When changing HTTP endpoints or payloads used by MCP, keep `app/studio_mcp.py`, `docs/mcp.md`, and `tests/test_studio_mcp*.py` in sync.
7. **Build retention:** Keep at most five completed, reusable native builds per AI across all local experiment build directories. Count explicitly requested checkpoints toward the five and retire the oldest unpinned outputs after each build. Remove disposable staging files after successful, failed, and cancelled builds. Protect active jobs, the current project runtime, and installed DLLs during cleanup. Retain source ZIPs, build logs and receipts needed for provenance. Match evidence and replay packages have their own lifecycle.
8. **Startboxes required for test matches:** Always ensure explicit startboxes (`StartPosType=2` with `StartRect*` boxes) are present for every headless/automated BAR test match unless the user explicitly asks to test without startboxes. Note that `start_box="default"` in `app/headless.py` emits `StartPosType=0` (fixed map positions, no startboxes), so pass an explicit `--start-box <mode>` matching the map's default startboxes (e.g., `--start-box east_west` for `Special Creek 1.0`); if a map has no default startboxes, ask the user before running the match.

## Running Tests

CI runs on `windows-latest` with Python 3.10 and Node.js 22 (`.github/workflows/windows-tests.yml`):

```powershell
# Python unit & integration tests
python -m unittest discover -s tests

# Studio JavaScript unit tests (Node.js 22+ supports globs directly; on PowerShell with Node 20, expand paths)
node --test 'tests/*.test.js'
node --test (Get-ChildItem tests\*.test.js)

# Optional Playwright Chromium UI suite
node --test tests/studio.browser.cjs
```

## Workspace Skills

Additional on-demand reference skills live under `.agents/skills/`:
- `bar-ai-studio-architecture` — Deep module map, HTTP API & MCP tool surface, frontend script load order, and JSONC/AngelScript editor conventions.
- `bar-ai-testing-and-profiles` — Test execution, fixture-based testing patterns, BARbarIAn config/AngelScript/C++ layering, and native DLL build notes.
