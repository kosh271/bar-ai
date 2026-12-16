function widget:GetInfo()
    return { name = "PracTac allied air strike chat", enabled = true, layer = 0 }
end

local protocol = VFS.Include("luarules/utilities/ptstrike_protocol.lua")
local seen = {}

function widget:RecvSkirmishAIMessage(team, message)
    if not message or message:sub(1, #protocol.channel) ~= protocol.channel then return end
    local ai, _, host = Spring.GetAIInfo(team)
    if ai and host == Spring.GetMyPlayerID() then
        Spring.SendLuaRulesMsg(protocol.channel .. team .. ":" .. message:sub(#protocol.channel + 1))
    end
    return "ok"
end

local function show(team, entry)
    local r = protocol.decode(entry)
    local description = r and protocol.describe(r)
    if not description then return end
    local _, _, _, name = Spring.GetAIInfo(r.sender)
    name = name or ("Bot " .. r.sender)
    if WG.chat and WG.chat.addChatLine then
        WG.chat.addChatLine(r.frame, 1, name, name, description, nil, false, nil, "TEAM")
    end
    if r.event == "propose" or r.event == "retarget" then
        Spring.MarkerAddPoint(r.x, Spring.GetGroundHeight(r.x, r.z), r.z, name .. " air strike", true)
    end
    Spring.Echo("PTSTRIKE_CHAT", team, r.sender, entry, description)
end

function widget:GameFrame(frame)
    if frame % 10 ~= 0 then return end
    local spectator = Spring.GetSpectatingState()
    local watchAll = spectator and Spring.GetConfigInt("PracTacCoordinationSpectator", 0) == 1
    if spectator and not watchAll then return end
    local teams = watchAll and Spring.GetTeamList() or {Spring.GetMyTeamID()}
    for _, team in ipairs(teams) do
        local cursor = Spring.GetTeamRulesParam(team, "ptstrike_chat_count") or 0
        for index = math.max((seen[team] or 0) + 1, cursor - 31), cursor do
            local message = Spring.GetTeamRulesParam(team, "ptstrike_chat_" .. index % 32)
            -- Each team sees the same ally transcript. The slot index also de-duplicates a spectator's view.
            if message and (not watchAll or not seen[message]) then
                show(team, message)
                if watchAll then seen[message] = true end
            end
        end
        seen[team] = cursor
    end
end
