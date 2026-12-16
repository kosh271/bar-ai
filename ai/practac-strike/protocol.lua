local M = {}

M.channel = "pts1:"
M.visibility = { allied = true }
M.roles = {
    armliche = "payload",
    armpeep = "scout", armawac = "scout", corfink = "scout", corawac = "scout", legwhisper = "scout",
    armfig = "escort", armhawk = "escort", corveng = "escort",
    corvamp = "escort", legfig = "escort", legafigdef = "escort",
}
M.objectives = {
    armafus = "advanced fusion", corafus = "advanced fusion", legafus = "advanced fusion",
    armfus = "fusion", corfus = "fusion", legfus = "fusion", armckfus = "fusion", corckfus = "fusion",
    armsilo = "nuclear silo", corsilo = "nuclear silo", legsilo = "nuclear silo",
    armamd = "antinuke", corfmd = "antinuke", legabm = "antinuke",
    armshltx = "T3 factory", corgant = "T3 factory", leggant = "T3 factory",
}
M.sam = { armmercury = true, corscreamer = true, leglraa = true }
M.priority = {
    ["advanced fusion"] = 5, ["nuclear silo"] = 4, antinuke = 4, ["T3 factory"] = 3, fusion = 2,
}
M.reasons = {
    lost_target = "No visible replacement in the screened area",
    lost_screen = "The scout or fighter screen fell below the agreed minimum",
    claim_timeout = "An ally did not confirm its aircraft",
    unfilled = "Offers did not cover the required Liches, scout, and fighter screen",
    partner_lost = "An ally stopped reporting or withdrew its aircraft",
    stage_timeout = "The aircraft missed the assembly deadline",
    screen_timeout = "The screen could not open the approach in time",
    launch_timeout = "The pass window expired",
    payload_lost = "All Liches were lost or unavailable",
    unsafe_route = "The available escort cannot cover the observed SAMs",
    declined = "An ally could no longer supply its aircraft",
    missed = "No assigned rocket was confirmed on the objective",
    survived = "The assigned target survived the pass",
    cleared = "The assigned target was destroyed after confirmed rocket damage",
    externally_cleared = "The objective disappeared after launch without confirmed rocket damage",
}
local valueOf = {
    ["advanced fusion"] = "cut their largest power source", fusion = "cut enemy energy production",
    ["nuclear silo"] = "stop nuclear launches", antinuke = "remove nuclear interception",
    ["T3 factory"] = "stop T3 production",
}

function M.clock(frame)
    local seconds = math.floor((frame + 29) / 30)
    return string.format("%d:%02d", math.floor(seconds / 60), seconds % 60)
end

-- One record drives both the machine interface and the chat text.
function M.decode(record)
    local fields = {}
    for value in (record .. "|"):gmatch("(.-)|") do
        fields[#fields + 1] = value
    end
    if #fields ~= 26 or fields[1] ~= "PTS1" then return end
    return {
        id = tonumber(fields[2]), revision = tonumber(fields[3]), event = fields[4],
        frame = tonumber(fields[5]), sender = tonumber(fields[6]), target = tonumber(fields[7]),
        label = fields[8], x = tonumber(fields[9]), z = tonumber(fields[10]),
        deadline = tonumber(fields[11]), payload = tonumber(fields[12]), scouts = tonumber(fields[13]),
        fighters = tonumber(fields[14]), needScouts = tonumber(fields[15]), needFighters = tonumber(fields[16]),
        shots = tonumber(fields[17]), hits = tonumber(fields[18]), reason = fields[19], roster = fields[20],
        stageX = tonumber(fields[21]), stageZ = tonumber(fields[22]), impactETA = tonumber(fields[23]),
        needPayload = tonumber(fields[24]), payloadSurvived = tonumber(fields[25]), payloadCommitted = tonumber(fields[26]),
    }
end

local function force(r)
    local result = {}
    local function add(count, singular, plural)
        if count > 0 then result[#result + 1] = count .. " " .. (count == 1 and singular or plural) end
    end
    add(r.payload, "Liche", "Liches")
    add(r.scouts, "scout", "scouts")
    add(r.fighters, "fighter", "fighters")
    return table.concat(result, ", ")
end

function M.describe(r)
    local target = string.format("%s at (%d, %d)", r.label, r.x, r.z)
    local prefix = string.format("[Air strike %d.%d] ", r.id, r.revision)
    local event = r.event
    if event == "propose" or event == "retarget" then
        local lead = event == "retarget" and "New target: " or "Propose striking "
        local missing = force({ payload = r.needPayload, scouts = r.needScouts, fighters = r.needFighters })
        local need = missing ~= "" and " Need " .. missing .. " from allies." or " Can take additional allies."
        if event == "retarget" then need = "" end
        local offer = event == "retarget" and " Reconfirming " or " I can bring "
        local risk = r.label == "advanced fusion" and " Its destruction blast can kill Liches on the pass." or ""
        return prefix .. lead .. target .. " to " .. (valueOf[r.label] or "hit their base core")
            .. "." .. offer .. force(r) .. "." .. need .. " Screen flies first to draw SAM fire, then Liches fire together."
            .. risk .. " First impact estimated near " .. M.clock(r.impactETA) .. ". Confirm by " .. M.clock(r.deadline) .. "."
    elseif event == "offer" then
        return prefix .. "I can bring " .. force(r) .. " for the pass on " .. target .. "."
    elseif event == "commit" then
        return prefix .. "Confirmed " .. force(r)
            .. string.format(". Assemble at (%d, %d) by ", r.stageX, r.stageZ) .. M.clock(r.deadline)
            .. ". Hold fire until the screen opens the approach. First impact estimated near "
            .. M.clock(r.impactETA) .. "."
    elseif event == "ready" then
        return prefix .. "Scout and fighters are ahead. Liches are on their final run to " .. target
            .. ". Expected first impact near " .. M.clock(r.impactETA) .. "."
    elseif event == "withdraw" then
        local reason = M.reasons[r.reason]
        return prefix .. (reason and reason .. ". " or "") .. "Aircraft are heading out. "
            .. r.shots .. " rockets released so far."
    elseif event == "abort" or event == "result" then
        local survivors = r.payloadCommitted > 0
            and " Liches surviving at handoff: " .. r.payloadSurvived .. " of " .. r.payloadCommitted .. "."
            or ""
        return prefix .. (M.reasons[r.reason] or "Strike ended") .. ". "
            .. r.shots .. " rockets released, " .. r.hits .. " confirmed hits on the assigned target." .. survivors
    end
end

return M
