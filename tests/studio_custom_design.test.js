"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

global.window = {};
require("../web/studio/config.js");
require("../web/studio/custom-design.js");

const CustomDesign = global.window.StudioCustomDesign;
const StudioConfig = global.window.StudioConfig;

test("designNavItems falls back to null when design_ui is unset or unknown", () => {
    assert.equal(CustomDesign.designNavItems(""), null);
    assert.equal(CustomDesign.designNavItems(null), null);
    assert.equal(CustomDesign.designNavItems(undefined), null);
    assert.equal(CustomDesign.designNavItems("unknown_pack"), null);
});

test("zathras pack registers 5 pages with valid metadata and guides", () => {
    const items = CustomDesign.designNavItems("zathras");
    assert.ok(Array.isArray(items));
    assert.deepEqual(
        items.map(i => i.page),
        ["zathras_overview", "zathras_terrain", "zathras_economy", "zathras_combat", "advanced"],
    );
    for (const item of items) {
        if (item.page === "advanced") continue;
        const meta = CustomDesign.getPageMeta(item.page);
        assert.ok(Array.isArray(meta) && meta[0].length > 0, `missing meta for ${item.page}`);
        const guide = CustomDesign.getGuide(item.page);
        assert.ok(guide && typeof guide.intro === "string" && guide.intro.length > 0, `missing guide for ${item.page}`);
        assert.ok(Array.isArray(guide.brief) && guide.brief.length > 0);
        assert.ok(Array.isArray(guide.detail) && guide.detail.length > 0);
        assert.ok(Array.isArray(guide.glossary) && guide.glossary.length > 0);
    }
    const opts = CustomDesign.listOptions();
    assert.ok(opts.some(o => o.value === ""));
    assert.ok(opts.some(o => o.value === "zathras"));
});

test("resolvePageForProject transitions cleanly between default, zathras, and shared pages", () => {
    const shared = new Set(["projects", "runtime", "match", "telemetry"]);
    assert.equal(CustomDesign.resolvePageForProject("projects", "zathras", shared), "projects");
    assert.equal(CustomDesign.resolvePageForProject("telemetry", "", shared), "telemetry");
    assert.equal(CustomDesign.resolvePageForProject("opening", "zathras", shared), "zathras_overview");
    assert.equal(CustomDesign.resolvePageForProject("zathras_terrain", "", shared), "overview");
    assert.equal(CustomDesign.resolvePageForProject("zathras_terrain", "unknown", shared), "overview");
    assert.equal(CustomDesign.resolvePageForProject("zathras_terrain", "zathras", shared), "zathras_terrain");
    assert.equal(CustomDesign.resolvePageForProject("advanced", "zathras", shared), "advanced");
    assert.equal(CustomDesign.resolvePageForProject("advanced", "", shared), "advanced");
});

test("extractKeyComments reads comments above keys and StudioConfig.scalar preserves them", () => {
    const sample = [
        "{",
        "  \"expansion\": {",
        "    // Max slope allowed for ground builders.",
        "    // Keeps units off sheer cliffs.",
        "    \"max_ground_builder_slope\": 0.34,",
        "    \"require_land_reachable_build_sites\": true",
        "  }",
        "}",
    ].join("\n");
    const comments = CustomDesign.extractKeyComments(sample);
    assert.equal(
        comments.get("expansion.max_ground_builder_slope"),
        "Max slope allowed for ground builders. Keeps units off sheer cliffs.",
    );
    const root = StudioConfig.parse(sample);
    const node = StudioConfig.at(root, ["expansion", "max_ground_builder_slope"]);
    const updated = StudioConfig.scalar(sample, node, 0.28);
    assert.match(updated, /\/\/ Max slope allowed for ground builders\./);
    assert.match(updated, /"max_ground_builder_slope": 0\.28,/);
    assert.match(updated, /"require_land_reachable_build_sites": true/);
});

