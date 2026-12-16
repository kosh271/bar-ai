The most important tactical behavior is probably not kiting—it is knowing when not to fight. A force that retreats early, stays cohesive, and avoids overkill will outperform a much more elaborate AI that feeds units into bad engagements.

I’d build the tactical layer from reusable role-based behaviors, not unit-specific scripts. Units can be classified dynamically as screens, brawlers, skirmishers, artillery, raiders, AA, sensors, repairers, resurrectors, and so forth.

> **Do not inherit Barbarian's role model uncritically.** BAR ships the Barbarian AI's CircuitAI config in-tree at
> `Beyond-All-Reason/luarules/configs/BARb/stable/config/`, and it is a genuinely useful reference — `response.json` is a
> tuned role-vs-role counter matrix, and `behaviour.json` has real numbers for retreat thresholds and commander safety.
> But it also classifies resurrection bots (`armrectr`, `cornecro`, `legrezbot`) as **raiders**, whose documented job is
> to operate "grouped apart from others" and "find weak spots." Those units have no `weapondefs` table at all: 220 HP,
> speed 78, `canassist = false`. They are unarmed. Sending them to probe for weak spots is why Barbarian visibly throws
> away rez bots, and it is a warning about the whole config: its role tags are production/targeting hints, not
> behavioral contracts. Resurrectors are a **support** role that follows a secured front, per "Support and recovery"
> below. Validate every inherited role tag against the unit's actual weapons, HP, and speed before using it.

## What the bridge already supports

Verified against this checkout rather than assumed. These findings change the order of the work below, and two of them rule out approaches the rest of this document would otherwise imply.

**Formations need no new engine capability.** An order carries `unit_ids` plus a `position` (`bridge/orders.py`) and the widget hands it to `GiveOrderToUnitArray` (`bridge/bar_ai_bridge.lua:1129`). A formation is therefore N orders with N positions, not an engine feature. The single shared-destination `FIGHT` at `army_manager.py:147` *is* the ball formation; splitting it is the whole mechanism.

**Terrain-aware movement is mostly built and unused.** `MapGraph` already detects chokepoints, runs A\*, measures real overland distance and enumerates alternate lanes (`world/map.py`), and chokepoints are published on the world snapshot (`world/state.py:763`). `ArmyManager` ignores all of it and moves by straight-line distance; its one chokepoint reference picks an arbitrary cell (`army_manager.py:316`) behind a dead `hasattr` guard. Priority 8 below is mostly wiring, which is why it is cheap.

**Standoff fire already has a working pattern.** `_fire_on_static_ghosts` (`army_manager.py:152`) makes an idle unit attack-ground a remembered structure within its own range, deliberately without walking into fog. That is artillery and LRPC behavior with a smaller radius; generalizing it is cheaper than writing it.

**The classification and geometry inputs exist.** `Archetype` already has `ARTILLERY` and `SKIRMISHER` (`world/unit_catalog.py`), and the catalog carries per-def `radius`, `ground_range`, `max_range`, `dps` and `death_explosion_radius` — the exact inputs a spacing and range-banding solver needs.

### Hard limits to design around

| Limit | Consequence |
| --- | --- |
| `max_orders = 64` per batch, silently truncated (`config.toml`, `bar_ai_bridge.lua:1174`) | Per-unit orders turn one army move into dozens. A large army plus build and factory orders overflows the cap with no rejection message — orders simply vanish. Raise the cap and give each manager an order budget before building anything per-unit. |
| One snapshot per second; orders expire after 90 frames (`config.toml`) | Enough for positioning, spacing, formation changes, engagement and retreat decisions. Not enough for shot-level timing. |
| Hull facing cannot be set from a widget — `SetUnitRotation` and `SetUnitHeadingAndUpDir` are `LuaSyncedCtrl`, gadget-only | Orientation can only be influenced by the approach vector of the final move leg. Heading is *readable* (`GetUnitHeading` is `LuaSyncedRead`) but is absent from `friendlyUnit` in the state schema today. Most BAR units traverse their turrets independently, so this matters mainly for fixed-gun units and for turn time when a threat appears off-axis. |
| Enemy jammer fields are not directly queryable (`LosHandler.cpp:987`, and the Lua wrapper is marked `//FIXME`) | Jamming can only be inferred from our own radar coverage versus expected contacts, so the coverage grid gates the detector. Likewise, aircraft cannot be distinguished from ground units at all today — the catalog has no `can_fly`, and BAR's `unitgroup` tag does not separate them. |
| No widget-reachable group-speed mechanism | `unit_wanted_speed.lua` is gated behind the `emprework` modoption, `GG.att_moveMult` is gadget-side, and the engine’s `SET_WANTED_MAX_SPEED` is marked unused. Pacing a mixed-speed group must be done with intermediate waypoints, which spends order budget. |

The one-second cadence is the reason to treat fire control cautiously. Reserving expected damage before assigning another shooter, and synchronizing burst damage, both need sub-second knowledge of what is already in flight. At 1 Hz the achievable versions are coarse — spread assignments so the whole army does not fire at one target, and prefer targets that cannot out-repair incoming damage — not true shot accounting. Anything finer needs a faster snapshot rate or widget-side logic, and is a protocol decision rather than a tactical one.

## Highest-priority behaviors

| Priority | Behavior               | What it must do                                                                                                                                       |
| -------- | ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1        | Engagement selection   | Choose engage, probe, hold, retreat, or bypass using matchup, range, terrain, defenses, reinforcements, and uncertainty—not merely total metal value. |
| 2        | Cohesion and leashing  | Prevent fast units from arriving before the main force, stop pursuit into defenses, and keep units near their assigned objective.                     |
| 3        | Target allocation      | Focus enough fire to kill targets, but reserve incoming shots so the entire army does not fire at one nearly dead unit.                               |
| 4        | Retreat and regroup    | Withdraw before the force is destroyed, choose a safe retreat vector, collect stragglers, and redeploy before fighting again.                         |
| 5        | Range control          | Kite slower enemies, close against longer-ranged but fragile enemies, and maintain the preferred range band for each role.                            |
| 6        | Screening              | Put durable or expendable units between threats and artillery, skirmishers, AA, builders, and resurrectors.                                           |
| 7        | Spacing                | Spread against artillery, bombers, and splash damage; concentrate when protection from raiders or melee units is more important.                      |
| 8        | Terrain-aware movement | Avoid chokepoint congestion, use ridges and obstacles, preserve firing lanes, and avoid moving through known defensive coverage.                      |
| 9        | Threat-based targeting | Prioritize the enemy units that currently counter the group rather than following a fixed global unit priority.                                       |
| 10       | Damaged-unit rotation  | Pull valuable damaged units behind the line, repair them, and return them instead of leaving every unit in combat until death.                        |

