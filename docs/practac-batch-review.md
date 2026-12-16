# PracTac-D vs PracTac: thirteen-batch review

Thirteen batches of five games each, all run concurrently. PracTac-D (projects/PracTacD, native DLL plus the
`profiles/practac` profile) played PracTac (the Willtest profile `profiles/practac` on the installed
Willtest/1 DLL). Each batch used the same five maps: Special Creek, DWorld V4, Flats and Forests, All That
Glitters and Supreme Isthmus. Slots and factions rotated between batches. Games ran headless with a
60-minute limit. Both bots were reviewed after every batch, and changes were made before the next one.

Working data is in `data/practac-batches/`: per-game logs, `batchNN-summary.txt`, `NOTES.md`, the DLL
builds and the policy test.

## Results

| Batch | PracTac-D | Crashes | Timeouts | D build | Notes |
|---|---|---|---|---|---|
| 1 | 0–4 | 1 | – | installed | baseline |
| 2 | 0–4 | 1 | – | b02 | |
| 3 | 1–3 | – | 1 | b03 | first win |
| 4 | 1–3 | 1 | – | b04 | |
| 5 | 1–4 | – | – | b05 | crash fixed for good |
| 6 | 1–4 | – | – | b06 | T2 air timing fixed |
| 7 | 0–4 | – | 1 | b07 | worker-floor regression |
| 8 | 0–5 | – | – | b08 | PracTac at its strongest |
| 9 | 1–4 | – | – | b09 | first win on Supreme Isthmus |
| 10 | 1–4 | – | – | b10 | |
| 11 | 0–5 | – | 1 | b11 | factory exit lanes; first run voided (bad label) |
| 13 | 0–4 | 1 | – | b13 | placement trace; one engine crash (g2, 35 min); batch 12 was built, not played |
| 14 | 1–4 | – | – | b14 | air plants exempt from exit lanes; win on Supreme Isthmus |

PracTac-D won 7 of 65 games (batch 12 was built but never played). Both bots changed throughout, so the column measures the gap between them
at that point, not progress against a fixed opponent. PracTac received seven changes and by batch 8 reached
100–193 extractors in long games.

## The early T2 air plant

PracTac-D sometimes opened a T2 air plant too soon. Reclaim was part of the cause, but there were three
separate routes:

