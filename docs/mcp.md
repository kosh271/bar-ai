# BAR AI Studio MCP

The Model Context Protocol (MCP) server lets a local MCP client work with the same projects, profiles, installed game content, and match queue as the Studio browser UI.

## Start Studio

Use Python 3.10 or newer. From the repository root, install the optional MCP dependency and start Studio on a fixed loopback port.

```powershell
python -m pip install -r requirements-mcp.txt
python -m app --port 8765
```

Select and save a BAR installation and engine in Studio before scanning content, installing an AI, or starting a game. For a headless Studio session with an installation already saved, add `--no-browser` to the Studio command. Use the same port for Studio and MCP. Once MCP registers with Studio, you can close the browser tab and continue through the client. After updating the checkout, restart Studio and reconnect your MCP client using the same checkout.

## Connect an MCP client

Configure a local **stdio** server using the same Python environment where you installed the MCP dependency. Clients that accept an `mcpServers` JSON configuration can use the following entry. Replace the script path with the absolute path on your machine and use an absolute path to `python.exe` if the client cannot find the right Python on its PATH.

```json
{
  "mcpServers": {
    "bar-ai-studio": {
      "command": "python",
      "args": ["D:/code/BAR/mike-bench/app/studio_mcp.py", "--port", "8765"]
    }
  }
}
```

When the client supports setting the working directory, set it to the repository root and use `python -m app.studio_mcp --port 8765` as the command. The client starts the MCP process and exchanges messages with it over stdio.

Call `list_projects` to confirm the connection. If the tools appear but calls report that Studio is unavailable, check that Studio is running on the port in your MCP configuration.

## Work with Studio

| Goal | Tools |
| --- | --- |
| Find a project and inspect the profile it contains | `list_projects`, `list_profile_files`, `read_profile_file` |
| Edit a workspace file or update its installed copy | `save_profile_file`, `get_project_install_status`, `install_project` |
| Edit native C++ or Rust sources for the open AI and build its AI DLL | `get_ai_cpp_status`, `enable_ai_cpp`, `list_ai_cpp_files`, `read_ai_cpp_file`, `save_ai_cpp_file`, `check_ai_cpp_prerequisites`, `generate_ai_dll`, `read_ai_cpp_build_log` |
| Find installed game names, map names, and AI identities | `get_installed_content`, `scan_installed_content` |
| Look up a unit by name or ID | `build_unit_catalog`, `find_units` |
| Submit a test match, track queued games, or read match logs | `start_test_match`, `get_run_status`, `list_queue_games`, `list_matches`, `read_match_log` |
| Analyze multiple `.sdfz` replays and Studio matches | `list_replays`, `summarize_replays`, `compare_replay_cohorts`, `analyze_match_timeline`, `search_match_logs`, `audit_match` |
| Run a round-robin tournament or numeric parameter sweep | `start_experiment`, `preview_sweep_literal`, `get_run_status`, `list_experiments`, `get_experiment` |
| Create a profile from a qualifying sweep candidate | `promote_sweep_candidate` |
| Control an active run | `set_parallel_games`, `set_experiment_paused`, `cancel_match_game`, `cancel_run` |

### Read, edit, and install profiles

`list_profile_files` lists editable paths and revision hashes. Pass `next_offset` as `offset` to read the next page. `read_profile_file` returns a page of text and the full file's SHA-256 revision. If it returns a continuation, pass both `next_line` and `next_column` as `start_line` and `start_column` in the next call. Coordinates start at 1. Each page defaults to at most 100 lines and 12,000 characters. If the revision changes between pages, read again from the start for a consistent copy.

Pass the entire edited text and the last-read revision to `save_profile_file`. Studio rejects a stale revision and returns the committed revision on success. Call `get_project_install_status` before using `install_project` to deploy the saved workspace to the configured BAR engine. If installation returns a `confirmation`, ask the user to decide and retry only if they approve. Pass the exact accepted prompt in `confirmations` alongside any prompts they already approved for this installation.

### Edit and build native C++ or Rust for the open AI

Open an AI project in the Studio editor and call `get_ai_cpp_status`. The response identifies the project, reports its native `language` (`"cpp"` or `"rust"`) and `directory`, validates its source tree, and reports its most recent build. Pass `project` to the other native source tools. Studio rejects the call if the open AI project has changed by the time it handles it.

