---
name: improveAI
description: >-
  Run an iterative headless test-match, forensic post-mortem, and fix loop to
  improve a BAR AI project until it achieves 3 consecutive wins against a chosen
  opponent on a chosen map. Use when invoked via `/improveAI` or when asked to
  repeatedly test, diagnose, and fix an AI until it wins 3 times in a row.
---

# Iterative AI Improvement Loop (`improveAI`)

Repeatedly run a headless test match for a target BAR AI project, diagnose any loss or failure to win using the `postmortem` skill, fix the identified root causes, rebuild/reinstall the AI, and repeat until the target AI wins **3 consecutive matches**.

## Interactive Setup (No Arguments Initially)

Invoke this skill with no required arguments. Before asking questions, inspect:
- Available projects under `projects/` (and their `project.json` + `profiles/`)
- `data/settings.json` (`bar_root`, `engine`)
- `data/studio-preferences.json` (saved defaults for game, map, rosters, and `start_options`)
- `data/studio-matches/content-cache/*.json` (installed games, maps, AIs, and profiles)

Then ask the user (using `ask_question` or concise structured prompts) for any unspecified required settings:

1. **AI to be improved** — workspace project name and profile key (e.g., `<Project>` / `<profile>`).
2. **AI to be tested against** — installed opponent `short_name`, `version`, and `profile` (e.g., `BARb` / `stable` / `hard`, or another installed AI from the content cache).
3. **Number of players** — team size / match format (e.g., `1v1`, `2v2`, `4v4`, up to `8v8`).
4. **Factions to use** — per-slot factions or mirror/random choices across `Armada`, `Cortex`, and `Legion`.
5. **Map to play on** — installed BAR map name from the content cache.

Also confirm or default:
- **Game-time limit**: default `120` minutes simulated game time.
- **Timeout / draw handling**: treat as a non-win (reset win streak to `0`, run `postmortem`, and fix) unless the user asks otherwise.
- **Start options**: reuse saved `data/studio-preferences.json` `match.start_options` or standard BAR defaults (`starting_metal`, `starting_energy`, `starter_base`, `build_turret`, `start_box`). **Always require explicit startboxes (`StartPosType=2` with `StartRect*`) unless the user explicitly says to test without startboxes** — `start_box="default"` in `app/headless.py` emits `StartPosType=0` (fixed spots, no startboxes), so always pass an explicit `--start-box <mode>` matching the map's default startboxes (e.g., `--start-box east_west` for `Special Creek 1.0`). If a map has no default startboxes, ask the user before starting.
- **Demo recording**: always enable `record_demo: true` so the `postmortem` skill can decode `demos/*.sdfz`.
- **Git policy**: confirm whether fixes inside `projects/<AI>` should be committed or left uncommitted.
- **Runner target**: prefer a running BAR AI Studio server on its active port (via `app.studio_mcp.StudioClient(<port>)`); otherwise use direct Python `app.studio_matches.MatchService`, `app.installation`, and `app.rust_build`.

## Helper Scripts (`tools_for_ai_support/`)

Prefer these repository CLI scripts over ad-hoc inline Python so commands stay reusable and easy to auto-approve:

- **Rust AI build, install & cache sync:** `python tools_for_ai_support/build_and_install_rust_ai.py <Project>`.
- **C++ AI build & install:** `python tools_for_ai_support/install_ai_dll.py <Project>`.
- **Headless test match runner:** `python tools_for_ai_support/run_test_match.py --project <AI> --profile <profile> --opponent <Opponent> --opponent-version <ver> --opponent-profile <opp_profile> --map "<Map>" --factions "Armada,Cortex" --start-box <mode> --minutes 120`.

## Procedure

### 1. Prepare & Sync the Target AI

1. Check if the target AI uses a native source tree (`projects/<AI>/rust/` or `projects/<AI>/cpp/`):
   - Compare current source SHA-256 against `projects/<AI>/runtime/runtime.json`.
   - If changed or missing a built DLL, run unit tests and rebuild the DLL into `projects/<AI>/runtime/`.
     - For Rust AIs on Windows, always run `cargo` with `app.rust_build._sanitized_windows_env()` so POSIX/MSYS2 `link.exe` on `PATH` does not shadow MSVC `link.exe`.
2. Install the target AI into BAR (`POST /api/install` if Studio is running, else `app.installation.install` + `MatchService.sync_project_ais`).
   - Stop and inspect before answering any unexpected confirmation prompt (for example, overwriting unmanaged files).
3. Resolve the active installed version string (`1-<dll_sha256[:16]>` for native runtimes, or `1` for config/AngelScript-only profiles) dynamically before every match.

