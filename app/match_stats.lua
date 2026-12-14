function widget:GetInfo()
    return {
        name = "Studio Match Statistics",
        desc = "Writes team totals to the headless match log",
        layer = -100000,
        enabled = true,
    }
end

local fields = {
    "damageDealt", "damageReceived", "metalProduced", "energyProduced",
    "metalUsed", "energyUsed", "metalExcess", "energyExcess",
    "metalReceived", "energyReceived", "unitsProduced", "unitsKilled", "unitsDied",
}

local gameOver = false
local tacticalNames = {armemp = true, cortron = true, legperdition = true}
local tacticalUnits = {}
local tacticalHistory = {}
local seenTacticalProjectiles = {}

function widget:UnitFinished(id, defID, team)
    local def = UnitDefs[defID]
    if def and tacticalNames[def.name] then
        local xp = Spring.GetUnitExperience(id) or 0
        local entry = {id = id, name = def.name, team = team, initialXP = xp, maxXP = xp, kills = 0,
            shotsObserved = 0, stockpileWeapons = {}}
        for _, mount in ipairs(def.weapons or {}) do
            local weapon = WeaponDefs[mount.weaponDef]
            if weapon and weapon.stockpile then
                entry.stockpileWeapons[mount.weaponDef] = true
            end
        end
        tacticalUnits[id] = entry
        tacticalHistory[#tacticalHistory + 1] = entry
    end
end

function widget:UnitDestroyed(id, defID, team, attackerID, attackerDefID, attackerTeam, weaponID)
    local attacker = tacticalUnits[attackerID]
    if attacker and attackerTeam == attacker.team and UnitDefs[attackerDefID] and
       UnitDefs[attackerDefID].name == attacker.name and
       team ~= Spring.GetGaiaTeamID() and not Spring.AreTeamsAllied(attackerTeam, team) then
        attacker.kills = attacker.kills + 1
    end
    local launcher = tacticalUnits[id]
    if launcher then
        local xp = Spring.GetUnitExperience(id)
        if xp and xp > launcher.maxXP then
            launcher.maxXP = xp
        end
    end
    tacticalUnits[id] = nil
end

local function sampleTactical()
    for id, launcher in pairs(tacticalUnits) do
        local xp = Spring.GetUnitExperience(id)
        if xp and xp > launcher.maxXP then
            launcher.maxXP = xp
        end
    end
end

-- Sample projectiles rather than inferring fire from experience. Fast projectiles can
-- disappear between samples, so this is a lower bound on shots, not a hit count.
local function sampleTacticalShots()
    if not next(tacticalUnits) then
        seenTacticalProjectiles = {}
        return
    end
    local seenNow = {}
    local projectiles = Spring.GetProjectilesInRectangle(0, 0, Game.mapSizeX, Game.mapSizeZ, false, true) or {}
    for _, projectile in ipairs(projectiles) do
        if seenTacticalProjectiles[projectile] then
            seenNow[projectile] = true
        else
            local owner = Spring.GetProjectileOwnerID(projectile)
            local launcher = owner and tacticalUnits[owner]
            local weapon = launcher and Spring.GetProjectileDefID(projectile)
            if weapon and launcher.stockpileWeapons[weapon] and
               Spring.GetProjectileTeamID(projectile) == launcher.team then
                launcher.shotsObserved = launcher.shotsObserved + 1
                seenNow[projectile] = true
            end
        end
    end
    seenTacticalProjectiles = seenNow
end

local function reportTactical()
    sampleTactical()
    for _, launcher in ipairs(tacticalHistory) do
        Spring.Echo(string.format(
            "Studio tactical experience: team=%d unit=%d type=%s gained=%.8f kills=%d",
            launcher.team, launcher.id, launcher.name, launcher.maxXP - launcher.initialXP, launcher.kills))
        Spring.Echo(string.format(
            "Studio tactical shots: team=%d unit=%d type=%s observed=%d",
            launcher.team, launcher.id, launcher.name, launcher.shotsObserved))
    end
end

local function report(frame, logTotals)
    if frame <= 0 then
        return
    end
    local lines = {tostring(frame)}
    local gaia = Spring.GetGaiaTeamID()
    for _, team in ipairs(Spring.GetTeamList()) do
        if team ~= gaia then
            local count = Spring.GetTeamStatsHistory(team)
            local samples = count and Spring.GetTeamStatsHistory(team, count, count)
            local sample = samples and samples[1]
            if sample then
                local totals = {}
                for _, field in ipairs(fields) do
                    if type(sample[field]) == "number" then
                        totals[#totals + 1] = string.format("%s=%.6f", field, sample[field])
                    end
                end
                local line = string.format("Team %d stats: %s", team, table.concat(totals, ", "))
                lines[#lines + 1] = line
                if logTotals then
                    Spring.Echo(line)
                end
            end
        end
    end
    local snapshot = io.open("LuaUI/Config/studio_match_live.txt", "wb")
    if snapshot then
        lines[#lines + 1] = "end\n"
        snapshot:write(table.concat(lines, "\n"))
        snapshot:close()
    end
end

function widget:GameFrame(frame)
    sampleTactical()
    if frame % 15 == 0 then
        sampleTacticalShots()
    end
    if not gameOver and frame % 450 == 1 then
        report(frame, frame > 1 and frame % 900 == 1)
    end
end

function widget:GameOver()
    if not gameOver then
        gameOver = true
        local frame = Spring.GetGameFrame()
        Spring.Echo("Studio match GameOver frame: " .. frame)
        report(frame, true)
        reportTactical()
    end
end

function widget:Shutdown()
    if not gameOver then
        report(Spring.GetGameFrame(), true)
        reportTactical()
    end
end
