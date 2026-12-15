function widget:GetInfo()
    return { name = "PracTac-D coordination relay", enabled = true, layer = 0 }
end

local common = VFS.Include("luarules/utilities/pdc_common.lua")
local available, plans, retryAt, probes, lastRejection = {}, {}, {}, {}, {}
local announce = tostring(Spring.GetModOptions().pdc_announce) == "1"
local nextPlan = 0

local function send(team, ...)
    Spring.SendLuaRulesMsg(common.channel .. team .. ":" .. table.concat({...}, ":"))
end

local function clock(frame)
    local seconds = math.floor(frame / 30)
    return string.format("%d:%02d", math.floor(seconds / 60), seconds % 60)
end

local function say(plan, team, text, ping)
    local frame = Spring.GetGameFrame()
    local name = "PracTac-D " .. team
    common.report("chat", plan.id, team, text)
    local spectator = Spring.GetSpectatingState()
    local view = (spectator and Spring.GetConfigInt("PracTacCoordinationSpectator", 0) == 1)
        or (not spectator and Spring.GetMyAllyTeamID() == plan.ally)
    if not view then
        return
    end
    if WG.chat and WG.chat.addChatLine then
        WG.chat.addChatLine(frame, 1, name, name, text, nil, false, nil, "TEAM")
    end
    if ping then
        Spring.MarkerAddPoint(plan.x, Spring.GetGroundHeight(plan.x, plan.z), plan.z, name .. (plan.kind == "relief" and " DEFEND?" or " ATTACK?"), true)
    end
end

local function reject(team, reason, frame)
    local key = team .. ":" .. reason
    if frame >= (lastRejection[key] or 0) then
        lastRejection[key] = frame + 300
        common.report("reject", team, reason)
    end
end

local function stagePoint(squad, target, defenders)
    local dx, dz = squad.x - target.x, squad.z - target.z
    local distance = common.distance(squad.x, squad.z, target.x, target.z)
    if distance < target.range + 120 or distance > 2200 then
        return
    end
    local radius = target.range + 155
    local x = math.floor(target.x + dx / distance * radius)
    local z = math.floor(target.z + dz / distance * radius)
    if x > 128 and z > 128 and x < Game.mapSizeX - 128 and z < Game.mapSizeZ - 128
            and common.safePoint(defenders, x, z) then
        return { x, z }
    end
end

local function approachETA(squad, point, target, defenders)
    local longest = 0
    for _, member in ipairs(squad.members) do
        local toStage = common.route(member.def, member.x, member.z, point[1], point[2], 90, defenders)
        local toRange = toStage and common.route(member.def, point[1], point[2],
            target.x, target.z, member.range * 0.97)
        if not toRange then
            return
        end
        longest = math.max(longest, math.ceil((toStage + toRange) / member.def.speed * 30))
    end
    return longest + 90
end

