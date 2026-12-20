# Working on Vein

Vein is a Windows x64 Rust DLL loaded by Recoil. Start at [lib.rs](src/lib.rs) for the native event handler and [bot.rs](src/bot.rs) for decisions. The Survey profile is defined by [AIOptions.lua](package/AIOptions.lua). The game observer used by the duel runner is separate from the installed package.

## From an engine event to a build

1. Recoil sends an event to `handleEvent`. It carries a team identifier, a topic and an untyped pointer. [lib.rs](src/lib.rs) decodes the payload and finds the teamâ€™s `Bot`.
2. `Bot::update` surveys the map when the commander spawns. Then it runs economy and construction once per game second and squad movement three times per game second. Recoil runs 30 simulation frames per second.
3. `Survey::observe` creates a `World` with friendly units, resources and visible threats. `Survey::update` reconciles earlier work, advances the opening, and dispatches new work in priority order.
4. A planner builds a `Planned` value and passes it to `issue_one` or the commanderâ€™s queue. [native.rs](src/native.rs) submits the order using the Recoil C interface. The AI waits for a matching creation and completed unit before counting construction as finished.

A `UnitId` refers to a live instance. A `DefId` refers to a type in the game catalog. Both use the engineâ€™s integer type, so keep their roles explicit when adding callbacks. When a unit dies, discard pending records keyed to its ID since Recoil may reuse it. The order ledger records pending destinations before the engine makes them visible. That ledger, the factory doorways and the lane corridors protect space across planners.

## Where to make a change

| Change | Start here |
| --- | --- |
| Opening phases, power batch, commander travel | [opening.rs](src/bot/opening.rs) |
| Build reservations, placement, interruptions and retries | [construction.rs](src/bot/construction.rs), [placement.rs](src/placement.rs) |
| Ways out of the base for factory units | [egress.rs](src/egress.rs), [lanes.rs](src/bot/lanes.rs) |
| Workers, expansion and the order of economic priorities | [development.rs](src/bot/development.rs), [economy.rs](src/economy.rs) |
| Replacement builders, factory support and resource conversion | [industry.rs](src/bot/industry.rs), [support.rs](src/bot/support.rs), [recovery.rs](src/bot/recovery.rs) |
| When to tech up, and getting T2 started | [tech_model.rs](src/tech_model.rs), [pressure.rs](src/pressure.rs), [tech.rs](src/bot/tech.rs) |
| Unit mixes and T2 build chains | [production.rs](src/production.rs), [technology.rs](src/technology.rs) |
| Deposits, field scores, terrain access and passages | [metal_map.rs](src/metal_map.rs), [strategy.rs](src/strategy.rs), [factory.rs](src/factory.rs), [chokepoint.rs](src/chokepoint.rs) |
| Hilltops, strongpoints and weapon-aware siting on uneven ground | [high_ground.rs](src/high_ground.rs) |
| Where spotted enemies can be in the next 45 seconds | [threat/](src/threat/mod.rs): contacts, prediction, grid, routing |
| Threat coverage, layout ranking and actual defense sites | [defense_model.rs](src/defense_model.rs), [defense_layout.rs](src/defense_layout.rs), [defense.rs](src/defense.rs) |
| Mission scoring and commitments | [mission.rs](src/assault/mission.rs), [mission_model.rs](src/mission_model.rs) |
| When a squad presses an attack or falls back | [engagement.rs](src/assault/engagement.rs), [posture.rs](src/squad/posture.rs), [odds.rs](src/squad/odds.rs) |
| How long a choice is kept, and what may override it | [hysteresis.rs](src/hysteresis.rs) |
| Target selection, formations, raids and local movement | [assault_target.rs](src/assault_target.rs), [assault.rs](src/assault.rs), [focus.rs](src/assault/focus.rs), [squad/](src/squad/mod.rs), [navigation.rs](src/navigation.rs) |

## How policy scores turn into orders

