function gadget:GetInfo()
    return { name = "PracTac allied air strike planner", enabled = true, layer = 0 }
end

if not gadgetHandler:IsSyncedCode() then return end

local protocol = VFS.Include("luarules/utilities/ptstrike_protocol.lua")
local roles = { "payload", "scout", "escort" }
local pools, plans, retry, unavailableUntil, chatCount, inFlight = {}, {}, {}, {}, {}, {}
local nextPlan = 0
local second = 30
local samRadius = 2400
local maxFighters = 12

local function now() return Spring.GetGameFrame() end
local function set(team, key, value)
    Spring.SetTeamRulesParam(team, "ptstrike_" .. key, value, protocol.visibility)
end

local function distance(x, z, tx, tz)
    return math.sqrt((x - tx)^2 + (z - tz)^2)
end

local function emit(p, event, team, deadline, members, reason)
    local target = p.target
    local count = { payload = 0, scout = 0, escort = 0 }
    local roster = {}
    for _, member in ipairs(members or {}) do
        count[member.role] = count[member.role] + 1
        roster[#roster + 1] = member.id
    end
    local record = table.concat({
        "PTS1", p.id, p.revision, event, now(), team, target.id, target.label, math.floor(target.x),
        math.floor(target.z), deadline or 0, count.payload, count.scout, count.escort,
        event == "propose" and math.max(0, 1 - count.scout) or 0,
        event == "propose" and math.max(0, p.need - count.escort) or 0,
        p.shots, p.hits, reason or "", table.concat(roster, ","),
        math.floor(p.route.stage.x), math.floor(p.route.stage.z), p.impactEstimate or 0,
        event == "propose" and math.max(0, p.needPayload - count.payload) or 0,
        p.payloadSurvived or 0, p.payloadCommitted or 0,
    }, "|")
    Spring.Echo("PTSTRIKE", record)
    local index = (chatCount[p.ally] or 0) + 1
    chatCount[p.ally] = index
    for _, allied in ipairs(Spring.GetTeamList(p.ally)) do
        set(allied, "chat_" .. index % 32, record)
        set(allied, "chat_count", index)
    end
end

local function aircraft(team, id, frame, staging)
    if Spring.GetUnitTeam(id) ~= team or Spring.GetUnitIsDead(id) then return end
    local def = UnitDefs[Spring.GetUnitDefID(id)]
    local role = def and protocol.roles[def.name]
    if not role then return end
    local hp, max, _, _, progress = Spring.GetUnitHealth(id)
    if not hp or progress < 1 or hp < max * (staging and 0.15 or 0.75) then return end
    if not staging and role == "payload" and (Spring.GetUnitWeaponState(id, 1, "reloadFrame") or 0) > frame then
        return
    end
    local x, _, z = Spring.GetUnitPosition(id)
    if x then return { id = id, team = team, role = role, x = x, z = z, speed = def.speed } end
end

local function decodePool(team, roster, frame)
    if #roster > 240 or roster:find("[^%d,]") then return end
    local group = { payload = {}, scout = {}, escort = {}, frame = frame }
    local seen = {}
    for token in roster:gmatch("%d+") do
        local id = tonumber(token)
        if not id or id > 1000000 or seen[id] then return end
        seen[id] = true
        local member = aircraft(team, id, frame)
        if member then
            local role = group[member.role]
            role[#role + 1] = member
        end
    end
    return group
end

local function aliveTeam(team)
    local _, _, dead = Spring.GetTeamInfo(team, false)
    return dead == false
end

local function observed(ally, id)
    local team = Spring.GetUnitTeam(id)
    if not team or team == Spring.GetGaiaTeamID() or Spring.GetUnitIsDead(id) then return end
    local _, _, _, _, _, otherAlly = Spring.GetTeamInfo(team, false)
    if not otherAlly or otherAlly == ally then return end
    local sight = Spring.GetUnitLosState(id, ally)
    return sight and sight.los
end

local function objective(ally, id)
    if not observed(ally, id) then return end
    local def = UnitDefs[Spring.GetUnitDefID(id)]
    local label = def and protocol.objectives[def.name]
    if not label then return end
    local x, _, z = Spring.GetUnitPosition(id)
    if x then
        local hp = Spring.GetUnitHealth(id)
        local liche = UnitDefNames.armliche
        local damage = liche and WeaponDefs[liche.weapons[1].weaponDef].damages
        local shot = damage and (damage[def.armorType] or damage[0]) or 0
        local payload = hp and shot > 0 and math.min(4, math.max(1, math.ceil(hp / shot))) or 4
        return { id = id, label = label, x = x, z = z, payload = payload }
    end
end

local function bestTarget(ally, x, z, radius, excluded)
    local winner, best
    for _, id in ipairs(Spring.GetUnitsInCylinder(x, z, radius)) do
        local goal = id ~= excluded and objective(ally, id)
        if goal then
            local value = protocol.priority[goal.label] * 1000 - distance(x, z, goal.x, goal.z) * 0.35
            if not best or value > best or (value == best and id < winner.id) then
                winner, best = goal, value
            end
        end
    end
    return winner
end

local function point(x, z)
    return { x = math.min(Game.mapSizeX - 96, math.max(96, x)),
             z = math.min(Game.mapSizeZ - 96, math.max(96, z)) }
end

local function observedSAM(ally, target)
    local result = {}
    for _, id in ipairs(Spring.GetUnitsInCylinder(target.x, target.z, 3800)) do
        local def = UnitDefs[Spring.GetUnitDefID(id)]
        if def and protocol.sam[def.name] and observed(ally, id) then
            local x, _, z = Spring.GetUnitPosition(id)
            local range = 0
            for _, mount in ipairs(def.weapons) do
                range = math.max(range, WeaponDefs[mount.weaponDef].range)
            end
            result[#result + 1] = { x = x, z = z, range = range > 0 and range or samRadius }
        end
    end
    return result
end

local function routeFor(ally, target, startX, startZ)
    local direction = math.atan2(startZ - target.z, startX - target.x)
    local best, lowest
    local sams = observedSAM(ally, target)
    for _, angle in ipairs({0, 0.52, -0.52, 1.05, -1.05}) do
        local dx, dz = math.cos(direction + angle), math.sin(direction + angle)
        local stage
        for radius = 1850, 4250, 300 do
            local node = point(target.x + dx * radius, target.z + dz * radius)
            local safe = distance(node.x, node.z, target.x, target.z) >= radius - 220
            for _, sam in ipairs(sams) do
                safe = safe and distance(node.x, node.z, sam.x, sam.z) > sam.range + 570
            end
            if safe then stage = node; break end
        end
        if stage then
            local covered = 0
            for _, sam in ipairs(sams) do
                local length = distance(stage.x, stage.z, target.x, target.z)
                local progress = math.max(0, math.min(length, (sam.x - target.x) * dx + (sam.z - target.z) * dz))
                if distance(sam.x, sam.z, target.x + dx * progress, target.z + dz * progress) < sam.range then
                    covered = covered + 1
                end
            end
            local cost = covered * 750 + distance(startX, startZ, stage.x, stage.z) + 850 * math.abs(angle)
            if not lowest or cost < lowest then
                best, lowest = { stage = stage, dx = dx, dz = dz, need = 4 + 2 * covered, sams = sams }, cost
            end
        end
    end
    if best and best.need <= maxFighters then return best end
end

local function fresh(team, frame)
    local pool = pools[team]
    if pool and frame >= (unavailableUntil[team] or 0) and frame - pool.frame <= 75 and aliveTeam(team) then
        return pool
    end
end

local function available(ally, route, frame)
    local candidates = { payload = {}, scout = {}, escort = {} }
    for _, team in ipairs(Spring.GetTeamList(ally)) do
        local pool = fresh(team, frame)
        if pool then
            for _, role in ipairs(roles) do
                local viable = {}
                for _, member in ipairs(pool[role]) do
                    local current = aircraft(team, member.id, frame)
                    if current then
                        current.eta = distance(current.x, current.z, route.stage.x, route.stage.z)
                            / math.max(1, current.speed)
                        if current.eta <= 27 then viable[#viable + 1] = current end
                    end
                end
                table.sort(viable, function(a, b)
                    return a.eta < b.eta or (a.eta == b.eta and a.id < b.id)
                end)
                local reserve = role == "escort" and math.floor(#pool.escort / 4) or 0
                for i = 1, math.min(#viable, #pool[role] - reserve) do
                    local list = candidates[role]
                    list[#list + 1] = viable[i]
                end
            end
        end
    end
    for _, list in pairs(candidates) do
        table.sort(list, function(a, b) return a.eta < b.eta or (a.eta == b.eta and a.id < b.id) end)
    end
    return candidates
end

local function selectRoster(p, options)
    local roster, group, teams, longest = {}, {}, {}, 0
    for _, role in ipairs(roles) do
        local count = role == "payload" and p.needPayload or role == "scout" and 1 or math.min(maxFighters, p.need + 4)
        for index = 1, math.min(count, #options[role]) do
            local member = options[role][index]
            if not group[member.team] then
                group[member.team] = {}
                teams[#teams + 1] = member.team
            end
            local members = group[member.team]
            members[#members + 1] = member
            roster[#roster + 1] = member
            longest = math.max(longest, member.eta)
        end
    end
    table.sort(teams)
    return roster, group, teams, longest
end

local function writeRequest(p, team)
    local roster = {}
    for _, member in ipairs(p.groups[team]) do roster[#roster + 1] = member.id end
    set(team, "roster", table.concat(roster, ","))
    set(team, "revision", p.revision)
    set(team, "plan", p.id)
end

local function give(member, cmd, params)
    if Spring.GetUnitTeam(member.id) == member.team and not Spring.GetUnitIsDead(member.id) then
        Spring.GiveOrderToUnit(member.id, cmd, params, {})
    end
end

local function move(member, direction)
    give(member, CMD.MOVE, { direction.x, Spring.GetGroundHeight(direction.x, direction.z), direction.z })
end

local function live(member)
    return aircraft(member.team, member.id, now(), true)
end

local function screenStrength(p)
    local payload, scouts, escorts = 0, 0, 0
    for _, member in ipairs(p.roster) do
        if live(member) then
            if member.role == "payload" and not member.fired then payload = payload + 1 end
            if member.role == "scout" then scouts = scouts + 1 end
            if member.role == "escort" then escorts = escorts + 1 end
        end
    end
    return payload, scouts, escorts
end

local function homePoint(member, p)
    local x, _, z = Spring.GetTeamStartPosition(member.team)
    if not x or x < 0 then return p.route.stage end
    return point(x, z)
end

local function egress(p, member)
    local x, _, z = Spring.GetUnitPosition(member.id)
    local vx, _, vz = Spring.GetUnitVelocity(member.id)
    local speed = vx and math.sqrt(vx * vx + vz * vz) or 0
    local home = homePoint(member, p)
    if not x or speed < 1 then move(member, home); return end
    local direction = math.atan2(vz, vx)
    local winner, best
    for _, angle in ipairs({ 0, 0.66, -0.66, 1.27, -1.27 }) do
        local tx = x + 2000 * math.cos(direction + angle)
        local tz = z + 2000 * math.sin(direction + angle)
        local turn = point(tx, tz)
        local length = distance(x, z, turn.x, turn.z)
        if length > 850 then
            local cost = 500 * math.abs(angle) + 0.6 * distance(turn.x, turn.z, home.x, home.z)
            for _, sam in ipairs(p.route.sams) do
                for i = 1, 8 do
                    local fraction = i / 8
                    local sx, sz = x + (turn.x - x) * fraction, z + (turn.z - z) * fraction
                    if distance(sx, sz, sam.x, sam.z) < sam.range then cost = cost + 450 end
                    sx, sz = turn.x + (home.x - turn.x) * fraction, turn.z + (home.z - turn.z) * fraction
                    if distance(sx, sz, sam.x, sam.z) < sam.range then cost = cost + 240 end
                end
            end
            if not best or cost < best then winner, best = turn, cost end
        end
    end
    member.egress, member.turnDeadline = winner, now() + 13 * second
    move(member, winner or home)
end

local function advanceEgress(p, frame)
    for _, member in ipairs(p.roster) do
        if member.egress then
            local x, _, z = Spring.GetUnitPosition(member.id)
            if not x or frame >= member.turnDeadline or distance(x, z, member.egress.x, member.egress.z) < 520 then
                member.egress = nil
                move(member, homePoint(member, p))
            end
        end
    end
end

local function recover(p, reason)
    local frame = now()
    if p.phase == "offer" then
        emit(p, "abort", p.leader, 0, nil, reason)
        plans[p.ally], retry[p.ally] = nil, frame + 30 * second
        return
    end
    if p.phase == "return" then return end
    p.reason = reason
    p.phase, p.deadline = "return", frame + (p.staged and 38 or 1) * second
    p.returnAt = frame
    if p.staged then
        for _, member in ipairs(p.roster) do
            if p.claimed[member.team] and not member.fired then move(member, homePoint(member, p)) end
        end
        emit(p, "withdraw", p.leader, 0, nil, reason)
    end
end

local function finish(p)
    local reason = p.reason
    if p.shots > 0 then
        if p.destroyed then
            reason = p.hits > 0 and "cleared" or "externally_cleared"
        elseif not reason then
            reason = p.hits > 0 and "survived" or "missed"
        end
    end
    p.payloadSurvived = 0
    for _, team in ipairs(p.teams) do
        if p.claimed[team] then
            for _, member in ipairs(p.groups[team]) do
                if member.role == "payload" and Spring.GetUnitTeam(member.id) == team
                        and not Spring.GetUnitIsDead(member.id) then
                    p.payloadSurvived = p.payloadSurvived + 1
                end
                if member.previousFire ~= nil then
                    give(member, CMD.STOP, {})
                    give(member, CMD.FIRE_STATE, { member.previousFire })
                end
                inFlight[member.id] = nil
            end
        end
        set(team, "active", 0)
        set(team, "plan", 0)
        set(team, "revision", 0)
        set(team, "roster", "")
        pools[team] = nil
    end
    emit(p, p.shots > 0 and "result" or "abort", p.leader, 0, nil, reason)
    plans[p.ally], retry[p.ally] = nil, now() + 45 * second
end

local function returned(p)
    if now() - p.returnAt < 6 * second then return false end
    for _, member in ipairs(p.roster) do
        if p.claimed[member.team] and Spring.GetUnitTeam(member.id) == member.team
                and not Spring.GetUnitIsDead(member.id) then
            local x, _, z = Spring.GetUnitPosition(member.id)
            local home = homePoint(member, p)
            if x and distance(x, z, home.x, home.z) > 820 then return false end
        end
    end
    return true
end

local function stage(p)
    local frame = now()
    local route = p.route
    local function lateral(member)
        local x, _, z = Spring.GetUnitPosition(member.id)
        return -route.dz * (x - route.stage.x) + route.dx * (z - route.stage.z)
    end
    local payload = {}
    for _, member in ipairs(p.roster) do
        if member.role == "payload" and live(member) then payload[#payload + 1] = member end
    end
    p.payloadCommitted = p.payloadCommitted or #payload
    table.sort(payload, function(a, b)
        local first, second = lateral(a), lateral(b)
        return first < second or (first == second and a.id < b.id)
    end)
    for index, member in ipairs(payload) do
        member.lane = (index - (#payload + 1) / 2) * 180
    end
    for _, member in ipairs(p.roster) do
        if live(member) then
            if member.previousFire == nil then
                local states = Spring.GetUnitStates(member.id)
                member.previousFire = states and states.firestate or 2
            end
            local widen = member.lane or ((member.id % 9) - 4) * 80
            member.slot = point(route.stage.x - route.dz * widen, route.stage.z + route.dx * widen)
            give(member, CMD.FIRE_STATE, { member.role == "escort" and 2 or 0 })
            move(member, member.slot)
            inFlight[member.id] = p
        end
    end
    p.staged, p.phase, p.deadline = true, "stage", frame + math.min(34, math.max(12, p.transit + 9)) * second
    p.impactEstimate = frame + math.floor((p.transit + 20) * second)
    emit(p, "commit", p.leader, math.floor(p.deadline), p.roster)
end

local function assembled(p)
    for _, member in ipairs(p.roster) do
        local current = member.slot and live(member)
        if current and distance(current.x, current.z, member.slot.x, member.slot.z)
                > (member.role == "payload" and 490 or 710) then return false end
    end
    return true
end

local function offset(p, forward, lateral)
    local route, target = p.route, p.target
    return point(target.x + route.dx * forward - route.dz * lateral, target.z + route.dz * forward + route.dx * lateral)
end

local function launchScreen(p)
    p.phase, p.deadline = "screen", now() + 19 * second
    local escorts = {}
    for _, member in ipairs(p.roster) do
        if member.role == "escort" then escorts[#escorts + 1] = member end
    end
    local route = p.route
    local function side(member)
        local x, _, z = Spring.GetUnitPosition(member.id)
        return -route.dz * x + route.dx * z
    end
    table.sort(escorts, function(a, b)
        local first, second = side(a), side(b)
        return first < second or (first == second and a.id < b.id)
    end)
    for i, member in ipairs(escorts) do
        member.screen = offset(p, -550, (i - (#escorts + 1) / 2) * 275)
        if i % 2 == 0 then move(member, member.screen)
        else member.screenAt = now() + 57 end
    end
    p.scoutAt = now() + 27
end

local function screenReady(p)
    local front, scout = 0, false
    local target, route = p.target, p.route
    local depth = distance(route.stage.x, route.stage.z, target.x, target.z)
    for _, member in ipairs(p.roster) do
        local current = live(member)
        if current then
            local d = distance(current.x, current.z, target.x, target.z)
            if member.role == "escort" and d < depth - 510 then front = front + 1 end
            if member.role == "scout" and d < depth - 180 then scout = true end
        end
    end
    return front >= math.min(3, p.need) and scout
end

local function launchPayload(p)
    local frame = now()
    p.phase, p.deadline = "run", frame + 23 * second
    local longest = 0
    for _, member in ipairs(p.roster) do
        local current = live(member)
        if current and member.role == "payload" then
            member.runIn = offset(p, 980, member.lane)
            local dx, dz = member.runIn.x - current.x, member.runIn.z - current.z
            local d = math.sqrt(dx * dx + dz * dz)
            local vx, _, vz = Spring.GetUnitVelocity(member.id)
            local speed = vx and math.sqrt(vx * vx + vz * vz) or 0
            local turn = speed > 0.9 and d > 1
                and 37 * (1 - (vx * dx + vz * dz) / (speed * d)) or 0
            member.eta = d * second / math.max(1, member.speed) + turn
            longest = math.max(longest, member.eta)
        end
    end
    for _, member in ipairs(p.roster) do
        if member.runIn then
            member.depart = frame + math.max(0, math.min(120, math.floor(longest - member.eta)))
        end
    end
    p.impactEstimate = frame + math.floor(longest) + 6 * second
    emit(p, "ready", p.leader, 0)
end

local function runPayload(p, frame)
    local remaining = false
    for _, member in ipairs(p.roster) do
        local current = member.role == "payload" and live(member)
        if current and not member.fired and frame < p.deadline then
            remaining = true
            if not member.started and frame >= member.depart then
                member.started = frame
                move(member, member.runIn)
            end
            if member.started and not member.attacking then
                local dist = distance(current.x, current.z, member.runIn.x, member.runIn.z)
                if dist <= 410 or (frame >= member.started + math.max(60, member.eta) + 90 and dist <= 760) then
                    give(member, CMD.FIRE_STATE, { 0 })
                    member.attacking = p.target.id
                    give(member, CMD.ATTACK, { p.target.id })
                end
            end
        end
    end
    if not remaining then recover(p, p.shots == 0 and "launch_timeout" or nil) end
end

local function retarget(p, frame)
    if p.shots > 0 then
        recover(p, not p.destroyed and "lost_target" or nil)
        return
    end
    if p.phase ~= "search" then
        if p.revision >= 2 then recover(p, "lost_target"); return end
        p.phase, p.deadline = "search", frame + 5 * second
        for _, member in ipairs(p.roster) do
            if member.role == "payload" then
                move(member, member.slot)
                member.attacking, member.runIn, member.depart, member.started = nil, nil, nil, nil
            elseif member.role == "escort" then
                move(member, member.slot)
                member.screenAt = nil
            end
        end
    end
    if objective(p.ally, p.target.id) then
        stage(p)
        return
    end
    local target = bestTarget(p.ally, p.target.x, p.target.z, 850, p.target.id)
    if not target then
        if frame >= p.deadline then recover(p, "lost_target") end
        return
    end
    local route = routeFor(p.ally, target, p.route.stage.x, p.route.stage.z)
    local _, _, escorts = screenStrength(p)
    if not route or escorts < route.need then recover(p, "unsafe_route"); return end
    p.target, p.route, p.need = target, route, route.need
    p.revision, p.phase, p.deadline, p.destroyed = p.revision + 1, "reconfirm", frame + 5 * second, nil
    p.transit = 10
    p.impactEstimate = frame + 30 * second
    p.confirmed = {}
    for _, team in ipairs(p.teams) do writeRequest(p, team) end
    emit(p, "retarget", p.leader, p.deadline, p.roster)
end

local function airStart(ally, frame)
    local teams, adapters = Spring.GetTeamList(ally), 0
    for _, team in ipairs(teams) do
        if fresh(team, frame) then adapters = adapters + 1 end
    end
    if adapters < 2 then return end
    for _, team in ipairs(teams) do
        local pool = fresh(team, frame)
        for _, bom in ipairs(pool and pool.payload or {}) do
            local current = aircraft(team, bom.id, frame)
            local target = current and bestTarget(ally, current.x, current.z, 7000)
            local route = target and routeFor(ally, target, current.x, current.z)
            if route then
                local options = available(ally, route, frame)
                if #options.payload > 0 then
                    nextPlan = nextPlan + 1
                    local plan = { id = nextPlan, revision = 1, phase = "offer", leader = team, ally = ally,
                                   target = target, route = route, need = route.need, needPayload = target.payload,
                                   deadline = frame + 14 * second,
                                   shots = 0, hits = 0, groups = {}, claimed = {}, reported = {}, confirmed = {} }
                    plans[ally] = plan
                    local _, groups, _, transit = selectRoster(plan, options)
                    plan.impactEstimate = frame + math.floor((transit + 23) * second)
                    emit(plan, "propose", team, plan.deadline, groups[team])
                    return
                end
            end
        end
    end
end

local function negotiate(p, frame)
    if not objective(p.ally, p.target.id) then recover(p, "lost_target"); return end
    local options = available(p.ally, p.route, frame)
    local roster, groups, teams, transit = selectRoster(p, options)
    local sufficient = #teams >= 2 and #options.payload >= p.needPayload
        and #options.scout > 0 and #options.escort >= p.need
    for _, team in ipairs(teams) do
        local size = { payload = 0, scout = 0, escort = 0 }
        for _, member in ipairs(groups[team]) do size[member.role] = size[member.role] + 1 end
        local offer = size.payload .. ":" .. size.scout .. ":" .. size.escort
        if team ~= p.leader and (not p.reported[team] or (sufficient and p.reported[team] ~= offer)) then
            emit(p, "offer", team, p.deadline, groups[team])
            p.reported[team] = offer
        end
    end
    if sufficient then
        p.roster, p.groups, p.teams, p.transit = roster, groups, teams, transit
        p.phase, p.deadline = "claim", frame + 5 * second
        for _, team in ipairs(teams) do writeRequest(p, team) end
    elseif frame >= p.deadline then
        recover(p, "unfilled")
    end
end

local function allConfirmed(p)
    for _, team in ipairs(p.teams) do
        if not p.confirmed[team] then return false end
    end
    return true
end

local function missedConfirmation(p, frame)
    for _, team in ipairs(p.teams) do
        if not p.confirmed[team] then unavailableUntil[team] = frame + 90 * second end
    end
    recover(p, "claim_timeout")
end

local function update(p, frame)
    if p.phase == "offer" then negotiate(p, frame); return end
    if p.phase == "return" then
        advanceEgress(p, frame)
        if frame >= p.deadline or returned(p) then finish(p) end
        return
    end
    if p.phase == "claim" then
        if allConfirmed(p) then
            if not objective(p.ally, p.target.id) then recover(p, "lost_target"); return end
            local payload, scouts, escorts = screenStrength(p)
            if payload >= p.needPayload and scouts >= 1 and escorts >= p.need then stage(p)
            else recover(p, "lost_screen") end
        elseif frame >= p.deadline then missedConfirmation(p, frame) end
        return
    end
    for _, team in ipairs(p.teams) do
        if not aliveTeam(team) or frame - p.claimed[team] > 120 then
            unavailableUntil[team] = frame + 90 * second
            recover(p, "partner_lost")
            return
        end
    end
    if p.shots == 0 then
        local payload, scout, fighters = screenStrength(p)
        if payload == 0 then recover(p, "payload_lost"); return end
        local entered = p.phase == "screen" or p.phase == "run"
        local fightersNeeded = entered and 2 or p.need
        local scoutNeeded = p.phase ~= "run" or not objective(p.ally, p.target.id)
        if (scoutNeeded and scout < 1) or fighters < fightersNeeded then recover(p, "lost_screen"); return end
    end
    if p.phase == "search" or not objective(p.ally, p.target.id) then retarget(p, frame); return end
    if p.phase == "reconfirm" then
        if allConfirmed(p) then stage(p)
        elseif frame >= p.deadline then missedConfirmation(p, frame) end
    elseif p.phase == "stage" then
        if assembled(p) then launchScreen(p)
        elseif frame >= p.deadline then recover(p, "stage_timeout") end
    elseif p.phase == "screen" then
        if p.scoutAt and frame >= p.scoutAt then
            for _, member in ipairs(p.roster) do
                if member.role == "scout" then move(member, offset(p, -120, 180)) end
            end
            p.scoutAt = nil
        end
        if screenReady(p) then launchPayload(p)
        elseif frame >= p.deadline then recover(p, "screen_timeout") end
    elseif p.phase == "run" then
        runPayload(p, frame)
        advanceEgress(p, frame)
    end
    if p.phase == "screen" or p.phase == "run" then
        for _, member in ipairs(p.roster) do
            if member.screenAt and frame >= member.screenAt then
                member.screenAt = nil
                move(member, member.screen)
            end
        end
    end
end

function gadget:Initialize()
    Spring.SetGameRulesParam("ptstrike_api", 1)
    for name, role in pairs(protocol.roles) do
        local def = UnitDefNames[name]
        if def and role == "payload" then
            for _, mount in ipairs(def.weapons) do Script.SetWatchProjectile(mount.weaponDef, true) end
        end
    end
end

function gadget:RecvLuaMsg(message, sender)
    if #message > 260 then return end
    local team, command, body = message:match("^pts1:(%d+):(%a+):(.*)$")
    team = tonumber(team)
    if not team or team > 255 then return end
    local ai, _, host = Spring.GetAIInfo(team)
    local _, _, dead, _, _, ally = Spring.GetTeamInfo(team, false)
    if not ai or host ~= sender or dead then return end
    local frame, p = now(), plans[ally]
    if command == "pool" then
        if not pools[team] or frame > pools[team].frame + 15 then
            pools[team] = decodePool(team, body, frame)
        end
        return
    end
    local id, revision = body:match("^(%d+):(%d+)$")
    if not p or p.id ~= tonumber(id) or p.revision ~= tonumber(revision) or not p.groups[team]
            or p.phase == "return" then return end
    if command ~= "alive" and frame > p.deadline then return end
    if command == "claim" and p.phase == "claim" and not p.claimed[team] then
        for _, member in ipairs(p.groups[team]) do
            if not aircraft(team, member.id, frame) then recover(p, "declined"); return end
        end
        p.claimed[team], p.confirmed[team] = frame, true
        set(team, "active", p.id)
        Spring.Echo("PTSTRIKE_CLAIM", p.id, team, frame)
    elseif command == "ack" and p.phase == "reconfirm" and p.claimed[team] then
        p.claimed[team], p.confirmed[team] = frame, true
        Spring.Echo("PTSTRIKE_ACK", p.id, p.revision, team, frame)
    elseif command == "alive" and p.claimed[team] then
        p.claimed[team] = frame
    elseif command == "decline" then
        unavailableUntil[team] = frame + 90 * second
        recover(p, "declined")
    end
end

function gadget:GameFrame(frame)
    if frame % 6 == 0 then
        for _, ally in ipairs(Spring.GetAllyTeamList()) do
            local p = plans[ally]
            if p then update(p, frame)
            elseif frame % 90 == 0 and frame >= (retry[ally] or 0) then airStart(ally, frame) end
        end
    end
end

function gadget:ProjectileCreated(projectile, unit)
    local p = unit and inFlight[unit]
    if not p then return end
    for _, member in ipairs(p.roster) do
        if member.id == unit and member.attacking == p.target.id and not member.fired then
            member.fired = true
            p.shots = p.shots + 1
            Spring.Echo("PTSTRIKE_ROCKET", p.id, p.revision, now(), member.team, unit, p.target.id, projectile)
            egress(p, member)
            return
        end
    end
end

function gadget:UnitDamaged(id, _, _, _, _, _, _, attacker)
    local p = attacker and inFlight[attacker]
    if not p or id ~= p.target.id then return end
    for _, member in ipairs(p.roster) do
        if member.id == attacker and member.fired and not member.hit then
            member.hit = true
            p.hits = p.hits + 1
            Spring.Echo("PTSTRIKE_HIT", p.id, p.revision, now(), member.team, attacker, id)
            return
        end
    end
end

function gadget:UnitDestroyed(id)
    for _, p in pairs(plans) do
        if p.target.id == id then p.destroyed = true end
    end
end