test("extractSpatialSummary summarizes map_survey telemetry fields accurately", () => {
    const summary = CustomDesign.extractSpatialSummary({
        init: {map_name: "Hooked 1.1.1", map_size: [3072, 2048]},
        map_survey: {
            access: {selected: "Bot", preferred: "Bot", wet_start: false},
            deposits: [{id: 0, x: 100, z: 200, income: 2.0}],
            clusters: [{id: 0, x: 100, z: 200, width: 400, opening: true}],
            passages: [
                {x: 1500, z: 1000, width: 320, domain: "bot", primary: true, leads_nowhere: false},
                {x: 900, z: 500, width: 200, domain: "bot", primary: false, leads_nowhere: true},
            ],
            terrain_grid: {w: 192, h: 128, cell_size: 16, bot_rows: ["111"], vehicle_rows: ["101"]},
        },
        snapshots: [{frame: 900}],
        orders: [{frame: 100}],
    });
    assert.equal(summary.mapName, "Hooked 1.1.1");
    assert.deepEqual(summary.mapSize, [3072, 2048]);
    assert.equal(summary.cellSize, 16);
    assert.deepEqual(summary.gridDims, [192, 128]);
    assert.equal(summary.accessSelected, "Bot");
    assert.equal(summary.depositCount, 1);
    assert.equal(summary.clusterCount, 1);
    assert.equal(summary.passageCount, 2);
    assert.equal(summary.primaryPassages, 1);
    assert.equal(summary.deadEnds, 1);
    assert.deepEqual(summary.availableLayers, ["bot", "vehicle"]);
    assert.equal(summary.snapshotCount, 1);
    assert.equal(summary.orderCount, 1);
});

test("extractSpatialSummary resolves map name from TraceCatalog metadata when init.map_name is absent", () => {
    const trace = {
        init: {ai_name: "Zathras", profile: "zathras", faction: "leg", map_size: [8192, 8192]},
        map_survey: {access: {selected: "Bot", preferred: "Bot", wet_start: false}},
    };
    const meta = {
        id: "studio-matches/match-jy4yn11g/zathras-ai1.jsonl",
        group: "match-jy4yn11g",
        filename: "zathras-ai1.jsonl",
        faction: "arm",
        selected_factory: "Vehicle",
        match: {scenario: null, result: "Time limit reached (35 game minutes).", side: null, map: "Digsite 2.0"},
    };
    assert.equal(CustomDesign.extractSpatialSummary(trace, meta).mapName, "Digsite 2.0");
    assert.equal(
        CustomDesign.formatTraceOptionLabel(meta),
        "Digsite 2.0 · match-jy4yn11g · zathras-ai1.jsonl · arm/Vehicle",
    );
    assert.equal(
        CustomDesign.resolveTraceMapName({init: {}}, {group: "match-abc"}),
        "match-abc",
    );
    assert.equal(CustomDesign.resolveTraceMapName({init: {}}, null), "Unknown map");
});

test("brainLegendItems reflects active layer, heightmap, manual chokes, and overlays", () => {
    const botItems = CustomDesign.brainLegendItems("bot", {metal: true, chokepoints: true, manualChokepoints: true});
    const botLabels = botItems.map(i => i.label);
    assert.ok(botLabels.includes("Passable (1)"));
    assert.ok(botLabels.includes("Mixed boundary (2)"));
    assert.ok(botLabels.includes("Impassable (0)"));
    assert.ok(botLabels.includes("Metal"));
    assert.ok(botLabels.includes("Zathras choke"));
    assert.ok(botLabels.includes("Dead-end"));
    assert.ok(botLabels.includes("Manual choke"));

    const heightLabels = CustomDesign.brainLegendItems("heightmap", {}, {min_height: -200, max_height: 600}).map(i => i.label);
    assert.ok(heightLabels.some(l => l.includes("-200e")));
    assert.ok(heightLabels.some(l => l.includes("600e")));

    const controlLabels = CustomDesign.brainLegendItems("map_control", {}).map(i => i.label);
    assert.deepEqual(controlLabels, ["Friendly", "Hostile", "Contested"]);

    const zoneLabels = CustomDesign.brainLegendItems("off", {zones: true}).map(i => i.label);
    assert.deepEqual(zoneLabels, ["Territory zones"]);

    assert.deepEqual(CustomDesign.brainLegendItems("off", {}), []);
});

