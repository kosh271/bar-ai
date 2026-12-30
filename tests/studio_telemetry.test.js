"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

global.window = {};
const V = require("../web/studio/telemetry.js");

test("evaluatePerceptronJs matches linear and multi-layer ReLU math", () => {
    const linear = {layers: [{weights: [[3, -2]], bias: [0.5], activation: "linear"}]};
    assert.equal(V.evaluatePerceptronJs(linear, [1, 2]).score, -0.5);

    const deep = {
        layers: [
            {weights: [[1, 2], [-1, 0]], bias: [1, 0], activation: "relu"},
            {weights: [[2, 1]], bias: [-1], activation: "linear"},
        ],
    };
    const res = V.evaluatePerceptronJs(deep, [1, 2]);
    assert.equal(res.score, 11);
    assert.deepEqual(res.layers[0].outputs, [6, 0]);
});

test("recomputeWhatIf detects rank and threshold flips", () => {
    const evalData = {
        model: "defense.worth",
        feature_names: ["value", "exposure"],
        candidates: [
            {label: "siteA", threshold: 0.5, accepted: true, trace: {inputs: [0.8, 0.1], score: 0.85}},
            {label: "siteB", threshold: 0.5, accepted: false, trace: {inputs: [0.2, 0.9], score: 0.45}},
        ],
    };
    const edited = {layers: [{weights: [[0.1, 1.0]], bias: [0.0], activation: "linear"}]};
    const rows = V.recomputeWhatIf(evalData, edited, 0.5);
    assert.equal(rows[0].label, "siteB");
    assert.equal(rows[0].rankFlipped, true);
    assert.equal(rows[0].thresholdFlipped, true);
    assert.equal(rows[0].newAccepted, true);
    assert.equal(rows[1].label, "siteA");
    assert.equal(rows[1].newAccepted, false);
    assert.equal(rows[1].thresholdFlipped, true);
});

