---
name: bar-ai-studio-architecture
description: >-
  Detailed architectural reference for BAR AI Studio: backend module boundaries,
  HTTP API endpoints, MCP tool parity, web/studio script load order and globals,
  and source-preserving JSONC/AngelScript editing patterns. Activate when
  implementing features, refactoring modules, adding API or MCP endpoints, or
  debugging Studio UI/backend interactions.
---

# BAR AI Studio Architecture Guide

Use this skill when modifying backend modules in `app/`, frontend modules in
`web/studio/`, or the MCP bridge in `app/studio_mcp.py`.

## Key Design Patterns

1. **Zero-bundler classic JS frontend (`web/studio/`):**
   - `web/studio/index.html` loads scripts with `defer` in this exact order:
     `/session.js` -> `config.js` -> `tooltips.js` -> `scripts.js` ->
     `editors.js` -> `openings.js` -> `grids.js` -> `experiments.js` ->
     `guides.js` -> `logs.js` -> `defense-templates.js` -> `replays.js` ->
     `telemetry.js` -> `match-history.js` -> `studio.js`.
   - Keep pure parsing/formatting/domain logic in the modular `window.Studio*`
     files (`StudioConfig`, `StudioScripts`, `StudioEditors`, `StudioLogs`,
     `StudioTips`, `StudioGuides`) so Node.js unit tests can load them with
     `global.window = {}; require("../web/studio/<file>.js")`.
   - `studio.js` owns application state, DOM rendering, dialog workflows, and
     `fetch()` calls authenticated via `X-Workshop-Token: window.WORKSHOP_TOKEN`.

2. **Server-side concurrency and shutdown (`app/studio_server.py`):**
   - `StudioServer` binds exclusively to `127.0.0.1` and tracks live browser/MCP
     clients via `/api/client/heartbeat` (`CLIENT_HEARTBEAT_TIMEOUT = 120s`,
     auto-shutdown `5s` after the last client disconnects if no requests or
     engine jobs are active).
   - File/project/runtime mutations take `server.write_lock` (`threading.RLock`).
   - Confirmable destructive/overwrite actions (e.g. installing over unmanaged
     files in a BAR engine) raise `ConfirmationRequired` and return structured
     confirmation prompts rather than silently overwriting user data.

3. **Source-preserving JSONC & AngelScript editing:**
   - Never round-trip BARbarIAn config files through `JSON.parse`/`JSON.stringify`
     when saving user edits; use span-based edits in `web/studio/config.js` so
     comments, trailing commas, and number spellings survive.
   - Similarly, `web/studio/scripts.js` and `web/studio/openings.js` recognize
     specific safe AngelScript constructs and leave unrecognized code/comments
     untouched.
   - On the Python side, `app/profile_text.py` handles revision-checked
     (SHA-256) byte writes and newline preservation; `app/studio_sweeps.py`
     patches single numeric literals by line/column span with revision guards.

4. **MCP Bridge (`app/studio_mcp.py`):**
   - Connects over loopback HTTP to a running `StudioServer` on `--port`,
     extracts `WORKSHOP_TOKEN` from `/session.js`, sends periodic heartbeats,
     and exposes paginated/bounded MCP tools over stdio.
   - Keep text reads paginated (`start_line`, `start_column`, `line_count`,
     `max_chars`) and writes guarded by last-read `sha256`.

## Detailed Reference

Consult [modules-and-apis.md](./references/modules-and-apis.md) for the full
module table, HTTP `/api/*` endpoint inventory, and MCP tool list.
