return {
    {
        key = "profile",
        name = "Profile",
        desc = "Vein's opening and expansion policy.",
        type = "list",
        def = "survey",
        items = {
            {key = "survey", name = "Survey", desc = "Open on a nearby metal cluster and adjust tech and military spending to hostile distance."},
        },
    },
    {
        key = "trace",
        name = "Telemetry Trace",
        desc = "Optional structured decision and belief telemetry for Vein Inspector.",
        type = "list",
        def = "off",
        items = {
            {key = "off", name = "Off", desc = "Disable structured telemetry (default, zero overhead)."},
            {key = "ring", name = "Ring Buffer", desc = "Keep recent telemetry in memory only."},
            {key = "record", name = "Record File", desc = "Write NDJSON telemetry to the Vein traces cache."},
            {key = "live", name = "Live Tap", desc = "Expose a loopback TCP telemetry stream for Studio Inspector."},
        },
    },
}
