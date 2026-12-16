function gadget:GetInfo()
    return { name = "Allied air strike witness", enabled = true, layer = 10000 }
end

if not gadgetHandler:IsSyncedCode() then
    function gadget:GameFrame(frame)
        if frame >= 5700 then Spring.SendCommands("quitforce") end
    end
    return
end

local tag, roles, projectiles = {}, {}, {}
local core, sam, failureAt, firstMove, firstScreen
local function log(event, ...)
    Spring.Echo("PTSTRIKE_WITNESS", Spring.GetGameFrame(), event, ...)
end

local function unit(label, name, team, x, z, role)
    local id = assert(Spring.CreateUnit(name, x, Spring.GetGroundHeight(x, z), z, 0, team), name)
    tag[id], roles[id] = label, role
    if role or label == "sam" then
        for _, weapon in ipairs(UnitDefNames[name].weapons) do Script.SetWatchProjectile(weapon.weaponDef, true) end
    end
    log("created", label, id, team)
    return id
end

function gadget:GameFrame(frame)
    if frame == 120 then
        unit("observer", "armeyes", 0, 6448, 7745)
        unit("sam_observer", "armeyes", 0, 5000, 7530)
        core = unit("core", "corafus", 3, 6448, 7592)
        Spring.SetUnitMaxHealth(core, 18700)
        Spring.SetUnitHealth(core, 18700)
        unit("near_decoy", "corllt", 3, 3710, 7390)
        unit("far_decoy", "coracv", 3, 5100, 7900)
        sam = unit("sam", "corscreamer", 3, 5100, 7570)
        local points = {{1440, 6780}, {1970, 7110}, {2360, 8080}, {2830, 7840}}
        for i, p in ipairs(points) do
            local team = i <= 2 and 0 or 2
            unit("liche" .. i, "armliche", team, p[1], p[2], "payload")
        end
        unit("scout", "armpeep", 2, 2140, 7820, "scout")
        if witnessCase ~= "unfilled" then
            for i = 1, 14 do
                unit("fighter" .. i, "armfig", 1, 1900 + 55 * i, 7240 + 65 * (i % 4), "escort")
            end
        end
    end
    if (witnessCase == "retarget" or witnessCase == "lost_target") and firstScreen and frame == firstScreen + 1 then
        log("remove_core", core)
        Spring.DestroyUnit(core, false, true)
        failureAt = frame
    elseif witnessCase == "retarget" and failureAt and frame == failureAt + 38 then
        local alternate = unit("alternate", "corfus", 3, 6512, 7300)
        Spring.SetUnitMaxHealth(alternate, 18700)
        Spring.SetUnitHealth(alternate, 18700)
        unit("second_observer", "armeyes", 2, 6550, 7320)
    elseif witnessCase == "abort" and firstMove and frame == firstMove + 2 then
        log("remove_fighters")
        for _, id in ipairs(Spring.GetTeamUnits(1)) do
            if roles[id] == "escort" then Spring.DestroyUnit(id, false, true) end
        end
    end
    for projectile in pairs(projectiles) do
        local kind, target = Spring.GetProjectileTarget(projectile)
        if kind == string.byte("u") then log("sam_target", tag[target] or "-", target) end
        projectiles[projectile] = nil
    end
end

function gadget:UnitCommand(id, _, team, cmd, params)
    if not roles[id] or (Spring.GetTeamRulesParam(team, "ptstrike_active") or 0) == 0 then return end
    if cmd == CMD.MOVE and roles[id] == "payload" and not firstMove then firstMove = Spring.GetGameFrame() end
    if cmd == CMD.MOVE then log("move", tag[id], math.floor(params[1]), math.floor(params[3])) end
    if cmd == CMD.MOVE and roles[id] == "escort" and params[1] > 6100 and not firstScreen then
        firstScreen = Spring.GetGameFrame()
    end
    if cmd == CMD.ATTACK and roles[id] == "payload" then
        local states = Spring.GetUnitStates(id)
        log("attack", tag[id], tag[params[1]] or "-", states.firestate, team)
    end
end

function gadget:ProjectileCreated(projectile, owner)
    if owner == sam then projectiles[projectile] = true end
    if roles[owner] == "payload" then
        log("rocket", tag[owner], projectile, Spring.GetTeamRulesParam(Spring.GetUnitTeam(owner), "ptstrike_active") or 0)
    end
end

function gadget:UnitDamaged(id, _, _, damage, _, weapon, _, attacker)
    if attacker == sam and roles[id] then
        log("sam_hit", tag[id], math.floor(damage))
    elseif roles[attacker] == "payload" and tag[id] then
        log("impact", tag[attacker], tag[id], math.floor(damage))
    elseif roles[id] == "payload" then
        log("payload_damage", tag[id], tag[attacker] or tostring(attacker), weapon, math.floor(damage))
    end
end

function gadget:UnitDestroyed(id)
    if tag[id] then log("destroyed", tag[id], id) end
end
