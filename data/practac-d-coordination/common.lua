local M = {}

M.channel = "pdc1:"
M.active = "pdc_active"
M.ready = "pdc_ready_eta"
M.launch = "pdc_launch"
M.contactLow = "pdc_contact_low"
M.contactHigh = "pdc_contact_high"
M.lastPlan = "pdc_last_plan"
M.outcome = "pdc_outcome"
M.allied = { allied = true }

function M.distance(x, z, tx, tz)
    return math.sqrt((x - tx)^2 + (z - tz)^2)
end

local profiles = {}

function M.fire(def)
    if not def or def.canFly then
        return 0, 0
    end
    local known = profiles[def.id]
    if not known then
        local dps, range = 0, 0
        for _, weapon in ipairs(def.weapons) do
            local spec = WeaponDefs[weapon.weaponDef]
            local targets = weapon.onlyTargets
            local airOnly = targets and targets.vtol and not (targets.ground or targets.notair or targets.surface)
            if not airOnly and not spec.paralyzer and spec.type ~= "TorpedoLauncher" then
                local damage = spec.damages[0] or 0
                if damage > 0 and spec.range > 0 and spec.reload > 0 then
                    dps = dps + damage * (spec.salvoSize or 1) * (spec.projectiles or 1) / spec.reload
                    range = math.max(range, spec.range)
                end
            end
        end
        known = { dps, range }
        profiles[def.id] = known
    end
    return known[1], known[2]
end

