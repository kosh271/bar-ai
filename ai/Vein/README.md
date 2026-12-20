# Vein

Vein is a standalone Rust Skirmish AI for Beyond All Reason. Its **Survey** profile uses Recoil's C interface for game state and orders. The two Lua files in the package declare the native AI's identity and lobby option. Game decisions live in the DLL. The separate [duel observer](duel_observer.lua) runs only during developer tests.

See the [Rust code guide](DEVELOPMENT.md) for how a game event reaches a planner and the [validation report](VALIDATION.md) for native match results and limitations.

## Build and install

Run this command from the repository root with Rust 1.85 or newer and the Windows x64 MSVC toolchain.

```powershell
pwsh -File ai/Vein/package.ps1
```

The script produces `ai/Vein/target/package/AI/Skirmish/Vein/0.1`. To install, run the same script with `-DataRoot` pointing at BAR's writable `data/engine/recoil_2026.09.03` directory. The installer also registers Vein in BAR's simplified **Choose AI** list. Restart BAR to load the new entry. In MikeBench, open **Test match** and refresh installed content for the same engine to select **Vein / Survey**. The package uses the native short name `Vein`, version `0.1`, and start-script option `profile=survey`.

To update an existing installation, pass `-PreviousPackage` with a checkpoint of the currently installed package. The installer checks that the checkpoint matches before replacing the installed files.

## How Survey plays

- **Metal fields.** The AI reads BAR's published metal spots when available and samples the engine's raw metal grid on maps without discrete deposits. On a continuous metal map it takes the richest of five samples per tile, with at most 40 tiles on each axis. This gives a finite opening even when every patch contains metal. It groups spots up to 520 world units apart, with that limit applied to every pair in a cluster. It rates each cluster using total and average yield, diameter, and the extractor metal, energy and estimated builder time required to tap the full cluster. Builder time includes an approximate route between deposits.
- **Opening.** On land, the commander plans and queues the whole opening together. It develops a nearby cluster with two mexes per solar, then builds the selected T1 factory and adds up to four turbines and two solar collectors. Average wind above 7 calls for wind only. Within 1,100 world units of an expected enemy, the batch is capped at two turbines and one collector. An underwater start develops nearby submerged metal and tidal power when possible, then a shipyard. A close naval start prioritizes a submarine over a surface scout. Vein compares travel routes over the terrain grid while keeping required build steps in order. The factory receives the first constructor and, when available, a combat unit in its production queue during construction. Production waits for the commander's power batch so the commander can help build the first constructor. The commander issues a single repair on the unfinished unit and stops assisting on completion. It never guards the constructor. The commander also queues several mexes at once when expanding into a suitable cluster.
- **Threat and tech.** Detected enemies, public start positions or start boxes inform expected hostile distance. When the start script supplies no usable enemy location, Survey estimates one across the map. A larger distance widens the expansion search. A shorter distance increases the minimum combat force. The defense model weighs enemy distance and observed pressure separately for each site. The policy log’s defense target is a distance summary. The defense planner uses its site scores to decide what to build. Constructors favor safer fields. The commander gives more weight to contested fields.

Vein tracks each construction order by the unit Recoil creates for its builder. The stall timer starts when an order reaches the front of the queue. A travel order that makes no progress for 30 seconds releases its site, with earlier recovery when the engine reports failed movement. Once construction starts, Vein allows two minutes without build progress before releasing the job. Vein replans the remaining batch after an interruption. A surviving partial structure is eligible for repair after the site's retry delay.

## Development and recovery

Every second Survey checks resources, visible threats, completed foundations and pending orders before assigning builders. An idle factory replenishes losses and scales production with income. A land opener favors raiders for the first five minutes, then brings in heavier or longer-range units. Enemy aircraft trigger air cover. If fighters and constructors are both missing, the emergency fighter request has a 45-second cooldown.

- **Expansion.** One to five T1 workers share site reservations. They skip occupied allied deposits and check for a reachable building position. Workers can pull back from an attack and leave a site on cooldown. The commander stays closer to home during raids.
- **Throughput.** Stationary construction turrets can guard factories. Mobile builders issue one-time repairs for nearby projects. Idle builders can reclaim nearby metal when reserves are low. They bias new generators away from close threats and add converters when there is surplus power and room for metal.
- **Recovery.** If the opening factory is destroyed, a surviving builder can start another. Abandoned factories can be resumed after their exit is checked. An interrupted builder releases its unbuilt reservations, with a delay before the same site is retried.
- **Later economy.** A completed T2 line produces an advanced constructor, then a second when there are at least three basic extractors. They upgrade the opening field first and then other safe extractors near the base. With the opening field done and nothing left to upgrade, they add a fusion plant when the economy can support it.

## Teching up

A small perceptron decides when to move to T2 from two inputs: time played and military pressure. Pressure is the metal value of damage Vein's units have taken, fading with a two minute half-life, or of enemy combat units near its base and extractors, whichever is larger. With the default weights the decision comes at minute 8 in a quiet game and no later than minute 16 under heavy pressure, so the plant can be standing by minute 20. Once made, it is not withdrawn. Vein orders the plant as soon as its energy income allows, and from minute 16 regardless. Nearby builders help finish the plant and its advanced constructors. Edit [tech-weights.json](package/tech-weights.json) beside the DLL to tune the two inputs.

