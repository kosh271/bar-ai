# PracTac-D coordinated ground push

Two allied PracTac-D instances can negotiate either a ground push against a visibly defended economic position or relief of an allied extractor or factory threatened by visible mobile ground units. The relay renders `LOCAL_OVERMATCH` as **ATTACK?** and `ALLY_UNDER_PRESSURE` as **DEFEND?**, with a local map marker and a bot-named chat line. Each side can offer two to five healthy ground combat units from one of up to three existing native attack or raid tasks.

Offers require observed opposition, a contribution from both squads, routes for the committed units, and cover against visible enemies near each home start. A peer can counter once with a revised force or arrival time. Assaults wait for both squads to stage and then aim for a shared contact window. Relief squads depart once both claims are confirmed and use their own interception routes. An observed damage rate can rule out a rescue that would arrive too late. Every committed member needs a route. The contact estimate uses the second member of each squad.

The overlay uses the current packaged PracTac-D DLL and a temporary `UnitControl` handoff. The synced add-on issues the scoped stage and attack orders. Surviving units return to native task assignment when the objective falls or the plan ends. This version runs on one local host with the relay widget loaded.

## Run it

From the mike-bench root, use a new run label each time. The harness requires the pinned Recoil 2026.09.03 engine, `Beyond All Reason test-32159-bd98fc0`, and `Flats and Forests v2.2` in the BAR data directory. Use `--data` for a non-default BAR data path.

```powershell
python data/practac-d-coordination/run.py watch-push --mixed-squads --watch
python data/practac-d-coordination/run.py staged-push
python data/practac-d-coordination/run.py staged-control --mode announce
python data/practac-d-coordination/run.py staged-loss --mode peer-loss
python data/practac-d-coordination/run.py staged-relief --relief
python data/practac-d-coordination/run.py ordinary-2v2 --free-play --minutes 18 --factions Armada Cortex --opening armada-bots
```

`--watch` opens the graphical local match. The staged battle starts four game seconds after load. `--swap` interchanges the allied squad starting positions. `--mixed-squads` stages four Rocketeers and five Stouts against one HLT and one HLLT. Free play defaults to announcement-only and leaves squad control with the ordinary attack tasks. It supports fixed allied starts on Flats and Forests and DWorld. The optional opening preference applies to the staged AI package and favors one bot lab and one vehicle plant.

Each run keeps its isolated AI package, derived game archive, start script, input hashes, native log, event trace, result, and replay under `runs/LABEL`. The game archive is required to view the replay. The replay shows movement and combat. The text event trace records the original coordination messages and game frames.

`campaign.py LABEL` runs five configured pairs, one announcement-only game and one execution game each. The campaign freezes the PracTac-D runtime and profiles, stock opponents, overlay and fixture, and records the actual starting positions and loaded package checksums. Use `--previous campaigns/ROUND/inputs` with the full bundle path to reuse the frozen runtime, profiles, and opponents for another implementation round.

## Mixed-squad witness

Four Rocketeers countered with a later contact estimate and took the support role. They and the five Stouts hit within 1.0 game second of each other and cleared the cluster by 44.8 seconds. The matched announcement-only run took 77.7 seconds. The peer-loss case returned all five surviving Stouts in 38 frames, about 1.3 game seconds, with no coordinated attack order. [Execution](runs/squad-v2-mixed-pass/events.txt) · [Announcements](runs/squad-v2-mixed-control/events.txt) · [Peer loss](runs/squad-v2-recovery/events.txt)

## Two-round panel campaign

Astra 6.3 Medium, Terra High, and Luna High independently reviewed the design, the first ten games, and the second ten games. Each round used the same five scenarios with announcement-only and execution arms. All ten games in each round completed with zero AI script and fixture errors. All ten pairs matched their configured inputs, and both bundles retained the same base runtime, profiles, opponents and fixture. The relief execution arm failed its behavioral witness in each round. The campaign distinguishes engine completion from witness success.