function M.units(team, encoded, trim)
    if #encoded == 0 then
        return nil, "no_squad"
    end
    if not encoded:match("^%d[%d,]*$") or #encoded > 40 then
        return nil, "roster_invalid"
    end
    local group = { units = {}, members = {}, seen = {}, x = 0, z = 0, range = 0 }
    local rejected
    for token in encoded:gmatch("%d+") do
        local id = tonumber(token)
        local def = UnitDefs[Spring.GetUnitDefID(id)]
        local dps, range = M.fire(def)
        if group.seen[id] or Spring.GetUnitTeam(id) ~= team or dps == 0
                or not def.moveDef or def.isBuilder or def.speed <= 0 or def.minWaterDepth > 0 then
            return nil, "roster_invalid"
        end
        local ux, _, uz = Spring.GetUnitPosition(id)
        local health, maximum, _, _, progress = Spring.GetUnitHealth(id)
        if ux and health and health >= maximum * 0.7 and progress == 1 then
            group.units[#group.units + 1], group.seen[id] = id, true
            group.members[#group.members + 1] = { id = id, def = def, x = ux, z = uz, health = health,
                dps = dps, range = range }
            group.x, group.z, group.range = group.x + ux, group.z + uz, group.range + range
        elseif not trim then
            return nil, "squad_unhealthy"
        else
            rejected = "squad_unhealthy"
        end
    end
    local count = #group.units
    if count < 2 or count > 5 then
        return nil, rejected or "roster_invalid"
    end
    group.roster = table.concat(group.units, ",")
    group.x, group.z, group.range = group.x / count, group.z / count, group.range / count
    for _, member in ipairs(group.members) do
        if M.distance(member.x, member.z, group.x, group.z) > 500 then
            return nil, "squad_scattered"
        end
    end
    return group
end

function M.observed(team, ally, unit)
    local los = Spring.GetUnitLosState(unit, ally)
    local owner = Spring.GetUnitTeam(unit)
    return los and los.los and owner and owner ~= Spring.GetGaiaTeamID()
        and not Spring.AreTeamsAllied(team, owner)
end

-- Only observed enemies contribute to the opportunity or route risk.
function M.defenders(team, ally, x, z, radius)
    local defenders = {}
    for _, unit in ipairs(Spring.GetUnitsInCylinder(x, z, radius or 900)) do
        if M.observed(team, ally, unit) then
            local def = UnitDefs[Spring.GetUnitDefID(unit)]
            local dps, range = M.fire(def)
            if dps > 0 then
                local ux, _, uz = Spring.GetUnitPosition(unit)
                local health, maximum, _, _, progress = Spring.GetUnitHealth(unit)
                if health and progress == 1 then
                    defenders[#defenders + 1] = { id = unit, def = def, x = ux, z = uz, health = health,
                        maximum = maximum, dps = dps, range = range }
                end
            end
        end
    end
    return defenders
end

function M.safePoint(defenders, x, z)
    for _, defender in ipairs(defenders) do
        if M.distance(x, z, defender.x, defender.z) < defender.range + 55 then
            return false
        end
    end
    return true
end

-- The observed range advantage changes how much firepower can be brought to bear.
function M.strength(units, opposingRange)
    local power = 0
    for _, unit in ipairs(units) do
        local rangeFactor = math.max(0.75, math.min(1.25, (unit.range - opposingRange) / 1300 + 1))
        power = power + math.sqrt(unit.dps * unit.health) * rangeFactor
    end
    return power
end

function M.required(defenders, a, b)
    return M.strength(defenders, math.max(a.range, b.range)) * 1.25
end

function M.homeCovered(team, ally, group)
    local x, _, z = Spring.GetTeamStartPosition(team)
    if not x or x < 0 or z < 0 then
        return false
    end
    for _, attacker in ipairs(M.defenders(team, ally, x, z, 1150)) do
        local cover = 0
        for _, unit in ipairs(Spring.GetUnitsInCylinder(attacker.x, attacker.z, 1000, team)) do
            if not group.seen[unit] then
                local def = UnitDefs[Spring.GetUnitDefID(unit)]
                local dps, range = M.fire(def)
                local ux, _, uz = Spring.GetUnitPosition(unit)
                local health, _, _, _, progress = Spring.GetUnitHealth(unit)
                local reach = range + (def.isImmobile and 25 or 270)
                if dps > 0 and health and progress == 1 and M.distance(ux, uz, attacker.x, attacker.z) <= reach then
                    cover = cover + math.sqrt(dps * health)
                end
            end
        end
        if cover < math.sqrt(attacker.dps * attacker.health) then
            return false
        end
    end
    return true
end

function M.asset(def)
    return def and (def.extractsMetal > 0 or def.isFactory)
end

function M.objective(team, ally, target, kind)
    if kind == "relief" then
        local owner = Spring.GetUnitTeam(target)
        if not owner or not Spring.AreTeamsAllied(team, owner)
                or not M.asset(UnitDefs[Spring.GetUnitDefID(target)]) then
            return
        end
        local x, _, z = Spring.GetUnitPosition(target)
        local _, _, _, _, progress = Spring.GetUnitHealth(target)
        if not x or progress ~= 1 then
            return
        end
        local hostile = {}
        for _, enemy in ipairs(M.defenders(team, ally, x, z, 760)) do
            if not enemy.def.isImmobile and M.distance(x, z, enemy.x, enemy.z) <= enemy.range + 280 then
                hostile[#hostile + 1] = enemy
            end
        end
        if #hostile > 0 then
            return { x = x, z = z, assets = {target}, defenders = hostile }
        end
        return
    end
    if not M.observed(team, ally, target) then
        return
    end
    local def = UnitDefs[Spring.GetUnitDefID(target)]
    local dps, range = M.fire(def)
    if not def or not def.isImmobile or dps <= 0 then
        return
    end
    local x, _, z = Spring.GetUnitPosition(target)
    local assets = {}
    for _, unit in ipairs(Spring.GetUnitsInCylinder(x, z, 650)) do
        if M.observed(team, ally, unit) then
            if M.asset(UnitDefs[Spring.GetUnitDefID(unit)]) then
                assets[#assets + 1] = unit
            end
        end
    end
    if #assets > 0 then
        table.sort(assets)
        return { x = x, z = z, range = range, assets = assets, defenders = M.defenders(team, ally, x, z) }
    end
end

function M.route(def, x, z, tx, tz, radius, defenders)
    if M.distance(x, z, tx, tz) <= radius then
        return 0
    end
    local path = Spring.RequestPath(def.moveDef.id, x, Spring.GetGroundHeight(x, z), z,
        tx, Spring.GetGroundHeight(tx, tz), tz, radius)
    local points = path and path:GetPathWayPoints()
    local ending = points and points[#points]
    if not ending or M.distance(ending[1], ending[3], tx, tz) > radius + 65 then
        return
    end
    local length = 0
    for _, point in ipairs(points) do
        if defenders and not M.safePoint(defenders, point[1], point[3]) then
            return
        end
        local step = M.distance(x, z, point[1], point[3])
        if step > 0 and M.distance(point[1], point[3], tx, tz) <= radius then
            -- The path can end at the target center. Estimate arrival at the range boundary.
            local dx, dz = point[1] - x, point[3] - z
            local ox, oz = x - tx, z - tz
            local projection = ox * dx + oz * dz
            local discriminant = projection^2 - step^2 * (ox^2 + oz^2 - radius^2)
            local fraction = (-projection - math.sqrt(math.max(0, discriminant))) / step^2
            return length + step * math.max(0, math.min(1, fraction))
        end
        length = length + step
        x, z = point[1], point[3]
    end
    return length
end

function M.reliefRoute(group, objective, earlyPoint)
    local nearest, distance
    for _, enemy in ipairs(objective.defenders) do
        local d = M.distance(group.x, group.z, enemy.x, enemy.z)
        if not distance or d < distance or (d == distance and enemy.id < nearest.id) then
            nearest, distance = enemy, d
        end
    end
    local dx, dz = group.x - nearest.x, group.z - nearest.z
    local angle = math.atan2(dz, dx)
    local range = group.range
    for _, member in ipairs(group.members) do
        range = math.min(range, member.range)
    end
    local best
    local points = {}
    if earlyPoint then
        points[#points + 1] = earlyPoint
    end
    for _, offset in ipairs({0, 0.65, -0.65, 1.15, -1.15}) do
        points[#points + 1] = {math.floor(nearest.x + math.cos(angle + offset) * range * 0.68),
            math.floor(nearest.z + math.sin(angle + offset) * range * 0.68)}
    end
    for _, point in ipairs(points) do
        local x, z = point[1], point[2]
        if M.distance(x, z, objective.x, objective.z) <= 850
                and M.distance(x, z, nearest.x, nearest.z) <= range * 0.85
                and x > 32 and z > 32 and x < Game.mapSizeX - 32 and z < Game.mapSizeZ - 32 then
            local estimates = {}
            for _, member in ipairs(group.members) do
                local length = Spring.TestMoveOrder(member.def.id, x, Spring.GetGroundHeight(x, z), z)
                    and M.route(member.def, member.x, member.z, x, z, 55)
                if not length then
                    break
                end
                estimates[#estimates + 1] = math.ceil(length / member.def.speed * 30) + 24
            end
            if #estimates == #group.members then
                table.sort(estimates)
                if not best or estimates[2] < best.eta then
                    best = { x = x, z = z, eta = estimates[2], last = estimates[#estimates] }
                end
            end
        end
    end
    return best
end

function M.reliefDeadline(asset, frame)
    local observedAt = Spring.GetUnitRulesParam(asset, "pdc_damage_observed")
    local rate = Spring.GetUnitRulesParam(asset, "pdc_damage_per_frame")
    local health = Spring.GetUnitHealth(asset)
    if observedAt and rate and rate > 0 and health and frame - observedAt <= 45 then
        return frame + math.floor(health / rate)
    end
end

function M.report(event, ...)
    Spring.Echo("PDC", event, Spring.GetGameFrame(), ...)
end

return M