local function assess(team, ally, mine, peer, theirs, target, kind, frame, objective)
    local defenders, range = objective.defenders, objective.range or 0
    for _, enemy in ipairs(defenders) do
        if kind == "relief" then
            range = math.max(range, enemy.range)
        end
    end
    local required = common.required(defenders, mine, theirs)
    local a = common.strength(mine.members, range)
    local b = common.strength(theirs.members, range)
    if math.max(a, b) >= required then
        return nil, "solo_sufficient"
    end
    if a + b < required or math.min(a, b) < required * 0.2 then
        return nil, "insufficient_combined_force"
    end
    local x, z = objective.x, objective.z
    local marker = { x = x, z = z, range = range }
    local first, second, etaA, etaB
    if kind == "relief" then
        local aRoute, bRoute = common.reliefRoute(mine, objective), common.reliefRoute(theirs, objective)
        if not aRoute or not bRoute or math.max(aRoute.eta, bRoute.eta) > 660
                or math.max(aRoute.last, bRoute.last) > 810 then
            return nil, "blocked_or_slow_relief"
        end
        first, second = {aRoute.x, aRoute.z}, {bRoute.x, bRoute.z}
        etaA, etaB = aRoute.eta, bRoute.eta
        local deadline = common.reliefDeadline(target, frame)
        if deadline and frame + math.min(etaA, etaB) + 60 >= deadline then
            return nil, "relief_too_late"
        end
    else
        first, second = stagePoint(mine, marker, defenders), stagePoint(theirs, marker, defenders)
        if not first or not second or common.distance(first[1], first[2], second[1], second[2]) < 145 then
            return nil, "unsafe_or_shared_approach"
        end
        etaA = approachETA(mine, first, marker, defenders)
        etaB = approachETA(theirs, second, marker, defenders)
        if not etaA or not etaB or math.max(etaA, etaB) > 1080 then
            return nil, "blocked_or_slow_route"
        end
    end
    if not common.homeCovered(team, ally, mine) or not common.homeCovered(peer, ally, theirs) then
        return nil, "home_defense_needed"
    end
    local support = theirs.range > mine.range and peer or team
    return {
        kind = kind, target = target, x = x, z = z, assets = #objective.assets,
        stage = { [team] = first, [peer] = second },
        roster = { [team] = mine.roster, [peer] = theirs.roster },
        counts = { [team] = #mine.units, [peer] = #theirs.units },
        eta = { [team] = frame + etaA, [peer] = frame + etaB },
        roles = { [team] = support == team and "support" or "push",
            [peer] = support == peer and "support" or "push" },
    }
end

local function opportunity(team, ally, myGroups, peer, peerGroups, frame, requested)
    local denial = "no_observed_objective"
    local considered = 0
    local objectives = {}
    for _, mine in ipairs(myGroups) do
        for _, theirs in ipairs(peerGroups) do
            if common.distance(mine.x, mine.z, theirs.x, theirs.z) <= 3600 then
                local candidates, seen = {}, {}
                local function add(id, kind, x, z)
                    if not seen[id] then
                        local a = common.distance(mine.x, mine.z, x, z)
                        local b = common.distance(theirs.x, theirs.z, x, z)
                        if math.max(a, b) <= (kind == "relief" and 1750 or 2200) then
                            seen[id] = true
                            local key = kind .. id
                            if objectives[key] == nil then
                                objectives[key] = common.objective(team, ally, id, kind) or false
                                if not objectives[key] then
                                    common.report("prefilter", team, kind, "no_valued_objective")
                                end
                            end
                            if objectives[key] then
                                candidates[#candidates + 1] = { id = id, kind = kind, distance = math.max(a, b),
                                    objective = objectives[key] }
                            end
                        end
                    end
                end
                if requested then
                    add(requested.target, requested.kind, requested.x, requested.z)
                else
                    for _, owner in ipairs({team, peer}) do
                        local hx, _, hz = Spring.GetTeamStartPosition(owner)
                        for _, id in ipairs(Spring.GetUnitsInCylinder(mine.x, mine.z, 1750, owner)) do
                            if common.asset(UnitDefs[Spring.GetUnitDefID(id)]) then
                                local x, _, z = Spring.GetUnitPosition(id)
                                if hx and common.distance(x, z, hx, hz) > 1100 then
                                    add(id, "relief", x, z)
                                end
                            end
                        end
                    end
                    for _, target in ipairs(common.defenders(team, ally, mine.x, mine.z, 2200)) do
                        if target.def.isImmobile then
                            add(target.id, "assault", target.x, target.z)
                        end
                    end
                end
                table.sort(candidates, function(a, b)
                    return a.distance < b.distance or (a.distance == b.distance and a.id < b.id)
                end)
                for index = 1, math.min(#candidates, 8) do
                    local candidate = candidates[index]
                    local offer, reason = assess(team, ally, mine, peer, theirs, candidate.id, candidate.kind,
                        frame, candidate.objective)
                    considered = considered + 1
                    common.report("assessment", team, peer, candidate.kind, reason or "viable")
                    if offer then
                        common.report("probe", team, #myGroups, #peerGroups, considered, "viable")
                        return offer
                    end
                    denial = reason
                    reject(team, reason, frame)
                end
            else
                denial = "squads_too_far_apart"
            end
        end
    end
    common.report("probe", team, #myGroups, #peerGroups, considered, denial)
    return nil, denial
end

local function fresh(team, frame)
    local snapshot = available[team]
    return snapshot and frame - snapshot.frame <= 65 and snapshot.groups
end

local function selected(team, groups, roster)
    if roster then
        for _, group in ipairs(groups) do
            if group.roster == roster then
                return group
            end
            local contained = true
            for id in roster:gmatch("%d+") do
                if not group.seen[tonumber(id)] then
                    contained = false
                    break
                end
            end
            if contained then
                return common.units(team, roster)
            end
        end
    end
end

local function phase(plan, team, roster)
    if not plan.offered then
        return team == plan.leader and plan.roster[team] == roster and "offer"
    end
    if plan.accepted then
        return plan.roster[team] == roster and not plan.claimed[team] and "claim"
    end
    if plan.countered then
        return team == plan.leader and plan.roster[team] == roster and "confirm"
    end
    if team == plan.peer then
        if plan.roster[team] ~= roster or plan.eta[team] > plan.eta[plan.leader] + 90 then
            return "counter"
        end
        return "join"
    end
end

local function poll(team, ally, roster, frame)
    local groups, denial = {}, "no_squad"
    for encoded in roster:gmatch("[^/]+") do
        local group, reason = common.units(team, encoded, true)
        if group then
            groups[#groups + 1] = group
        else
            denial = reason
        end
        if #groups == 3 then
            break
        end
    end
    available[team] = #groups > 0 and { frame = frame, groups = groups } or nil
    if #groups == 0 then
        reject(team, denial, frame)
        return "wait"
    end
    local plan = plans[ally]
    if not plan and frame >= math.max(retryAt[ally] or 0, probes[team] or 0) then
        probes[team] = frame + 120
        local hasPeer, peerReady = false, false
        for _, peer in ipairs(Spring.GetTeamList(ally)) do
            hasPeer = hasPeer or peer > team
            local theirs = peer > team and fresh(peer, frame)
            if theirs then
                peerReady = true
                local reason
                plan, reason = opportunity(team, ally, groups, peer, theirs, frame)
                if plan then
                    nextPlan = math.max(nextPlan + 1, frame * 8 + 1)
                    plan.id, plan.ally, plan.leader, plan.peer = nextPlan, ally, team, peer
                    plan.reason = plan.kind == "relief" and "ALLY_UNDER_PRESSURE" or "LOCAL_OVERMATCH"
                    plan.expires, plan.claimed = frame + 180, {}
                    plans[ally] = plan
                    break
                end
                reject(team, reason, frame)
            end
        end
        if hasPeer and not peerReady then
            reject(team, "no_peer_squad", frame)
            common.report("probe", team, #groups, 0, 0, "no_peer_squad")
        end
    end
    if not plan then
        return "wait"
    end
    local pinned = selected(team, groups, plan.roster[team])
    if (plan.accepted or team == plan.leader) and not pinned and not plan.claimed[team] then
        plan.missingSince = plan.missingSince or {}
        plan.missingSince[team] = plan.missingSince[team] or frame
        if frame - plan.missingSince[team] >= 45 then
            plan.cancelText = "The agreed squad can no longer join."
            reject(team, "agreed_squad_changed", frame)
            plan.expires = frame - 1
        end
    elseif plan.missingSince then
        plan.missingSince[team] = nil
    end
    local group = pinned or groups[1]
    local action = phase(plan, team, group.roster)
    return action and action .. ":" .. plan.id .. ":" .. group.roster or "wait"
end

local function contribution(plan, team)
    local role = plan.kind == "relief" and "to intercept the attackers"
        or (plan.roles[team] == "support" and "to attack the defenders" or "to clear the position")
    return "I can send " .. plan.counts[team] .. " ground units " .. role
        .. ". Earliest contact " .. clock(plan.eta[team]) .. "."
end

local function accept(plan, team, frame)
    common.report("accept", plan.id, team, plan.counts[team])
    if announce then
        retryAt[plan.ally], plans[plan.ally] = frame + 1800, nil
    else
        plan.accepted = frame
        plan.expires = frame + 1200
    end
end

function widget:RecvSkirmishAIMessage(team, message)
    if not message or message:sub(1, #common.channel) ~= common.channel then
        return
    end
    local aiID, _, host = Spring.GetAIInfo(team)
    local _, _, dead, _, _, ally = Spring.GetTeamInfo(team, false)
    if not aiID or dead or host ~= Spring.GetMyPlayerID() then
        return "wait"
    end
    local frame = Spring.GetGameFrame()
    local roster = message:match("^pdc1:poll:([%d,/]*)$")
    if roster and #roster <= 128 then
        return poll(team, ally, roster, frame)
    end
    local action, id
    action, id, roster = message:match("^pdc1:(%a+):(%d+):([%d,]+)$")
    local plan = plans[ally]
    if not plan or plan.id ~= tonumber(id) or frame > plan.expires then
        return "wait"
    end
    if action == "decline" and plan.roster[team] == roster then
        plan.cancelText = "A squad could not be assigned."
        plan.expires = frame - 1
    elseif action == phase(plan, team, roster) then
        if action == "offer" then
            plan.offered = true
            common.report("offer", plan.id, team, plan.target, plan.reason, plan.counts[team], plan.roles[team])
            local question = plan.kind == "relief" and "DEFEND? An allied position is under pressure. "
                or "ATTACK? Together we can clear this defended position. "
            say(plan, team, question .. contribution(plan, team), true)
        elseif action == "counter" then
            local theirGroups, ourGroups = fresh(plan.leader, frame), fresh(team, frame)
            local leader = theirGroups and selected(plan.leader, theirGroups, plan.roster[plan.leader])
            local peer = ourGroups and selected(team, ourGroups, roster)
            local revised, denial
            if leader and peer and peer.roster == roster then
                revised, denial = opportunity(plan.leader, ally, {leader}, team, ourGroups, frame, plan)
            end
            if revised then
                for key, value in pairs(revised) do
                    plan[key] = value
                end
                plan.countered = true
                common.report("counter", plan.id, team, plan.counts[team], plan.eta[team], plan.roles[team])
                say(plan, team, "Change of plan. " .. contribution(plan, team))
            else
                reject(team, denial or "squad_changed", frame)
                plan.cancelText = "The revised force or route no longer supports the attack."
                plan.expires = frame - 1
            end
        elseif action == "join" then
            say(plan, team, "Agreed. " .. contribution(plan, team))
            accept(plan, team, frame)
        elseif action == "confirm" then
            say(plan, team, "Agreed to the revised " .. (plan.kind == "relief" and "defense." or "push.")
                .. " Earliest time both could be in contact "
                .. clock(math.max(plan.eta[team], plan.eta[plan.peer])) .. ".")
            accept(plan, team, frame)
        elseif action == "claim" then
            plan.claimed[team] = frame
            send(team, "stage", plan.id, frame, plan.target, plan.stage[team][1], plan.stage[team][2],
                plan.kind, plan.roles[team], roster)
            return "ok"
        end
    end
    return "wait"
end

local explanations = {
    cancelled = "The allied plan ended.",
    early_contact = "A squad came under fire during staging.",
    force_changed = "A squad lost its agreed strength.",
    force_lost = "A squad took too many losses.",
    home_defense_needed = "Home defense needs the squad back.",
    insufficient_combined_force = "Reinforcements made the two squads too weak for the push.",
    lease_expired = "The attack window expired.",
    objective_or_peer_changed = "The objective or allied squad changed.",
    readiness_changed = "A squad could not safely make the launch window.",
    target_lost = "We lost sight of the target.",
    asset_lost = "The allied position was lost.",
    relief_too_late = "The squads could not reach the allied position in time.",
    outside_relief_area = "The fighting moved outside the area the squads agreed to defend.",
    route_rejected = "A squad's staging route was blocked.",
    stage_unsafe = "The staging position is exposed.",
    target_changed = "Scouts lost the target or the cluster changed.",
}

local function ended(team, plan)
    if Spring.GetTeamRulesParam(team, common.lastPlan) == plan.id then
        return Spring.GetTeamRulesParam(team, common.outcome)
    end
end

local function updatePlan(ally, plan, frame)
    local leader, peer = plan.leader, plan.peer
    local first = Spring.GetTeamRulesParam(leader, common.active)
    local second = Spring.GetTeamRulesParam(peer, common.active)
    local endedA, endedB = ended(leader, plan), ended(peer, plan)
    local contact = Spring.GetTeamRulesParam(leader, common.launch)
    if plan.requestedLaunch and not plan.launched and contact == plan.requestedLaunch and first == plan.id then
        plan.launched, plan.expires = true, contact + 570
        local firstFrame, lastFrame = contact - 45, contact + 105
        if plan.kind == "relief" then
            firstFrame = Spring.GetTeamRulesParam(leader, common.contactLow)
            lastFrame = Spring.GetTeamRulesParam(leader, common.contactHigh)
        end
        common.report("schedule", plan.id, firstFrame, lastFrame)
        local message = plan.kind == "relief" and "Both squads moving to defend. Expected contact "
            or "Both squads ready. Contact window "
        say(plan, leader, message .. clock(firstFrame) .. " to " .. clock(lastFrame) .. ".")
    end
    if not plan.requestedLaunch and first == plan.id and second == plan.id then
        local etaA = Spring.GetTeamRulesParam(leader, common.ready) or 0
        local etaB = Spring.GetTeamRulesParam(peer, common.ready) or 0
        if etaA > 0 and etaB > 0 then
            plan.requestedLaunch = frame + 90 + math.max(etaA, etaB)
            plan.launchDeadline = frame + 150
            send(leader, "launch", plan.id, frame, peer, plan.requestedLaunch)
        end
    end
    local reason = (endedA == "asset_lost" or endedB == "asset_lost") and explanations.asset_lost
        or explanations[endedA] or explanations[endedB]
    if plan.requestedLaunch and not plan.launched and frame >= plan.launchDeadline then
        reason = reason or "The order controller could not confirm the launch."
    end
    if plan.launched and (first == plan.id or second == plan.id) and frame <= plan.expires then
        return
    end
    local function stageTimedOut(team, current)
        return current ~= plan.id and plan.accepted and frame >= (plan.claimed[team] or plan.accepted) + 120
    end
    if not reason and (stageTimedOut(leader, first) or stageTimedOut(peer, second)) then
        reason = "A squad could not stage."
    end
    if reason or frame > plan.expires or plan.launched then
        if first == plan.id or second == plan.id or (not plan.launched and next(plan.claimed)) then
            send(leader, "cancel", plan.id, frame, peer)
        end
        if plan.offered then
            local outcome = endedA == "objective" and endedB == "objective"
                and (plan.kind == "relief" and "No attackers in sight at the protected position. "
                    or "Target area cleared. ") .. "Handing squads back to normal orders."
                or (plan.kind == "relief" and "Defense cancelled. " or "Attack cancelled. ")
                    .. (reason or plan.cancelText or "The offer or staging window expired.")
            say(plan, leader, outcome)
        end
        retryAt[ally], plans[ally] = frame + 1800, nil
    end
end

function widget:GameFrame(frame)
    if frame % 10 == 0 then
        for ally, plan in pairs(plans) do
            updatePlan(ally, plan, frame)
        end
    end
end