### 2. Improvement Loop (`consecutive_wins = 0`, stop at `3`)

Maintain a concise match log tracking match number, `run_id`, target AI version, outcome, simulated duration, win streak, and fixes applied.

#### A. Start a Headless Test Match
- Submit one match with `record_demo=True`, `minutes=<limit>`, `skip_smoke=False`, the chosen map, game, players (`ally=0` for the target AI, `ally=1` for the opponent), factions, and `start_options` including an explicit `start_box` mode (`east_west`, `north_south`, `nw_se`, `ne_sw`) matching the map's default startboxes (never leave `start_box="default"` unless the user explicitly requested no startboxes; ask if the map has no default startboxes).
- If a Studio server is running on its active port, submit via `StudioClient(<port>).request("/api/match/start", ...)` and wait cleanly in a single process polling `/api/match/status` until complete.
- Otherwise run via `app.studio_matches.MatchService(Path("."))` in a single backgrounded command, polling until `state not in ("running", "cancelling")`.
- Print the final status, `run_id`, outcome, and `result.json` summary when finished.

#### B. Evaluate Outcome
Read `data/studio-matches/matches/<run_id>/result.json`:
- **Clean win for the target AI** (`winning_sides == [0]`, no crash or failure):
  - Always run `python -m app.replay_analysis audit --run-id <run_id> --format markdown` even on wins to catch masked teammate/eco/nano/spawn anomalies (e.g., `high_idle_nano`, `low_e_conv`, `lopsided_teammate_metal`, `spawn_drift`, `empty_chokes`, `zero_reclaim_metric`) before treating the win as clean.
  - Increment `consecutive_wins += 1`.
  - Report match summary (`run_id`, duration, key scoreboard stats, health-audit flags, and streak `<consecutive_wins> / 3`).
  - If `consecutive_wins == 3`, **stop** and present a complete final summary (all matches played, root causes fixed, and the 3 consecutive winning `run_id`s).
  - Otherwise, start the next match (Step 2A).
- **Loss, timeout, draw, or failure to close out**:
  - Reset `consecutive_wins = 0`.
  - Proceed to Step 2C.

#### C. Diagnose Root Causes (`postmortem` Skill)
Follow `.agents/skills/postmortem/SKILL.md` strictly (read-only during analysis, no leftover temp scripts):
1. Launch **Agent B** (`invoke_subagent`, `TypeName="self"`, `Role="Independent Match Analyst"`) on `<run_id>` for independent forensic analysis.
2. Concurrently run **Agent A** analysis across `result.json`, `script.txt`, `python -m app.replay_analysis timeline --run-id <run_id> --interval 60 --format markdown`, `barai-gadgets.log`, filtered `infolog.txt`, in-memory `.sdfz` packet decoding, and exact source lines in `projects/<AI>/`.
3. Cross-examine via `send_message` until evidence-backed consensus (or clearly stated opposed positions) on ranked root causes.
4. Present the post-mortem summary in chat before editing code.

#### D. Fix, Test, Rebuild, and Reinstall
1. Implement targeted, high-leverage fixes for the top consensus root causes in `projects/<AI>/` (`rust/src/`, `cpp/`, or `profiles/`).
   - **Fair-play invariant**: never add resource cheats, maphacks, or cross-`ally_team_id` state sharing.
   - Add or update unit tests covering each fix.
2. Run the target AI's unit tests (e.g., `cargo test` with sanitized MSVC `PATH`). Ensure 100% pass.
3. Rebuild the native DLL (if `rust/` or `cpp/`):
   - Studio running: `POST /api/cpp/selected` with `{"project": "<AI>", "action": "build"}` and wait for `build.state == "completed"`.
   - Direct fallback: `app.rust_workspace` + `app.native_runtime` + `app.rust_build.build` (or `app.native_build.build` for C++).
   - Confirm `projects/<AI>/runtime/runtime.json` reports the new `dll_sha256` and matching `source_sha256`.
4. Reinstall the target AI into BAR and refresh/sync its installed version (`1-<new_dll_sha256[:16]>`).
5. Commit or leave uncommitted according to the user's choice, then return to Step 2A.

## Verification

- Confirm `.agents/skills/improveAI/SKILL.md` is valid Markdown with `name` and `description` YAML frontmatter.
- Before ending the loop, verify:
  - Target AI achieved **3 consecutive clean wins** (or clearly report why the loop stopped if blocked).
  - Unit tests pass for the final AI source state.
  - No temporary forensic scripts or unintended edits were left in the repository (`git status -s`).
