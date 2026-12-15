function gadget:GetInfo()
    return { name = "PracTac-D coordination orders", enabled = true, layer = 0 }
end

if not gadgetHandler:IsSyncedCode() then
    return
end

local common = VFS.Include("luarules/utilities/pdc_common.lua")
local squads, controllers, cancelledThrough, failedPlans = {}, {}, {}, {}
local assetDamage = {}
local ready
local announce = tostring(Spring.GetModOptions().pdc_announce) == "1"

function gadget:Initialize()
    Spring.SetGameRulesParam("pdc_api", 1)
end

local function set(team, key, value)
    Spring.SetTeamRulesParam(team, key, value, common.allied)
end

local function outcome(team, id, reason)
    if reason ~= "objective" then
        failedPlans[id] = Spring.GetGameFrame() + 150
    end
    set(team, common.lastPlan, id)
    set(team, common.outcome, reason)
    common.report("release", id, team, reason)
end

local function finish(team, reason)
    local squad = squads[team]
    if not squad then
        return
    end
    squads[team] = nil
    for _, unit in ipairs(squad.units) do
        controllers[unit] = nil
        if Spring.GetUnitTeam(unit) == team and not Spring.GetUnitIsDead(unit) then
            Spring.GiveOrderToUnit(unit, CMD.STOP, {}, {})
        end
    end
    set(team, common.active, 0)
    set(team, common.ready, 0)
    set(team, common.launch, 0)
    set(team, common.contactLow, 0)
    set(team, common.contactHigh, 0)
    outcome(team, squad.id, reason)
end