BAR’s simulated projectiles, terrain, ballistic interactions, and terrain-obstructed radar make positioning and firing lanes especially important; these cannot be reduced to DPS comparisons alone. [BAR game overview](https://www.beyondallreason.info/)

Firing lanes are worth more than they look. `avoidFriendly` defaults to true in the engine (`RecoilEngine/rts/Sim/Weapons/WeaponDef.cpp:49`), so a unit with a friendly in the way does not take a worse shot — it takes *no* shot. A blob genuinely deals less damage than the same units in a line, which makes spacing and range banding a direct DPS gain rather than only a loss-reduction measure.

## Formations worth implementing

Formations should be temporary responses to a threat vector, not rigid shapes marched around the map.

| Formation         | Best use                                                                                                            |
| ----------------- | ------------------------------------------------------------------------------------------------------------------- |
| Screened gunline  | Durable units in front; skirmishers and glass cannons behind them.                                                  |
| Concave           | Maximizes the number of ranged units that can fire simultaneously while partially surrounding an approaching enemy. |
| Dispersed grid    | Reduces losses to artillery, bombers, paralysis, and other area effects.                                            |
| Protective box    | Vulnerable artillery, AA, resurrectors, or builders in the center; mobile combat units around them.                 |
| Artillery echelon | Spotters forward, screen ahead of the artillery, AA and recovery units behind it.                                   |
| Flanking crescent | Fast units split around a slower force to reach its artillery, retreat route, or economy.                           |
| Defense in depth  | Several fallback positions rather than one line that collapses completely when breached.                            |
| March column      | Only for efficient travel through constrained terrain; deploy into a fighting formation before contact.             |
| Raider spread     | Small independent elements hitting multiple economic targets so defenders cannot intercept the whole group.         |

The formation solver needs to account for unit footprint, speed, turn rate, weapon range, weapon arc, terrain passability, and the direction of the principal threat. Mixed-speed groups should move at the speed of their operational core unless explicitly performing a flank — which, given no group-speed mechanism is reachable from a widget, means staged waypoints rather than a speed cap.

Weapon arc deserves care for the same reason: the solver can choose *where* a unit stands but not which way its hull points, so arc-limited units have to be placed such that their approach vector already aims them at the threat. Treat facing as an output of slot choice, not an independent control.

BAR ships a usable reference for the assignment half of this. `cmd_customformations2.lua` exposes a programmatic `WG.customformations` API, but it is coupled to live modifier keys, the current selection and a mouse-drag pixel threshold, so driving it from the sidecar would mean hijacking the player's selection and faking keystrokes every tick. The part worth taking is the algorithm: `GetOrdersHungarian` with its `GetOrdersNoX` fallback solves unit-to-slot assignment and self-tunes the crossover threshold (default 20 units) against a measured time budget. Port that to Python, where it runs off the simulation thread and can afford a much higher threshold. Do not vendor the widget.

## Additional tactical patterns

### Fire control

* Match targets to weapons: riots against swarms, precision weapons against expensive units, artillery against slow or stationary concentrations.
* Estimate time-to-impact and reserve expected damage before assigning another shooter.
* Avoid firing expensive or slow-reloading weapons at targets already certain to die.
* Synchronize burst damage against priority targets, shields, commanders, or units receiving repair.
* Preserve firing lanes so rear units do not continually reposition behind the screen.
* Use hold-fire, return-fire, explicit targeting, area attack, and trajectory controls where appropriate. BAR already exposes many of these command concepts. [BAR commands](https://www.beyondallreason.info/commands-20)

### Raiding and interception

* Route around the main army and defensive threat fields.
* Prefer undefended extractors, builders, radar, energy infrastructure, and production.
* Assign an escape route before entering the target area.
* Abort when interception makes the expected trade unfavorable.
* Use mobile defensive groups to intercept raiders rather than pulling the entire army away.
* Predict likely targets and meet raiders along their route instead of chasing them from behind.

### Scouting and information control

* Probe uncertain areas with cheap or fast units before committing the army.
* Maintain spotters for artillery without exposing the artillery itself.
* Track last-seen enemies with decaying confidence rather than omniscient state.
* Treat radar contacts as uncertain classifications until identified.
* Protect radar, jammers, scouts, and forward observers as force multipliers.
* Use terrain and radar shadows when choosing approach routes.

### Static-defense interaction

* Recognize defense coverage and avoid casually entering overlapping ranges.
* Concentrate enough force to breach one point rather than attacking the entire perimeter.
* Read the defense before choosing how to break it. Slow-reload, low-splash emplacements are beaten by saturation; fast-reload or splash emplacements have to be outranged or out-traded. See "Saturation and spotting" below.
* Draw mobile defenders away before beginning a siege.
* Fight within friendly turret and repair coverage when defending.
* Fall back from one defensive line to the next.
* Stop chasing once the enemy retreats under stronger defenses.

Softening a defense cluster with long-range artillery or gunships before pushing ground units through it is a *sequencing* problem, not a positioning one, and it needs the state machine below rather than another rule. Two constraints shape how well it can work:

* **Vision, not range, is the binding limit.** An LRPC outranges its own line of sight by a wide margin, and the observation is honest about fog — radar-only contacts are rounded to a 128-unit cell and health is LOS-only. Without a committed spotter holding LOS on the target cluster, softening is open-loop: fire a fixed number of shells, start the advance on a timer, and hope. Closed-loop softening means spending a scout for the duration, which makes "maintain spotters for artillery without exposing the artillery itself" a prerequisite rather than a refinement.
* **The units are gated on tech, not tactics.** LRPCs are T2 and gunships are air, both outside current scope. The standoff-fire behavior is nearly free to write (see `_fire_on_static_ghosts` above); producing something that can use it is the long pole. Air additionally needs its own movement model, since `MapGraph` does not apply to it, and an AA threat layer to avoid flying into flak.

### Support and recovery

* Triage repairs by combat power recovered per second of build power.
* Repair expensive, nearly saved units before cheap units that are still combat-capable.
* Keep repairers behind the combat line and move damaged units to them.
* Secure a wreck field before sending resurrection bots into it.
* Choose among resurrection, reclamation, and abandonment based on:

  * recovered unit value;
  * energy availability;
  * resurrection and repair time;
  * enemy proximity;
  * whether the wreck can be held;
  * the value of denying it to the enemy.
* Immediately reclaim valuable wrecks that cannot safely be resurrected.

BAR makes this unusually valuable: repair consumes build power but no resources, while resurrection consumes energy but no metal. Resurrectors are fragile and stealthy, making cautious battlefield recovery a meaningful tactical operation. [BAR reclaim, resurrection, and repair guide](https://www.beyondallreason.info/guide/reclaim-resurrect-repair)

### Combined-arms protection

* Keep AA close enough to protect valuable units but spread sufficiently to avoid one bombing run disabling all AA.
* Place riot units where they can intercept fast swarms before those reach artillery.
* Use scouts or cheap units ahead of slow, high-value weapons.
* Maintain a small reserve rather than committing every unit to the initial contact.
* Replace depleted screens instead of allowing support units to become the new front line.
* Split incompatible movement classes when terrain would cause one class to delay or strand the others.

### Specialist behaviors

These can follow once the fundamentals work:

* EMP/paralysis coordination: stop applying disable damage once sufficient, then assign conventional damage.
* Cloaked ambushes: hold fire until targets enter the kill zone and reserve enough energy to remain cloaked.
* Suicide units: approach from multiple directions, avoid premature detonation, and target dense or expensive groups.
* Commander micro: use special weapons opportunistically while managing exposure and friendly blast risk.
* Counter-battery: locate artillery from observed fire, reposition threatened artillery, and respond with appropriate units.
* Tactical construction: build radar, repair coverage, obstacles, or defenses behind a temporarily stable front.
* Naval screening: protect long-range ships with anti-submarine, scouting, and close-defense elements.

The remaining specialists — air operations, strategic weapons, and the sensor/counter-sensor war — are large enough to
have their own section below, because each is a multi-step operation with real preconditions rather than a unit
behavior.

## BAR-specific systems

Everything in this section was verified against the unit definitions and engine source in this repository rather than
from community guides. The numbers are Armada values unless stated; Cortex and Legion equivalents differ slightly and
should be read from the catalog at runtime, never hardcoded. 

> [!NOTE]
> In Beyond All Reason, the **Legion faction is disabled by default** behind the `experimentallegionfaction = 1`
> mod-option. While experimental in standard presets, Legion is wildly popular in multiplayer lobbies and custom 1v1 play.
> The runtime unit catalog dynamically ingests Legion definitions (`leg*`) whenever this option is enabled, so all
> tactical calculations below—reload-to-splash ratios, evasion, screening, and shield geometry—apply symmetrically
> whether Visigoth is playing as Legion or combating a human/AI Legion opponent.

### Saturation and spotting — the scout stream

A continuous stream of the cheapest fast units into a defended position, sustained for the rest of the game. It reads
like waste and is not, because it does two unrelated things at once with the same unit, and neither of them is damage.

The units are trivially cheap and see unusually far for the price:

| | Metal | HP | Speed | Sight |
|---|---|---|---|---|
| `armflea` | 21 | 60 | 132 | 600 |
| `corfav` | 26 | 90 | 153 | 600 |
| `legscout` | 28 | 85 | 148 | 610 |
| `armfav` | 31 | 105 | 168 | 635 |

**Effect one: overkill against slow reloads.** A heavy emplacement fires one enormous single-target shot on a long
cycle. `armanni` (3500 metal) deals 1800 damage every 9.9 seconds with `areaofeffect = 16` — effectively no splash. A
21-metal Flea absorbs that entire shot, wasting 96.7% of its damage, and buys 9.9 seconds of a 3500-metal turret's
undivided attention. Sustained, the turret deletes about 2.1 metal per second, which any T1 lab out-produces without
noticing.

The exploitable property is reload time against splash radius, not cost or damage, and it varies enormously:

| Emplacement | Metal | Reload | AoE | Verdict |
|---|---|---|---|---|
| `armanni` | 3500 | 9.9 s | 16 | maximally exploitable |
| `cordoom` | 3000 | 6.0 s | 12 | maximally exploitable |
| `legbastion` (heavy rail) | ~3200 | 8.0 s | 16 | maximally exploitable |
| `corbhmth` | 3100 | 4.166 s | 192 | resistant — real splash |
| `armguard` | 1250 | 2.85 s | 100 | resistant |
| `armpb` | 680 | 1.6 s | 24 | resistant — reload too fast |

So this must be computed per emplacement from the catalog — roughly reload time divided by splash radius against
expected unit spacing — and never hardcoded to unit names. The same arithmetic tells the AI when it is on the
receiving end: an `armanni` or Legion heavy rail wall is a liability against a swarm, and the answer is a splash defense beside it, which is
what the counter-response matrix already exists to decide.

**Effect two: spotting for weapons that cannot see.** `armbrtha` has range 4650 and `sightdistance` 273. `corint` has
range 4950 and sight 273. Legion's heavy long-range plasma cannons (`leglrpc` Olympus) similarly field 4800+ range with low native sight.
These weapons shoot roughly seventeen times further than they can see and are physically
incapable of aiming themselves. The engine's `CUnit::GetErrorVector` makes the consequence exact: a target in
`LOS_INLOS` gets `errorMult = 0` — no position error at all — while a radar-only contact is aimed at an offset
position scaled by the ally team's radar error size. A 21-metal Flea or 28-metal Legion scout standing in LOS is what converts a scattered
barrage into aimed fire.

One honest limit: the same function gives zero error to previously-seen immobiles that leave ghosts. Against a static
base already scouted, long-range fire is accurate without a spotter, and the existing `_fire_on_static_ghosts` pattern
already exploits that. The spotter earns its cost against **mobile** targets, against newly built structures, and for
seeing whether the last salvo actually landed. Do not claim it as a general accuracy bonus.

**How this constrains the implementation:**

* It is a **production** commitment before it is a tactical behavior — a factory effectively locked to scouts for the
  rest of the match. That belongs to `production_manager` and to the composition targets, not to the army manager.
* Scouts in this role must **loiter in LOS**, which is close to the opposite of raid behavior. Do not reuse the raider
  path: raiders seek undefended economy and leave, spotters hold position inside a threat field and are expected to
  die. They need their own role, budget and replacement rate.
* It is **never the attack**. The stream does almost no damage; it only buys reload cycles and vision for something
  else. Committing to it without heavies or artillery behind it is pure donation, so the goal that launches it should
  require the supported force to exist.
* Splash defense and fast-reload defense both counter it outright, so it needs a live abort condition rather than
  running until the metal is gone.

It is also, unusually, **cheap under the current bridge limits**. One order carries an array of `unit_ids` with a
single shared position, so a hundred scouts moving to one place is one order, not a hundred. Of everything in this
document, the scout stream is the behavior that fits the existing single-destination blob implementation and the
64-order cap best — it is the one case where a shared destination is genuinely correct rather than a limitation.

### Evasive micro — projectile dodging for high-agility units

This behavior is only relevant for a narrow subset of units with extreme turn rates and acceleration:

| Unit | Faction | Role | Speed | Turn Rate | Max Accel | Max Decel | Footprint |
|---|---|---|---|---|---|---|---|
| `armflea` (Tick) | Armada | Scout / Harasser | 132 | 1807 (~317°/s) | 0.575 | 1.725 | $11 \times 11$ |
| `corroach` (Bedbug) | Cortex | Crawling Bomb | 105 | 1540 (~270°/s) | 0.500 | 1.500 | $16 \times 16$ |
| `legscout` | Legion | Raider / Scout | 148 | 850–900 (~150°/s) | 0.280 | 0.700 | $18 \times 18$ |
| `corfav` / `armfav` | Armada / Cortex | Raider / Scout | 153–168 | 750–800 | 0.220 | 0.600 | $22 \times 22$ |

Against moving units, RecoilEngine's ballistic solver (`CUnit::GetErrorVector` / `Weapon.cpp`) samples the target's
current velocity vector $\vec{v}$ and projects the impact point forward:

$$\vec{x}_{\text{impact}} = \vec{x}_{\text{target}} + \vec{v} \cdot t_{\text{flight}}$$

For standard plasma cannons, unguided rockets, and kinetic turrets, projectile speed is typically 250–500 elmos/s. Over
an engagement distance of 400–600 elmos, projectile flight time is roughly 1.0 to 1.5 seconds. A unit moving at
132 elmos/s covers 130–200 elmos during shell flight. Moving in a straight line, the lead calculation connects cleanly.

However, a unit with `turnrate = 1807` and `maxacc = 0.575` can snap its heading by $45^\circ–90^\circ$ in under 0.2
seconds without dropping speed. When zig-zagging or oscillating across the line of fire, the unit's actual position
when the shell lands deviates from the predicted point by 80–150 elmos. Because light emplacements and combat units have
small splash radii (`areaofeffect = 16–48`), **ballistic shells miss completely**. A zig-zagging Tick is nearly
impossible to hit with anything other than:

1. **Hitscan / Instantaneous Beam Lasers (`weapontype = BeamLaser`).** Weapons with zero projectile travel time
   (`armanni`, `cordoom`, `legbastion` / `legrail`, Commander D-Gun, Tachyon accelerators, or beam laser towers). If the turret traverses to the target, the
   beam connects instantly regardless of movement.
2. **Massive AoE artillery / heavy splash.** Weapons where `areaofeffect > 128` (e.g. `corbhmth` AoE 192, `leglob`), where the
   blast radius exceeds the evasive displacement.
3. **High-turn tracking missiles.** Homing projectiles whose turning rate and tracking logic can match the unit's
   angular displacement.
4. **Point-blank fire.** Engagements under 100 elmos where projectile travel time approaches zero.

**Execution under bridge limits:**
* **The 1 Hz snapshot trap:** Sending a new single `MOVE` command once per second causes the unit to run in a straight
  line for 1.0 s (132 elmos)—giving ballistic weapons plenty of time to predict and land hits.
* **The solution: Shift-queued lateral waypoints.** When issuing movement orders to an agile unit, queue 2–3
  alternating micro-waypoints offset laterally ($\pm 35–50$ elmos perpendicular to the advance axis) before the main
  destination (`coded = 32` / `CMD.OPT_SHIFT`). The engine executes the waypoint transitions at native sim rate (30 Hz),
  producing continuous lateral oscillation without requiring sub-second bridge traffic.
* **Order budget discipline:** Applying micro-waypoints across an entire army would instantly exhaust the 64-order
  cap. Restrict this behavior strictly to high-agility specialist tasks: Tick probes drawing turret fire in the scout
  stream, and Roach bomb runs approaching high-value targets. A pack of 4–6 dodging units costs only 8–12 queued orders,
  yielding disproportionate survivability for negligible order overhead.

### Air-drop operations

A drop is not a transport order. It is a sequenced operation with an abort at every stage, and it is the main way to
reach positions ground units cannot: high ground, across water, behind a defensive line, or an approach vector the
enemy is not watching.

Hard constraints from the unit definitions:

* **Every BAR transport has `transportcapacity = 1`.** Atlas, Valkyrie, Mantis, Dragonfly, Sea Hawk, Hippotes — all
  single-unit. A six-unit drop is six transports flying in formation, and the planner must treat the transport group
  as the thing being escorted, not the cargo.
* T1 transports (`armatlas` 265 HP, `corvalk` 280 HP, `legvcarry` 270 HP) die to almost any AA. T2 (`armdfly` 1170 HP, `corseah` 2200 HP, `legatrans` 1200 HP)
  can survive a mistake and carry `transportsize = 4` cargo.
* **If a transport dies, its cargo dies with it.** There is no partial loss; a shot-down drop is a total write-off of
  both transport and cargo cost. This asymmetry is what justifies the whole suppression sequence below.
* Load and unload require the transport to be within 10 elmos (T1) or 15 elmos (T2) of the target position and are
  refused outside it (`unit_airtransport_load_unload.lua`). Unload geometry must be planned, not approximated.

The operation:

1. **Select the objective by inaccessibility, not by value.** The drop is worth its cost when the position is one
   ground units cannot reach or cannot reach unseen — a plateau overlooking the enemy line, the far side of a water
   gap, the rear of a base whose defenses all face the front.
2. **Scout the corridor and the landing zone for AA immediately ahead of the transports.** Send a cheap air scout on
   the actual flight path, not a general sweep. Air LOS is higher than ground LOS, so the scout sees AA before the
   transports enter its range. Abort here is cheap; abort later is not.
3. **Suppress what the scout finds, choosing the tool by what the AA is.** Static AA under 2000 elmos of an anti-nuke
   umbrella is not a nuke target. Isolated static AA is a bomber or artillery target. Mobile AA escorting an army is a
   gunship or raid target. Tactical missiles (below) suppress a cluster of AA in one shot. This step is the reason the
   drop planner must be able to *issue* goals to other groups and wait on them, rather than being a leaf behavior.
4. **Re-scout to confirm suppression** before committing. Suppression that was assumed and not verified is how drops
   die.
5. **Fly the corridor with fighter escort**, screening ahead to absorb interceptors.
6. **Unload, then decide the transports' fate explicitly** — hold for extraction, or fly home. Idle transports loitering
   in AA range are free kills.
7. **Plan the dropped force's survival before dropping it.** A drop into a position it cannot hold or escape is a
   donation.

### Bomber strike planning — ingress and egress corridors around known AA

Bombers in BAR are powerful burst-damage tools whose survival is governed almost entirely by their flight path. Naive
targeting is the primary reason bombers die without value:

| | Metal | Speed | Turn Radius | Notes |
|---|---|---|---|---|
| `armthund` (Thunderbird) | 150 | 250 | 64 | T1 tactical bomber, unguided gravity drop |
| `corshad` (Shadow) | 145 | 250 | 64 | T1 tactical bomber, unguided gravity drop |
| `legspbomber` (Pyrphoros) | 155 | 255 | 64 | T1 tactical seaplane bomber |
| `armpnix` (Phoenix) | 480 | 280 | 72 | T2 strategic bomber |
| `corhurc` (Hurricane) | 520 | 275 | 72 | T2 strategic bomber |
| `legphoenix` (Phoenix) | 500 | 280 | 72 | T2 strategic bomber |

Fixed-wing flight physics in RecoilEngine create two inescapable constraints:
* **No hovering or stalling:** Bombers must maintain constant high forward velocity (`speed = 250+`).
* **Post-drop overshoot:** Bombs are dropped directly overhead at full flight speed. A bomber cannot reverse or bank
  instantly; it continues forward along its release heading for an overshoot distance:

  $$D_{\text{overshoot}} \approx 2 \times \text{turnradius} + \text{banking buffer} \approx 200–350\text{ elmos}$$

  before its turning circle completes a turn back toward friendly territory.

**The lethal failure mode:**
Issuing a default `ATTACK` order on a target behind an enemy line forces the aircraft to fly the straight line from the
airfield, fly directly over front-line AA on ingress, release bombs, and overshoot deeper into the enemy base
across rear AA. The bomber spends its entire slow turning arc inside dense flak and missile envelopes and is shot down
on the way out.

**Vector-planned ingress and egress:**
The controller must treat every bombing run as an **optimal corridor search** over the known AA threat field (static
missile turrets, flak, and mobile AA escort groups):

1. **Evaluate approach headings:** Discretize candidate attack headings $\theta \in [0, 2\pi)$ centered on target $\vec{T}$.
2. **Project ingress and egress corridors:**
   * **Ingress leg:** Evaluated from staging point $\vec{S} = \vec{T} - R_{\text{in}} \hat{u}(\theta)$ to $\vec{T}$.
   * **Egress leg (overshoot):** Evaluated from $\vec{T}$ continuing forward along $\hat{u}(\theta)$ for distance
     $D_{\text{overshoot}}$, followed by the banking arc curving toward safe airspace.
3. **Score cumulative exposure:**

   $$\text{Cost}(\theta) = \int_{\text{ingress}} \text{AA}(\vec{x})\,ds + w_{\text{egress}} \int_{\text{egress}} \text{AA}(\vec{x})\,ds$$

   where $w_{\text{egress}} \approx 1.5–2.0$. Egress is weighted higher because an aircraft that has already delivered its
   payload is taking damage for zero combat return, and banking aircraft present predictable tracking arcs for flak.
4. **Select or abort:** Select heading $\theta^*$ with minimal cumulative AA exposure. If all candidate headings exceed
   an acceptable damage threshold (e.g. dense overlapping flak with no exposed approach angles), **abort or hold the
   strike**. The target must first be softened by artillery, EMP, or a ground push.

**Execution via shift-queued orders:**
Never issue a naked attack order on enemy targets. Issue a 3-stage shift-queued sequence:

1. `MOVE(staging_point)` — positions the bomber at the ingress origin outside AA range;
2. `ATTACK(target)` (or `ATTACK_GROUND` on a ghost position) — executes the run along heading $\theta^*$;
3. `MOVE(safe_egress_point)` (queued with `CMD.OPT_SHIFT`) — immediately directs the post-drop overshoot into the safe
   corridor and initiates the turn toward home, preventing the default suicidal circular loiter over enemy defenses.

### Escorts and ablative screening — the protected-asset pattern

Escorting bombers with fighters and expendable scouts is one instance of a pattern that recurs throughout this document: a high-value, fragile, single-purpose unit paired with cheaper units whose job is to absorb or deny its counter. The same shape covers spotters for artillery, riot units ahead of a gunline, AA travelling with an army, screens ahead of resurrectors, and the shield pocket below. Implement it once as a **protected-asset pairing**, not as a bomber-specific rule.

An escort assignment needs four fields:

| Field | Meaning |
|---|---|
| Protected asset | The unit or group whose survival defines mission success |
| Threat class | What actually kills it — enemy interceptors, static SAM and flak, raiders, artillery |
| Escort composition | Which roles counter that threat class, and in what ratio |
| Geometry | Where escorts sit relative to the asset and the threat vector |

Threat class is the discriminating field, and it is why a single escort type cannot generalize. Fighters answer enemy interceptors, a *mobile, reactive* threat; ablative scouts answer static AA, a *fixed, attritional* one. A fighter screen does nothing against a flak wall and a scout screen does nothing against interceptors. That mapping is exactly what the counter-response matrix already has to carry, so escort composition should be a query against that matrix rather than a second hand-maintained table.

**Ablative screening is emergent, not commanded.** Cheap units can be placed into the threat envelope ahead of the asset, but enemy AA cannot be made to prefer them — engine target selection is not ours to control. What is controllable is numbers, arrival order and spacing: bodies in the envelope first, spread widely enough that one flak burst does not clear the screen and the asset together. Treat the soak as a statistical effect with a price, and measure it — escort metal lost per successful strike is the metric that says whether the pattern is paying for itself.

Two sequencing consequences:

* Escorts must arrive **with or before** the asset. An escort trailing the bomber is decoration. This is the same arrival-synchronization problem as pacing a mixed-speed ground group, with the same answer: stage, then commit together.
* Escort loss is a **mission abort condition**, not merely attrition. A strike package arriving stripped of its screen should turn around, and that check belongs in the same commitment logic as the bomber abort rule above.

### Stealing stunned units with transports

This is a real and decisive BAR mechanic, and the engine rules are exact:

* `CUnit::CanTransport` in the engine permits loading an enemy unit whenever the target's `transportByEnemy` is set,
  which **defaults to `true`** — so essentially every BAR unit is stealable.
* BAR's `unit_airtransport_load_unload.lua` gadget adds the real gate: an enemy unit can only be picked up if its
  **velocity is below 0.5**. That means stationary or, in practice, **paralyzed**.
* Cloaked enemies cannot be loaded. Units with `cantbetransported` (69 defs — the T3/Gantry units) cannot be loaded.
  **Commanders can be**: `armcom`, `corcom`, and `legcom` do not set that flag and their 3×3 footprint fits a `transportsize = 3`
  T1 transport.

So the play is: EMP the target, arrive with a transport inside the paralysis window, and fly it away. Applied to a
commander it wins the game outright. The AI needs this in both directions:

* **Offense.** Pair a paralysis source with a transport as a single joint operation with a shared timer — the drop
  planner above, retargeted at a unit instead of a position. Value the target by what losing it costs the enemy, not
  by its metal cost.
* **Defense, which matters more.** Treat "own commander or other irreplaceable unit is paralyzed" as a top-priority
  emergency, above ordinary threat response. Keep AA within reach of the commander at all times, specifically to deny
  this. Any enemy transport approaching a high-value friendly unit is a maximum-priority AA target, ahead of bombers.

### Shields

Verified numbers (Armada `armgate` / Cortex `corgate` / Legion shield emitters): ~3000 metal, 54000 energy, 3550 HP, radius 550, power ~6000–6200,
regen 130/s (`powerregenenergy = 562.5`/s during recharge), `startingpower = 2090`.

Three engine-level properties drive all placement decisions:

* **`exterior = true`.** The shield only stops projectiles crossing its boundary from outside to inside. An enemy unit that
  walks *inside* the bubble is completely unaffected, and its shots originate inside the perimeter. Shields counter artillery,
  missiles, and standoff fire; they do nothing against anything that closes to point-blank range.
* **`smart = true`.** Friendly units fire *out* of the bubble with complete impunity. Projectiles originating inside the
  shield do not collide with it, allowing defenders to trade with total asymmetry.
* **Regeneration is energy, not metal.** `powerregenenergy = 562.5` per second while recharging. A shield converts surplus
  energy into continuous effective hit points (130 HP/s). Without dedicated energy income behind it, a shield is merely a
  one-shot absorber; sustained bombardment on a shield is an attack on the player's energy grid.

#### Where shields are best placed: Frontline screen vs. naive backline turtling

The intuitive but naive placement is clustering shields in the deep rear over critical infrastructure—advanced fusion
reactors (`armafus` / `corafus` / `legafus`), T3 gantries, nuke silos (`armsilo` / `corsilo` / `legsilo`), or anti-nuke silos (`armamd` / `corfmd` / `legabm`). While protecting high-value backline
assets is necessary when facing T3 long-range plasma artillery (Bertha/Intimidator/Olympus) or tactical missiles, treating backline
defense as the *primary* role of shields is a strategic mistake:

1. **Wasted regeneration throughput:** An `armgate` / `corgate` / `leggatet3` regenerates 130 shield power per second. Sitting in the deep rear, it is
   rarely attacked during the midgame; 95% of the time its 6175 capacity sits full and its regeneration capacity sits idle.
   You have locked 3000 metal and 54000 energy into an insurance policy that yields zero active combat return.
2. **The `exterior = true` collapse trap:** A backline shield has no physical defense against advancing ground forces. If the
   front line collapses, enemy brawlers, tanks, or raiders simply walk across the 550-elmo perimeter into the bubble. The
   moment an enemy unit steps inside, the shield absorbs nothing, and both the shield emitter and the expensive infrastructure
   it was supposed to protect are deleted in seconds.

**The optimal placement doctrine: Covering the front line while screening valuable forward assets.**

The single most effective position for a shield is **anchoring the forward edge of the bubble over the active frontline
fortification while screening high-value, fragile support assets nestled in the rear half of the bubble.**

This synergy solves the core vulnerabilities of both the shield and the front line:

* **Mutual reinforcement:** The front line (Dragon's Teeth, perimeter obstacles, combat units, direct-fire turrets) physically
  stops enemy units from crossing into the bubble, eliminating the shield's `exterior = true` failure mode. In return, the
  forward projection of the shield bubble protects frontline obstacles, turrets, and combat units from enemy standoff
  artillery, rocket poke, and splash damage.
* **Continuous economic utilization:** On the front line, the shield constantly absorbs enemy skirmisher fire, mortar shells,
  and artillery barrages. Its 130/s regen is actively running, converting surplus energy into tens of thousands of effective
  combat hit points and saving huge amounts of metal in turret and unit repairs.
* **Asymmetric firing bastion (`smart = true`):** Frontline heavy turrets (`armanni`, `cordoom`, `legbastion` / `legrail`, gausses, beamers) and combat
  units stationed under the shield can fire outward at full rate without hindrance, while all incoming return fire from the
  enemy is absorbed by the shield.

#### The Screened Asset Pocket

A 550-radius shield covers an 1100-elmo diameter area. Offsetting the emitter ~250–350 elmos behind the frontline obstacle
line ensures the forward half of the bubble covers the fighting line, while the rear half creates a protected "staging pocket"
for high-value forward assets that normally die easily to enemy standoff fire:

1. **Forward Nano Turrets (`armnanotc` / `cornanotc` / `legnanotc`):** Nano turrets provide massive local repair throughput (300+ BP),
   essential for keeping the front line standing. However, unshielded nano turrets have low health and die instantly to stray
   artillery or mortar splash. Nestled safely in the screened pocket behind the line, they continuously auto-repair frontline
   defenses, combat units, and the shield emitter itself under fire, creating a self-sustaining repair loop.
2. **Heavy precision turrets (`armanni` / `cordoom` / `legbastion` / `armamb`):** High-value defensive investments (3000–3500 metal) that
   excel at destroying heavy units but are vulnerable to being whittled down by mobile rocket skirmishers or long-range
   artillery. Shielding them prevents enemy standoff wear.
3. **Forward tactical & EMP missile launchers (`armemp` / `cortron` / `legavroc`):** As established below, tactical and EMP missiles have
   limited range (2250–3650 elmos) and are forward-committed structures. Placing them under a frontline shield provides the
   security needed to stage and launch these game-changing strikes without losing the launcher to counter-battery.
4. **Sensors and EW (`armrad` / `corrad` / `legrad`, `armjamt` / `corjamt` / `legjam`):** Advanced radar and jammers stationed in the screened pocket maintain firing
   lanes and radar coverage for the front while hiding the pocket's exact composition from enemy radar.
5. **Damaged-unit triage and rapid rotation:** Under Priority 10 ("Damaged-unit rotation"), front-line combat units that take
   heavy damage do not need to make a long, vulnerable retreat back to base. They step 50–100 elmos backward into the screened
   nano pocket, receive 300+ BP of rapid healing under complete projectile immunity, and re-enter the fighting line seconds
   later.

#### Placement geometry and rules

* **Emitter offset:** Never place the shield emitter (`armgate` / `corgate` / `leggatet3`) directly on the frontline obstruction. Place it ~250–350 elmos behind the
  Dragon's Teeth (`armdrag` / `cordrag` / `legdrag`) or frontline wall. The front 200–300 elmos of the bubble covers the teeth and primary turrets; the rear
  200–300 elmos houses the screened nano turrets, heavy guns, and triage staging.
* **Chokepoints and approach corridors:** Prioritize anchoring shields at map chokepoints and primary attack lanes where enemy
  approaches are geometrically constrained.
* **Energy stall prevention:** Shield regeneration stops when energy is depleted. A heavily bombarded frontline shield draws
  562.5 energy/s; the AI must verify local energy capacity or battery buffering before placing the emitter to avoid sudden
  bubble collapse under fire.
* **Frontline overlap:** Overlapping two shields on the front line is justified when the enemy fields dedicated heavy artillery
  (e.g., Tremor or Bertha) to double the effective regeneration rate (260 HP/s across the overlapping zone).

### Fortification engineering — Dragon's Teeth and Walls

Barbarian AI explicitly marks Dragon's Teeth and walls with `"ignore": true` in its configuration (`behaviour.json`), leaving obstacle placement and path obstruction entirely unhandled by existing bot logic. This presents an enormous asymmetrical advantage for Visigoth: static fortifications are among the highest-leverage investments in the entire game engine when placed intentionally.

#### Verified numbers and engine properties

Numbers verified from `Beyond-All-Reason/units/` across Armada, Cortex, and Legion:

| Structure | Faction IDs | Metal | Energy | Build Time | Health (HP) | HP / Metal | Footprint | Max Slope | Crush Resist | Height (Elmos) | Corpse | Repairable |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **T1 Dragon's Teeth** | `armdrag` / `cordrag` / `legdrag` | 8 | 0 | 255 (~1.3s @ 200 BP) | **2800** | **350.0** | 2x2 | 64 | 250 | 22 (`32 22 32`) | `ROCKTEETH` (non-blocking) | No |
| **T2 Fortification Wall** | `armfort` / `corfort` / `legforti` | 40 | 500 | 900–1000 (~4.5s @ 200 BP) | **8900** | **222.5** | 2x2 | 32–64 | 1000 | 50–52 (`32 52 32`) | `ROCKTEETHX` (**blocking**, 3000 HP) | No |
| **Floating Dragon's Teeth** | `armfdrag` / `corfdrag` / `legfdrag` | 15 | 0 | 370 (~1.8s @ 200 BP) | **4450** | **296.7** | 2x2 | N/A (Water) | 250 | Surface | `ROCKTEETH` (non-blocking) | No |

Key mechanical observations:
1. **The 350 HP/metal asymmetry:** Dragon's Teeth deliver 350 hitpoints per unit of metal, dwarfing every other unit or structure in the game (an LLT provides ~2.8 HP/metal, a light laser bot ~3.7 HP/metal, and a heavy laser tower ~8.6 HP/metal). An 8-metal tooth requires hundreds of enemy projectile rounds to remove if attacked directly.
2. **Crush resistance physics (`crushresistance`):** T1 Dragon's Teeth feature `crushresistance = 250`. Standard T1/T2 combat units and heavy battle tanks (Stouts, Reapers, Bulls, Pawns, Grunts) cannot crush or roll over them. Only tier-3 experimental super-heavies (Krogoth, Juggernaut, Titan) have crush strength exceeding 250. T2 Fortification Walls feature `crushresistance = 1000`, making them uncrushable by virtually any unit in the game.
3. **Slope tolerance (`maxslope = 64`):** Standard factories have `maxslope = 15–18` and defense turrets have `maxslope = 24–30`. DT's `maxslope = 64` allows it to be placed on extreme inclines, canyon lips, and steep cliff ramps where no factory or turret can be founded.
4. **Collision height and line of fire (22 vs 50+ elmos):** DT has a collision height of 22 elmos (`scales = "32 22 32"`). Virtually all ground turrets (LLT, Gauss, Beamer, HLT, Sentinel) fire well above 25 elmos, firing over friendly DT with zero obstruction while low-trajectory enemy raider shots are absorbed. For T2 Fortification Walls (`scales = "32 50 32"` / `"32 52 32"`, standing 47–55 elmos tall), direct-fire clearance depends strictly on turret piece elevation:
   * **Light Laser Towers (LLTs):** Weapon flare sits at Y = 62.9–64.4 elmos (only 11–14 elmos clearance above the wall). This creates a prohibitive ground-level blind spot out to ~146 elmos from the turret (~98 elmos beyond the wall), severely handicapping anti-raider defense on flat terrain.
   * **Medium Laser Towers (`armbeamer` / `corhllt`):** Weapon flares sit significantly higher—`armbeamer` at Y = 79.4 elmos (+29.4 elmos clearance) and `corhllt` upper flare at Y = 89.8 elmos (+37.8 elmos clearance). Their downward firing angle hits ground level within ~38 elmos of the wall (and hits 15-elmo tall bots/tanks just ~22 elmos past the wall), easily clearing T2 walls on flat ground across 95%+ of their 490-elmo weapon range.
   * **Heavy Laser Towers (`armhlt` / `corhlt`):** Weapon flares sit at Y = 79.0 elmos (`armhlt`) and Y = 86.1 elmos (`corhlt`), clearing 50-elmo walls with ease out to their 620 range.
5. **Corpse mechanics (`ROCKTEETH` vs `ROCKTEETHX`):** When destroyed, T1 DT leaves `ROCKTEETH` with `blocking = false`, clearing the tile. However, T2 Fortification Walls leave `ROCKTEETHX`, which has `blocking = true` and **retains 3000 hit points of blocking wreckage**. An enemy force must inflict 11,900 total damage (8900 + 3000) or bring reclaim nanolaths before a single tile can be traversed.
6. **No repairs, instant demolition (`repairable = false`, `selfdestructcountdown = 1`):** Fortifications cannot be repaired by nanolaths or constructors (`repairable = false`). Instead, both DT and walls possess `selfdestructcountdown = 1`: an AI-controlled tooth can be self-destructed in exactly 1.0 second, allowing immediate opening of corridors for friendly counter-pushes without waiting for reclaim orders.

#### Six Core Placement Doctrines

##### 1. The Turret Cage (Anti-Raider / Anti-Bomb Rings)
* **Problem:** Light and medium defensive turrets (LLTs, Gauss, Beamers, Sentinels, HLTs) are vulnerable to fast raider swarms circling into point-blank blind spots, or crawling suicide bombs (Roaches `corroach`, Ticks `cortick`, Skuttles `armskutt`, Spiders) detonating directly against the turret hull.
* **Doctrine:** Build a tight semi-circle or ring of 4–6 Dragon's Teeth tightly hugging the front and flanks of the turret (leaving the rear open for repair nanolaths or builder access).
* **Tactical Effect:**
  * Fast raiders cannot body-block or close into minimum range; they are held at optimal turret weapon range.
  * Suicide bombs detonate on the 2800 HP teeth. The splash damage (Roach AoE 256, 1250 damage) is completely absorbed by the teeth, leaving the 800–1200 HP turret unharmed.
  * Direct-fire weapons fire cleanly over the 22-elmo teeth.

##### 2. The Chevron Funnel ("The Kill Box")
* **Problem:** Continuous solid walls stretched across an open corridor or plain are passive, brittle, and invite enemy standoff artillery, or cause the enemy AI to mass up and punch a single hole.
* **Doctrine:** Form a Chevron (V-shape) pointing back toward friendly lines with a 2- to 3-unit-wide opening at the vertex. Defensive turrets and heavy fire-support units are anchored in a concave arc facing down the throat of the opening.
* **Tactical Effect:**
  * Engine pathfinding (`QFlow` / potential field pathfinder) prioritizes open paths over attacking static barriers. Incoming assault columns naturally steer into the funnel opening rather than attacking the 2800 HP teeth.
  * The funnel physically compresses wide enemy formations into a narrow 2-unit column.
  * Lanchester's Square Law is artificially enforced: while only the front 1–2 enemy units can bring weapons to bear, the defender's entire concave line of turrets and skirmishers focuses combined DPS on the lead units as they emerge from the chokepoint.

##### 3. Ramp and Ridge Sealing
* **Problem:** Maps with verticality often have narrow access ramps or side trails that allow raiders to flank high-ground expansions or main bases.
* **Doctrine:** Deploy 2–4 Dragon's Teeth across the lip of the ramp. With `maxslope = 64`, teeth adhere to the steep crest where normal defensive structures cannot be queued.
* **Tactical Effect:** Permanently closes the flank with under 32 metal and 4 seconds of builder time, completely freeing up mobile combat groups to concentrate on main combat lanes.

##### 4. Frontline Shield Anchoring (`exterior = true` Integration)
* **Problem:** As detailed in the shield doctrine, mobile area shields (`armgate`, `corgate`, `leggatet3`) feature `exterior = true`. Plasma projectiles cannot enter from outside, but mobile enemy units can simply walk straight through the bubble perimeter and engage high-value assets inside.
* **Doctrine:** Lay a continuous or slotted DT barrier 250–350 elmos ahead of the shield emitter (along the forward perimeter of the 600-elmo bubble).
* **Tactical Effect:** Enemy assault units are stopped at the physical teeth right inside the protective zone of the shield. Friendly turrets behind the teeth shoot outward through the bubble with impunity, while enemy return fire and standoff artillery detonate harmlessly against the shield.

##### 5. Anti-Heavy Vehicle Porcupine Belts (Staggered Checkerboards)
* **Problem:** Heavy tank pushes (Stouts, Reapers, Goliaths, Bulls) possess high burst damage and high health, easily overpowering light defenses in open field maneuvers.
* **Doctrine:** Lay a staggered, checkerboard array of Dragon's Teeth with 1-tile gaps between teeth.
* **Tactical Effect:**
  * Small friendly bots (Pawns, Peewees, Rockos, Hammers) and light scouts can fluidly navigate between the teeth.
  * Large-chassis heavy vehicles (footprint 3x3 or larger) cannot fit through the 1-tile gaps. Heavy vehicles suffer severe pathing collision locks, turning delays, and traffic jams, remaining stranded under fire from friendly artillery, rocketeers, and skirmishers.

##### 6. The Medium / Heavy Laser Bastion (The ~300-Metal Mid-Game Bunker)
* **Problem:** Medium laser towers (`armbeamer` / `corhllt`) deliver exceptional, continuous anti-swarm/anti-raider DPS (266–321 DPS, 490 range), but their low hull durability (1430–1670 HP) makes them vulnerable to being overwhelmed by medium armor pushes or picked off by focus fire.
* **Doctrine:** Form a shallow 3-segment frontal wall of T2 Fortification Walls (`armfort` / `corfort` / `legforti`) positioned immediately in front of a T1 Medium Laser Tower or Heavy Laser Tower (`armhlt` / `corhlt`).
* **Tactical Effect:**
  * **Asymmetrical Durability for Metal:** 3 T2 wall segments cost 120 metal ($3 \times 40\text{ m}$) and provide **26,700 HP** ($3 \times 8900\text{ HP}$). Factoring in the blocking `ROCKTEETHX` wreckage ($3 \times 3000\text{ HP} = 9000\text{ HP}$), an attacking force must inflict **35,700 total damage** or bring dedicated reclaim units to breach the barrier.
  * **Complete Package Cost:** Turret (190–195 m) + 3 walls (120 m) = **~310–315 metal total**—comparable to the cost of a single light combat vehicle or ~3 LLTs, but with nearly $40\times$ the effective defensive durability.
  * **Ballistic Clearance:** Because `armbeamer`'s emitter perches at Y = 79.4 elmos and `corhllt`'s upper turret reaches Y = 89.8 elmos, both comfortably fire over the 50-elmo wall on flat ground. Downward ground interception occurs only ~38 elmos from the wall face (~22 elmos for typical bot/tank hull heights), leaving virtually zero actionable deadzone for enemy assault units.
  * **Pathing Dilemma:** Attackers must either slowly grind through 35k HP under constant, point-blank 266–321 DPS laser fire, or attempt to flank around the wall wings, exposing their sides to the turret's full 490-range firing envelope.

#### Operational Rules for AI Construction and Combat

1. **Self-Destruct Corridor Clearing (`selfdestructcountdown = 1`):**
   * Before launching a major counter-offensive through a fortified zone, the AI must not wait to reclaim friendly teeth.
   * Visigoth identifies the 2–3 teeth obstructing the planned departure corridor and issues immediate `self_d` commands. Within 1.0 second flat, a clean breakthrough lane opens for friendly armor.
2. **Combat Replacement over Repair (`repairable = false`):**
   * Nanolaths cannot repair damaged teeth. Constructors must not be tasked with repairing DT.
   * When a tooth falls below 20% health during a lull in combat, the AI should self-destruct the weakened tooth and queue an immediate replacement.
3. **Line-of-Sight & Ballistic Clearing for T2 Walls:**
   * **Do NOT use T2 walls directly in front of flat-ground Light Laser Towers (LLTs):** LLT weapon flares sit at Y = 62.9–64.4 elmos, yielding only 11–14 elmos clearance over 50-elmo walls. This induces a ~100-elmo forward deadzone where low-chassis raiders cannot be targeted.
   * **DO pair T2 walls with T1 Medium and Heavy Laser Towers (`armbeamer`, `corhllt`, `armhlt`, `corhlt`):** Elevated flares (Y = 79.0–89.8 elmos) provide 29–40 elmos of clearance over 50-elmo walls, allowing clean direct fire across their effective engagement envelopes.
   * **Reserve continuous T2 wall perimeters for:**
     - Medium/Heavy laser bastions (the 3-wall frontal bunker).
     - Frontlines supporting high-arc ballistic units (plasma artillery, mortars, Thugs, Wolverines, Pitbulls).
     - Rear-echelon asset protection (protecting anti-nuke silos, fusion reactors, and energy storage from long-range snipers and perimeter explosions).


### Nukes and anti-nuke

Verified numbers (Armada, with Cortex `corsilo`/`corfmd` and Legion equivalents operating under identical Starburst flight, interception coverage, and 2-second reload throttling):

| | Metal | Energy | Per shot | Stockpile time | Notes |
|---|---|---|---|---|---|
| `armsilo` / `corsilo` / `legsilo` (nuke) | 8100 | 90000 | 1000 m + 125000 e | 120 s | AoE 1280, range 72000 (global), Starburst (`weapontimer = 5.5 s`, accel 100, max vel 1600) |
| `armamd` / `corfmd` / `legabm` (anti-nuke) | 1500 | 38000 | 150 m + 7500 e | 90 s | **coverage radius 2000**, `stockpilelimit = 20`, **`reloadtime = 2 s`**, `interceptSolo = true` |

Anti-nuke coverage fails in five distinct ways, each requiring different tactical handling:

* **Coverage gaps (seams).** Interception only applies to impacts inside a 2000-elmo radius. This is the common failure
  and the cheapest one to exploit: the AI must maintain a coverage map of enemy anti-nuke radii and target high-value
  structures sitting in seams between bubbles. Defensively, overlapping bubbles both eliminate unshielded seams and
  provide necessary coverage depth over high-value assets.
* **Perimeter blast penetration (AoE boundary clipping).** Interception is triggered strictly by the incoming
  warhead's targeted ground impact coordinates: an ABM fires if and only if the impact point falls inside its
  `coverage = 2000` elmos radius. However, nuclear warheads have a massive blast radius (`AoE = 1280` elmos). If an
  attacker targets ground just outside the ABM umbrella ($D \approx 2001$ elmos from the silo), **the ABM does not
  fire**, but the detonation's 1280-elmo blast wave washes deep across the perimeter. Consequently, the true "hard-immune"
  safe radius of a single ABM against un-intercepted boundary detonations is not 2000 elmos, but only:

  $$R_{\text{safe}} = R_{\text{coverage}} - R_{\text{AoE}} = 2000 - 1280 = 720\text{ elmos}$$

  Any structure sitting in the 1280-elmo outer band (between 720 and 2000 elmos from the silo) is vulnerable to outside-the-bubble
  splash damage without ever provoking an interceptor launch.
  * **Offensively (boundary sniping):** If scouting finds enemy fusion reactors, energy converters, or tech labs placed
    near the outer perimeter of an ABM circle ($D > 720$ elmos), do not waste an alpha strike trying to break the silo.
    Ground-target a position immediately outside the 2000-elmo boundary adjacent to the target: the ABM will stand down
    while the splash damage wipes the asset or triggers energy chain detonations.
  * **Defensively (inward safety erosion):** Core infrastructure must be concentrated within $R_{\text{safe}} \le 720$
    elmos of an ABM, or protected by overlapping bubbles that push the exterior interception perimeter $\ge 1280$ elmos
    past all critical structures. Coverage maps cannot treat the raw 2000-elmo circle as uniformly safe; they must erode
    exterior boundaries inward by $R_{\text{AoE}} = 1280$ elmos.
* **Out-of-plane 3D terrain clipping (Low-elevation aim exploit).** RecoilEngine's ABM interception logic evaluates range
  strictly on the flat horizontal $XZ$ plane against the missile's *commanded target coordinate* $\vec{T} = (x_T, y_T, z_T)$:
  an ABM engages if and only if $\sqrt{(x_T - x_{\text{ABM}})^2 + (z_T - z_{\text{ABM}})^2} \le 2000$ elmos. However,
  nuclear warheads fly in full 3D: Starburst launchers boost vertically, cruise at high altitude, and dive along an
  inclined trajectory toward $\vec{T}$. If an attacker selects a target coordinate at a low elevation (a trench, crater,
  river valley, cliff base, or sea level) situated just beyond the 2000-elmo boundary ($D_{XZ} > 2000$), **the ABM treats
  the missile as out-of-range and stands down**. If the defender's base sits on elevated terrain (a plateau, ridge, or
  hill) *inside* the 2000-elmo perimeter along that incoming approach corridor, the diving missile physically collides
  with the high ground or elevated structures (`Ground::GetHeight` / hitboxes) **before ever reaching $\vec{T}$**.
  The result: **the nuke detonates physically inside the ABM's coverage radius with zero interceptor opposition.**
  * **Offensively (terrain clipping / low-point aiming):** When attacking an enemy base on elevated ground, trace the
    incoming trajectory vector from our silo through the enemy's high-ground assets to where the terrain drops off into
    low ground just beyond the enemy ABM's 2000-elmo radius. Ground-target that low spot: the ABM will not engage because
    the commanded target is out of range, but the missile clips the elevated base along its terminal descent, destroying
    the target un-intercepted.
  * **Defensively (topography-aware siting & 3D ray-casting):** Defenses situated on high ground overlooking depressions
    or water are critically vulnerable to terrain clipping. ABMs must be pushed forward toward cliff and slope edges so
    their 2000-elmo horizontal envelope extends deep into adjacent lowlands. In coverage map calculations, the AI must
    not treat coverage as a flat 2D disc; it must cast rays along plausible enemy incoming azimuths across the 3D heightmap
    to detect unshielded low-ground aim vectors that intersect elevated friendly assets.
* **Magazine exhaustion.** Each interception consumes one stockpiled interceptor from a magazine capped at 20. One
  anti-nuke replenishes every 90 s (0.67 missiles/min) while one silo fires every 120 s (0.50 missiles/min). A single
  anti-nuke easily out-produces a single silo indefinitely. Draining a full 20-missile magazine through slow attrition is
  grindingly inefficient ("exhausting the ABM silo sucks" — donating 1000 metal and 125000 energy per shot for minimal
  progress). However, if an opponent builds two or more silos ($\ge 1.0$ missile/min), a single ABM falls into a
  permanent production deficit and will eventually starve. Overlapping ABM silos scale stockpile production in parallel
  (two ABMs replenish one interceptor every 45 s, three every 30 s), outpacing multi-silo enemy economies.
* **Burst-fire rate saturation (ABM reload throttling).** The practical way to break an anti-nuke umbrella without
  relying on placement mistakes or waiting to drain a 20-missile stockpile is burst-firing through it. Even if an ABM
  silo has a full 20/20 magazine, it is physically rate-limited by its weapon cycle: `reloadtime = 2` seconds per
  interceptor launch. Because `interceptSolo = true`, each interceptor locks onto one incoming warhead, and the silo
  must wait its 2-second reload before launching at the next one. When multiple nuke silos launch simultaneously at the
  same target, the incoming missiles arrive in a tight cluster. The ABM silo cannot dump its magazine; it can only
  launch as many interceptors as fit into the nuke's time of flight:

  $$N_{\text{intercept}} \approx \left\lfloor \frac{T_{\text{flight}}(D)}{t_{\text{reload}}} \right\rfloor$$

  where $t_{\text{reload}} = 2.0\text{ s}$ (plus initial lock/aim latency) and $T_{\text{flight}}(D)$ is the missile's
  total flight time over launcher-to-target distance $D$ (a 5.5 s vertical boost phase followed by acceleration at
  100 elmos/s² toward the target up to 1600 elmos/s). If the simultaneous salvo size exceeds $N_{\text{intercept}}$,
  the ABM runs out of time rather than ammunition, and the surplus warheads penetrate to destroy the target and the ABM.

  **Distance-based silo scaling & the $N+1$ offensive doctrine:**
  Human players routinely win games by exploiting the single-ABM reload throttle: they calculate (or estimate) the
  interception cap $N_{\text{intercept}}$ for the map distance and construct **$N+1$ nuke silos**. When launched as a
  synchronized alpha strike, $N$ warheads are intercepted and the 1 penetrating warhead obliterates the target base and
  the lone ABM silo itself, permanently popping the defensive umbrella for subsequent strikes.
  * **Rule of thumb (baseline): seven silos.** At typical mid-to-long map engagement distances (~8,000–12,000 elmos,
    total flight time ~14–16 seconds), an ABM silo can cycle roughly 6 to 7 interceptors before impact. A synchronized
    salvo from **7–8 silos** is the standard threshold to overwhelm a single ABM site on the first volley.
  * **Forward / closer silos: ~4–5 silos.** If silos are built closer to the front (~4,000–6,000 elmos), flight time
    drops to ~10–12 seconds. The ABM has time for only 4–5 launches before impact, dramatically reducing the silo count
    required to punch through.
  * **Far backline / large maps: ~8–11+ silos.** Across massive maps (e.g. 16,000+ elmos), flight time extends to
    20–24+ seconds, allowing the ABM to cycle 8–10+ interceptors out of its stockpile. Overwhelming a single ABM requires
    scaling the salvo up or staging silos further forward.

  **Defensive counterpart — ABM clustering as essential redundancy:**
  This arithmetic dictates that high-value areas cannot rely on a single anti-nuke site regardless of its stockpile count.
  Overlap is **fundamental redundancy** in three distinct ways:
  1. **Alpha strike resistance:** Clustering $K$ overlapping ABM silos multiplies the instantaneous intercept rate
     to $K / t_{\text{reload}}$ (two silos launch one interceptor every 1.0 s, three every 0.67 s), scaling total
     intercepts during flight to $\sum N_{\text{intercept}} = K \times N_{\text{intercept}}$. Beating a 2-ABM cluster
     requires an attacker to field $(2N) + 1$ silos (typically 13–15 silos at mid range), which is economically
     unviable compared to the defender's tiny 1500 metal investment.
  2. **Physical knockout redundancy:** A single ABM is a catastrophic single point of failure. It can be sniped or
     neutralized by non-nuke threats that ignore anti-nukes entirely — un-interceptable tactical/EMP missiles (Cortron/EMP),
     T3 long-range plasma artillery (Bertha/Intimidator), stealth bomber runs, or commando infiltrations. Spaced,
     overlapping ABMs ensure that losing one launcher does not leave the core base completely defenseless.
  3. **Stockpile replenishment throughput:** As noted above, parallel ABMs produce 2–3x more interceptors per minute,
     preventing multi-silo enemy economies from draining stockpiles over time.

Both directions follow from that arithmetic:
* **Offensively:** A nuke salvo is worth launching when:
  1. The target sits in a coverage seam;
  2. A high-value target sits in the outer perimeter ring ($R > R_{\text{coverage}} - R_{\text{AoE}}$) and can be clipped
     by targeting ground just outside the ABM radius without triggering interception;
  3. A high-value target sits on elevated ground whose terminal descent corridor can be clipped by targeting an uncovered
     low-elevation point beyond the enemy ABM radius;
  4. The enemy ABM's magazine is confirmed depleted (observed via scouting);
  5. The lone enemy ABM can be pre-emptively knocked out with tactical/EMP missiles or artillery; or
  6. We can fire a synchronized alpha strike from $N+1$ silos exceeding total overlapping intercept capacity
     ($N_{\text{silos}} > \sum N_{\text{intercept}}$ across all active ABM sites covering the impact zone).
  Firing an undersized salvo into covered ground is donating 1000 metal and 125000 energy per missile. Dedicated scouting
  for enemy silo and anti-nuke construction is required to make this decidable.
* **Defensively:** Build anti-nuke on coverage-gap evidence, and ensure **coverage depth $\ge 2$ (overlapping redundancy)**
  over core infrastructure (fusion plants, factories, Commander). In coverage calculations:
  * Erode exterior boundaries inward by $R_{\text{AoE}} = 1280$ elmos to guarantee assets are safe from boundary splash;
  * Trace 3D terminal descent trajectories across the heightmap to verify that low-elevation points outside the bubble
    cannot clip high-ground assets;
  * Push ABMs toward cliff and slope edges overlooking lower ground; and
  * Add second or third ABMs as soon as enemy silo count threatens $N+1$ burst saturation or multi-silo replenishment
    starvation.
  * Add another ABM for every 10 minutes that have passed after 30 minutes.
  * Prioritize coverage of core base first, but leverage mobile anti-nukes (`armscab` / `cormabm` / `legavantinuke`) for forward coverage of advance staging areas, defensive clusters, and high value targets.

### Tactical and EMP missiles

These are far cheaper than nukes and are the workhorse strategic weapons:

| | Metal | Range | AoE | Stockpile | Effect |
|---|---|---|---|---|---|
| `armemp` | 1600 | 3650 | 312 | 65 s | `paralyzetime = 35` — paralysis, no kill |
| `cortron` | 1200 | 2250 | 380 | 75 s | conventional damage |
| `legavroc` (Boreas) | 1350 | 2500 | 350 | 70 s | heavy tactical rocket / conventional burst |

Both are **not interceptable by anti-nuke** (only the nuke warhead sets `targetable = 1`), which makes them the correct
answer to a defended position that a nuke cannot profitably hit. Their limited range means they are forward
structures: placing one is a commitment to holding ground within ~2250–3650 elmos of the target.

EMP capability (whether via `armemp`, Cortex EMP weapons, or Legion shock/paralysis units) is the enabler for the whole paralysis game: it is the AA-suppression tool in step 3 of a drop, it opens the
window for stealing a stunned unit, and it neutralizes a defensive cluster for 35 seconds without the AI having to out-
damage it. Fire discipline matters — paralysis does not stack usefully past the point of disabling, so the EMP
allocator must stop once a target is stunned and switch to conventional damage, exactly as the fire-control rules
above require.

### The sensor and counter-sensor war

* **Jammers** (`armjamt`, `armveil`, `corjamt`, `corshroud`, `legjam`, `legajam`, mobile `armjam`, `coreter`, `legajamk`, `legavjam`) hide units from enemy radar
  within their radius (450–980 elmos depending on the unit). Building them is not optional at higher levels: they
  decide whether an approach is seen. The AI should place them along its own attack corridors and over forward
  staging, and it must understand the inverse — its own radar picture has holes where enemy jammers are, so *absence*
  of radar contacts in a region that previously had them is itself a detection.
* **Stealth and cloak are different mechanics needing different counters.** `stealth = true` removes a unit from enemy
  *radar* while leaving it visible to LOS; cloak removes it from *LOS* while leaving it on radar. A unit with both is
  invisible until something forces a decloak. This is not a niche case — 96 BAR unit definitions set `stealth`,
  including the `armhawk` fighter, the `armstil` stealth bomber, `armspy`, `armgremlin`, every mine type, and static
  defenses such as `armclaw` and `armferret`. A radar picture is therefore incomplete even inside full radar coverage,
  and "no radar contact" is never proof of an empty approach.
* **The observation layer already models this correctly.** The widget gates every contact on
  `Spring.GetUnitLosState(uid, myAllyTeamID)` and reports `los` / `radar` / `typed` separately
  (`bar_ai_bridge.lua:813`), so a cloaked enemy arrives with no LOS flag, a stealthed one with no radar flag, and a unit
  with both never appears at all. Nothing needs fixing there — but the tactical layer must stop reading an empty
  `enemies` list as an empty map. Sectors we hold coverage over are *unverified*, not clear.
* **Enemy jammer fields cannot be queried, only inferred.** `Spring.IsUnitInJammer` answers only for a unit you already
  have a handle on, returns false whenever the ally team passed owns that unit (`LosHandler.cpp:987`), and is marked
  `//FIXME` in the engine. BAR sets `separateJammers = true` (`modrules.lua:53`), so an enemy jammer hides *their* units
  from *our* radar — and those hidden units are exactly the handles we lack. The absence-of-contacts inference above is
  the only available detector, and it requires knowing where our own radar coverage actually reaches. A radar/LOS
  coverage grid is therefore a hard prerequisite for jammer detection, not a convenience.
* **Our own cloak state is not observable either.** `friendlyUnit` carries no cloak field, so the sidecar cannot tell
  whether a cloaked unit is currently hidden, is paying upkeep, or has been decloaked by proximity. Sustained cloak is
  both an energy commitment and an ambush precondition; both need the flag exposed.
* **Radar shadow.** BAR radar is terrain-obstructed, so low ground behind ridges is naturally invisible. Approach
  routing should prefer it, and defensive radar placement should aim to eliminate it.
* **Juno** (`armjuno` / `corjuno` / `legjuno`, ~640 metal, near-global range, AoE 1400) is a cheap area sweep that specifically
  destroys radar, jammers and minefields. It is the counter to everything in this subsection, and to any AI that
  invests heavily in sensors without expecting it. Both using it and expecting it belong in the plan.
* **Seismic detection** (2000 elmo radius) sees ground movement without LOS or radar, and is not defeated by jammers.
* **Cloak** costs energy continuously (`armspy` / `corspy` / `legaspy`: 15–20 idle / 40–50 moving; commanders 100 / 1000) and breaks within
  `mincloakdistance` of an enemy. Cloaked units cannot be stolen by transports. Sustained cloak is an energy commitment
  the economy layer has to be told about.
* **Decoys** (`armdecom` / `cordecom` / `legdecom` decoy commanders) exist and are cheap. The AI should build them to absorb
  commander-snipe attempts, and should be suspicious of an enemy commander that is somewhere improbable.
* **Capture.** 51 unit definitions can capture, and all commanders (`armcom`, `corcom`, `legcom`) set `cancapture = true`. Capturing beats destroying for
  expensive or irreplaceable targets. Barbarian carries an explicit anti-capture action, which is worth mirroring:
  units being captured need to be rescued or denied.
* **Mines** are laid by minelayers (`armmlv` / `cormlv` / `legmlv`). Barbarian has these commented out of its config entirely, so there is no
  reference behavior to copy — but minefields on chokepoints and expansion approaches are cheap area denial, and the
  Juno counter above is what makes them a real decision rather than a free one.

**The response to a detected hole is vision, not reasoning.** A suspected jammer bubble or stealth approach justifies a `SCOUT_REGION` goal with several cheap units on divergent paths, because one scout walking into a jammed area only proves what it personally bumps into. Once a jammer or radar is actually *seen*, killing it is ordinary target prioritization — `radar_radius` and `jammer_radius` are already in the catalog, so sensor structures can be scored above nearby combat units with no new observation work. Noticing the hole is the hard half; the kill is easy. The same scout stream feeds the stealth case, since LOS is the only thing that reveals a stealthed unit.

### Self-destruct as a dedicated tactical action

BAR exposes self-destruct as an actual unit command, so the sidecar can issue it through the same bridge as movement and attack orders. [BAR self-destruct command](https://www.beyondallreason.info/commands/self-destruct)

However, the controller must inspect current unit definitions rather than assuming every unit behaves alike:

* **Can it self-destruct?** (`canSelfD`)
* **What is its countdown?** (`selfDestructCountdown`, typically 5 seconds for normal units)
* **What are the normal-death and self-destruct explosions?** (`explodeAs` vs `selfDestructAs`)
* **What are their damage and area of effect?** (`damage` per armor type and `areaofeffect` in the respective weapon definitions)
* **What wreck or reclaim value would otherwise remain?** (`corpse` / metal salvage)
* **Is this unit’s loss game-ending?** (e.g. Commander death under game-ending rules)
* **Can nearby units escape during the countdown?** (Clearance distance $\ge \text{speed} \times \text{countdown}$)

#### Self-destruct utility

For each endangered unit, compare:

$$U_{\text{self-destruct}} = \text{expected enemy blast damage} + \text{enemy salvage denied} + \text{enemy resurrection denied} - \text{friendly blast damage} - \text{own recovery forfeited} - \text{own salvage forfeited}$$

against the expected value of retreating, continuing to fight, or dying normally.

#### When self-destruct is appropriate

* The unit is trapped, immobilized, or virtually certain to die.
* Capture or live reclaim is imminent.
* The enemy will control the wreck field.
* The unit’s self-destruct explosion is materially stronger than its normal death.
* It is already close to valuable enemy units.
* It can survive long enough for the countdown to complete.
* Friendly units can leave the blast radius.
* The enemy cannot simply disengage at negligible cost.

It is especially attractive when an expensive unit behind enemy lines cannot escape: self-destruct can convert an inevitable loss into blast damage while denying metal and resurrection opportunities. BAR’s wreck economy makes that denial strategically significant. [BAR reclaim and resurrection guide](https://www.beyondallreason.info/guide/reclaim-resurrect-repair)

#### Safety rules

* Never self-destruct a Commander when its death ends the game.
* Do not self-destruct when friendly-fire losses exceed the gain.
* Do not deny a wreck field that friendly resurrectors or reclaimers can probably secure.
* Do not self-destruct merely because health is low; escape and repair may be much more valuable.
* Account for the enemy moving out of the blast radius during the countdown.
* Limit simultaneous self-destruct orders unless a deliberate chain explosion is beneficial.
* Re-evaluate and cancel an armed self-destruct if the engine permits cancellation and the tactical situation changes.
* Use a substantial decision margin so small sensor fluctuations do not arm and cancel units repeatedly.

## A practical tactical state machine

Each controlled group can use the same basic lifecycle:

```mermaid
stateDiagram-v2
    [*] --> Assemble
    Assemble --> Approach: Cohesive
    Approach --> Deploy: Contact likely
    Deploy --> Engage: Favorable
    Deploy --> Hold: Unfavorable
    Engage --> Pursue: Enemy breaks
    Engage --> Retreat: Trade worsens
    Pursue --> Regroup: Leash reached
    Retreat --> Regroup: Safe anchor
    Hold --> Engage: Advantage gained
    Regroup --> Approach: Ready
```

The Commander should provide only:

* objective;
* acceptable risk;
* time pressure;
* retreat anchor;
* priority targets;
* forces allocated.

The tactical controller should independently choose formation, spacing, targets, movement, pursuit, retreat, and support actions. An LLM should not decide individual unit orders in real time. The one-second snapshot cadence makes that structural rather than stylistic: nothing outside the widget can react at shot granularity anyway.

This is the architectural change the rest of the document depends on. Managers today re-derive everything from the world state each tick — `plan()` takes the world and returns orders with almost no memory — so no behavior spanning multiple ticks can be expressed. The `ArmyGroup` dataclass in `army_manager.py` already has `stance` and `last_issued_frame` fields and is barely used; it is the natural home for this lifecycle. Build it before the behaviors that assume it, because kiting, layering, focus fire, retreat and sequenced softening all mutate the same state and will fight each other as independent rules.

One existing detail will need replacing rather than extending: `_should_reissue` is built around a single shared destination with a 400-elmo retarget threshold. Per-slot formations need per-slot tolerance, or the group either spams orders every tick or never corrects drift.

### Operational commitment vs. tactical movement

The fix is to separate tactical movement from operational commitment. A unit backing up to kite is not the same thing as the army abandoning its attack. The current AI likely keeps recalculating “fight or retreat?” from the immediate local position, so normal breakthrough losses cause it to reverse just when the strategic value of advancing has increased.

### Commitment-aware attack state machine

While the baseline group lifecycle tracks general deployment stances, an active offensive or breach operation requires a commitment-aware attack state machine:

```mermaid
stateDiagram-v2
    [*] --> Staging
    Staging --> Breaching: Attack begins
    Breaching --> Exploiting: Corridor opens
    Breaching --> Withdraw: Breach fails
    Exploiting --> Consolidating: Objective reached
    Exploiting --> Withdraw: Catastrophic trigger
    Consolidating --> Exploiting: Next target exposed
    Consolidating --> Withdraw: Counterattack dominates
```

Each attack should carry an explicit plan:

```yaml
objective: destroy production behind this defensive line
attack_axis: selected corridor through the line
acceptable_losses: 45% of committed value
exploit_targets: artillery → factories → economy
retreat_anchor: friendly defensive position
commit_until: breach resolved or abort condition reached
reserve: units withheld for interception/reinforcement
```

#### 1. Recognize a breakthrough as an event

The controller should declare a breakthrough when some combination of these becomes true:

* Defensive weapon coverage across the attack axis falls substantially.
* A traversable corridor exists through the defensive line.
* The group’s screen has crossed the former defense position.
* Important counters—artillery, anti-swarm, AA, or anti-heavy weapons—have been destroyed.
* Valuable targets behind the line are reachable before enemy reinforcements arrive.
* Enemy units are retreating or no longer maintaining a coherent front.

This event must be remembered. It should not disappear because one enemy unit briefly enters sensor range.

#### 2. Switch objectives after the breach

During **BREACHING**, the AI’s goal is to win the local fight. During **EXPLOITING**, its goal becomes reaching and damaging what the defense was protecting.

Target priority should change accordingly:

1. Units that can stop the exploitation.
2. Enemy artillery and reinforcements.
3. Factories and valuable constructors.
4. Energy infrastructure and extractors.
5. Radar, jammers, and other enablers.
6. Fleeing units only when they are easy kills or still dangerous.

The army should not chase a cheap raider sideways while the enemy’s fusion, factory, or artillery line is directly ahead.

#### 3. Give attacks hysteresis

Do not use one threshold for both advancing and retreating. For example:

* Begin an attack when estimated success is above 65%.
* Continue an existing attack unless it falls below 35%.
* Require the unfavorable condition to persist for several seconds.
* After a breakthrough, impose a short exploitation commitment window.

Those numbers are starting points, not final balance. The important properties are different enter/exit thresholds, persistence, and memory.

#### 4. Recalculate the value of the new position

Destroying a defensive line changes the calculation. The AI must immediately remove destroyed defenses from its threat map and include the newly accessible targets.

Compare:

$$U_{\text{push}} = \text{reachable target value} + \text{production disrupted} + \text{territory gained} + \text{wreck field secured} - \text{expected additional losses} - \text{counterattack risk}$$

against:

$$U_{\text{retreat}} = \text{surviving force preserved} - \text{breach forfeited} - \text{enemy salvage gained} - \text{enemy rebuilding opportunity}$$

This is not “continue because we already paid for the attack.” That would be sunk-cost reasoning. It is “continue because destroying the defenses has made the next thirty seconds unusually valuable.”

#### 5. Separate group retreat from individual survival

During an exploitation:

* Damaged valuable units may peel off for repair.
* Skirmishers may backstep while firing.
* Artillery may reposition.
* Screens may rotate.
* Stragglers may regroup.

None of those should change the army’s operational state from **EXPLOITING** to **WITHDRAW**. Only the group controller can do that.

#### 6. Use explicit catastrophic abort conditions

Commitment must not become suicidal rigidity. Abort exploitation when:

* The force can no longer damage its intended targets.
* A previously unseen counter makes the matchup decisively unfavorable.
* The retreat corridor is about to close.
* Enemy reinforcements will arrive before meaningful damage can be done.
* The screen collapses and irreplaceable support units are exposed.
* Commander survival or another game-ending condition is threatened.
* The target has already been evacuated and no worthwhile follow-on target exists.

This yields an AI that is persistent but not blindly aggressive.

## Coordinated maneuver — operations involving more than one group

Everything above this point describes a single force acting on a single axis. Pincers, flanks and feints are a different class of behavior: several groups acting on a shared clock against a shared objective, where the value comes from the *relationship* between their actions rather than from any one of them. A flank that arrives late is a piecemeal attack. A feint that is not followed up is a donated probe.

Two structural facts make this an architectural change rather than another rule:

* **Only one goal per kind is visible.** `GoalBoard` physically stores a tuple, but every consumer reads through `of(kind)`, which returns the first match, and `_since` is keyed by kind alone. A pincer is two concurrent `ASSAULT_REGION` goals on different sectors; a feint is a deliberately weak one plus a real one. Neither is currently sayable in a form a manager would ever see.
* **The army groups are dead scaffolding.** `ArmyManager.groups` (`main`, `defense`, `scout`) is assigned once and never read. `plan()` works on one flat unit list plus raiders, and `_destination` returns a single point and stance for the whole body.

The one working precedent is `_plan_raids`, which already sends units to several separate destinations at once, tracks per-unit assignments, and refuses to commit so many that home is left empty. That bookkeeping is most of what a maneuver needs; what it lacks is a shared clock and a trigger.

### The operation object

An operation names the axes and the condition that ties them together:

```yaml
objective: destroy production behind the northern line
axes:
  - name: fixing
    role: feint            # fixing | main | flank | reserve
    force: 25% of committed value
    sector: [2, 5]
    commit_until: enemy QRF observed committing, or 45s elapsed
  - name: main
    role: main
    force: 60%
    sector: [5, 5]
    trigger: fixing axis confirms the pull
  - name: reserve
    role: reserve
    force: 15%
    release_on: main axis breakthrough, or either axis withdrawing
abort_if: pull not confirmed, or main axis unassembled when the trigger fires
```

Axis roles matter because they carry different retreat rules. A fixing force is *supposed* to survive and disengage — it has done its job the moment the enemy reacts, and pressing on converts a successful feint into a lost detachment. A main axis holds under the ordinary commitment rules above. A reserve is not committed at all until a named condition fires, which is the part every weak AI gets wrong by having no uncommitted units left when the fight turns.

### The four patterns

| Pattern | Structure | Fails when |
|---|---|---|
| **Flank** | One group fixes the enemy frontally while a faster group reaches artillery, the retreat corridor, or economy behind them | The flanking group is slower than assumed, arrives alone, and is destroyed separately |
| **Pincer** | Two groups converge on one objective from divergent approach vectors, arriving together | Arrival is not synchronized; the enemy defeats each in turn from a central position |
| **Feint and commit** | A probe pulls a mobile defender off its post; the main force strikes the position it left | The pull is assumed rather than observed, and the army has split against an opponent who never moved |
| **Reserve commitment** | Force withheld from initial contact, released on breakthrough or collapse | Everything is committed at contact, so there is nothing to exploit or cover a withdrawal with |

Flank and pincer are geometry problems, and the existing `MapGraph` already supplies what they need — `find_lanes` enumerates genuinely distinct approach routes and `path_distance` gives real overland travel time rather than straight-line distance. Synchronized arrival is then the same staging problem as pacing a mixed-speed group: compute each axis's arrival time from path distance and its slowest member, stage the early axis short of contact, and release both against the later arrival. Do not start a pincer whose two halves cannot be made to arrive within a tolerance of each other; run it as a single-axis attack instead.

### The enemy-reaction detector

Feints are the one pattern that cannot be built from geometry, because success is defined by something the *enemy* does. This needs a detector that does not exist anywhere yet:

* **What is available.** `EnemyContact` keeps `last_seen_frame`, carries the remembered definition forward, and retains stale contacts with `in_los`/`on_radar` cleared rather than deleting them. `contact_strength` and `enemy_strength_near` already quantify force in a region.
* **What is missing.** There is no trajectory history — only a current position, an LOS-only velocity, and a last-seen frame. Detecting that a defending force *left its post* means the sidecar accumulating its own short per-sector history of remembered enemy strength across snapshots. That is a sidecar structure, not a bridge change, and one snapshot per second is ample for movement at this scale.
* **The test.** Enemy strength in the sector the probe is attacking rises, *and* strength in the sector the main axis will hit falls, by more than the noise of contacts decaying out of LOS. Both halves are required. A rise at the probe alone may just be what was always garrisoned there.
* **The honest failure mode.** Under fog you will frequently observe neither half, because the defender moved through territory you have no coverage over. Absence of a confirmed pull must read as *abort*, not as *proceed*. Treating unconfirmed as confirmed is strictly worse than never feinting — it splits the army on an assumption.

This is also where a feint pays for scouting that would otherwise be hard to justify: the probe axis itself generates the LOS that confirms or refutes the pull, and a cheap observer watching the *target* sector is what detects the departure.

### Sequencing

Coordinated maneuver sits on top of nearly everything else in this document and should be built last among the core behaviors. It is several instances of the group lifecycle machine sharing a clock, so it needs that machine, threat-weighted routing, arrival synchronization and group withdrawal to already work. Attempted earlier, it produces an army split into halves that each fight badly.

## Recommended implementation order

Three items jump the queue because the groundwork already exists and they are wiring rather than new systems:

* [ ] Raise `max_orders` and add per-manager order budgeting — a prerequisite for every per-unit behavior below, and silent truncation today
* [ ] Threat-weighted route selection over the existing `MapGraph` chokepoints, lanes and A\*, replacing straight-line movement
* [ ] The group lifecycle state machine on `ArmyGroup`, since the items below assume multi-tick state

Then:

* [ ] Cohesion, straggler handling, and pursuit leash
* [ ] Target scoring and overkill prevention
* [ ] Engagement estimator and early retreat
* [ ] Range control and basic kiting
* [ ] Screened gunline and concave formations
* [ ] Threat-sensitive spreading and regrouping
* [ ] Damaged-unit rotation and repair triage
* [ ] Raider targeting, escape planning, and interception
* [ ] Spotter, artillery, and AA coordination
* [ ] Resurrection, reclaim, and wreck denial
* [ ] Concurrent same-kind goals and live army groups — the two structural prerequisites for any multi-group operation
* [ ] Reserve commitment: withhold force from initial contact, release on a named condition
* [ ] Flank and pincer, using `find_lanes` for divergent approaches and `path_distance` for synchronized arrival
* [ ] Enemy-reaction detection, then feint-and-commit on top of it
* [ ] Cloak, suicide, and naval specialists

The three prerequisites plus the first six items in that second list are the real tactical MVP. If they work, even ordinary unit compositions should visibly fight better. The specialized behaviors add BAR expertise afterward.

The BAR-specific systems come last, and in this order — each depends on the one before it:

* [ ] **The scout stream and evasive micro.** Out of order on purpose: it is T1, it needs no new order type, and it is the one behavior
  that works *with* the shared-destination blob and the 64-order cap instead of against them. Two pieces — an
  emplacement-vulnerability score from reload and splash in the catalog, and a spotter role that loiters in LOS rather
  than raiding — plus shift-queued lateral waypoints for high-agility units (Ticks, Bedbugs) to break ballistic lead calculations.
* [ ] **Anti-nuke and shield coverage maps.** Purely defensive, no new order types, and the cheapest of these to build:
  for anti-nuke, a radius query over own structures answering "what of mine is uncovered," applying an inward safety erosion of
  $R_{\text{AoE}} = 1280$ elmos along exterior perimeter edges, ray-casting 3D terrain descent corridors to detect low-point
  elevation clipping into high-ground bases, and calculating coverage depth (flagging single-ABM failure points against
  enemy $N+1$ alpha strikes); for shields, evaluating frontline chokepoints and defensive bastions to cover the combat line
  while screening high-value forward support assets (nano turrets, EMP launchers, Annihilators) and triage pockets.
  Also the first thing that stops a game being lost to a single missile or sustained artillery poke.
* [ ] **Defense against unit theft.** Paralysis of a high-value own unit becomes a top-priority emergency, and any
  enemy transport near one becomes the top AA target. Needs no new capability, only a priority rule — and the cost of
  omitting it is losing outright.
* [ ] **Jammer, radar-shadow and seismic awareness**, including treating the disappearance of known radar contacts as
  a detection rather than an absence.
* [ ] **Tactical and EMP missile employment.** Forward structures, un-interceptable, and the enabler for both
  operations below. EMP fire discipline reuses the overkill-prevention allocator from the MVP list.
* [ ] **Air-drop operations**, as a multi-stage plan with scout-ahead, suppression tasked to other groups, verification
  and abort at each stage. This is the first behavior that must *issue goals to other groups and wait on them*, so it
  should not be attempted until the group lifecycle state machine is solid.
* [ ] **Bomber strike planning with ingress and egress corridors.** Vector-optimization over the AA threat field that
  approaches targets along low-threat angles and routes the post-drop overshoot turning circle away from flak and defenses.
* [ ] **Offensive theft of stunned units**, which is the drop planner retargeted from a position to a unit.
* [ ] **Nuke employment**, gated on coverage seams, magazine exhaustion, or distance-calculated burst-fire saturation —
  the least value per metal of anything here, and the easiest to waste.
* [ ] **Juno, mines, decoys, and capture**, as the long tail.

Two constraints from the bridge section apply specifically to these. Every transport carries one unit, so an air drop
spends one order per transport per leg on top of escort and suppression orders — it is one of the heaviest consumers of
the `max_orders` budget in the whole document, and cannot be prototyped before that cap is raised. And a drop's
scout → suppress → verify → commit sequence spans many seconds, which the 1 Hz snapshot rate handles comfortably; the
timing that is genuinely tight is the paralysis window for stealing a stunned unit, where the transport must already be
in position before the EMP lands rather than being dispatched in response to it.

A note on sequencing against the wider project: most of these are T2-and-later systems, and the roadmap does not reach
T2 transitions until Phase 8. Three are worth building before then. The coverage maps and the theft defense are cheap
and prevent losses rather than create wins. The scout stream is T1 on both ends — it is built from the cheapest units
in the game, and it is aimed at *enemy* T2 defenses, which SimpleAI and Barbarian will field long before we do. The
rest should wait for the game coverage that makes them reachable. Offline tactical unit test suites and scenarios
involving Legion must run with `experimentallegionfaction = 1` to ensure the engine loads the full `leg*` catalog.

### Attack commitment and self-destruct checklist

* [ ] Add attack phases: `STAGING`, `BREACHING`, `EXPLOITING`, `CONSOLIDATING`, `WITHDRAWING`.
* [ ] Distinguish per-unit backstepping from group-level withdrawal.
* [ ] Store destroyed defenses and opened corridors in short-term tactical memory.
* [ ] Assign every breach an exploitation objective behind the defensive line.
* [ ] Add different attack and retreat thresholds with time persistence.
* [ ] Add explicit catastrophic-abort conditions.
* [ ] Prevent distraction by low-value targets outside the attack axis.
* [ ] Let damaged units peel off without dragging the entire formation backward.
* [ ] Parse self-destruct capability, countdown, explosions, and wreck value from BAR’s live unit definitions.
* [ ] Implement denial, blast-enhancement, and capture-prevention self-destruct cases.
* [ ] Add friendly-fire, Commander, recovery, and countdown safety gates.
* [ ] Record every push/retreat and self-destruct decision with its computed alternatives.

### Fortification and obstacle engineering checklist

* [ ] Implement turret-cage placement templates (semi-circle/ring of 4–6 DT around LLTs, Gauss, Beamers, Sentinels) in `build_manager.py` to defeat raider swarms and suicide crawl-bombs.
* [ ] Implement chokepoint and cliff-ramp sealing using DT's extreme slope tolerance (`maxslope = 64`).
* [ ] Implement Chevron / V-funnel placement patterns directing enemy potential-field pathfinding into concentrated defensive kill boxes.
* [ ] Coordinate frontline DT belts with area shield bubbles (placing teeth 250–350 elmos ahead of emitters to solve the `exterior = true` walk-in vulnerability).
* [ ] Implement instant 1-second self-destruct corridor clearing (`selfdestructcountdown = 1`) for friendly counter-attacks and breakthrough surges.
* [ ] Enforce line-of-fire checks: forbid T2 walls (height 50–52 elmos) directly in front of low-profile direct-fire turrets on level ground.
* [ ] Handle non-repairability (`repairable = false`): suppress repair orders on damaged teeth; replace weakened teeth (<20% HP) via self-destruct and rebuild.

### Evaluation metrics and decision logging

* **Breakthrough and exploitation metrics:** Track “value destroyed or territory secured within 30–60 seconds after opening a breach,” paired with an “overextension loss” metric.
* **Self-destruct metrics:** Track net value swung—including denied wreck value—and a regret rate measuring how often the unit could instead have escaped or been recovered.
* **Decision audit trail:** Record every push/retreat and self-destruct decision alongside its computed alternatives to allow post-match review of commitment vs. retreat tradeoffs.

