"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const source = readFileSync(require.resolve("../web/studio/studio.js"), "utf8");

test("game RAM warning is shown only above 75 percent of total memory", () => {
    const context = vm.createContext({window: {}});
    vm.runInContext(source.slice(0, source.indexOf('$("dialog-close").addEventListener')), context);
    assert.equal(vm.runInContext("gameMemoryWarning(0, 20e9)", context), "");
    assert.equal(vm.runInContext("gameMemoryWarning(3, 24e9)", context), "");
    assert.match(vm.runInContext("gameMemoryWarning(4, 20e9)", context), /24 GB.*120.0%/);
});

test("a new scan is polled while the previous match history is loading", async () => {
    const context = vm.createContext({window: {}, AbortController, setTimeout, clearTimeout});
    vm.runInContext(source.slice(0, source.indexOf('$("dialog-close").addEventListener')), context);
    await vm.runInContext(`(async () => {
        let releaseHistory, historyStarted;
        const entered = new Promise(resolve => { historyStarted = resolve; });
        loadMatchHistory = () => new Promise(resolve => { releaseHistory = resolve; historyStarted(); });
        updateMatchStatus = () => {};
        render = () => {};
        const settings = {bar_root: "BAR", engine: "engine"};
        state.settings = settings;
        const match = {id: "old", operation: "match", state: "completed"};
        const scan = {id: "new", operation: "scan", state: "completed", result: {content: {games: ["BAR"]}}};
        let backendStatus = match;
        api = async () => backendStatus;
        state.match.snapshot = match;
        const previous = pollMatch();
        await entered;
        state.match.scanSettingsKey = matchSettingsKey(settings);
        state.match.snapshot = {id: "new", operation: "scan", state: "running"};
        backendStatus = scan;
        await pollMatch(true);
        releaseHistory();
        await previous;
    })()`, context);
    assert.equal(vm.runInContext("state.match.content?.games[0]", context), "BAR");
});

test("api sends X-Workshop-Client, retries GET on transient TypeError, and formats network errors", async () => {
    const calls = [];
    let getAttempts = 0;
    let VmTypeError;
    const context = vm.createContext({
        window: {WORKSHOP_TOKEN: "tok"},
        fetch: async (url, options) => {
            calls.push({url, options});
            if (options.method === "GET" && url === "/api/runtime/log?id=1") {
                getAttempts += 1;
                if (getAttempts === 1) throw new VmTypeError("NetworkError when attempting to fetch resource.");
            }
            if (options.method === "POST") throw new VmTypeError("NetworkError when attempting to fetch resource.");
            if (url === "/api/fail") throw new VmTypeError("NetworkError when attempting to fetch resource.");
            return {ok: true, status: 200, json: async () => ({tail: "ok"})};
        }
    });
    vm.runInContext(source.slice(0, source.indexOf('$("dialog-close").addEventListener')), context);
    VmTypeError = vm.runInContext("TypeError", context);
    vm.runInContext('clientId = "tab-123";', context);

    const logResult = await vm.runInContext('api("/api/runtime/log?id=1")', context);
    assert.equal(logResult.tail, "ok");
    assert.equal(calls.length, 2);
    assert.equal(calls[0].options.headers["X-Workshop-Client"], "tab-123");

    await assert.rejects(
        () => vm.runInContext('api("/api/cpp", {project: "Zathras", action: "build"})', context),
        error => error instanceof VmTypeError
    );
    assert.equal(calls.length, 3);

    const formatted = await vm.runInContext(
        'api("/api/fail").catch(error => errorText(error))',
        context
    );
    assert.match(formatted, /^Could not reach the local Studio server \(NetworkError when attempting to fetch resource\.\)\./);
});