## Factory choice

Vein reads the engine's slope and elevation grids and the movement definitions of regular BAR T1 and T2 factory units. It finds the nearest-rank 90th percentile of maximum slope separately for Recoil's standard tank and kbot classes. The sample excludes specialist amphibious, underwater, and all-terrain movement definitions. Each representative also supplies its water-depth limit.

For each class, Vein searches from the start cell for connected terrain that meets those limits. Terrain accessibility is the reachable share of the whole map. For every metal cluster, Vein finds the shortest grid route to one of its reachable deposits and sums those distances. Metal accessibility is the fraction of clusters reached, discounted by mean route length relative to the map diagonal. The grid estimates terrain connectivity and route length. It omits transient blockers and fine-grained footprint clearance.

Vein chooses a shipyard for an underwater start. On land it chooses vehicles at 70% vehicle accessibility, otherwise bots at 70% bot accessibility. Below 30% bot accessibility it chooses air. In the remaining range, the perceptron ranks vehicles and bots using `[terrain_accessibility, metal_accessibility]` for each candidate. If BAR game options disable a preferred factory, Vein checks the other factory types.

Edit [factory-weights.json](package/factory-weights.json) for the next package build or edit the copy beside the installed DLL for the next match. The default output is a single linear score. Each row of `weights` describes one neuron, with a matching `bias` value. Add `relu` or `linear` layers before the final scalar output to use a deeper network.

Vein caches the accessibility measurements by map and game checksum, start cell, movement limits, and metal layout. Weights are applied after lookup, so changing them reuses the cached measurements. BAR stores them in its writable data cache. MikeBench shares a cache across its isolated headless engines using `VEIN_FACTORY_CACHE`.

## Factory placement

Vein favors the facing closest to the nearest known or expected enemy. It searches other locations and facings when the preferred exit is blocked. Each factory keeps two areas clear:

- A **doorway** of its own in front of the factory mouth, twice as wide as the largest unit footprint it produces.
- A **lane** from the doorway out of the base, toward an enemy start where the terrain allows it. Factories of one type share lanes where their routes meet. A lane uses only ground or water that all of the factory's products can travel, and only where the largest of them fits.

No later Vein building may cover a doorway or a lane. A doorway may lie across another factory's lane. Lanes prefer to leave unclaimed metal spots free. The base ends 640 to 1,360 world units from the start, depending on how near the enemy is expected to be; Vein protects nothing beyond that edge. Aircraft plants need only the doorway. If no site has a lane out, as on a small island, the factory is placed with its doorway alone and the log says so. New units rally a short way down the lane.

## Defenses and air

Three perceptrons decide whether to defend a site, how much to spend, and which template to build. Vein considers its base and metal clusters it has begun to extract. Site inputs include metal value, expected exposure, local enemy pressure, existing coverage, available resources, and frontage. Template inputs compare each candidate's ground and air roles, terrain fit, strength, frontage, and cost with the needs at that site. Air pressure is a continuous input to the ranking, so the planner uses the same scoring path for every layout. The default planner considers 12 templates. On a wide frontage it can place copies beside the original layout. Each copy must fit its required positions and the shared metal and energy budget. Builders check that they can construct and reach the next slot before taking it. If no builder takes a slot for 30 seconds, the unfinished layout releases its reservations. Build sites must also be reachable and clear of metal deposits and reserved factory exits. Surface and air coverage are evaluated separately, using the effective range against each target class. A recent aircraft sighting remains relevant for 90 seconds.

The air perceptron becomes eligible after the opening factory line's T2 plant is complete and every deposit in the initial cluster has a completed T2 extractor. Vein produces an advanced constructor and upgrades existing mexes in place at their exact positions. BAR refunds and removes the old extractor when the upgrade finishes. The default weights allow the transition as soon as both conditions are met. Vein queues a fighter and a strike aircraft for its new air plant or, with an air opening, for the existing advanced air plant. Initial aircraft in an air opening follow the original opening policy.

Edit [defense-weights.json](package/defense-weights.json) and [air-weights.json](package/air-weights.json) in the native AI directory to tune the next match. Each default uses a single linear layer. The shared evaluator accepts hidden ReLU layers. The defense weights use the inputs in the order listed above. The air weight order is T2 factory readiness, fraction of initial deposits upgraded, surplus metal, and surplus energy. Placement and resource limits, factory completion, and fully upgraded metal coverage are explicit checks. Changing weights can delay air by requiring more surplus metal or energy.

## Chokepoints and high ground

The chokepoint survey runs separately for the same vehicle and bot movement classes. It finds narrow joins between wider connected areas on the starting terrain grid. The default search considers passages up to 256 world units across and requires an approach of at least 32,768 square world units on each side.

