function gadget:GetInfo()
    return { name = "PracTac-D coordination witness", enabled = true, layer = 10000 }
end

if not gadgetHandler:IsSyncedCode() then
    return
end

local labels, firstContact = {}, {}
local options = Spring.GetModOptions()
local relief = tostring(options.pdc_relief) == "1"
local asset, raiders = nil, {}

local function report(event, ...)
    Spring.Echo("PDC_WITNESS", event, Spring.GetGameFrame(), ...)
end

if tostring(options.pdc_free) == "1" then
    local opened = {}

    function gadget:GameFrame(frame)
        if frame == 1 then
            for _, team in ipairs(Spring.GetTeamList()) do
                if team ~= Spring.GetGaiaTeamID() then
                    for _, unit in ipairs(Spring.GetTeamUnits(team)) do
                        if UnitDefs[Spring.GetUnitDefID(unit)].customParams.iscommander then
                            local x, _, z = Spring.GetUnitPosition(unit)
                            report("start", team, math.floor(x), math.floor(z))
                            break
                        end
                    end
                end
            end
        end
    end

    function gadget:UnitFinished(_, defID, team)
        local def = UnitDefs[defID]
        if not opened[team] and def.isFactory then
            opened[team] = true
            report("factory", team, def.name)
        end
    end

    function gadget:UnitDestroyed(unit, defID, team, _, _, enemy)
        local def = UnitDefs[defID]
        if not enemy or Spring.AreTeamsAllied(team, enemy) then
            return
        end
        local x, _, z = Spring.GetUnitPosition(unit)
        local hx, _, hz = Spring.GetTeamStartPosition(team)
        local home = x and hx and hx >= 0 and (x - hx)^2 + (z - hz)^2 <= 1200^2
        local _, _, _, _, progress = Spring.GetUnitHealth(unit)
        report("free_loss", team, math.floor(def.metalCost * (progress or 1) + 0.5), home and 1 or 0)
    end

    return
end

local function spawn(label, name, team, x, z)
    local y = Spring.GetGroundHeight(x, z)
    local unit = assert(Spring.CreateUnit(name, x, y, z, 0, team), name .. " spawn failed")
    labels[unit] = label
    report("spawn", label, team, unit, x, z, name)
    return unit
end

function gadget:GameFrame(frame)
    if frame == 120 then
        local a, b = 0, 1
        local mixed = tostring(options.pdc_mixed) == "1"
        if options.pdc_swap == "1" then
            a, b = 1, 0
        end
        if relief then
            asset = spawn("protected", "armvp", 0, 10000, 3950)
            for index = 1, 7 do
                local id = spawn("raider" .. index, "corthud", 2, 10230 + (index % 2) * 55,
                    3950 + (index - 4) * 65)
                raiders[#raiders + 1] = id
                Spring.GiveOrderToUnit(id, CMD.FIRE_STATE, {0}, {})
            end
        else
            spawn("turret1", "corhlt", 2, 10000, 3950)
            spawn("turret2", mixed and "corhllt" or "corhlt", 2, 10145, 3910)
            spawn("mex1", "cormex", 2, 10230, 4015)
            spawn("mex2", "cormex", 2, 10120, 4095)
            spawn("mex3", "cormex", 2, 10270, 3870)
        end
        spawn("vision", "armeyes", 0, 10040, 4140)
        spawn("vision", "armeyes", 0, 10270, 3950)
        Spring.SetTeamResource(2, "energy", 1000)
        for index = 1, 5 do
            local offset = (index - 3) * 46
            spawn("squad", "armstump", a, 9010 + (index % 2) * 50, 3670 + offset)
            if not mixed or index < 5 then
                spawn("squad", mixed and "armrock" or "armstump", b, 9060 + offset, 4770 + (index % 2) * 40)
            end
        end
        for index = 1, 2 do
            spawn("reserve", "armstump", 0, 2100 + index * 64, 7635)
            spawn("reserve", "armstump", 1, 2600 + index * 64, 7800)
        end
    end
    if relief and frame == 560 and Spring.GetUnitTeam(asset) == 0 then
        for _, id in ipairs(raiders) do
            if Spring.GetUnitTeam(id) == 2 then
                Spring.GiveOrderToUnit(id, CMD.FIRE_STATE, {2}, {})
                Spring.GiveOrderToUnit(id, CMD.ATTACK, {asset}, {})
            end
        end
    end
    if relief and frame == 1800 then
        report("asset_retained", Spring.GetUnitTeam(asset) == 0 and 1 or 0)
    end
    if options.pdc_remove_peer == "1" then
        -- For the failure case, remove the peer force only after its staged lease exists.
        local active = Spring.GetTeamRulesParam(1, "pdc_active") or 0
        if active > 0 and not firstContact.removed then
            firstContact.removed = true
            local tanks = {}
            for _, unit in ipairs(Spring.GetTeamUnits(1)) do
                if labels[unit] == "squad" then
                    tanks[#tanks + 1] = unit
                end
            end
            for _, unit in ipairs(tanks) do
                Spring.DestroyUnit(unit, false, true)
            end
            report("peer_removed", active)
        end
    end
end

function gadget:UnitDamaged(unit, _, _, damage, paralyzer, _, _, attacker, _, team)
    local label = labels[unit]
    if not paralyzer and damage > 0 and label and labels[attacker] == "squad"
            and (label:match("^turret") or label:match("^mex") or label:match("^raider")) then
        report("damage", team, label, math.floor(damage), attacker)
        if not firstContact[team] then
            firstContact[team] = true
            report("contact", team, label, attacker)
        end
    end
end

function gadget:UnitDestroyed(unit, defID, team, attacker, _, attackerTeam)
    local label = labels[unit]
    if label then
        report("loss", team, label, UnitDefs[defID].metalCost, attacker and (attackerTeam or -1) or -1)
    end
end