| Decision | What decides | What can still prevent the order |
| --- | --- | --- |
| Opening factory | Public terrain rules select a class when a threshold is met. In the middle band, compare the same terrain and metal score for vehicles and bots. | The commander and factory must have the required build options. The site and exit must fit. |
| Defend a site | Rank sites by the worth score. A site becomes a candidate when it meets the configured threshold. | The builder needs a valid, reachable position. |
| Defense spending | Multiply the spend score, clamped to 0 through 1, by the configured budget. | The current metal and energy budget still limits construction. |
| Defense template | Compare every affordable template by its score. Strength, layout, air coverage and surface coverage all influence the ranking. Try the next layout if placement fails. | Required slots must be available in the builder’s menu and fit the terrain, existing structures and reservations. |
| Tech up | A score of zero or higher from game time and military pressure approves T2 for the rest of the game. | A legal constructor and site, and before minute 16 enough energy income. |
| Start an air program | After the opening line’s T2 factory and initial field upgrades are complete, a score of zero or higher starts the program. Once it has started, normal production handles replacements. | Production still needs a legal aircraft, a buildable factory if one is missing, and the resources to start it. |
| Assign a squad mission | Compare eligible raids, scout probes, screening sites and regrouping with the same adjustable score. | A squad needs a reachable approach. A raid needs a weapon that can damage its target. |

The default linear models compute a weighted sum plus bias. For defense worth, a change of 0.2 in exposure adds 0.14 to the score, and a change of 0.2 in existing coverage subtracts 0.25. Scores and their thresholds belong to the policy JSON. Placement and prerequisite checks belong to the planner. The order of the arrays in the model files follows `DefenseFeatures::inputs`, `TemplateFeatures::inputs`, `AirInputs::features` and `Access::inputs`.

Worker decisions are listed in priority order in `assign_constructor`. Each action returns whether it submitted an order. This lets a builder fall through to the next action when a site is unreachable, a design is unaffordable, or another builder has already reserved the job.

Squad mission ranking usually refreshes every three game seconds. While choosing, a squad releases its previous commitment, then adds its new one so the next squad sees it. Enemy threat raises both the value of screening and the risk of going there. Friendly reinforcements reduce the estimated risk, and the commitment input lowers the appeal of already-covered objectives. The tactical planner issues orders between strategic updates.

## Keeping a decision

A choice that is remade from scratch every few seconds flips whenever two options score about the same. [hysteresis.rs](src/hysteresis.rs) holds the shared rule: a held choice stays for `min_frames`, and after that a challenger must beat it by `margin`. An emergency, or the choice ceasing to exist, ends the hold at once. Each owner keeps its own `Hold` constant beside the code that judges it.

| Choice | Held for | What overrides the hold |
| --- | --- | --- |
| Squad mission | 20 s, then a 0.10 better score | The target disappears, the risk becomes overwhelming before contact, or a defended asset comes under pressure |
| Squad posture | 3 s advancing, 8 s attacking, 10 s withdrawing | Contact begins while advancing, or the odds become hopeless and escape is likely |
| Interception target | 4 s, then 40% closer | A higher-priority contact, or the target is gone |
| Hostile-distance policy | 45 s, then a change of 150 units | A closer reading applies at once |
| Tech approval | The rest of the game | None |

## Rust in this project

- `&Terrain` borrows the map. A planner can query it without copying the grid. `&mut Survey` gives a planner exclusive access to the work ledger while it assigns jobs.
- `Option<T>` models a missing site, unit or movement profile. `?` inside a function returning `Option` exits early with `None`. `Result<T, E>` models failures with a reason, such as invalid policy weights.
- `pub(super)` exposes an operation to its parent module. The files under `bot/` can extend the same private `Survey` while keeping the feature code separate.
- `#[repr(C)]` fixes the layout of a native payload to the C ABI. Check new callback signatures against the pinned Recoil headers. Keep new strategy logic outside `unsafe` code.
- `Perceptron<6>` declares six inputs in the Rust type. [perceptron.rs](src/perceptron.rs) checks JSON dimensions at load time and computes the default single-layer score without heap allocations. [defense_model.rs](src/defense_model.rs) and [air_model.rs](src/air_model.rs) document the policy inputs. Try a single layer for independently weighted inputs. A hidden layer is available when useful combinations cannot be expressed by a weighted sum. The air milestones and construction checks remain explicit rules.

Keep model arithmetic and game decisions testable without loading the DLL. Use a native match to verify anything that depends on the engine, including which commands Recoil accepts and how the units actually move or build. The [README](README.md) lists both commands.