Each result records the center, estimated width, two approach anchors, and the terrain and metal income on each approach. A temporary local closure tests whether the passage divides those approaches or leaves a detour. Passage width, the smaller approach's area, the metal served, and the effect of closing the passage all contribute to the score. The model uses the static grid, with width and detour measured at that grid's resolution.

At a defended land site, an important passage up to 480 world units away can orient the layout if it is within 60 degrees of the hostile approach. Once the enemy is closer than the passage, the immediate contact takes precedence. The local terrain sample still checks nine approach lanes.

Vein also finds hilltops and combines them with the best passages into a list of **strongpoints**. Defense planning offers them as extra sites, and squads screen the ones in front of what they are protecting. Within a site, each building position is scored for the weapon being placed. Height extends the reach of cannons but not lasers. Weapons firing flat need a clear line to their targets, while cannons that lob on a high arc can shelter behind a crest. A position hidden behind a crest from the expected attack scores better when the weapon can still hit past it.

Vein memoizes the ranked chokepoint results by map, movement limits, and deposit positions and yields. The startup log shows up to three results per movement class. The full results are in `chokepoints-v1-*.json` in the Vein survey cache.

## Predicted threat

Vein tracks armed enemies it can see and projects where each group could be over the next 45 seconds, from its speed, heading, weapon range and numbers. The projection spreads only along ground or water that the enemy can actually cross, reaches less far for units standing still, and fades with time. It shows what could arrive, summed over groups, rather than what probably will. Separate maps cover what threatens air, surface, ship and submarine targets, so a squad ignores weapons that cannot hit it. Squads route around strong predicted threats on the way to a raid, and missions weigh the pressure on their destination.

## Assaults

Squads compare four missions with a shared perceptron. They can raid observed economic targets, scout new areas, screen friendly extractors, builders and strongpoints, or regroup. The score weighs mission value, local combat risk, travel time, confidence in the information, nearby commitments, and the value of keeping the current mission. The commitment penalty grows as more squads join the same objective, with room for reinforcements when a fight calls for them. A chosen mission is kept for at least 20 seconds unless it becomes impossible or something urgent happens. Edit [mission-weights.json](package/mission-weights.json) beside the DLL to tune these six inputs. Vein Inspector records the scores and inputs for competing missions when a squad changes assignment.

Scouts share checked locations. They look at public start boxes or inferred enemy starts, then mirrored starts, sectors, and secondary deposits. A sighting completes the scout assignment and can supply a raid candidate. Vein values observed economic groups by replacement cost and resource output, using deposit yield for enemy extractors when available. Raid targets must be reachable and vulnerable to the squad's weapons. Exact attack orders require current line of sight. A remembered site can still receive a positional attack order.

Combat units assemble after clearing the factory rally point. Units of the same type travel in formation and can wait for a nearby reinforcement before leaving.

Each squad has a **posture**. Before contact it may refuse a fight that looks badly outmatched and fall back to a rally point. It does not offer itself that raid again for 30 seconds. Once it is engaged it stays and fights in a battle line, standing off at a distance set by its shortest-ranged member. It withdraws from an engagement only when the odds are hopeless and its units are likely to get away, since turning to run from faster attackers usually loses the squad for nothing.

Close to a known raid target, an advancing squad tries to split into two wings and attack from opposite sides. A lone unit never declines a fight this way. It tries to fire from beyond the enemy's range or retreat when there is no safe firing distance. Retreats alternate left and right when lasers account for less than half of threatening DPS. An outranged scout can follow a tangent around a threat when a safe route exists. Nearby squads can respond to attacks on builders or extractors and take opportunities against exposed workers. Interceptors fly home between contacts. Terrain checks can narrow a formation or rule out a flank. Range, DPS, and reachability are estimates from Recoil's unit definitions and terrain.

## Verify

```powershell
cargo test --offline --locked --manifest-path ai/Vein/Cargo.toml
cargo clippy --offline --locked --manifest-path ai/Vein/Cargo.toml --all-targets -- -D warnings
python -m unittest ai.Vein.test_duel
```

For a headless run, set the AI short name and version to `Vein/0.1` and inspect `infolog.txt` for `Vein |` lines. They record cluster yield, diameter, cost and hostile distance, followed by the policy, accepted orders and observed construction completions.

The [duel runner](duel.py) uses MikeBench's script builder and the installed Recoil engine. Run it from the repository root after packaging. Give it a fresh output directory. It stages two independent teams and keeps the chosen map and factions fixed while swapping which side plays the candidate.

```powershell
$data = 'C:/Program Files/Beyond-All-Reason/data'
python -m ai.Vein.duel $data ai/Vein/target/series/example titan tripolis --jobs 2
```

The default opponent is BARb Hard with cheating disabled. Add `--baseline <directory>` to compare with a six- or seven-file Vein checkpoint, or `--candidate <directory>` to test a package with different weights. Use `--trace` to capture decisions. The default horizon is 25 game minutes. See `python -m ai.Vein.duel --help` for scenarios, the game archive override and the random seed. A run records a manifest, scripts, logs, per-game results and the combined `results.json`. Treat a time limit as unresolved. Only the engine's game-over event supplies a winner.
