# Modules, HTTP Endpoints, and MCP Tools

## Backend Modules (`app/`)

- **Entry & HTTP:**
  - `app/__main__.py` — Launches `studio_server.main()` (`python -m app`).
  - `app/studio_server.py` — `StudioServer` (loopback `ThreadingHTTPServer`), `StudioRequestHandler`, auth/origin checks, client heartbeat auto-shutdown, static file serving, and all `/api/*` routes.
  - `app/settings.py` — Persists `data/settings.json`, `data/studio-preferences.json`, legacy editor/match state, content cache, and validates start options (`starting_metal`, `starting_energy`, `starter_base`, `build_turret`).
  - `app/studio_storage.py` — Artifact disk usage reporting, run pinning, operation/mutation leases, and explicit cleanup of unprotected runs.
- **Projects, Profiles & History:**
  - `app/projects.py` — Project/profile directory structure, key validation, unsafe path/symlink/device-name rejection, size/entry limits (`64 MiB` total, `8 MiB`/file, `5000` entries).
  - `app/profile_text.py` — SHA-256 digest & newline-preserving revision-checked file read/replace.
  - `app/profile_exchange.py` — Profile ZIP import/export and two-profile merge with preview & stale-preview detection.
  - `app/project_archive.py` — Self-contained project ZIP import/export (includes profiles, C++ sources, and active runtime DLL).
  - `app/project_history.py` — Local project-scoped Git checkpoint creation, status summary, diffs, and clean-tree restores.
- **BAR Discovery, Content & Installation:**
  - `app/discovery.py` — Read-only discovery of BAR install root (`%LOCALAPPDATA%\Programs\Beyond-All-Reason` default) and installed Recoil engines.
  - `app/game_sources.py` — Read-only listing of installed `.sdp`/`.sdz`/`BAR.sdd` game sources and stock BARbarIAn profile extraction.
  - `app/content_scan.py` — Isolated subprocess querying installed games, maps (with dimensions), and AIs via `unitsync`.
  - `app/unit_catalog.py` — Isolated `unitsync` scan reading unit defs and factory build options from an installed game package.
  - `app/unit_icons.py` — On-demand Pillow conversion of unit icons from `data/games/BAR.sdd/unitpics`.
  - `app/installation.py` — Safe install/update/remove of project AIs into a selected BAR engine without mutating stock BARbarIAn; manages `.bar-ai-editor.json` manifests and `LuaMenu/configs/gameConfig/byar/aiSimpleName.lua` entries with explicit confirmation prompts when unmanaged files exist.
- **Headless Matches, Experiments & Replays:**
  - `app/headless.py` — Prepares isolated write dirs, generates `script.txt`, runs smoke tests & headless engine matches, parses autohost events, filters known benign engine diagnostics, collects match telemetry (`app/match_stats.lua`), and uses `app/headless.cfg`.
  - `app/studio_matches.py` — `MatchService`: async queue for single matches, multi-game series, scans, round-robin tournaments, and parameter sweeps; manages parallel workers, live progress, cancellation, log paging, and persistent `history.json`.
  - `app/studio_experiments.py` — Schedules mirrored pairs, faction pairings (up to 12,000 games), win-rate resolution budgets, standings, matchup matrices, provenance, and telemetry summaries.
  - `app/studio_sweeps.py` — Previews and patches numeric literals by line/column with SHA-256 guards, materializes isolated sweep variants, and promotes qualifying winners (`>= 2` clean mirrored pairs, `> 50%` paired score).
  - `app/system_capacity.py` — Computes default parallel games from host RAM (6 GB/game) and CPU (5%/game) targeting 75% utilization.
  - `app/studio_replays.py` — Parses local BAR demo replays (`.sdfz`) for setup, team stats, and full time-series data.
  - `app/replay_analysis.py` — Unified stdlib replay & match analysis engine and CLI (`list`, `timeline`, `summarize`, `compare`, `search-logs`) across `.sdfz` demos and Studio runs.
- **Native C++ & DLL Builds:**
  - `app/cpp_workspace.py` — Manages AI project-level editable `cpp/` trees copied from `app/templates/barbarian-cpp.zip` or `app/templates/scratch-cpp/`.
  - `app/native_runtime.py` — Validates PE/Windows x64 DLLs and manages project-wide `runtime/` attachments.
  - `app/native_build.py` — Docker Linux-container recipe compiling `BARb` against digest-pinned `recoil-build-amd64-windows` and pinned Recoil `recoil_2026.09.03` sources, with Windows Job Object cleanup.
  - `app/studio_runtime.py` — Coordinates background native DLL build jobs, logs, cancellation, and status reporting.
- **MCP & Legacy UI:**
  - `app/studio_mcp.py` — Stdio MCP server wrapping a running Studio HTTP instance.
  - `app/replay_mcp.py` — Standalone offline read-only MCP server for replay and match analysis.
  - `app/legacy_gui.py`, `app/project_editor.py`, `app/match_editor.py`, `app/control_help.py` — Retained Tkinter desktop editor.

