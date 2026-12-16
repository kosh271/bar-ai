# Working on Vein

Vein is a Windows x64 Rust DLL loaded by Recoil. Start at [lib.rs](src/lib.rs) for the native event handler and [bot.rs](src/bot.rs) for decisions. The Survey profile is defined by [AIOptions.lua](package/AIOptions.lua). The game observer used by the duel runner is separate from the installed package.

## From an engine event to a build

1. Recoil sends an event to `handleEvent`. It carries a team identifier, a topic and an untyped pointer. [lib.rs](src/lib.rs) decodes the payload and finds the teamâ€™s `Bot`.
2. `Bot::update` surveys the map when the commander spawns. Then it runs economy and construction once per game second and squad movement three times per game second. Recoil runs 30 simulation frames per second.
3. `Survey::observe` creates a `World` with friendly units, resources and visible threats. `Survey::update` reconciles earlier work, advances the opening, and dispatches new work in priority order.
4. A planner builds a `Planned` value and passes it to `issue_one` or the commanderâ€™s queue. [native.rs](src/native.rs) submits the order using the Recoil C interface. The AI waits for a matching creation and completed unit before counting construction as finished.

A `UnitId` refers to a live instance. A `DefId` refers to a type in the game catalog. Both use the engineâ€™s integer type, so keep their roles explicit when adding callbacks. When a unit dies, discard pending records keyed to its ID since Recoil may reuse it. The order ledger records pending destinations before the engine makes them visible. That ledger and the factory exit rectangles protect space across planners.

## Where to make a change

| Change | Start here |
| --- | --- |
| Opening phases, power batch, commander travel | [opening.rs](src/bot/opening.rs) |
| Build reservations, placement, interruptions and retries | [construction.rs](src/bot/construction.rs), [placement.rs](src/placement.rs) |
| Workers, expansion and the order of economic priorities | [development.rs](src/bot/development.rs), [economy.rs](src/economy.rs) |
| Replacement builders, factory support and resource conversion | [industry.rs](src/bot/industry.rs), [support.rs](src/bot/support.rs), [recovery.rs](src/bot/recovery.rs) |
| Unit mixes and T2 build chains | [production.rs](src/production.rs), [technology.rs](src/technology.rs) |
| Deposits, field scores, terrain access and passages | [metal_map.rs](src/metal_map.rs), [strategy.rs](src/strategy.rs), [factory.rs](src/factory.rs), [chokepoint.rs](src/chokepoint.rs) |
| Threat coverage, layout ranking and actual defense sites | [defense_model.rs](src/defense_model.rs), [defense_layout.rs](src/defense_layout.rs), [defense.rs](src/defense.rs) |
| Target selection, formations, raids and local movement | [assault_target.rs](src/assault_target.rs), [assault.rs](src/assault.rs), [squad.rs](src/squad.rs), [navigation.rs](src/navigation.rs) |

## How policy scores turn into orders

| Decision | What decides | What can still prevent the order |
| --- | --- | --- |
| Opening factory | Public terrain rules select a class when a threshold is met. In the middle band, compare the same terrain and metal score for vehicles and bots. | The commander and factory must have the required build options. The site and exit must fit. |
| Defend a site | Rank sites by the worth score. A site becomes a candidate when it meets the configured threshold. | The builder needs a valid, reachable position. |
| Defense spending | Multiply the spend score, clamped to 0 through 1, by the configured budget. | The current metal and energy budget still limits construction. |
| Defense template | Compare every affordable template by its score. Strength, layout, air coverage and surface coverage all influence the ranking. Try the next layout if placement fails. | Required slots must be available in the builder’s menu and fit the terrain, existing structures and reservations. |
| Start an air program | After the opening line’s T2 factory and initial field upgrades are complete, a score of zero or higher starts the program. Once it has started, normal production handles replacements. | Production still needs a legal aircraft, a buildable factory if one is missing, and the resources to start it. |

The default linear models compute a weighted sum plus bias. For defense worth, a change of 0.2 in exposure adds 0.14 to the score, and a change of 0.2 in existing coverage subtracts 0.25. Scores and their thresholds belong to the policy JSON. Placement and prerequisite checks belong to the planner. The order of the arrays in the model files follows `DefenseFeatures::inputs`, `TemplateFeatures::inputs`, `AirInputs::features` and `Access::inputs`.

Worker decisions are listed in priority order in `assign_constructor`. Each action returns whether it submitted an order. This lets a builder fall through to the next action when a site is unreachable, a design is unaffordable, or another builder has already reserved the job.

## Rust in this project

- `&Terrain` borrows the map. A planner can query it without copying the grid. `&mut Survey` gives a planner exclusive access to the work ledger while it assigns jobs.
- `Option<T>` models a missing site, unit or movement profile. `?` inside a function returning `Option` exits early with `None`. `Result<T, E>` models failures with a reason, such as invalid policy weights.
- `pub(super)` exposes an operation to its parent module. The files under `bot/` can extend the same private `Survey` while keeping the feature code separate.
- `#[repr(C)]` fixes the layout of a native payload to the C ABI. Check new callback signatures against the pinned Recoil headers. Keep new strategy logic outside `unsafe` code.
- `Perceptron<6>` declares six inputs in the Rust type. [perceptron.rs](src/perceptron.rs) checks JSON dimensions at load time and computes the default single-layer score without heap allocations. [defense_model.rs](src/defense_model.rs) and [air_model.rs](src/air_model.rs) document the policy inputs. Try a single layer for independently weighted inputs. A hidden layer is available when useful combinations cannot be expressed by a weighted sum. The air milestones and construction checks remain explicit rules.

Keep model arithmetic and game decisions testable without loading the DLL. Use a native match to verify anything that depends on the engine, including which commands Recoil accepts and how the units actually move or build. The [README](README.md) lists both commands.