test("decodeZoneCells, zoneAtPoint, and extractSpatialSummary handle territory_zones", () => {
    // 2x2 grid: [1, 0xFFFF, 2, 0] -> little-endian uint16
    const buf = Buffer.alloc(8);
    buf.writeUInt16LE(1, 0);
    buf.writeUInt16LE(0xFFFF, 2);
    buf.writeUInt16LE(2, 4);
    buf.writeUInt16LE(0, 6);
    const b64 = buf.toString("base64");
    const decoded = CustomDesign.decodeZoneCells(b64, 4);
    assert.deepEqual(Array.from(decoded), [1, 0xFFFF, 2, 0]);

    const vbuf = Buffer.alloc(8);
    vbuf.writeUInt16LE(3, 0);
    vbuf.writeUInt16LE(3, 2);
    vbuf.writeUInt16LE(0, 4);
    vbuf.writeUInt16LE(0, 6);
    const vb64 = vbuf.toString("base64");

    const survey = {
        territory_zones: {
            w: 2,
            h: 2,
            cell_size: 500,
            zones: [
                {id: 0, domain: "land", x: 250, z: 250, area: 250000, mex_count: 2, geo_count: 1, chokes: [0], neighbors: [1]},
                {id: 1, domain: "land", x: 250, z: 750, area: 250000, mex_count: 1, geo_count: 0, chokes: [0], neighbors: [0]},
                {id: 2, domain: "vehicle", x: 500, z: 250, area: 500000, mex_count: 2, geo_count: 1, chokes: [], neighbors: []},
            ],
            land_cells_b64: b64,
            vehicle_cells_b64: vb64,
            sea_cells_b64: "",
        },
    };
    assert.equal(CustomDesign.zoneAtPoint(survey, 100, 100, 1000, 1000, "bot")?.id, 0);
    assert.equal(CustomDesign.zoneAtPoint(survey, 100, 100, 1000, 1000, "bot")?.geo_count, 1);
    assert.equal(CustomDesign.zoneAtPoint(survey, 900, 100, 1000, 1000, "bot"), null); // choke boundary
    assert.equal(CustomDesign.zoneAtPoint(survey, 100, 900, 1000, 1000, "bot")?.id, 1);
    assert.equal(CustomDesign.zoneAtPoint(survey, 900, 900, 1000, 1000, "bot"), null); // impassable
    assert.equal(CustomDesign.zoneAtPoint(survey, 100, 100, 1000, 1000, "vehicle")?.id, 2);
    assert.equal(CustomDesign.zoneAtPoint(survey, 900, 100, 1000, 1000, "vehicle")?.id, 2);

    const sum = CustomDesign.extractSpatialSummary({init: {map_size: [1000, 1000]}, map_survey: {...survey, geo_spots: [{id: 0, x: 100, z: 100}, {id: 1, x: 900, z: 100}]}});
    assert.equal(sum.landZoneCount, 2);
    assert.equal(sum.vehicleZoneCount, 1);
    assert.equal(sum.seaZoneCount, 0);
    assert.equal(sum.geoCount, 2);

    const geoLegend = CustomDesign.brainLegendItems("bot", {metal: true, geos: true});
    const geoItem = geoLegend.find(i => i.label === "Geothermal");
    assert.ok(geoItem, "expected Geothermal legend item");
    assert.equal(geoItem.shape, "diamond");
});