For C++ projects without native sources yet, call `enable_ai_cpp` to copy the bundled BARbarIAn sources into `cpp/`. Paths from `list_ai_cpp_files` are relative to the AI project's `cpp/` or `rust/` folder. Read text, encoding, and revision with `read_ai_cpp_file`. Use `save_ai_cpp_file` with the full edited text and last-read `sha256`. Source reads use the same line and column pagination as profile reads.

Check build prerequisites (Docker for C++, local `cargo`/`rustc` for Rust) with `check_ai_cpp_prerequisites` and start a background build with `generate_ai_dll`. Pass `fast=True` for faster inner-loop Rust builds (`opt-level=2`, no LTO, separate `rust-target/shared-fast` cache); leave `fast=False` for full LTO release checkpoints. Optionally pass `engine` (e.g. `recoil_2026.11.06` or `recoil_2026.09.03`) to build for a specific supported Recoil engine; otherwise Studio defaults to the selected engine in `settings.json` when supported. Poll `get_ai_cpp_status` and use `read_ai_cpp_build_log` with the build ID and `next_offset` to read compiler output for the open AI project. Recent build IDs are available during the Studio session. Ask the user before restarting the build. If approved, pass that build ID as `restart` to `generate_ai_dll`. A successful build activates the new DLL for every profile of the AI. Use `install_project` to deploy it to BAR.

### Start and track games

Call `get_installed_content` for the exact game, map, AI version, and profile names. If a scan is needed, call `scan_installed_content`, poll `get_run_status` with the returned ID, and read the content again after completion. For units, start `build_unit_catalog`, poll its ID, and search the completed catalog with `find_units`.

`start_test_match` submits a game to Studio's shared queue. To queue a series in one submission, pass `series` with the number of `games` and optional `maps`, `swap_sides`, and `faction_pairs`. A successful submission includes `submission.queue_id`, `submission.batch_id`, `submission.first_game_index`, and `submission.game_count`. Each submission gets its own batch ID, even when it joins an existing queue. Use the queue ID with `get_run_status` and `list_queue_games` to read current progress. To cancel one game, pass the queue ID and the game's `game_index` to `cancel_match_game`. `cancel_run` cancels the entire operation identified by the run ID.

For saved results, `list_matches` supports filters for `project`, `profile`, `map_name`, and `checkpoint`. To read `infolog.txt`, `stdout.txt`, or `result.json`, use the game's artifact ID from `logs.run_id` in a queue row or `run_dir` in match history. Pass `next_offset` as `offset` to read the next page of a log or results list.

`start_test_match` and `start_experiment` accept `parallel_games`, `start_options`, and optional per-player `handicap` (`0`–`100`, emitted as `Handicap=<n>;` in `[TEAMn]` when `> 0`). `start_test_match` also accepts `skip_smoke` (default `false`; set `true` after already verifying the active DLL version) and `record_telemetry` (default `false`) to toggle AI telemetry recording and live streaming for headless matches. The start options specify `starting_metal`, `starting_energy`, `starter_base`, `build_turret`, and optional `start_box` (`default`, `north_south`, `east_west`, `nw_se`, `ne_sw`, `random`, or `full_map`), `extra_units`, `deathmode` (`killall`, `com`, or `neverend`), `tweakdefs`, `tweakunits` (base64 strings), and `modoptions` (extra non-reserved `key: value` modoptions). Setting parallel capacity to zero stops dispatch of additional games while active games finish. Use `set_parallel_games` with a positive capacity to resume dispatch.

### Run experiments

For `start_experiment`, `game_minutes` is simulated time per game and `real_time_seconds` is the real-time budget for the whole experiment. Poll `get_run_status` with the returned ID to see progress and preparation errors. Use the same ID with `get_experiment` for standings, per-game results, and the planned schedule. Pass `next_game_offset` as `game_offset` to continue. The offset applies separately to the results and schedule, so a page can include planned games beyond the number of recorded results. Use `set_experiment_paused` to pause after in-flight games or resume.

For a parameter sweep, specify the workspace project and profile as the first player using the project key as `short_name`. Use an installed AI as the second player. A sweep builds its candidates from the saved workspace profile. Pass a one-based line and Unicode character column and the revision from `read_profile_file` to `preview_sweep_literal` to verify the number's starting column and length. Include the revision in the sweep parameters to guard against concurrent source edits.

