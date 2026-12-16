"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

global.window = {};
const V = require("../web/studio/vein.js");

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