test("reconcileChokepoints preserves bad marks, hides fixed old chokes, and keeps overlapping manuals", () => {
    const passages = [
        {x: 4840, z: 3496, width: 288, domain: "bot", domains: ["bot", "vehicle"], tier: "tight", detour_ratio: 2.4, one_way_advantage: 45, siblings: [1], primary: true, anchors: [[4840, 3352], [4840, 3640]]},
        {x: 2000, z: 2000, width: 200, domain: "bot", primary: false, anchors: [[1900, 2000], [2100, 2000]]},
    ];
    const annotations = {
        zathras_reviews: [
            {key: "bot:4840:3496", x: 4840, z: 3496, domain: "bot", status: "bad", notes: "Open south"},
            {key: "bot:999:999", x: 999, z: 999, domain: "bot", status: "bad", notes: "Fixed in newer algo"},
        ],
        manual_chokepoints: [
            {id: "m-1", anchors: [[1920, 2000], [2080, 2000]], domains: ["hover", "bot", "vehicle"], notes: "Matches Zathras"},
            {id: "m-2", anchors: [[3000, 5000], [3200, 5000]], domain: "bot", notes: "Missed ramp"},
        ],
    };
    assert.deepEqual(CustomDesign.normalizeDomains(["hover", "bot", "bogus", "bot"]), ["bot", "hover"]);
    assert.deepEqual(CustomDesign.normalizeDomains([], "vehicle"), ["vehicle"]);

    const {zathrasRows, manualRows} = CustomDesign.reconcileChokepoints(passages, annotations, {algo_version: "v2", dll_sha256: "abc"});
    assert.equal(zathrasRows.length, 2);
    assert.equal(zathrasRows[0].status, "bad");
    assert.equal(zathrasRows[0].notes, "Open south");
    assert.deepEqual(zathrasRows[0].domains, ["bot", "vehicle"]);
    assert.equal(zathrasRows[0].tier, "tight");
    assert.equal(zathrasRows[0].detour_ratio, 2.4);
    assert.equal(zathrasRows[0].one_way_advantage, 45);
    assert.deepEqual(zathrasRows[0].siblings, [1]);
    assert.equal(zathrasRows[1].status, "ok");
    assert.equal(manualRows.length, 2);
    assert.equal(manualRows[0].matchesZathras, true);
    assert.deepEqual(manualRows[0].domains, ["bot", "vehicle", "hover"]);
    assert.equal(manualRows[1].matchesZathras, false);
    assert.deepEqual(manualRows[1].domains, ["bot"]);

    const chat = CustomDesign.formatChokepointsForChat("Digsite 2.0", {algo_version: "v2", dll_sha256: "abc123def456"}, zathrasRows, manualRows, "projects/Zathras/map-annotations/digsite.json");
    assert.match(chat, /Digsite 2\.0/);
    assert.match(chat, /\[BAD\]/);
    assert.match(chat, /bot\+vehicle\+hover/);
    assert.match(chat, /Manual chokepoints/);
    assert.match(chat, /"domains": \[/);
});

test("sampleHeightAt decodes quantized heightmap base64 values accurately", () => {
    const b64 = Buffer.from([0, 128, 255, 64]).toString("base64");
    const hm = {w: 2, h: 2, min_height: -200, max_height: 600, values_b64: b64};
    assert.equal(CustomDesign.sampleHeightAt(hm, 0, 0, 1000, 1000), -200);
    assert.equal(CustomDesign.sampleHeightAt(hm, 100, 900, 1000, 1000), 600);
    assert.equal(CustomDesign.sampleHeightAt(hm, 900, 100, 1000, 1000), Math.round((-200 + (128 / 255) * 800) * 10) / 10);
});

test("studio.js wires validate, saveAndInstall, cloneProject, and legacyNativeBanner into StudioCustomDesign.renderPage", () => {
    const studioSrc = fs.readFileSync(path.join(__dirname, "../web/studio/studio.js"), "utf8");
    const match = studioSrc.match(/StudioCustomDesign\?\.renderPage\(state\.page,\s*target,\s*\{([\s\S]*?)\}\);/);
    assert.ok(match, "expected StudioCustomDesign?.renderPage call in studio.js");
    const body = match[1];
    assert.doesNotMatch(body, /(^|[\s,])validate\s*,/m, "must not pass undefined shorthand validate");
    assert.match(body, /validate:\s*\(\)\s*=>\s*showValidation\(C\.validateProfile\(state\.files,\s*state\.catalog\)\)/);
    assert.match(body, /saveAndInstall:\s*\(thenTest\s*=\s*false\)\s*=>\s*saveAndInstall\(\{thenTest:\s*Boolean\(thenTest\)\}\)/);
    assert.match(body, /\bcloneProject\b/);
    assert.match(body, /legacyNativeBanner:\s*\(\)\s*=>\s*legacyNativeBanner\(selectedProject\(\)\)/);
});

test("Zathras custom pages render cleanly and invoke Overview callbacks", () => {
    function makeEl(tag) {
        const listeners = new Map();
        const children = [];
        return {
            tagName: tag.toUpperCase(),
            className: "",
            textContent: "",
            type: "",
            value: "",
            checked: false,
            disabled: false,
            hidden: false,
            tabIndex: 0,
            isConnected: false,
            style: {},
            children,
            classList: {
                _set: new Set(),
                add(c) { this._set.add(c); },
                remove(c) { this._set.delete(c); },
                toggle(c, force) {
                    const on = force === undefined ? !this._set.has(c) : Boolean(force);
                    if (on) this._set.add(c); else this._set.delete(c);
                    return on;
                },
            },
            setAttribute() {},
            getBoundingClientRect() { return {width: 720, height: 440, left: 0, top: 0}; },
            getContext() {
                return {
                    save() {}, restore() {}, scale() {}, fillRect() {}, strokeRect() {},
                    beginPath() {}, arc() {}, moveTo() {}, lineTo() {}, rect() {},
                    fill() {}, stroke() {}, setLineDash() {}, drawImage() {},
                    strokeText() {}, fillText() {},
                };
            },
            append(...nodes) { children.push(...nodes); },
            replaceChildren(...nodes) { children.length = 0; children.push(...nodes); },
            addEventListener(name, fn) {
                if (!listeners.has(name)) listeners.set(name, []);
                listeners.get(name).push(fn);
            },
            click() {
                for (const fn of listeners.get("click") || []) fn();
            },
        };
    }

    const prevDocument = global.document;
    global.document = {createElement: makeEl};
    try {
        const sampleAi = [
            "{",
            "  \"profile_name\": \"Zathras\",",
            "  \"start_position\": {\"metal_radius\": 600.0},",
            "  \"economy\": {\"metal_float_ratio\": 0.65},",
            "  \"expansion\": {\"max_ground_builder_slope\": 0.34, \"require_land_reachable_build_sites\": true},",
            "  \"production\": {\"diversity_floor\": 0.12},",
            "  \"combat\": {\"engage_power_ratio\": 1.05},",
            "  \"micro\": {\"commander_retreat_hp_ratio\": 0.45},",
            "  \"scouting\": {\"max_pinpointers_per_ai\": 3},",
            "  \"endgame\": {\"enable_mixed_arms_breach\": true, \"enable_lane_baiting\": false},",
            "  \"teamplay\": {\"enable_hive_coordination\": true},",
            "  \"performance\": {\"enable_dynamic_load_shedding\": true},",
            "  \"debug\": {\"metrics_interval_frames\": 900, \"enable_telemetry_inspector\": true, \"telemetry_inspector_live\": true}",
            "}",
        ].join("\n");
        const aiFile = {path: "config/ai.json", text: sampleAi};
        const calls = {
            validate: 0,
            saveAndInstall: [],
            cloneProject: 0,
            legacyBanner: 0,
            renderAdvanced: 0,
            notices: [],
        };
        const buttons = new Map();
        const bannerNode = makeEl("div");
        const ctx = {
            project: {key: "Zathras", name: "Zathras", design_ui: "zathras", history_error: "disk offline"},
            profile: {key: "zathras", name: "Zathras"},
            profileKey: "zathras",
            files: [aiFile],
            find: p => (p === "config/ai.json" ? aiFile : null),
            assign: (f, t) => { f.text = t; },
            status: () => {},
            api: async () => ({traces: []}),
            notice: (text, warn) => {
                calls.notices.push({text, warn});
                const n = makeEl("div");
                n.textContent = text;
                return n;
            },
            button: (label, fn) => {
                const b = makeEl("button");
                b.textContent = label;
                b.addEventListener("click", fn);
                buttons.set(label, b);
                return b;
            },
            navigate: () => {},
            validate: () => { calls.validate += 1; },
            saveAndInstall: thenTest => { calls.saveAndInstall.push(thenTest); },
            cloneProject: () => { calls.cloneProject += 1; },
            legacyNativeBanner: () => { calls.legacyBanner += 1; return bannerNode; },
            setActiveFile: () => {},
            renderAdvanced: () => { calls.renderAdvanced += 1; },
        };

        for (const page of ["zathras_overview", "zathras_terrain", "zathras_economy", "zathras_combat", "advanced"]) {
            const target = makeEl("div");
            const handled = CustomDesign.renderPage(page, target, ctx);
            assert.equal(handled, true, `expected ${page} to be handled`);
        }

        buttons.get("Validate profile").click();
        buttons.get("Save & install").click();
        buttons.get("Save, install & test").click();
        buttons.get("Create AI from this project").click();

        assert.equal(calls.validate, 1);
        assert.deepEqual(calls.saveAndInstall, [false, true]);
        assert.equal(calls.cloneProject, 1);
        assert.equal(calls.legacyBanner, 1);
        assert.equal(calls.renderAdvanced, 1);
        assert.ok(calls.notices.some(n => n.text.includes("disk offline") && n.warn === true));
    } finally {
        global.document = prevDocument;
    }
});
