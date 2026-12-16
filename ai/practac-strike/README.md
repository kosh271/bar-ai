# PracTac allied air strike

PracTac and PracTac-D can contribute different aircraft to a shared Liche pass. A bot with Liches can propose a strike on a visible core structure and ask for bombers, reconnaissance, or fighters. Allies offer available aircraft. The plan gives each bot a roster to confirm and tells the alliance where to assemble, when the first rockets are expected, which structure the Liches will hit, and why it matters.

The fighters fly in two groups to draw long-range SAMs away from the Liches. Bounded fighter commitments leave a reserve with the donor. The scout follows the first group. The Liches form loose lanes with a shared run-in, stay on hold fire, and receive a direct unit attack on the assigned structure. Once a Liche launches, it takes an exit based on its heading and the known SAM positions. The planner records the rocket, its damage on the assigned target, the target's fate, and surviving Liches at handoff. The bots can use the same aircraft again after return and reload.

The bots confirm the roster before staging. An offer expires when the allies cannot fill the required roles. Losing the scout or the screen before it opens, an unconfirmed assignment, or a participant that stops checking in can end the operation. A participant that declines an assignment or fails to confirm or check in is skipped for 90 game seconds. Combat losses do not incur that cooldown. If the target disappears before the first rocket, the bombers hold while the planner looks for an observed replacement within 850 elmos for up to five game seconds. A replacement increments the plan revision and every assigned bot has to acknowledge it. A strike can retarget once. If a rocket is already away when the target disappears, the remaining bombers break off. Aircraft leases expire and return survivors to normal AI control even after an abort.

An advanced fusion's destruction blast can kill the Liches that destroy it. The proposal calls out that risk and the result reports surviving payload aircraft. For tactical decisions, use the result and physical event trace as well as the target's nominal value.

## Run

The harness uses local copies of the installed Willtest runtime and the packaged PracTac-D runtime for Recoil 2026.09.03. It adds the same AngelScript adapter to both profiles in the isolated run directory. The derived BAR game archive contains the synced planner and LuaUI widget. The stock installations stay available. Current defaults are BAR development build `test-32235-f9206a9` and Flats and Forests v2.2.

```powershell
python ai/practac-strike/run.py baseline
python ai/practac-strike/run.py watch-pass mixed --watch
python ai/practac-strike/run.py ordinary-smoke ordinary
```

The first command runs six staged checks. `mixed` has two PracTac-D bomber teams and one PracTac fighter donor. `reverse` switches the runtimes that supply the air roles. `retarget` removes the original target after the screen starts and reveals a replacement after a short gap. `abort` removes the fighter screen during staging. `lost_target` removes the target in an area with no replacement. `unfilled` leaves the bombers searching for a fighter donor. `ordinary` loads a short 3v3 with standard starts and normal production. A watch run shows the allied chat and map pings in BAR's graphical client.

Run directories in `data/practac-air-strike/LABEL/CASE` include the game archive, replay, hashed match inputs, events, and results. The transcript records delivery through the ally-filtered widget on the local host. Remote-client delivery and full-match effectiveness remain unverified.

## Message interface

A `PTS1` record is a pipe-delimited line, with unit IDs comma-delimited in the roster field. `protocol.lua` decodes the record and renders it in BAR's ally chat. The coordinates use map elmos and the times use game frames at 30 frames per second. Fields are ordered as follows.

```
PTS1|planId|revision|event|frame|senderTeam|targetUnit|targetLabel|targetX|targetZ|deadline|liches|scouts|fighters|scoutsNeeded|fightersNeeded|rocketsReleased|targetHits|reasonCode|roster|stageX|stageZ|impactETA|lichesNeeded|lichesSurviving|lichesCommitted
```

The sender is a team ID. `propose` carries the leader's current offer, remaining needs, and confirmation deadline. `offer` carries the aircraft one allied bot can supply. `commit` publishes the confirmed roster and staging deadline. `ready` publishes the estimated impact time once the screen is ahead and the timed run begins. `retarget` replaces the target within the same plan and increases the revision. `withdraw` tells the alliance when the aircraft turn for home and why. `abort` and `result` close the plan. A zero clock or count can indicate an inapplicable field. The chat shows the relevant fields for each event. The synced planner publishes the records through allied team rule parameters with a rotating 32-record buffer.

The bots advertise their own aircraft through `pts1:pool:unitId,unitId,...`. The planner sends the selected roster, plan ID, and revision through team rule parameters. The adapter hands over that roster, then sends `pts1:claim:planId:revision`. `alive` renews the contribution, `ack` accepts a retarget, and `decline` ends a plan if the assigned aircraft cannot be supplied. The transport checks the AI host, plan revision, and aircraft ownership. A delayed commitment or acknowledgement from an old revision cannot issue orders. The synced planner owns flight orders during the lease. Its targets come from allied line of sight and its attack orders name a single enemy unit.