1. **Stored metal and reclaim passed the funding gate.** The expensive-plant gate passed on
   "stored ≥ 85 % of price" alone, and its income test used average income, which includes reclaim. A
   metal float or a reclaim field could buy a 2.9k plant on 4 extractors (batch 1). *Fix (b02):* gate on
   income that excludes reclaim (metal made by the team's own units), with at least 10 extractors and
   25 m/s.
2. **The plants bypassed or outran the native gates.** BARb's "no factory can make builders" fallback
   queued plants at NOW priority without checking the gates (batch 4). Duplicate plants were bought on
   reclaim surges and large banks (up to eight advanced air plants in one game, batch 3). *Fix (b04, b05):* the fallback
   must pass the gates, an advanced air plant needs 55 m/s and 20 extractors, and each extra plant of
   the same type needs another 100 m/s.
3. **The air-force script queued plants itself.** `air_force.as` (`EnsurePlants`) requested the
   advanced air plant on its own check (average income ≥ 50 at 14 min). It ignored every native gate.
   This was the remaining cause in batch 5. *Fix (b06):* the script now calls a new native check,
   `CanStartAdvancedPlant`, before it queues a plant.

Batch 5 also showed D reclaiming its own finished air plants. The factory exit-clearing pass reclaimed
any static unit in front of another factory, and the script kept rebuilding at the same spot: four 2.9k
plants in one game. *Fix (b06):* exit clearing never reclaims a factory or anything costing ≥ 600 metal.

After b06, D's first advanced air plant came at 20 min or later, on at least 28 extractors and 58 m/s of
income from extractors. No plant was reclaimed by D's own units in the later batches.

## Per batch: what was learned and what changed

**Batch 1** (installed builds)
- D crashed on Flats and Forests (`CanReachAt`, off-map sector). → b02: bounds check on reachability
  lookups.
- D floated at its storage cap from 8 to 25 min with 5–9 constructors. → b02: recruit a constructor every
  12 s while floating.
- T2 too soon on stored or reclaimed metal (route 1 above). → b02: gate on income excluding reclaim, with
  an extractor floor.
- PracTac floated metal mid-game. → PracTac: `buildpower` 1.2 → 1.35.

**Batch 2**
- A second crash with the same cause (threat-map lookup off the map). → b03: clamp threat and influence
  lookups.
- D's busy constructors floated anyway, walking to speculative free extractors, and D kept adding
  storage (16k). → b03: no speculative expansion while banked; no storage beyond max(3k, 40 × income).
- PracTac's Dragons killed 32–83k; D's AA screen stopped at three units. → b03: the AA screen scales to
  40 % of observed enemy air (up to 16 units); AA response share 0.2 → 0.3.
- PracTac lost 71–141 extractors per long game to raiders. → PracTac: two preventive defences per
  cluster.

**Batch 3**
- Commanders dueled at map centre on Special Creek. → b04: give ground when an enemy commander is
  within 750 and D's commander is away from base.
- Duplicate advanced air plants (up to eight per game) during reclaim surges. → b04: +100 m/s per extra
  air plant (+60 for ground).
- PracTac rebuilt 53 extractors inside a Guardian's range. → PracTac: Guardian and Punisher count double
  against builders.

**Batch 4**
- Root cause of all three crashes: the Advanced Fusion anchor was not clamped and fell off the map behind
  an edge factory. → b05: clamp it, and the converter grid.
- A clean T2-air-too-soon case (22 extractors, 40 m/s, then 32k of aircraft lost), plus the fallback
  bypass. → b05: air-plant gate; the fallback must pass the gates.
- Worker shortage on Supreme Isthmus. → b05: worker floor of 7 at 5 min rising to 12 at 10.
- D's heavy air struck infrastructure while PracTac's heavies roamed. → b05: hunt heavies and
  commanders first.
- PracTac's commander dueled down to below 25 % health. → PracTac: commander retreat 0.6 → 0.75.

**Batch 5**
- No crashes; the anchor fix held.
- The script route for T2 air (route 3) and the self-reclaim of finished plants. → b06:
  `CanStartAdvancedPlant`; exit clearing spares factories.
- D built almost no T2 constructors (0–4 T2 extractors at 30 min vs 6–12). → b06: advanced plants keep
  2–6 T2 constructors, by extractor count.
- PracTac's Floating Radar build chain queued an Advanced Shipyard each time: two at 12 min on
  28 m/s. → PracTac: radar hubs no longer queue advanced shipyards (and the Armada hub's Cortex
  torpedo launcher became Harpoon).

**Batch 6**
- T2 air timing was confirmed fixed, and no self-reclaims occurred. D's T2 extractors improved
  (10–14 at 40–50 min).
- Past 20 min D held 7–17 constructors against PracTac's 17–41. → b07: worker floor rising to 24 at
  25 min.
- D's Krows decided D's wins, while PracTac's AA was capped. → PracTac: AA response share 0.2 → 0.3.

**Batch 7**
- The higher worker floor fed raiders: 17–30 constructors on 8–11 extractors, and all 13.5k of them
  lost. → b08: above 12, the floor follows the extractor count.
- The free-extractor scorer gave a just-raided deposit a 25 % bonus, sending builders back into the
  raiders (about 100 constructors lost in one game). → b08: such deposits now score four times farther
  for 2 minutes.
- PracTac lost 49 extractors inside a Dragon's Fury's range. → PracTac: Dragon's Fury counts double
  against builders.

**Batch 8**
- Krow wings killed 50–114k and D's commander; D's screen recruits one mobile AA unit at a time. → b09:
  static flak ring at base, one per 2.5k of enemy air (2–8 units).
- On Special Creek the commanders traded about 900 elmos from each base, just inside the exemption.
  → b09: the exemption shrinks to 600, and D's commander gives ground anywhere below 60 % health.
- PracTac won all five with no clear new failure → no PracTac change.

**Batch 9**
- Duel avoidance now fires; D's commander survives the Special Creek opening. Armada flak gets built,
  but Cortex flak never did (20 requests). → b10: alternate flak sites between the base and the air
  plants.
- PracTac's loss was metal starvation on Supreme Isthmus, a map problem D also had. → no PracTac
  change.

**Batch 10**
- Armada flak got built (7 of 8 in g4), and D's DWorld win had 79k of static defence. Cortex flak was
  still never built, so placement was not the cause.
- No early commander deaths.

**Batch 11** (b11: factories keep each other's outflow lanes clear)
- Prompted by the review: other factories should never be sited in another factory's exclusion zone or
  outflow path, so reclaiming them should never be needed. b06 only stopped the reclaim; it did not stop the
  siting. → b11: `IsInFactoryExit` rejects a factory site that lies in the 192-elmo lane in front of an
  existing factory (finished or under construction), or whose own lane points at one. It runs in the factory
  task's search predicate and in its explicit-position shortcut, which skipped the blocking map. Plops are
  exempt.
- The first run was void: a `--label` with spaces went into the AI version string and no AI loaded. It was
  rerun without a label.
- D went 0–5 (g3 timed out at 60 min), with no script errors. Factories were still sited in every game, so
  the guard did not stop siting. Its effect alone is not measurable: nothing logs a rejected site, and a
  batch of five is too small to separate it from map and opponent noise.
- The exit-clear logs showed the real pattern. Across batches 6 to 11, all 1,973 exit-clear reclaims were for
  air plants (corap 909, armap 591, coraap 324, armaap 149), none for a ground lab, and the targets were
  Advanced Solars, nano turrets and wind turrets. Ground labs' blocking-map yards already keep their exits
  clear. Aircraft use no ground lane, and BARb already skips air plants when it blocks lane paths. →
  exit clearing should skip air plants, and the lane guard should ignore air plants on both sides (b12/b14).
- b12 was built but never played; batch 13 traced the cause first and batch 14 tested the fix (b14).

**Batch 13** (b13: structure placement trace; exit lanes still on for air plants)
- Question: why do structures end up where they have to be reclaimed, which throws away the build power and
  energy that went into them even when the metal comes back? The witness widget now logs every factory, nano
  turret and energy building (position, facing, builder, and when it disappears), and the exit-clear log
  carries unit ids. `exit_trace.py` joins them.
- Result, 4 completed games plus the crashed one (D's air plants, 11 plants): 20 structures stood in front of
  them. 17 were reclaimed by D's own units, median about a minute after they were built, and 12 of the 20 were
  nano turrets. In the four finished games, only 2 of the 21 structures in front of a plant were
  there before it. So the plants were mostly not sited in front of existing buildings: D kept building into
  the front of finished plants and then removed what it built.
- Cause: a loop inside D. The profile's `AirNanos` script requests nano turrets "near the plant" within 140
  elmos with no regard for the plant's front, `ClearExits` in the native code reclaims anything in front of a
  factory, the nano count drops under quota, and the script asks again. Base solar and wind builds feed the
  same loop.
- The stock PracTac plants have structures in front too (21 in the same games, 13 still standing at the end,
  4 lost to enemy fire, 4 reclaimed), and they produce normally. Aircraft use no ground lane, and BARb itself
  skips air plants when it blocks lane paths. Ground labs never appeared in any exit-clear line in batches 6
  to 13, because their blocking-map yards already keep the exit clear.
- One engine crash (g2, 35 min, DWorld V4): an access violation in `IBuilderTask::Update` via
  `CBDefenceTask::Update`, in the same frame as a "Big gun: corint placed" line from the profile's big-gun
  script. The cause is not established. It is the first crash since b05 (about 35 games).

**Batch 14** (b14: air plants have no lane; ground labs unchanged)
- Fix: `ClearExits` and the lane guard ignore air plants (`AIR_PLANTS_HAVE_LANES = false`). The reclaim of a
  factory's front stays for ground labs.
- Confirmed: exit-clear lines fell from hundreds per batch to 0 in all five games. D's structures reclaimed by
  its own units in front of its air plants fell from 17 of 20 to 1 of 12. The structures now stand 20 to 40
  minutes and are removed by enemy attacks.
- D's air production did not suffer (12.6k to 64.7k metal of aircraft in the long games). D won 1 of 5
  (Supreme Isthmus, 39 min), with no crash and no script error. Five games cannot show a strength change.

## Still open

- **Early raid defence (D).** D loses 60–190 extractors per game to Peewees, Fleas and Grunts, and on
  Special Creek and Supreme Isthmus it stays capped at 6–15 extractors. This is now D's largest gap.
- **Cortex flak (D).** Birdshot requests never produce a building. Every Cortex T2 constructor can build
  it, and neither the D config nor the alternate placement explains it.
- **Exposed Advanced Bot Labs (D).** These are started in raided areas and destroyed unfinished, four or
  five times a game.
- **Exit-clear reclaims (D).** Fixed in b14: all were for air plants, which need no lane, and they fed a
  build-and-reclaim loop with the `AirNanos` script.
- **Engine crash (D).** One access violation in `IBuilderTask::Update` via `CBDefenceTask::Update` (batch 13,
  g2), next to a big-gun placement. Not reproduced in batch 14. Cause unknown.

## State of the code

- **PracTac-D native changes** are in the batch build tree `data/practac-batches/source/src/circuit`.
  Changed files: `TechInvestment.h`, `OpeningEconomy.h`, `EconomyManager.*`, `FactoryManager.cpp`,
  `TerrainManager.cpp`, `ThreatMap.cpp`, `InfluenceMap.cpp`, `CircuitAI.cpp`, `script/EconomyScript.cpp`.
  The policy checks are in `data/practac-batches/tests`. The latest build is `builds/b14/SkirmishAI.dll` (b12 was built but never played). The factory lane guard is in
  `FactoryManager.cpp` (`IsInFactoryExit`, `AIR_PLANTS_HAVE_LANES`) and `task/builder/FactoryTask.cpp`. The
  placement trace is `witness.lua` plus `exit_trace.py` in `data/practac-batches`.
- **PracTac-D profile changes** are live in `projects/PracTacD/profiles/practac`: `air_force.as`,
  `air_defence.as`, `main.as` and `response.json`. `air_force.as` now calls
  `aiEconomyMgr.CanStartAdvancedPlant`. `projects/PracTacD/runtime` now holds the b14 build (DLL SHA-256
  `ac9014e2…7404`, with its source zip and build receipt), so the live profile and DLL match.
- **PracTac changes** are live in `projects/Willtest/profiles/practac/config`: `economy.json`,
  `build_chain.json`, `behaviour.json` and `response.json`. Each is commented with the batch that
  motivated it.
