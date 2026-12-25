---
name: postmortem
description: >-
  Run a read-only, two-agent forensic match post-mortem and adversarial debate on
  a BAR Studio match ID (e.g., match-abc12345) to diagnose why the focus AI failed
  to convert or win and why the opponents won. Use when asked to perform a deep
  single-match post-mortem or invoke `/postmortem <match-id>`.
---

# Match Forensic Post-Mortem (`<match-id>`)

Conduct an evidence-packed, two-agent post-mortem of a BAR Studio match and deliver the complete report in the chat window without modifying any code or writing any project files.

## Arguments

- **`<match-id>`** *(required)*: Studio match run ID (for example `match-abc12345`), resolved under `data/studio-matches/matches/<match-id>` (or `data/matches/<match-id>`).
- **`[focus]`** *(optional)*: Focus AI / team / turning-point window if specified by the user (defaults to the local project AI in the match, or whichever side lost from a strong position).

## Strict Invariants

1. **Read-only only:** Do **not** modify any source code, configs, or project files, and do **not** leave temporary scripts behind. Pipe one-off Python forensic scripts directly via stdin (`@' ... '@ | python -`) to stdout.
2. **Deliver in chat:** Present the full synthesis directly in the chat response (do not write report artifacts into the project).
3. **Zero unverified claims:** Every timestamp, unit count, resource figure, coordinate, and code-path explanation must come directly from the match artifacts, `.sdfz` stream, or read source files.

---

## Phase 1 — Parallel Independent Investigation (Agent A + Agent B)

On the first turn after locating the match directory:

1. **Launch Agent B immediately** via `invoke_subagent`:
   - `TypeName`: `"self"`
   - `Model`: `"inherit"`
   - `Role`: `"Independent Match Analyst"`
   - Brief Agent B to inspect `<match-id>` **independently** (no shared hints or conclusions), stay strictly read-only, remain alive for follow-up debate rounds, and return:
     - **A.** Early/mid-game setup and any lead or near-win window established before the inflection.
     - **B.** Primary and secondary root causes for failing to convert and losing (distinguishing symptoms from true causes, backed by timestamps, `.sdfz` telemetry, and exact focus-AI source lines).
     - **C.** How and why the opponents survived, stabilized, and won.
     - **D.** Ranked causal thesis (#1 upward) and a clearly argued single/multi-stage turning point.

2. **Concurrently, Agent A conducts an independent forensic analysis** across all five layers:
   - **Timeline & Match Metadata:**
     - Run `python -m app.replay_analysis timeline --run-id <match-id> --interval 60 --format markdown` (and finer intervals around inflections if needed).
     - Run `python -m app.replay_analysis audit --run-id <match-id> --format markdown` to surface per-team outliers (`lopsided_teammate_metal`, `high_idle_nano`, `low_e_conv`, `spawn_drift`, `empty_chokes`, `zero_reclaim_metric`) even when the team won.
     - Read `result.json` (winners, team cumulative stats, mod options, AI versions) and `script.txt` (map, ally teams, factions, start positions mode, game rules).
   - **Economy, Energy Waste & Nano Logs (`barai-gadgets.log`):**
     - Parse `[BARAI_WASTE]` (`mWaste`, `mMade`, `eWaste`, `eMade`, `eConv`), `[BARAI_NANO]` (`n`, `bp`, `units`, `eco`, `struct`, `repair`, `idle`, `ally`), and `ORDERS` per team and per minute to pinpoint metal-rate plateaus, energy excess/conversion ratios, and nano starvation/idleness.
   - **Engine Telemetry & Events (`infolog.txt`):**
     - Filter out noisy `LoadSoundFile` / `WeaponDefs: Unknown tag` / `CreateYardMap` warnings and extract AI telemetry tags (e.g., project-specific boot, metrics, or chat telemetry tags), periodic `Team X stats`, Commander deaths/eliminations, and any AI script errors or resignations.
   - **Direct `.sdfz` Demo Packet Decode (in-memory Python via `gzip`/`struct`/`zlib`):**
     - Locate `demos/*.sdfz`, decompress the demo stream, and decode:
       - Exact `UnitDefs` table from `NETMSG_LUAMSG` (`id=50` payload containing `"unitdefs:"` + zlib-compressed JSON array, 1-indexed).
       - `NETMSG_STARTPOS` (`id=36`) for exact per-team start coordinates.
       - `NETMSG_AISHARE` (`id=16`) for exact metal/energy/unit transfers between allied teams.
       - `NETMSG_AICOMMAND` (`id=14`, header `<HBBBhiiB` at offset 1, float params starting at offset 21) for exact per-team, per-phase unit & structure build counts, first-build tech milestones, factory queue starvation/floods, spatial `(x, z)` order centroids/hotspots, retreat snap-backs, and command mixes (`Move=10`, `Patrol=15`, `Fight=16`, `Attack=20`, `Repair=40`, `Reclaim=90`, `Guard=25`, `SelfD=65`).
   - **Code-Path Verification:**
     - Cross-reference every observed behavioral failure (eco ceilings, converter/AFUS locks, lab/factory starvation, combat/target-selection skew, squad retreat/aggro bugs, sea/air/defense blindness) directly against exact files and line ranges in `projects/<AI>/` (`rust/src/` or `profiles/`).

---

## Phase 2 — Cross-Examination & Adversarial Debate (`send_message`)

Once Agent B returns its initial report:

1. **Identify every point of agreement and disagreement** between Agent A and Agent B (causal ranking, turning-point timing, dominant vs. co-equal causes, target-selection vs. eco vs. composition explanations).
2. **Send a sharp, structured Round 1 rebuttal** to Agent B challenging weak assumptions, unverified explanations, or disputed rankings with concrete `.sdfz` numbers, geometry, and code citations. Ask Agent B to stress-test your counter-thesis against fresh queries rather than agreeing prematurely.
3. **Run subsequent debate rounds** until every disputed point reaches one of two clear outcomes:
   - **Evidence-backed consensus** (explicitly recording which agent conceded what based on which verified data/code), or
   - **Firmly opposed positions** (clearly articulating both sides' strongest evidence and reasoning so the user can weigh them).

---

## Phase 3 — Full Report in Chat

Deliver a comprehensive, scannable post-mortem directly in the chat window containing:

1. **Match Overview & Full Scoreboard:** Map, teams/factions/start coords, duration, winner, and side-by-side totals + standout player stats (metal/energy produced, conversion %, energy waste %, team resource shares, damage dealt/efficiency, K/D).
2. **Pre-Inflection Dominance & Hidden Vulnerabilities:** Exact quantitative lead held at the peak/inflection window plus what the opponents had already seeded beneath the surface.
3. **Ranked Root Causes (Primary `#1` / Co-Equal `#1A & #1B` Downward):** Distinguish true root causes from symptoms; back each cause with timestamps, `.sdfz` build/order/coordinate counts, and clickable `file:///` links to exact source lines.
4. **Turning-Point Analysis:** Pinpoint the decisive strategic inflection (slope reversal) and/or tactical crossover climax with per-minute metrics.
5. **Why & How the Opponents Survived and Won:** Detail the opposing AIs' key pivots, eco/nano/resource-sharing execution, fortifications, and decisive unit pushes.
6. **Two-Agent Debate Record (Agent A vs. Agent B):** Summarize initial disagreements, exact evidence tested, concessions made, and final consensus vs. any remaining firmly opposed positions.

## Validation

Before finishing, verify that no source or project code was modified and no temporary/report files were left behind (`git status -s`).