local function stage(team, ally, id, issued, target, x, z, kind, role, roster)
    local frame = Spring.GetGameFrame()
    if squads[team] or issued > frame or frame - issued >= 90
            or x < 32 or z < 32 or x >= Game.mapSizeX - 32 or z >= Game.mapSizeZ - 32 then
        return
    end
    if id <= (cancelledThrough[team] or 0) or failedPlans[id] then
        return outcome(team, id, "cancelled")
    end
    local group = common.units(team, roster)
    local objective = common.objective(team, ally, target, kind)
    if not group then
        return outcome(team, id, "force_changed")
    end
    if not objective then
        return outcome(team, id, "target_changed")
    end
    if not common.homeCovered(team, ally, group) then
        return outcome(team, id, "home_defense_needed")
    end
    local tx, tz = objective.x, objective.z
    local defenders = objective.defenders
    if kind == "assault" and not common.safePoint(defenders, x, z) then
        return outcome(team, id, "stage_unsafe")
    end
    local units = group.units
    local dx, dz = x - tx, z - tz
    local magnitude = math.max(1, common.distance(x, z, tx, tz))
    local slots = {}
    for index, unit in ipairs(units) do
        local spread = (index - (#units + 1) / 2) * 45
        local sx, sz = x - dz / magnitude * spread, z + dx / magnitude * spread
        local ux, _, uz = Spring.GetUnitPosition(unit)
        local defID = Spring.GetUnitDefID(unit)
        local def = UnitDefs[defID]
        if kind == "assault" and (not Spring.TestMoveOrder(defID, sx, Spring.GetGroundHeight(sx, sz), sz)
                or not common.route(def, ux, uz, sx, sz, 55, defenders)) then
            common.report("route_rejected", id, team, unit)
            return outcome(team, id, "route_rejected")
        end
        slots[unit] = { sx, Spring.GetGroundHeight(sx, sz), sz }
    end
    squads[team] = { id = id, target = target, ally = ally, kind = kind, units = units, role = role, roster = roster,
        x = tx, z = tz, stageX = x, stageZ = z, expires = frame + 1150 }
    for _, unit in ipairs(units) do
        controllers[unit] = team
        if kind == "assault" then
            Spring.GiveOrderToUnit(unit, CMD.MOVE, slots[unit], {})
        else
            -- Claim the position as well as the unit. Old native orders must not
            -- carry the squad away while the peer's claim is in transit.
            Spring.GiveOrderToUnit(unit, CMD.STOP, {}, {})
        end
    end
    set(team, common.active, id)
    set(team, common.ready, 0)
    set(team, common.launch, 0)
    common.report("stage", id, team, #units, x, z, table.concat(units, "/"))
end

local function launch(team, id, peer, contact)
    local a, b = squads[team], squads[peer]
    local frame = Spring.GetGameFrame()
    if team >= peer or not a or not b or a.id ~= id or b.id ~= id or a.ally ~= b.ally
            or a.target ~= b.target or a.kind ~= b.kind or a.depart or b.depart
            or a.role == b.role
            or contact > frame + 900
            or (a.kind == "assault" and (not a.eta or not b.eta
                or contact - math.max(a.eta, b.eta) < frame + 10)) then
        return
    end
    local first, second = common.units(team, a.roster), common.units(peer, b.roster)
    local objective = common.objective(team, a.ally, a.target, a.kind)
    if not first or not second or not objective
            or not common.homeCovered(team, a.ally, first) or not common.homeCovered(peer, a.ally, second) then
        finish(team, "objective_or_peer_changed")
        finish(peer, "objective_or_peer_changed")
        return
    end
    local range, defenders = objective.range or 0, objective.defenders
    if a.kind == "relief" then
        for _, enemy in ipairs(defenders) do
            range = math.max(range, enemy.range)
        end
    end
    if common.strength(first.members, range) + common.strength(second.members, range)
            < common.required(defenders, first, second) then
        finish(team, "insufficient_combined_force")
        finish(peer, "insufficient_combined_force")
        return
    end
    local etaA = ready(team, a, frame, objective)
    local etaB = ready(peer, b, frame, objective)
    if not etaA or not etaB or (a.kind == "assault" and contact - math.max(etaA, etaB) < frame + 10) then
        finish(team, "readiness_changed")
        finish(peer, "readiness_changed")
        return
    end
    a.peer, b.peer = peer, team
    if a.kind == "relief" then
        local earliest, latest = frame + 5 + math.min(etaA, etaB), frame + 5 + math.max(etaA, etaB)
        local deadline = common.reliefDeadline(a.target, frame)
        common.report("relief_forecast", id, team, earliest, latest, deadline or -1)
        if deadline and earliest + 30 >= deadline then
            finish(team, "relief_too_late")
            finish(peer, "relief_too_late")
            return
        end
        a.depart, b.depart = frame + 5, frame + 5
        a.expires, b.expires = latest + 420, latest + 420
        set(team, common.contactLow, math.max(frame, earliest - 75))
        set(team, common.contactHigh, latest + 105)
    else
        a.depart, b.depart = contact - etaA, contact - etaB
        a.expires, b.expires = contact + 540, contact + 540
    end
    set(team, common.launch, contact)
    set(peer, common.launch, contact)
    common.report("launch", id, team, peer, contact, a.depart, b.depart)
end

function gadget:RecvLuaMsg(message, player)
    local owner, body = message:match("^pdc1:(%d+):(.+)$")
    if not owner or #body > 100 then
        return
    end
    if announce then
        return true
    end
    local team = tonumber(owner)
    local aiID, _, host = Spring.GetAIInfo(team)
    local _, _, dead, _, _, ally = Spring.GetTeamInfo(team, false)
    if not aiID or host ~= player or dead then
        return true
    end
    local id, issued, target, x, z, kind, role, roster =
        body:match("^stage:(%d+):(%d+):(%d+):(%d+):(%d+):(%a+):(%a+):([%d,]+)$")
    if id and (role == "push" or role == "support") and (kind == "assault" or kind == "relief") then
        stage(team, ally, tonumber(id), tonumber(issued), tonumber(target), tonumber(x), tonumber(z), kind, role, roster)
        return true
    end
    local frame = Spring.GetGameFrame()
    local peer, contact
    id, issued, peer, contact = body:match("^launch:(%d+):(%d+):(%d+):(%d+)$")
    if id and tonumber(issued) <= frame and frame - tonumber(issued) < 90 then
        launch(team, tonumber(id), tonumber(peer), tonumber(contact))
    else
        id, issued, peer = body:match("^cancel:(%d+):(%d+):(%d+)$")
        if id and tonumber(issued) <= frame and frame - tonumber(issued) < 90 then
            id, peer = tonumber(id), tonumber(peer)
            if team >= peer or not Spring.AreTeamsAllied(team, peer) then
                return true
            end
            cancelledThrough[team] = math.max(id, cancelledThrough[team] or 0)
            cancelledThrough[peer] = math.max(id, cancelledThrough[peer] or 0)
            local a, b = squads[team], squads[peer]
            if a and a.id == id then
                finish(team, "cancelled")
            end
            if b and b.id == id then
                finish(peer, "cancelled")
            end
        end
    end
    return true
end

ready = function(team, squad, frame, objective)
    if squad.kind == "relief" then
        local group = common.units(team, squad.roster)
        local route = group and common.reliefRoute(group, objective, {squad.stageX, squad.stageZ})
        if route and route.eta <= 660 and route.last <= 810 then
            return route.eta, route
        end
        if frame % 90 == 0 then
            common.report("relief_route_wait", squad.id, team, route and route.eta or -1, route and route.last or -1)
        end
        return
    end
    local estimates = {}
    local defenders = objective.defenders
    local tx, tz = objective.x, objective.z
    for _, unit in ipairs(squad.units) do
        local x, _, z = Spring.GetUnitPosition(unit)
        -- A tank can finish its move short of its slot when its squad mates occupy the area.
        -- Readiness depends on the actual footprint, threat and path, regardless of spacing.
        if not x or common.distance(x, z, squad.stageX, squad.stageZ) > 150 then
            if frame % 120 == 0 then
                common.report("waiting", squad.id, team, unit, x or -1, z or -1, squad.stageX, squad.stageZ)
            end
            return
        end
        if not common.safePoint(defenders, x, z) then
            if frame % 120 == 0 then
                common.report("unsafe_stage", squad.id, team, unit)
            end
            return
        end
        local def = UnitDefs[Spring.GetUnitDefID(unit)]
        local _, range = common.fire(def)
        local length = common.route(def, x, z, tx, tz, range * 0.97)
        if not length then
            if frame % 120 == 0 then
                common.report("no_final_route", squad.id, team, unit)
            end
            return
        end
        estimates[#estimates + 1] = math.ceil(length / def.speed * 30) + 18
    end
    table.sort(estimates)
    -- Contact is the first two committed units per squad. Every member must be able to reach it.
    return estimates[2]
end

local function update(team, squad, frame)
    if frame >= squad.expires then
        return finish(team, "lease_expired")
    end
    if not squad.attacking and failedPlans[squad.id] then
        return finish(team, "cancelled")
    end
    if squad.attacking then
        if squad.kind == "relief" then
            local owner = Spring.GetUnitTeam(squad.target)
            if not owner or not Spring.AreTeamsAllied(team, owner) then
                return finish(team, "asset_lost")
            end
            if not common.objective(team, squad.ally, squad.target, squad.kind) then
                return finish(team, "objective")
            end
            local inside = true
            for _, unit in ipairs(squad.units) do
                local x, _, z = Spring.GetUnitPosition(unit)
                if x and common.distance(x, z, squad.x, squad.z) > 1150 then
                    inside = false
                    break
                end
            end
            if squad.insideRelief and not inside then
                return finish(team, "outside_relief_area")
            end
            squad.insideRelief = inside
        else
            local cleared = true
            for _, target in ipairs(squad.targets) do
                if not squad.destroyed[target] then
                    if not common.observed(team, squad.ally, target) then
                        return finish(team, "target_lost")
                    end
                    cleared = false
                end
            end
            if cleared then
                return finish(team, "objective")
            end
        end
        local remaining = 0
        for _, unit in ipairs(squad.units) do
            if Spring.GetUnitTeam(unit) == team and not Spring.GetUnitIsDead(unit) then
                remaining = remaining + 1
            end
        end
        if remaining < math.ceil(#squad.units * 0.5) then
            return finish(team, "force_lost")
        end
        return
    end
    local group = common.units(team, squad.roster)
    if not group then
        return finish(team, "force_changed")
    end
    if (frame % 30 == 0 or (squad.depart and frame >= squad.depart))
            and not common.homeCovered(team, squad.ally, group) then
        return finish(team, "home_defense_needed")
    end
    local objective = common.objective(team, squad.ally, squad.target, squad.kind)
    if squad.kind == "relief" and not objective then
        local owner = Spring.GetUnitTeam(squad.target)
        return finish(team, owner and Spring.AreTeamsAllied(team, owner) and "target_lost" or "asset_lost")
    end
    if not objective or (squad.peer and not squads[squad.peer]) then
        return finish(team, "objective_or_peer_changed")
    end
    if squad.depart and frame >= squad.depart then
        local eta, route = ready(team, squad, frame, objective)
        if not eta then
            finish(squad.peer, "readiness_changed")
            return finish(team, "readiness_changed")
        end
        squad.attacking = true
        if squad.kind == "relief" then
            local x, z = route.x, route.z
            for _, unit in ipairs(squad.units) do
                Spring.GiveOrderToUnit(unit, CMD.FIGHT, {x, Spring.GetGroundHeight(x, z), z}, {})
            end
            common.report("engage_order", squad.id, team, squad.target)
            return
        end
        squad.targets = { squad.target }
        squad.destroyed, squad.positions = {}, {}
        local defenders = objective.defenders
        table.sort(defenders, function(a, b) return a.id < b.id end)
        for _, defender in ipairs(defenders) do
            if defender.id ~= squad.target and defender.def.isImmobile
                    and common.distance(squad.x, squad.z, defender.x, defender.z) <= 450 then
                squad.targets[#squad.targets + 1] = defender.id
            end
        end
        if squad.role == "push" then
            for _, target in ipairs(objective.assets) do
                squad.targets[#squad.targets + 1] = target
            end
        end
        for _, target in ipairs(squad.targets) do
            squad.positions[target] = {Spring.GetUnitPosition(target)}
        end
        for _, unit in ipairs(squad.units) do
            for index, target in ipairs(squad.targets) do
                Spring.GiveOrderToUnit(unit, CMD.ATTACK, { target }, index == 1 and {} or { "shift" })
            end
        end
        common.report("engage_order", squad.id, team, squad.target)
    elseif not squad.depart and (squad.kind == "assault" or frame % 15 == 0) then
        local eta = ready(team, squad, frame, objective)
        if eta ~= squad.eta then
            if eta and not squad.eta then
                common.report("ready", squad.id, team, eta)
            end
            squad.eta = eta
            set(team, common.ready, eta or 0)
        end
    end
end

function gadget:GameFrame(frame)
    if frame % 150 == 0 then
        for plan, expiry in pairs(failedPlans) do
            if frame >= expiry then
                failedPlans[plan] = nil
            end
        end
    end
    if frame % 5 == 0 then
        for _, team in ipairs(Spring.GetTeamList()) do
            if squads[team] then
                update(team, squads[team], frame)
            end
        end
    end
end

function gadget:UnitDamaged(unit, defID, damagedTeam, damage, paralyzer, _, _, attacker, _, attackerTeam)
    if not announce and not paralyzer and damage > 0 and attackerTeam
            and not Spring.AreTeamsAllied(damagedTeam, attackerTeam) and common.asset(UnitDefs[defID]) then
        local frame = Spring.GetGameFrame()
        local history = assetDamage[unit]
        if not history or frame - history.first > 90 then
            history = { first = frame, total = 0 }
            assetDamage[unit] = history
        end
        history.total = history.total + damage
        if frame - history.first >= 15 then
            Spring.SetUnitRulesParam(unit, "pdc_damage_observed", frame, common.allied)
            Spring.SetUnitRulesParam(unit, "pdc_damage_per_frame",
                history.total / math.max(30, frame - history.first), common.allied)
        end
    end
    local team = controllers[unit]
    local squad = team and squads[team]
    if squad and not squad.attacking and not paralyzer
            and attacker and attackerTeam and not Spring.AreTeamsAllied(team, attackerTeam) then
        finish(team, "early_contact")
    end
    local owner = attacker and controllers[attacker]
    local attacking = owner and squads[owner]
    if attacking and attacking.attacking and not attacking.contact
            and not paralyzer and common.observed(owner, attacking.ally, unit) then
        local x, _, z = Spring.GetUnitPosition(unit)
        if x and common.distance(x, z, attacking.x, attacking.z) <= 850 then
            attacking.contact = true
            common.report("roster_contact", attacking.id, owner, attacker, unit, attacking.kind)
        end
    end
end

function gadget:UnitDestroyed(unit)
    assetDamage[unit] = nil
    local owner = controllers[unit]
    local owned = owner and squads[owner]
    if owned and not owned.attacking then
        finish(owner, "force_changed")
    end
    for _, team in ipairs(Spring.GetTeamList()) do
        local squad = squads[team]
        local point = squad and squad.positions and squad.positions[unit]
        if point and point[1] and Spring.IsPosInLos(point[1], point[2], point[3], squad.ally) then
            squad.destroyed[unit] = true
        end
    end
end
