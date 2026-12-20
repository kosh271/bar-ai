---
name: bar-replay-analysis
description: >-
  Workflow for analyzing multiple BAR .sdfz replays and Studio headless match
  runs efficiently without flooding the context window. Activate when diagnosing
  AI win/loss patterns, comparing profiles or experiments, or inspecting
  match timelines and infolog diagnostics.
---

# BAR Replay & Match Analysis Workflow

When analyzing multiple BAR `.sdfz` replays or Studio headless matches, **never read raw `infolog.txt` or individual games one by one first**. Use the structured aggregation funnel via MCP tools (`bar-ai-studio` or standalone `bar-replay-analysis`) or the zero-dependency CLI (`python -m app.replay_analysis`).

## Low-Token Analysis Funnel

### 1. Start Broad: Aggregate the Cohort
Call `summarize_replays` (or CLI `summarize`) with `focus` set to the AI project, profile, or player name you are evaluating (e.g., `"<profile>"` or `"<player-or-project>"`):
- Inspect `counts`, `focus_summary`, `by_map`, and `by_faction` to see if losses cluster on specific maps, sides, or factions.
- Inspect `checkpoint_curves` (`focus_vs_opponent`) and `wins_vs_losses` to find the **earliest time checkpoint** (2m, 5m, 10m, 15m, 20m, 30m) where economy (`metal_produced`, `effective_eco`) or `damage_dealt` / `damage_efficiency` diverges between wins and losses.
- Inspect `outliers`: `fastest_focus_losses`, `eco_upsets`, `high_excess`, and `script_error_runs`.

```powershell
python -m app.replay_analysis summarize --source both --focus <profile-or-ai> --limit 50 --format markdown
```

### 2. Compare Variants or Patches Side-by-Side
Call `compare_replay_cohorts` (or CLI `compare`) to quantify B minus A across two profiles, projects, experiments, or time windows:
- Look at `deltas_b_minus_a.win_rate_delta`, `checkpoint_deltas`, and `shared_maps`.

```powershell
python -m app.replay_analysis compare --a-json '{"label":"baseline","profile":"hard","focus":"hard"}' --b-json '{"label":"candidate","profile":"<profile>","focus":"<profile>"}' --format markdown
```

### 3. Scan Logs Across Runs (Deduplicated)
Call `search_match_logs` (or CLI `search-logs`) before paging any individual `infolog.txt`:
- Use `preset="ai_errors"` to catch AngelScript compile/runtime errors across up to 50 runs (noisy engine startup warnings are automatically filtered).
- Use `preset="ai_events"` to verify loaded script paths, selected openers, and factory switches.
- Use `preset="tactical"` or a custom `pattern` regex for unit/telemetry echoes.

```powershell
python -m app.replay_analysis search-logs --preset ai_errors --project <Project> --max-runs 30 --format markdown
```

### 4. Drill Into Only Flagged Outliers
Pick 2–5 high-signal games from `outliers` (`fastest_focus_losses`, `eco_upsets`, `high_excess`) or `list_replays`, and call `analyze_match_timeline`:
- Prefer `interval_seconds=60` (or `30` for fast rushes).
- Read `turning_points` (`metal_lead_change`, `damage_lead_change`, `eco_stall`, `excess_spike`, `combat_spike`) and `diagnostics` (`ai_telemetry`, `filtered_errors`) before deciding whether raw `read_match_log` pagination is even necessary.

```powershell
python -m app.replay_analysis timeline --run-id <run-id> --interval 60 --format markdown
```

### 5. Translate Findings to Profile Changes
- **Early eco lag / metal or energy excess spikes**: check `config/economy.json`, `config/build_chain.json`, and `script/misc/commander.as` openers.
- **Bad damage efficiency / eco upsets**: check `config/factory*.json`, `config/response*.json`, `config/behaviour*.json`, and `script/manager/military.as`.
- **Script errors or missing callbacks**: verify `docs/circuitai-angelscript-limits.md` before editing `script/*.as` or enabling `cpp/`.