| Evidence | Round 1 | Round 2 |
| --- | --- | --- |
| Staged assault, first contact gap | 0.9 seconds | 0.9 seconds |
| Staged assault, cluster cleared with execution / announcements | 45.4 / 53.2 seconds | 44.6 / 54.1 seconds |
| Staged relief | No roster-linked contact; factory lost at frame 774 | One roster hit at frame 672; factory still lost at frame 774 |
| Ordinary matches | Three offers, zero coordinated launches | Two offers in announcement-only, zero coordinated launches |

Round 2 changed relief to depart immediately after paired authorization. It uses per-unit paths to reachable interception positions, checks for an observable deadline, filters unthreatened assets before evaluating routes, and preserves selected rosters when their native task gains members. The factory fell at frame 774 in both announcement controls as well. All surviving relief units returned to native tasking. The staged assault establishes a working scenario. The ordinary games show opportunities for negotiation, with no evidence of successful coordinated combat. A matched setup can still produce different ordinary trajectories and squad availability. [Round 1 receipts](campaigns/panel-r1/summary.json) · [Round 2 receipts](campaigns/panel-r2/summary.json)

After the second review, the synced controller began rejecting late staging for a plan as soon as it observed the peer's loss. A separate regression run lost the peer at frame 330, rejected the delayed stage, returned all five surviving units at frame 360, and issued no coordinated attack. The mixed assault rerun still recorded both squads hitting inside the advertised window. The scored bundles remain frozen. [Late-stage regression](runs/panel-final-cancel/events.txt) · [Assault regression](runs/panel-final-assault/result.json)

## Original tank-only witness

The coordinated runs cleared the two turrets and three extractors in 39.7 and 40.7 game seconds. The matched announcement-only runs cleared them in 70.5 and 100.9 seconds.

| Start layout | Gap between squads' first damage with coordination | Gap with announcement only | Net witnessed metal at 1:00, coordinated / announcement |
| --- | ---: | ---: | ---: |
| A | 0.23 s | 35.37 s | +885 / −975 |
| B | 0.83 s | 63.17 s | +885 / −495 |

The metric subtracts friendly tank losses from enemy turret and extractor losses by frame 1,800. Both committed squads dealt damage inside the advertised frame window. In the peer-loss fixture, the proposer received all five tanks back under native control and the cancelled operation issued no attack orders. The matched cases use the same seed, game archive, map, and DLL. [A](runs/area-a/events.txt) · [A control](runs/area-control-a/events.txt) · [B](runs/area-b/events.txt) · [B control](runs/area-control-b/events.txt) · [Peer loss](runs/area-stop/events.txt)

The original ordinary 18-minute 2v2 produced no offer because one ally never supplied a supported tank at the sampled frames. [Original squad trace](runs/free-diagnostic/events.txt)

## Ordinary 2v2 observations

Four 18-minute announcement-only games started with the allies on the same side of the map. The recorded openings included vehicle-vehicle, Armada bot-Cortex vehicle, and Cortex bot-Armada vehicle. Both allies reported candidate squads in every game. No game produced an offer. The most common sampled rejections were no available squad at that moment and no visible armed defender near the candidate squad. Some potential departures also failed the home-defense check. Rejection counts are sampled per reason and team, so they describe recurring conditions rather than unique attacks.

The mixed staged result measures the coordination mechanism with an available opportunity. The ordinary matches establish that both bots can supply ground squads using different openings. Ordinary-match combat benefit and graphical presentation still need separate verification. [Flats vehicles](runs/squad-v2-fixed-flats/result.json) · [DWorld vehicles](runs/squad-v2-fixed-world/result.json) · [Armada bots and Cortex vehicles](runs/squad-v2-bot-vehicle/result.json) · [Cortex bots and Armada vehicles](runs/squad-v2-vehicle-bot/result.json)