test("findSnapshotAtFrame, filterDecisions, and generateRustTest", () => {
    const snaps = [{frame: 30}, {frame: 60}, {frame: 120}];
    assert.equal(V.findSnapshotAtFrame(snaps, 15).frame, 30);
    assert.equal(V.findSnapshotAtFrame(snaps, 90).frame, 60);
    assert.equal(V.findSnapshotAtFrame(snaps, 500).frame, 120);

    const decs = [
        {decision_id: 1, frame: 30, category: "defense", outcome: "rejected", actor_id: 5, summary: "no slot", vetoes: ["overlap"]},
        {decision_id: 2, frame: 90, category: "tech", outcome: "accepted", actor_id: 5, summary: "T2 factory", vetoes: []},
    ];
    assert.equal(V.filterDecisions(decs, {category: "defense", maxFrame: 60}).length, 1);
    assert.equal(V.filterDecisions(decs, {search: "overlap"}).length, 1);

    const rustTest = V.generateRustTest({
        decision_id: 9,
        frame: 600,
        test_fixture: {
            kind: "defense",
            budget_metal: 450,
            site_features: {value: 0.7, exposure: 0.4, pressure: 0.2, coverage: 0.1, economy: 0.5, span: 0.3},
        },
    });
    assert.match(rustTest, /#\[test\]/);
    assert.match(rustTest, /DefenseFeatures/);
    assert.match(rustTest, /regression_defense_decision_9_frame_600/);
});

test("availableTerrainLayers hides missing overlays and preserves order", () => {
    assert.deepEqual(V.availableTerrainLayers(null), []);
    assert.deepEqual(V.availableTerrainLayers({}), []);
    assert.deepEqual(V.availableTerrainLayers({vehicle_rows: [], bot_rows: []}), []);

    const legacy = V.availableTerrainLayers({
        vehicle_rows: ["10", "01"],
        bot_rows: ["11", "01"],
    });
    assert.deepEqual(legacy.map(l => l.id), ["vehicle", "bot"]);

    const full = V.availableTerrainLayers({
        vehicle_rows: ["1"],
        bot_rows: ["1"],
        hover_rows: ["1"],
        climber_rows: ["1"],
        amphibious_rows: ["1"],
        sea_shallow_rows: ["1"],
        sea_deep_rows: ["1"],
    });
    assert.deepEqual(full.map(l => l.id), [
        "vehicle", "bot", "hover", "climber", "amphibious", "sea_shallow", "sea_deep",
    ]);
    assert.deepEqual(full.map(l => l.label), [
        "Terrain: Vehicle",
        "Terrain: Bot",
        "Terrain: Hover",
        "Terrain: Climber",
        "Terrain: Amphibious",
        "Terrain: Sea (shallow)",
        "Terrain: Sea (deep)",
    ]);
});

test("terrainCellColor maps open cyan, mixed cliff amber, and blocked red", () => {
    assert.equal(V.terrainCellColor("1"), "rgba(94, 200, 229, 0.08)");
    assert.equal(V.terrainCellColor("2"), "rgba(250, 173, 20, 0.22)");
    assert.equal(V.terrainCellColor("0"), "rgba(240, 90, 90, 0.22)");
});

test("controlCellColor maps friendly green, hostile red, contested yellow, and neutral transparent", () => {
    assert.equal(V.controlCellColor("F"), "rgba(74, 222, 128, 0.22)");
    assert.equal(V.controlCellColor("1"), "rgba(74, 222, 128, 0.22)");
    assert.equal(V.controlCellColor("H"), "rgba(240, 90, 90, 0.22)");
    assert.equal(V.controlCellColor("2"), "rgba(240, 90, 90, 0.22)");
    assert.equal(V.controlCellColor("C"), "rgba(250, 204, 21, 0.24)");
    assert.equal(V.controlCellColor("3"), "rgba(250, 204, 21, 0.24)");
    assert.equal(V.controlCellColor("."), null);
    assert.equal(V.controlCellColor("0"), null);
    assert.equal(V.controlCellColor(" "), null);
});

test("hasControlGridData returns true only when valid control_grid exists", () => {
    assert.equal(V.hasControlGridData(null), false);
    assert.equal(V.hasControlGridData({}), false);
    assert.equal(V.hasControlGridData({snapshots: []}), false);
    assert.equal(V.hasControlGridData({snapshots: [{frame: 30}]}), false);
    assert.equal(V.hasControlGridData({snapshots: [{control_grid: {rows: [], cell_size: 64}}]}), false);
    assert.equal(V.hasControlGridData({snapshots: [{control_grid: {rows: ["F."], cell_size: 0}}]}), false);
    assert.equal(V.hasControlGridData({snapshots: [{control_grid: {rows: ["F."]}}]}), false);

    assert.equal(V.hasControlGridData({
        map_survey: {control_grid: {rows: ["F.", ".H"], cell_size: 128}},
    }), true);
    assert.equal(V.hasControlGridData({
        snapshots: [
            {frame: 30},
            {frame: 60, control_grid: {rows: ["F.", ".H"], cell_size: 128}},
        ],
    }), true);
});

test("filterOnlineInstances keeps only reachable valid-port entries", () => {
    assert.deepEqual(V.filterOnlineInstances(null), []);
    assert.deepEqual(V.filterOnlineInstances([]), []);
    const list = [
        null,
        {port: 50001, reachable: false},
        {port: 0, reachable: true},
        {port: 70000, reachable: true},
        {port: 50002, reachable: true, ai: "Zathras"},
        {port: 50003, reachable: true, ai: "OtherAI"},
    ];
    assert.deepEqual(
        V.filterOnlineInstances(list),
        [
            {port: 50002, reachable: true, ai: "Zathras"},
            {port: 50003, reachable: true, ai: "OtherAI"},
        ],
    );
});

test("pickLiveInstancePort picks first reachable port and preserves valid current selection", () => {
    assert.equal(V.pickLiveInstancePort(null, ""), "");
    assert.equal(V.pickLiveInstancePort([], ""), "");
    assert.equal(V.pickLiveInstancePort([{port: 50001, reachable: false}], ""), "");
    assert.equal(V.pickLiveInstancePort([{port: 0, reachable: true}, {port: 70000, reachable: true}], ""), "");

    const list = [
        {port: 50001, reachable: false},
        {port: 50002, reachable: true},
        {port: 50003, reachable: true},
    ];
    assert.equal(V.pickLiveInstancePort(list, ""), "50002");
    assert.equal(V.pickLiveInstancePort(list, "50001"), "50002");
    assert.equal(V.pickLiveInstancePort(list, "59999"), "50002");
    assert.equal(V.pickLiveInstancePort(list, "50003"), "50003");
});

test("formatTraceSourceBadge labels known roots and falls back cleanly", () => {
    assert.equal(V.formatTraceSourceBadge("studio-matches"), "Match");
    assert.equal(V.formatTraceSourceBadge("local-traces"), "Local BAR");
    assert.equal(V.formatTraceSourceBadge("telemetry-traces"), "Saved");
    assert.equal(V.formatTraceSourceBadge("matches"), "Legacy");
    assert.equal(V.formatTraceSourceBadge("custom-root"), "custom-root");
    assert.equal(V.formatTraceSourceBadge(""), "Trace");
});