## HTTP API Surface (`app/studio_server.py`)

- **Workspace & Settings:** `/api/state`, `/api/settings`, `/api/inspect`, `/api/preferences`, `/api/client/heartbeat`, `/api/sources`
- **Projects & Profiles:** `/api/projects`, `/api/create-project`, `/api/clone-project`, `/api/project/manage`, `/api/project/export`, `/api/project/import`, `/api/profile`, `/api/clone`, `/api/save`, `/api/profile/export`, `/api/profile/import`, `/api/profile/merge-preview`, `/api/profile/merge`
- **Project Git History:** `/api/history`, `/api/history/checkpoint`, `/api/history/diff`, `/api/history/restore`
- **Installation:** `/api/install-status`, `/api/install`, `/api/installations/managed`
- **Native Runtime & C++:** `/api/cpp`, `/api/cpp/selected`, `/api/runtime`, `/api/runtime/attach`, `/api/runtime/file`, `/api/runtime/job`, `/api/runtime/log`
- **Unit Catalog & Icons:** `/api/catalog/latest`, `/api/catalog/start`, `/api/catalog/cancel`, `/api/unit-icons`, `/api/unit-icon/<unit>`
- **Matches & Logs:** `/api/match/cache`, `/api/match/scan`, `/api/match/start`, `/api/match/status`, `/api/match/cancel`, `/api/match/cancel-game`, `/api/match/parallel`, `/api/match/history`, `/api/match/logs`, `/api/match/replay/copy`
- **Experiments & Storage:** `/api/experiment/literal`, `/api/experiment/start`, `/api/experiment/pause`, `/api/experiment/history`, `/api/experiment/promote`, `/api/experiment/delete`, `/api/storage`
- **Played-Game Replays:** `/api/replays`, `/api/replays/details`
- **Replay & Match Analysis:** `/api/analysis/replays`, `/api/analysis/timeline`, `/api/analysis/summarize`, `/api/analysis/compare`, `/api/analysis/search-logs`

## Frontend Scripts (`web/studio/`)

- `config.js` (`window.StudioConfig`) — Comment-preserving JSONC tokenizer, parser, span-based mutator, and hypothetical layer merger.
- `tooltips.js` (`window.StudioTips`) — Distance/elmo scale anchors and contextual help tooltips.
- `scripts.js` (`window.StudioScripts`) — AngelScript tokenizer, `init.as` layer preset recognizer, threshold & construction-completion rule editors, cross-file static validator.
- `editors.js` (`window.StudioEditors`) — Normalized weight shares, searchable/filterable unit pickers, side-by-side profile comparison.
- `openings.js` (`window.StudioOpenings`) — Visual editor for recognized `GetOpenInfo()` factory opener queues in `script/misc/commander.as`.
- `grids.js` — Sortable/filterable table grid helpers.
- `experiments.js` — Tournament & parameter sweep builder, standings, hierarchical matchup matrices, sweep literal preview.
- `guides.js` (`window.StudioGuides`) — Built-in section walkthroughs and contextual briefs.
- `logs.js` (`window.StudioLogs`) — Bounded-page match log parser, severity filter, search, and jump map.
- `defense-templates.js` — Visual defense template editor.
- `replays.js` — Played-game replay browser and team stat comparison view.
- `telemetry.js` — Telemetry decision-trace inspector.
- `match-history.js` (`window.StudioMatchHistory`) — Matchup grouping, outcome label formatting, and series summary helpers for Test match history.
- `studio.js` — Main SPA router, workspace state, dialogs, save/install/history/C++/match workflows.
- `data/units.json` — Bundled English unit-name fallback reference.

## MCP Tools (`app/studio_mcp.py`)

- **Projects & Profiles:** `list_projects`, `list_profile_files`, `read_profile_file`, `save_profile_file`, `get_project_install_status`, `install_project`
- **AI C++ & DLL Builds:** `get_ai_cpp_status`, `check_ai_cpp_prerequisites`, `enable_ai_cpp`, `list_ai_cpp_files`, `read_ai_cpp_file`, `save_ai_cpp_file`, `generate_ai_dll`, `read_ai_cpp_build_log`
- **Content & Units:** `get_installed_content`, `scan_installed_content`, `build_unit_catalog`, `find_units`
- **Matches & Logs:** `start_test_match`, `get_run_status`, `list_queue_games`, `list_matches`, `read_match_log`, `cancel_match_game`, `cancel_run`, `set_parallel_games`
- **Experiments & Sweeps:** `start_experiment`, `list_experiments`, `get_experiment`, `preview_sweep_literal`, `promote_sweep_candidate`, `set_experiment_paused`
- **Replay & Match Analysis:** `list_replays`, `analyze_match_timeline`, `summarize_replays`, `compare_replay_cohorts`, `search_match_logs`
