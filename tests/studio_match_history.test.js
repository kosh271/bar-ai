"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

global.window = {};
require("../web/studio/match-history.js");
const H = global.window.StudioMatchHistory;

test("summarizeMatchup groups repeated players and stays compact for large rosters", () => {
    const entry1v1 = {
        players: [
            {short_name: "Alpha", profile: "aggro", faction: "Armada", ally: 0},
            {short_name: "Beta", profile: "", faction: "Cortex", ally: 1},
        ],
    };
    const m1 = H.summarizeMatchup(entry1v1);
    assert.equal(m1.format, "1v1");
    assert.equal(m1.team1.compact, "Alpha/aggro");
    assert.equal(m1.team2.compact, "Beta");
    assert.equal(m1.sortText, "Alpha/aggro vs Beta");

    const entry4v4 = {
        players: [
            {short_name: "Zathras", profile: "zathras", faction: "Armada", ally: 0},
            {short_name: "Zathras", profile: "zathras", faction: "Cortex", ally: 0},
            {short_name: "Zathras", profile: "zathras", faction: "Legion", ally: 0},
            {short_name: "Zathras", profile: "zathras", faction: "Armada", ally: 0},
            {short_name: "BARbarianMK3", profile: "practac", faction: "Armada", ally: 1},
            {short_name: "BARbarianMK3", profile: "practac", faction: "Cortex", ally: 1},
            {short_name: "BARbarianMK3", profile: "practac", faction: "Legion", ally: 1},
            {short_name: "BARbarianMK3", profile: "practac", faction: "Armada", ally: 1},
        ],
        sweep_source: {project: "Zathras", profile: "base"},
    };
    const m4 = H.summarizeMatchup(entry4v4);
    assert.equal(m4.format, "4v4");
    assert.equal(m4.team1.compact, "4× Zathras/zathras");
    assert.equal(m4.team2.compact, "4× BARbarianMK3/practac");
    assert.match(m4.team1.full, /Zathras\/zathras \(Armada\).*Zathras\/zathras \(Legion\)/);
    assert.match(m4.searchText, /4v4/);
    assert.match(m4.searchText, /Legion/);
    assert.match(m4.searchText, /practac/);
    assert.match(m4.searchText, /base/);

    const mixed3 = {
        players: [
            {short_name: "A", profile: "p1", faction: "Armada", ally: 0},
            {short_name: "A", profile: "p1", faction: "Cortex", ally: 0},
            {short_name: "B", profile: "p2", faction: "Legion", ally: 0},
            {short_name: "C", profile: "p3", faction: "Armada", ally: 0},
            {short_name: "D", profile: "p4", faction: "Cortex", ally: 1},
            {short_name: "E", profile: "p5", faction: "Legion", ally: 1},
        ],
    };
    const mm = H.summarizeMatchup(mixed3);
    assert.equal(mm.format, "4v2");
    assert.equal(mm.team1.compact, "2× A/p1 +2 more");
    assert.equal(mm.team2.compact, "D/p4, E/p5");

    const empty = H.summarizeMatchup({players: []});
    assert.equal(empty.format, "");
    assert.equal(empty.team1.compact, "—");
    assert.equal(empty.team2.compact, "—");
    assert.equal(empty.hasDetails, false);
});

test("summarizeOutcome returns clear team winners and repairs noisy smoke outcomes", () => {
    assert.deepEqual(
        H.summarizeOutcome({kind: "match", state: "completed", winner_side: 1, outcome: "Winner: side 1."}),
        {label: "Team 1 won", sublabel: "", tone: "team1", winnerTeam: 1, sortValue: "Team 1 won", title: ""},
    );
    assert.deepEqual(
        H.summarizeOutcome({
            kind: "match", state: "completed",
            outcome: "Smoke test passed: selected profiles loaded and no compilation errors were found.",
            summary: "Smoke test passed: ...\nWinner: side 2.",
        }),
        {label: "Team 2 won", sublabel: "", tone: "team2", winnerTeam: 2, sortValue: "Team 2 won", title: ""},
    );
    assert.equal(H.summarizeOutcome({kind: "match", state: "completed", outcome: "Draw."}).label, "Draw");
    assert.equal(H.summarizeOutcome({kind: "match", state: "completed", outcome: "Time limit reached (30 game minutes)."}).label, "Timeout");
    const wall = H.summarizeOutcome({kind: "match", state: "failed", outcome: "Timeout", summary: "Match exceeded its real-time deadline."});
    assert.equal(wall.label, "Timeout");
    assert.equal(wall.sublabel, "Wall deadline");
    assert.equal(H.summarizeOutcome({kind: "match", state: "cancelled", outcome: "Cancelled"}).label, "Cancelled");
    assert.equal(H.summarizeOutcome({kind: "match", state: "failed", outcome: "Smoke test failed."}).label, "Smoke test failed");
    const failed = H.summarizeOutcome({kind: "match", state: "failed", outcome: "Engine exited 1"});
    assert.equal(failed.label, "Failed");
    assert.equal(failed.title, "Engine exited 1");
    assert.equal(H.summarizeOutcome({kind: "match", state: "completed", outcome: "Smoke test passed: ok"}).label, "Completed");

    const s1 = H.summarizeOutcome({
        kind: "series", state: "completed",
        series: {side1_wins: 3, side2_wins: 1, draws: 0, timeouts: 0, failures: 0, completed_games: 4, total_games: 4, swap_sides: true},
    });
    assert.equal(s1.label, "Team 1 won");
    assert.equal(s1.winnerTeam, 1);
    assert.equal(s1.tone, "team1");
    assert.equal(s1.sublabel, "Series 3–1 (4/4)");
    assert.match(s1.title, /Sides swapped/);

    const s2 = H.summarizeOutcome({
        kind: "series", state: "completed",
        series: {side1_wins: 1, side2_wins: 2, draws: 1, timeouts: 0, failures: 0, completed_games: 4, total_games: 4},
    });
    assert.equal(s2.label, "Team 2 won");
    assert.equal(s2.winnerTeam, 2);
    assert.equal(s2.tone, "team2");
    assert.equal(s2.sublabel, "Series 1–2 (4/4) · 1D");

    const tied = H.summarizeOutcome({
        kind: "series", state: "completed",
        series: {side1_wins: 2, side2_wins: 2, draws: 0, timeouts: 0, failures: 0, completed_games: 4, total_games: 4},
    });
    assert.equal(tied.label, "Tied");
    assert.equal(tied.tone, "draw");

    assert.equal(H.summarizeOutcome({
        kind: "series", state: "cancelled",
        series: {side1_wins: 1, side2_wins: 0, draws: 0, timeouts: 0, failures: 0, completed_games: 1, total_games: 4},
    }).label, "Cancelled");
    assert.equal(H.summarizeOutcome({
        kind: "series", state: "failed",
        series: {side1_wins: 0, side2_wins: 0, draws: 0, timeouts: 0, failures: 2, completed_games: 2, total_games: 2},
    }).label, "Failed");
});