Use `promote_sweep_candidate` with the experiment ID, candidate ID, and new profile name. The sweep must be completed and the candidate must earn a majority from at least two clean mirrored pairs. Promotion creates a workspace profile. Use `install_project` to deploy it for ordinary matches.

### Analyze replays and matches

Use these read-only tools to analyze both played BAR `.sdfz` demos (`<bar_root>/data/demos/`) and Studio headless match runs (`data/studio-matches/`):

- `list_replays`: Unified filterable listing across `.sdfz` demos (`source="replays"`), Studio headless matches (`source="matches"`), or both (`source="both"`), including AI-vs-AI demos.
- `summarize_replays`: Aggregates up to 200 matches/replays into win rates by map, faction, and side, checkpoint economy/damage curves (`checkpoint_curves`), win-vs-loss divergence (`wins_vs_losses` when `focus` is set), and outlier lists (`fastest_decided`, `fastest_focus_losses`, `eco_upsets`, `high_excess`, `script_error_runs`). Accepts `experiment_id` to summarize an entire tournament or sweep.
- `compare_replay_cohorts`: Runs `summarize_replays` on two filter objects (`cohort_a` and `cohort_b`, each with a `label`) and returns `deltas_b_minus_a`.
- `analyze_match_timeline`: Downsamples a single match (`run_id`) or demo (`replay_file`) into interval buckets with rates (`metal_per_s`, `damage_per_s`), ratios (`metal_excess_pct`, `damage_efficiency`, `unit_kd`), automatic `turning_points` (`metal_lead_change`, `damage_lead_change`, `eco_stall`, `excess_spike`, `combat_spike`), and noise-filtered `diagnostics`.
- `search_match_logs`: Searches and deduplicates `infolog.txt` lines across up to 50 Studio matches using built-in presets (`ai_errors`, `ai_events`, `tactical`, `engine_errors`, `gameover`) or a regex `pattern`.
- `audit_match`: Runs the structured match health audit (teammate eco balance, idle nanos, spawn drift, reclaim, etc.) for a Studio `run_id`.

### Direct Standalone MCP (`app/direct_mcp.py`, no Studio HTTP server required)

For fast agent workflows (such as Gemini / Antigravity) without launching the Studio web UI, configure `app/direct_mcp.py` in `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "bar-ai": {
      "command": "python",
      "args": ["-m", "app.direct_mcp", "--repo", "C:/path/to/bar-ai"]
    }
  }
}
```

In addition to all replay analysis tools (including `audit_match`) and match/experiment queue controls (`skip_smoke`, per-player `handicap`, `ai.json` parameter sweeps), `direct_mcp.py` exposes:

- `sync_profile_file`: Copies a config/script file (default `config/ai.json`) across sibling profiles while preserving identity keys (`profile_name`).
- `build_and_install_rust_ai`: Runs local Cargo build (`fast=True` uses `opt-level=2`, no LTO, separate cache), installs the DLL into BAR, prunes old build logs, and syncs the Studio content cache.
- `pin_champion`, `unpin_champion`, `list_pinned_champions`: Pins a managed installed version so subsequent installs preserve it for paired Champion vs. Challenger self-play.
- `prune_match_history`: Caps `data/studio-matches/` history and orphan match/smoke directories when idle.

### Standalone Replay Analysis MCP & CLI (without Studio running)

If you only need read-only replay and match analysis without launching BAR AI Studio, configure the standalone `app/replay_mcp.py` server in your MCP client (global `~/.gemini/config/mcp_config.json` or a workspace plugin `.agents/plugins/<name>/mcp_config.json`):

```json
{
  "mcpServers": {
    "bar-replay-analysis": {
      "command": "python",
      "args": ["-m", "app.replay_mcp"]
    }
  }
}
```

Pass `--repo <path>` or `--bar-root <path>` if your client does not start in the repository root or uses a non-default BAR directory.

All five operations are also available without installing `mcp` via the stdlib CLI:

```powershell
python -m app.replay_analysis summarize --source both --focus mk2_config --format markdown
python -m app.replay_analysis timeline --run-id match-20k8z_85 --interval 60 --format markdown
python -m app.replay_analysis search-logs --preset ai_errors --max-runs 30 --format markdown
```
