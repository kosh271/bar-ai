-- Read-only headless instrumentation. Never issue orders or feed the AI.
-- Record completed units at one-minute intervals and once at the outcome.
function widget:GetInfo()
    return { name = "Vein Duel Observer", layer = -100000, enabled = true }
end

local done = false

local function sample(frame, team)
    local mex, army, defense, commander = 0, 0, 0, 0
    local counts = {}
    for _, id in ipairs(Spring.GetTeamUnits(team) or {}) do
        local def = UnitDefs[Spring.GetUnitDefID(id)]
        local hp, _, _, _, built = Spring.GetUnitHealth(id)
        if def and built and built >= 1 then
            counts[def.name] = (counts[def.name] or 0) + 1
            if def.extractsMetal > 0 then mex = mex + 1 end
            if def.customParams.iscommander or def.name:match("^...com$") then
                commander = hp
            elseif #def.weapons > 0 then
                if def.speed == 0 then
                    defense = defense + def.metalCost
                elseif not def.isBuilder then
                    army = army + def.metalCost
                end
            end
        end
    end
    local names = {}
    for name, n in pairs(counts) do
        names[#names + 1] = name .. "=" .. n
    end
    table.sort(names)
    Spring.Echo(("VEIN_TEAM frame=%d team=%d mex=%d army_metal=%d defense_metal=%d commander_hp=%d | %s")
        :format(frame, team, mex, army, defense, commander, table.concat(names, " ")))
end

function widget:GameFrame(frame)
    if not done and frame % 1800 == 0 then
        sample(frame, 0)
        sample(frame, 1)
    end
end

function widget:GameOver(winners)
    done = true
    local frame = Spring.GetGameFrame()
    sample(frame, 0)
    sample(frame, 1)
    Spring.Echo(("VEIN_RESULT frame=%d winners=%s"):format(frame, table.concat(winners or {}, ",")))
end

function widget:Shutdown()
    if not done then
        Spring.Echo(("VEIN_LIMIT frame=%d"):format(Spring.GetGameFrame()))
    end
end
