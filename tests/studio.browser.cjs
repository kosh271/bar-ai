"use strict";

const assert = require("node:assert/strict");
const {readFile} = require("node:fs/promises");
const {createServer} = require("node:http");
const path = require("node:path");
const {test, before, after} = require("node:test");
const {chromium} = require(process.env.STUDIO_PLAYWRIGHT_MODULE || "playwright");

const staticRoot = path.resolve(__dirname, "../web/studio");
const commander = `SOpener@ GetOpenInfo() {
    return SOpener({
        {Factory::armlab, array<SQueue> = {SQueue(1.0f, {SO(RT::BUILDER, 1)})}},
        {Factory::corlab, array<SQueue> = {SQueue(1.0f, {SO(RT::SCOUT, 2)})}}
    }, {SO(RT::BUILDER)});
}`;
const openingPath = "script/misc/commander.as";
const startOptions = {
    starting_metal: 650, starting_energy: 1700, starter_base: false, build_turret: true, start_box: "nw_se"
};
const settings = {bar_root: "Fixture BAR", engine: "Fixture Engine"};
const content = {
    games: ["Fixture BAR"],
    maps: [{name: "Fixture Map", width: 512, height: 512}],
    ais: [{short_name: "fixture", name: "Fixture AI", version: "1",
        profiles: [{key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}]}],
    warnings: []
};
let browser;

before(async () => {
    browser = await chromium.launch({executablePath: process.env.STUDIO_CHROMIUM_PATH || undefined});
});
after(async () => { await browser?.close(); });

async function workshop(t, options = {}) {
    const errors = [], requests = [];
    const settings = options.settings ?? {bar_root: "Fixture BAR", engine: "Fixture Engine"};
    const fixture = {
        snapshot: {state: "idle"},
        settings,
        preferences: options.preferences,
        installStatus: options.installStatus ?? null,
        project: options.newProject ? [] : (options.projects ?? [{
            key: "fixture", name: "Fixture Project", history_error: "Fixture history unavailable",
            default_profile: "hard", profiles: options.profiles ?? [{key: "hard", name: "Hard"}]
        }]),
        files: options.files ?? [{path: openingPath, text: commander, sha256: "fixture-original"}],
        cpp: {enabled: false, build: null, prerequisites: {
            ready: true, engine: "recoil_2026.09.03",
            install_url: "https://docs.docker.com/desktop/setup/install/windows-install/",
            install_command: "winget install --id Docker.DockerDesktop --exact", message: "Start Docker."
        }, ...options.cpp},
        runtime: options.runtime ?? null,
    };
    const records = [{kind: "match", state: "completed", run_dir: "match-fixture", map: "Fixture Map",
        outcome: "timeout", players: [], start_options: startOptions}];
    const lines = ["==== <Startup> ====", "Build commander", "==== </Startup> ====", "Needle A", "Needle B"];
    const server = createServer(async (req, res) => {
        const {pathname, searchParams} = new URL(req.url, "http://localhost");
        let data;
        if (req.method === "POST") {
            const chunks = [];
            for await (const chunk of req) chunks.push(chunk);
            const body = Buffer.concat(chunks);
            data = JSON.parse(pathname === "/api/runtime/attach" ? body.subarray(0, body.indexOf(10)) : body);
            requests.push({pathname, data});
        }
        const json = (value, code = 200) => {
            res.writeHead(code, {"Content-Type": "application/json"});
            res.end(JSON.stringify(value));
        };
        if (pathname === "/api/state") return json({projects: fixture.project,
            project_issues: [{project: "broken-project", message: "Fixture project metadata failed."}],
            settings: options.newProject ? null : fixture.settings, default_bar_root: fixture.settings.bar_root,
            preferences: fixture.preferences,
            game_capacity: {processor_cores: 8, parallel_games: 1}});
        if (pathname === "/api/install-status") return json(fixture.installStatus ?? {});
        if (pathname === "/api/settings") {
            fixture.settings = {bar_root: data.bar_root, engine: data.engine};
            return json(fixture.settings);
        }
        if (pathname === "/api/preferences") {
            fixture.preferences = {...fixture.preferences, ...data};
            return json({ok: true});
        }
        if (pathname === "/api/profile") {
            const profile = searchParams.get("profile");
            await fixture.profileLoadGate;
            if (fixture.unavailableProfile === profile) return json({error: "Fixture profile could not be loaded."}, 404);
            return json({files: fixture.files});
        }
        if (pathname === "/api/runtime/attach") {
            const result = {scope: "project", runtime: {
                engine: data.engine, recipe: data.recipe, dll_sha256: "",
                source_sha256: "fixture-source", source_revision: data.source_revision
            }, build: null};
            fixture.runtime = result;
            return json(result);
        }
        if (pathname === "/api/cpp") {
            const project = data?.project ?? searchParams.get("project");
            const keys = {project};
            if (searchParams.get("action") === "prerequisites") {
                await fixture.prerequisiteGate;
                return json({...keys, prerequisites: fixture.cpp.prerequisites});
            }
            if (data?.action === "enable") fixture.cpp.enabled = true;
            if (data?.action === "build") fixture.cpp.build = {
                id: data.restart ? "build-restarted" : "build-cpp", project, cpp: true, state: "running", message: "Building"
            };
            return json({...keys, enabled: fixture.cpp.enabled, valid: fixture.cpp.enabled, build: fixture.cpp.build, busy: false});
        }
        if (pathname === "/api/runtime") {
            const result = fixture.runtime;
            if (data?.action === "build") {
                result.build = {id: "build-fixture", state: "running", message: "Building"};
            }
            if (data?.action === "remove") fixture.runtime = null;
            return json(fixture.runtime ?? {scope: "stock", runtime: null, build: null});
        }
        if (pathname === "/api/runtime/job") {
            const output = searchParams.get("output");
            if (output === "download") {
                res.writeHead(200, {"Content-Type": "text/plain"});
                return res.end("[1/362] Compiling sources\n[362/362] Linking SkirmishAI.dll\n");
            }
            if (output === "tail") return json({tail: "[362/362] Linking SkirmishAI.dll"});
            if (fixture.cpp?.build) return json({build: fixture.cpp.build});
            const result = fixture.runtime;
            result.runtime.dll_sha256 = "fixture-dll";
            result.build = {id: "build-fixture", state: "completed", message: "DLL built and saved"};
            return json({build: result.build});
        }
        if (pathname === "/api/runtime/log") {
            if (searchParams.get("download") === "1") {
                res.writeHead(200, {"Content-Type": "text/plain"});
                return res.end("[1/362] Compiling sources\n[362/362] Linking SkirmishAI.dll\n");
            }
            return json({tail: "[362/362] Linking SkirmishAI.dll"});
        }
        if (pathname === "/api/project/manage") {
            const project = fixture.project.find(item => item.key === data.project);
            if (data.action === "rename_project") {
                project.name = data.name.trim();
                return json({project: project.key});
            }
            const profile = project.profiles.find(item => item.key === data.profile);
            if (data.action === "rename_profile") profile.name = data.name.trim();
            if (data.action === "set_default") project.default_profile = profile.key;
            if (data.action === "delete_profile") project.profiles = project.profiles.filter(item => item !== profile);
            return json({project: project.key, profile: data.action === "delete_profile" ? "" : profile.key});
        }
        if (pathname === "/api/project/migrate-native") {
            const project = fixture.project.find(item => item.key === data.project);
            const steps = project?.legacy_native?.auto_upgrade_steps ?? [`Applied ${data.action}`];
            if (project) delete project.legacy_native;
            return json({
                project: data.project,
                action: data.action,
                summary: "Updated project to the AI-level C++/DLL layout.",
                steps,
                legacy_native: null
            });
        }
        if (pathname === "/api/match/cache") return json({content: options.content ?? content});
        if (pathname === "/api/match/status") return json(fixture.snapshot);
        if (pathname === "/api/match/history") {
            const entries = fixture.history ??= options.history ?? [...records];
            const totalBytes = entries.reduce((sum, item) => sum + (item.artifact_bytes || 0), 0);
            return json({
                history: entries,
                next_offset: null,
                total_entries: entries.length,
                total_runs: entries.filter(item => item.run_dir).length,
                total_bytes: totalBytes,
            });
        }
        if (pathname === "/api/match/history/delete") {
            const entries = fixture.history ??= options.history ?? [...records];
            const targets = data.all ? entries : entries.filter(item => (item.id || item.run_dir) === data.id);
            const removed = targets.length;
            const removedArtifacts = targets.map(item => item.run_dir).filter(Boolean);
            fixture.history = data.all ? [] : entries.filter(item => (item.id || item.run_dir) !== data.id);
            return json({removed, removed_artifacts: removedArtifacts});
        }
        if (pathname === "/api/experiment/history") {
            const query = new URL(req.url, "http://localhost").searchParams;
            const saved = fixture.savedExperiments ??= options.savedExperiments ?? (options.savedExperiment ? [options.savedExperiment] : []);
            if (query.has("id")) return json({experiment: saved.find(item => item.id === query.get("id"))});
            return json({experiments: saved.map(item => (
                {id: item.id, mode: "tournament", state: "completed", started_at: item.started_at ?? "2026-09-24"}
            )), next_offset: null});
        }
        if (pathname === "/api/experiment/delete") {
            fixture.savedExperiments = data.all ? [] : fixture.savedExperiments.filter(item => item.id !== data.id);
            if (data.all || data.id === fixture.snapshot.id) fixture.snapshot = {state: "idle"};
            return json({removed: 1});
        }
        if (pathname === "/api/match/start") return json({error: "Fixture queue rejected this setup."}, 400);
        if (pathname === "/api/installations/managed") return json({issues: [], installations: fixture.installations ??= [
            {project: "retired", name: "Retired AI", engine: "Older Engine", path: "Fixture AI directory"}
        ]});
        if (pathname === "/api/remove") {
            fixture.installations = [];
            return json({});
        }
        if (pathname === "/api/sources") return json({error: "Fixture installation could not be inspected."}, 400);
        if (pathname === "/api/match/logs") return json({offset: 0, next_offset: null, ends_with_newline: true,
            lines: lines.map(text => ({text: "[t=00:00:01.000] [f=1] " + text, category: "other"}))});
        if (pathname === "/api/match/replay/copy") return json({path: `Fixture BAR/data/demos/${data.path.split("/").pop()}`});
        if (pathname === "/api/save") {
            await fixture.saveGate;
            fixture.files = data.files.map(file => ({...file, sha256: "fixture-saved"}));
            return json({files: fixture.files});
        }
        if (pathname === "/api/experiment/literal") {
            const source = fixture.files.find(file => file.path === data.path);
            const text = source?.text.split(/\r\n?|\n/)[data.line - 1] ?? "";
            const tokens = [...text.matchAll(/\d+(?:\.\d+)?f?/g)];
            const result = tokens.find(token => data.column - 1 >= token.index && data.column - 1 < token.index + token[0].length);
            return result ? json({column: result.index + 1, length: result[0].length}) : json({error: "Select a numeric literal."}, 400);
        }
        if (pathname === "/api/experiment/start") {
            if (options.experimentStartError) return json({error: options.experimentStartError}, 400);
            fixture.snapshot = {id: "experiment-fixture", operation: "experiment", state: "running",
                experiment: {id: "experiment-fixture", mode: data.mode, minutes: 1, games: [],
                    scheduled_games: 2, completed_games: 0, start_options: data.start_options},
                active_games: 1, parallel_games: 1};
            return json(fixture.snapshot);
        }
        if (pathname === "/api/unit-icons") return json({available: !!options.unitIcons});
        if (options.unitIcons && pathname.startsWith("/api/unit-icon/")) {
            res.writeHead(200, {"Content-Type": "image/svg+xml"});
            return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" fill="orange"/></svg>');
        }
        if (pathname.startsWith("/api/")) return json({});
        if (pathname === "/data/units.json") return json({units: {names: options.unitNames ?? {}}});
        if (pathname === "/session.js") {
            res.writeHead(200, {"Content-Type": "text/javascript"});
            return res.end('window.WORKSHOP_TOKEN = "fixture";');
        }
        const file = path.join(staticRoot, pathname === "/" ? "index.html" : pathname);
        const type = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}[path.extname(file)];
        try {
            const body = await readFile(file);
            res.writeHead(200, {"Content-Type": type});
            return res.end(body);
        } catch (error) {
            res.writeHead(error.code === "ENOENT" ? 404 : 500);
            return res.end();
        }
    });
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    t.after(() => new Promise(resolve => server.close(resolve)));
    const context = await browser.newContext({permissions: ["clipboard-read", "clipboard-write"]});
    t.after(async () => { await context.close(); assert.deepEqual(errors, []); });
    const page = await context.newPage();
    page.setDefaultTimeout(4500);
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(`http://127.0.0.1:${server.address().port}`);
    await page.getByRole("heading", {name: "Overview", exact: true}).waitFor();
    return {fixture, page, requests};
}

const isFocused = locator => locator.evaluate(node => node === document.activeElement);
const nav = (page, name) => page.getByRole("navigation").getByRole("button", {name});

test("played games discovers new replays automatically and compares damage and resources", async t => {
    const {page} = await workshop(t);
    const sides = [
        {ally_team: 0, players: ["Alice"], bots: []}, {ally_team: 1, players: ["Bob"], bots: []}
    ];
    const game = {filename: "canyon & ridge.sdfz", timestamp: 1_790_000_000, map: "Canyon & Ridge",
        mode: "pvp", sides, game_seconds: 900, has_stats: true};
    const aiGame = {...game, filename: "crater.sdfz", map: "Crater", mode: "vs-ai", has_stats: false};
    const games = [aiGame];
    await page.route(/\/api\/replays\?/, async route => {
        const query = new URL(route.request().url()).searchParams;
        const mode = query.get("mode"), search = query.get("query").toLowerCase();
        const matches = games.filter(item => (!mode || item.mode === mode) && item.map.toLowerCase().includes(search));
        await route.fulfill({json: {games: matches, total: matches.length, next_offset: null, source: "ready", skipped: 0}});
    });
    await page.route(/\/api\/replays\/details\?/, async route => {
        assert.equal(new URL(route.request().url()).searchParams.get("file"), game.filename);
        await route.fulfill({json: {game: {...game, winners: [0], teams: [
            {...sides[0], faction: "Armada", sample_seconds: 900, stats: {
                damage_dealt: 4500, damage_received: 1500, metal_used: 900, metal_produced: 1300,
                energy_used: 23000, energy_excess: 3000, units_killed: 22, units_died: 8
            }},
            {...sides[1], faction: "Cortex", sample_seconds: 900, stats: {metal_used: 0, damage_received: 0}}
        ]}}});
    });
    await page.clock.install();
    await nav(page, "Played games").click();
    await page.getByRole("button", {name: "View roster for Crater"}).waitFor();
    await page.getByLabel("Match type").selectOption("pvp");
    await page.getByText("No replays match these filters.").waitFor();
    games.push(game);
    await page.clock.fastForward(10_100);
    await page.getByRole("button", {name: "View stats for Canyon & Ridge"}).click();
    const details = page.getByRole("dialog", {name: "Canyon & Ridge"});
    const damage = details.getByRole("table", {name: "Damage and units"});
    const alice = damage.getByRole("row", {name: /Alice/});
    await alice.getByRole("cell", {name: "3×", exact: true}).waitFor();
    await alice.getByRole("cell", {name: "5", exact: true}).waitFor();
    await details.getByText("Side 1 won").waitFor();
    await details.getByRole("table", {name: "Metal", exact: true}).getByRole("cell", {name: "1,300"}).waitFor();
    await details.getByRole("table", {name: "Energy", exact: true}).getByRole("cell", {name: "3,000", exact: true}).waitFor();
    await details.getByRole("button", {name: "Close"}).click();
    await page.getByRole("searchbox", {name: "Map, player, or AI"}).fill("missing map");
    await page.clock.fastForward(300);
    await page.getByText("No replays match these filters.").waitFor();
});

test("defense template editor draws a wall row, moves a slot, and saves the native format", async t => {
    const templatePath = "config/defense_templates.json";
    const original = `{
      "defense_templates": {
        "enabled": true,
        "trace": true,
        "armada": [],
        "cortex": [{"id":"keep-cortex","slots":[{"unit":"corhllt","kind":"gun","right":96,"forward":0}]}],
        "legion": []
      }
    }`;
    const {page, requests} = await workshop(t, {files: [{path: templatePath, text: original, sha256: "template-original"}]});
    await page.setViewportSize({width: 1440, height: 1050});
    await nav(page, "Defense").click();
    await page.getByRole("button", {name: "New template", exact: true}).click();
    const templateId = page.getByRole("textbox", {name: "Template ID", exact: true});
    await templateId.fill("ramp-fort");
    await templateId.press("Tab");
    await page.getByRole("button", {name: "Draw row", exact: true}).click();
    await page.getByLabel("Building to place", {exact: true}).selectOption("armfort");
    const board = page.getByRole("group", {name: "Template grid"});
    const point = async (right, forward) => {
        const box = await board.boundingBox();
        return {x: box.x + box.width * (0.5 + right / 704), y: box.y + box.height * (0.5 - forward / 704)};
    };
    const start = await point(96, 144), end = await point(192, 144);
    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    await page.mouse.move(end.x, end.y, {steps: 10});
    await page.mouse.up();
    assert.equal(await board.getByRole("button").count(), 5);
    await page.getByRole("button", {name: "Select / move", exact: true}).click();
    await board.getByRole("button", {name: /armfort.*right 192/}).click();
    const right = page.getByRole("spinbutton", {name: "Right offset", exact: true});
    await right.fill("208");
    await right.press("Tab");
    await board.getByRole("button", {name: /armfort.*right 128/}).scrollIntoViewIfNeeded();
    const wall = await point(128, 144), movedWall = await point(128, 192);
    await page.mouse.move(wall.x, wall.y);
    await page.mouse.down();
    await page.mouse.move(movedWall.x, movedWall.y, {steps: 5});
    await page.mouse.up();
    await board.getByRole("button", {name: /armfort.*right 128.*forward 192/}).waitFor();
    await page.getByRole("button", {name: "Save changes", exact: true}).click();
    await page.getByText("Profile changes saved.", {exact: false}).waitFor();
    const saved = requests.find(request => request.pathname === "/api/save").data.files[0];
    assert.equal(saved.path, templatePath);
    assert.equal(saved.sha256, "template-original");
    const config = JSON.parse(saved.text).defense_templates;
    assert.equal(config.trace, true);
    assert.equal(config.cortex[0].id, "keep-cortex");
    assert.equal(config.armada[0].id, "ramp-fort");
    assert.deepEqual(config.armada[0].slots.map(slot => [slot.unit, slot.stage ?? 0, slot.right]), [
        ["armbeamer", 0, 96], ["armfort", 1, 96], ["armfort", 1, 128], ["armfort", 1, 160], ["armfort", 1, 208]
    ]);
    assert.equal(config.armada[0].slots[2].forward, 192);
});

test("a defense template with no required opening gun cannot be saved", async t => {
    const text = '{"defense_templates":{"enabled":true,"armada":[{"id":"ramp","slots":[{"unit":"armbeamer","kind":"gun","right":96,"forward":24}]}]}}';
    const {page, requests} = await workshop(t, {files: [{path: "config/defense_templates.json", text}]});
    await nav(page, "Defense").click();
    await page.getByRole("checkbox", {name: "Optional building"}).check();
    await page.getByRole("button", {name: "Save changes", exact: true}).click();
    await page.getByRole("dialog", {name: "Fix errors before saving"}).getByText("Stage 0 needs a required gun.").waitFor();
    assert.equal(requests.some(request => request.pathname === "/api/save"), false);
    await page.getByRole("button", {name: "Close", exact: true}).click();
    await page.getByRole("button", {name: "Undo", exact: true}).click();
    assert.equal(await page.getByRole("checkbox", {name: "Optional building"}).isChecked(), false);
});

test("defense template editor copies and pastes a group and shows when it is saved", async t => {
    const templatePath = "config/defense_templates.json";
    const slots = [
        {unit: "armbeamer", kind: "gun", right: 96, forward: 0},
        {unit: "armdrag", kind: "teeth", right: 128, forward: 0, optional: true, stage: 1},
        {unit: "armfort", kind: "wall", right: 160, forward: 0, stage: 1}
    ];
    const note = "/* Teeth guard the ramp. */";
    const text = JSON.stringify({defense_templates: {enabled: true, armada: [{id: "ramp", slots}]}})
        .replace('{"unit":"armdrag"', `${note}{"unit":"armdrag"`);
    const {page, requests, fixture} = await workshop(t, {files: [{path: templatePath, text}]});
    await page.setViewportSize({width: 1440, height: 1050});
    await nav(page, "Defense").click();
    const editor = page.locator(".template-editor");
    const board = page.getByRole("group", {name: "Template grid"});
    const tower = board.getByRole("button", {name: /armbeamer/});
    const teeth = board.getByRole("button", {name: /armdrag/});
    const wall = board.getByRole("button", {name: /armfort/});
    const selected = () => board.locator("button[aria-pressed=true]").count();
    const save = editor.getByRole("button", {name: "Save profile changes"});
    await editor.getByText("Template changes saved", {exact: true}).waitFor();
    assert.equal(await save.isEnabled(), false);

    await tower.click();
    await teeth.click({modifiers: ["Control"]});
    await wall.click({modifiers: ["Shift"]});
    assert.equal(await selected(), 3);
    await teeth.click({modifiers: ["Control"]});
    assert.equal(await selected(), 2);
    await page.keyboard.press("Control+c");
    await editor.getByText("Copied 2 buildings", {exact: true}).waitFor();
    assert.equal(await save.isEnabled(), false);
    await page.keyboard.press("Control+v");
    async function placeGroup() {
        await board.scrollIntoViewIfNeeded();
        const box = await board.boundingBox();
        const x = box.x + box.width * (0.5 - 160 / 704), y = box.y + box.height * (0.5 - 96 / 704);
        await page.mouse.move(x, y);
        await page.mouse.click(x, y);
    }
    await placeGroup();
    await editor.getByText("Unsaved template changes", {exact: true}).waitFor();
    assert.equal(await selected(), 2);
    assert.equal(requests.filter(request => request.pathname === "/api/save").length, 0);

    await page.getByRole("button", {name: "Undo", exact: true}).click();
    assert.equal(await board.getByRole("button").count(), 3);
    await editor.getByText("Template changes saved", {exact: true}).waitFor();
    await editor.getByRole("button", {name: "Paste buildings"}).click();
    await placeGroup();
    let resolveGate;
    const gate = {promise: new Promise(resolve => { resolveGate = resolve; }), resolve: resolveGate};
    fixture.saveGate = gate.promise;
    try {
        await save.click();
        await editor.getByText("Saving template changes…", {exact: true}).waitFor();
        assert.equal(await save.isEnabled(), false);
    } finally { gate.resolve(); }
    await editor.getByText("Template changes saved", {exact: true}).waitFor();
    const saves = requests.filter(request => request.pathname === "/api/save");
    assert.equal(saves.length, 1);
    const saved = saves[0].data.files[0].text;
    assert.ok(saved.includes(`${note}{"unit":"armdrag"`));
    assert.deepEqual(JSON.parse(saved.replace(note, "")).defense_templates.armada[0].slots, [
        slots[0], {...slots[0], right: -160, forward: 96}, slots[1], slots[2],
        {...slots[2], right: -96, forward: 96}
    ]);
});

test("defense template editor pastes one building with keyboard placement and lets Escape cancel", async t => {
    const text = '{"defense_templates":{"enabled":true,"armada":[{"id":"ramp","slots":[{"unit":"armbeamer","kind":"gun","right":96,"forward":24}]}]}}';
    const {page} = await workshop(t, {files: [{path: "config/defense_templates.json", text}]});
    await nav(page, "Defense").click();
    const board = page.getByRole("group", {name: "Template grid"});
    await page.getByRole("button", {name: "Copy buildings", exact: true}).click();
    await page.keyboard.press("Control+v");
    await page.keyboard.press("Escape");
    assert.equal(await board.getByRole("button").count(), 1);
    await page.getByText("Template changes saved", {exact: true}).waitFor();
    await page.keyboard.press("Control+v");
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("Enter");
    await board.getByRole("button", {name: /armbeamer.*right 112.*forward 64/}).waitFor();
    assert.equal(await board.getByRole("button").count(), 2);
    await page.getByText("Unsaved template changes", {exact: true}).waitFor();
});

for (const tool of ["Select / move", "Draw row", "Place building"]) {
    test(`a defense template building with a unit icon can be dragged with ${tool} active`, async t => {
        const text = '{"defense_templates":{"enabled":true,"armada":[{"id":"ramp","slots":[{"unit":"armbeamer","kind":"gun","right":96,"forward":24}]}]}}';
        const {page, requests} = await workshop(t, {unitIcons: true, files: [{path: "config/defense_templates.json", text}]});
        await page.setViewportSize({width: 1440, height: 1050});
        await nav(page, "Defense").click();
        await page.getByRole("button", {name: tool, exact: true}).click();
        const board = page.getByRole("group", {name: "Template grid"});
        const image = board.locator("button img");
        await image.waitFor({state: "visible"});
        await image.evaluate(img => img.decode());
        const icon = await image.boundingBox(), grid = await board.boundingBox();
        const x = icon.x + icon.width * 0.75, y = icon.y + icon.height * 0.75;
        await page.mouse.move(x, y);
        await page.mouse.down();
        await page.mouse.move(x + grid.width * 48 / 704, y - grid.height * 64 / 704, {steps: 8});
        await page.mouse.up();
        await board.getByRole("button", {name: /armbeamer.*right 144.*forward 96/}).waitFor({timeout: 1500});
        assert.equal(await board.getByRole("button").count(), 1);
        await page.getByRole("button", {name: "Save changes", exact: true}).click();
        await page.getByText("Profile changes saved.", {exact: false}).waitFor();
        const saved = requests.find(request => request.pathname === "/api/save").data.files[0];
        assert.deepEqual(JSON.parse(saved.text).defense_templates.armada[0].slots,
            [{unit: "armbeamer", kind: "gun", right: 144, forward: 96}]);
    });
}

test("defense template editor aligns legacy positions and chooses named barriers without typing IDs", async t => {
    const text = JSON.stringify({defense_templates: {enabled: true, armada: [{id: "ramp", slots: [
        {unit: "armbeamer", kind: "gun", right: 96, forward: 24},
        {unit: "armdrag", kind: "teeth", right: -114, forward: 59, stage: 1, optional: false}
    ]}]}});
    const {page, requests} = await workshop(t, {
        files: [{path: "config/defense_templates.json", text}],
        unitNames: {armbeamer: "Beamer", armdrag: "Dragon’s Teeth", armfort: "Fortification Wall", armrad: "Radar Tower"}
    });
    await page.setViewportSize({width: 1440, height: 1050});
    await nav(page, "Defense").click();
    const board = page.getByRole("group", {name: "Template grid"});
    await page.getByLabel("Grid snap").selectOption({label: "32 elmos"});
    const type = page.getByLabel("Building type");
    await type.selectOption("support");
    const building = page.getByLabel("Building", {exact: true});
    assert.equal(await building.inputValue(), "");
    assert.ok((await building.locator("option").allTextContents()).includes("Radar Tower"));
    assert.ok(!(await building.locator("option").allTextContents()).includes("Fortification Wall"));
    await page.getByText("Template changes saved", {exact: true}).waitFor();
    await board.getByRole("button", {name: /Dragon’s Teeth/}).click();
    assert.equal(await type.inputValue(), "barrier");
    assert.deepEqual(await building.locator("option").allTextContents(), ["Dragon’s Teeth", "Fortification Wall"]);
    await building.selectOption({label: "Fortification Wall"});
    await page.getByRole("button", {name: "Align to grid"}).click();
    await board.getByRole("button", {name: /Fortification Wall.*right -128.*forward 64/}).waitFor();
    await page.getByRole("button", {name: "Draw row", exact: true}).click();
    assert.deepEqual(await page.getByLabel("Building to place").locator("option").allTextContents(), ["Dragon’s Teeth", "Fortification Wall"]);
    const box = await board.boundingBox();
    const point = (right, forward) => ({x: box.x + box.width * (0.5 + right / 704), y: box.y + box.height * (0.5 - forward / 704)});
    const start = point(82, 114), end = point(159, 114);
    await page.mouse.move(start.x, start.y);
    assert.equal(await board.locator(".template-preview-slots .template-marker").count(), 1);
    await page.mouse.down();
    await page.mouse.move(end.x, end.y, {steps: 5});
    await page.mouse.up();
    await page.getByRole("button", {name: "Save profile changes"}).click();
    await page.getByText("Template changes saved", {exact: true}).waitFor();
    const saved = requests.find(request => request.pathname === "/api/save");
    assert.deepEqual(JSON.parse(saved.data.files[0].text).defense_templates.armada[0].slots, [
        {unit: "armbeamer", kind: "gun", right: 96, forward: 24},
        {unit: "armfort", kind: "wall", right: -128, forward: 64, stage: 1, optional: false, height: 52},
        ...[96, 128, 160].map(right => ({unit: "armdrag", kind: "teeth", right, forward: 128, stage: 1, height: 22, optional: true}))
    ]);
});

test("AI runtime accepts source-only packages and displays a completed build", async t => {
    const {fixture, page, requests} = await workshop(t);
    Object.assign(fixture.cpp.prerequisites, {ready: false, legacy_ready: true, message: "Install Docker Buildx."});
    await page.setViewportSize({width: 375, height: 650});
    await nav(page, "AI runtime").click();
    const runtime = page.locator(".native-runtime");
    await runtime.getByText("Stock BARbarian DLL", {exact: true}).waitFor();
    await runtime.getByText("Attach or replace runtime", {exact: true}).click();
    await runtime.getByLabel("Target engine").fill("recoil_2026.09.03");
    await runtime.getByLabel("Native source ZIP").setInputFiles({
        name: "barb5.zip", mimeType: "application/zip", buffer: Buffer.from("ZIP fixture")
    });
    await runtime.getByLabel("Source revision").fill("970442a");
    await runtime.getByRole("button", {name: "Save runtime attachment"}).click();
    await runtime.getByRole("button", {name: "Build attached source ZIP"}).click();
    await runtime.getByText("DLL built and saved", {exact: true}).waitFor();
    await runtime.getByRole("button", {name: "View build log"}).click();
    await runtime.getByText("[362/362] Linking SkirmishAI.dll", {exact: true}).waitFor();
    const [log] = await Promise.all([
        page.waitForEvent("download"), runtime.getByRole("button", {name: "Download full build log"}).click()
    ]);
    assert.equal(log.suggestedFilename(), "build.log");
    assert.match(await readFile(await log.path(), "utf8"), /\[1\/362\] Compiling sources/);
    await runtime.getByRole("button", {name: "Download DLL", exact: true}).waitFor();
    assert.ok(await runtime.evaluate(panel => panel.scrollWidth <= panel.clientWidth + 1));
    assert.deepEqual(requests.find(request => request.pathname === "/api/runtime").data,
        {project: "fixture", action: "build"});
    assert.equal(requests.find(request => request.pathname === "/api/runtime/attach").data.recipe, "recoil-windows-x64");
});

test("AI C++ enables before Docker is ready and persists across profile switching", async t => {
    const {fixture, page, requests} = await workshop(t, {profiles: [
        {key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}
    ]});
    fixture.cpp.prerequisites.ready = false;
    let releasePrerequisites;
    fixture.prerequisiteGate = new Promise(resolve => { releasePrerequisites = resolve; });
    await page.setViewportSize({width: 375, height: 650});
    await nav(page, "AI runtime").click();
    const runtime = page.locator(".native-runtime");
    const generate = runtime.getByRole("button", {name: "Generate DLL", exact: true});
    try {
        await runtime.getByText("Stock BARbarian DLL", {exact: true}).waitFor();
        await runtime.getByText("Checking Docker…", {exact: true}).waitFor();
        await runtime.getByRole("button", {name: "Enable C++", exact: true}).click();
        await generate.waitFor();
        assert.ok(await generate.isDisabled());
        await runtime.getByText("projects/fixture/cpp", {exact: true}).waitFor();
    } finally { releasePrerequisites(); }
    await runtime.getByText("winget install --id Docker.DockerDesktop --exact", {exact: true}).waitFor();
    fixture.cpp.prerequisites.ready = true;
    await runtime.getByRole("button", {name: "Check again", exact: true}).click();
    await runtime.getByText("The DLL will target recoil_2026.09.03. Your BAR installation selection uses Fixture Engine.", {exact: true}).waitFor();
    await generate.click();
    await runtime.getByText("Building", {exact: true}).waitFor();
    assert.ok(await generate.evaluate(button => button.classList.contains("is-building")));
    const statusCard = runtime.locator(".native-build-status");
    const progressBar = runtime.locator(".native-build-progress");
    await statusCard.waitFor();
    await progressBar.waitFor();
    const [buttonBox, statusBox] = await Promise.all([generate.boundingBox(), statusCard.boundingBox()]);
    assert.ok(buttonBox && statusBox);
    assert.ok(statusBox.y >= buttonBox.y + buttonBox.height - 1);
    assert.ok(statusBox.y - (buttonBox.y + buttonBox.height) < 32);

    fixture.cpp.build = {
        ...fixture.cpp.build,
        elapsed_seconds: 12,
        progress: {current: 142, total: 362, detail: "[142/362] Building CXX object foo.cpp.obj"}
    };
    await runtime.getByText("142 / 362 (39%)", {exact: false}).waitFor();
    await runtime.getByText("[142/362] Building CXX object foo.cpp.obj", {exact: true}).waitFor();
    assert.deepEqual(await progressBar.evaluate(bar => ({value: bar.value, max: bar.max})), {value: 142, max: 362});
    assert.ok(await runtime.evaluate(panel => panel.scrollWidth <= panel.clientWidth + 1));

    const cppRequests = () => requests.filter(request => request.pathname === "/api/cpp").map(request => request.data);
    page.once("dialog", dialog => dialog.dismiss());
    await generate.click();
    assert.equal(cppRequests().length, 2);
    await nav(page, "Project & profiles").click();
    await page.locator("#content").getByRole("button", {name: "Easy", exact: true}).click();
    await nav(page, "AI runtime").click();
    await runtime.getByText("projects/fixture/cpp", {exact: true}).waitFor();
    assert.equal(await page.getByText("Profile runtime", {exact: true}).count(), 0);
    let prompt;
    page.once("dialog", dialog => { prompt = dialog.message(); return dialog.accept(); });
    await Promise.all([
        page.waitForResponse(response => response.url().endsWith("/api/cpp") && response.request().method() === "POST"),
        generate.click()
    ]);
    assert.match(prompt, /cancel.*restart.*current C\+\+ source files/i);
    assert.deepEqual(cppRequests(), [
        {project: "fixture", action: "enable"},
        {project: "fixture", action: "build"},
        {project: "fixture", action: "build", restart: "build-cpp"}
    ]);
    assert.equal(fixture.preferences.workspace.profile, "hard");
});

test("multi-engine controls rebuild mismatched DLL for recoil_2026.11.06 from manage and runtime views", async t => {
    const {fixture, page, requests} = await workshop(t, {
        settings: {bar_root: "Fixture BAR", engine: "recoil_2026.11.06"},
        cpp: {
            enabled: true,
            build: null,
            prerequisites: {
                ready: true,
                engine: "recoil_2026.09.03",
                supported_engines: ["recoil_2026.09.03", "recoil_2026.11.06"],
                install_url: "https://www.rust-lang.org/tools/install",
                install_command: "",
                message: "Rust ready."
            }
        },
        runtime: {
            scope: "project",
            runtime: {
                engine: "recoil_2026.09.03",
                recipe: "rust-windows-x64",
                dll_sha256: "abc123",
                source_sha256: "def456",
            },
            build: null
        },
        installStatus: {
            installed: false,
            managed: false,
            status: "incompatible_engine",
            target: null,
            message: "This native runtime targets recoil_2026.09.03, but recoil_2026.11.06 is selected.",
            selected_engine: "recoil_2026.11.06",
            runtime_engine: "recoil_2026.09.03",
            runtime_engine_installed: true,
            supported_build_engines: ["recoil_2026.09.03", "recoil_2026.11.06"],
            can_rebuild: true,
            rebuild_language: "rust"
        }
    });

    await nav(page, "AI runtime").click();
    const runtime = page.locator(".native-runtime");
    const select = runtime.getByLabel("Build target engine");
    await select.waitFor();
    assert.equal(await select.inputValue(), "recoil_2026.11.06");
    await runtime.getByText(/The current DLL targets recoil_2026\.09\.03, but your BAR installation uses recoil_2026\.11\.06/).waitFor();
    await select.selectOption("recoil_2026.09.03");
    await runtime.getByText("The DLL will target recoil_2026.09.03. Your BAR installation selection uses recoil_2026.11.06.", {exact: true}).waitFor();
    await select.selectOption("recoil_2026.11.06");
    await runtime.getByRole("button", {name: "Generate DLL", exact: true}).click();
    await runtime.getByText("Building", {exact: true}).waitFor();

    await nav(page, "AI install / remove").click();
    await page.getByText("Native DLL targets another engine.", {exact: false}).waitFor();
    await page.getByRole("button", {name: "Switch BAR engine to recoil_2026.09.03", exact: true}).waitFor();
    fixture.cpp.build = null;
    await page.getByRole("button", {name: "Rebuild DLL for recoil_2026.11.06", exact: true}).click();
    await runtime.getByText("Building", {exact: true}).waitFor();

    const builds = requests.filter(r => r.pathname === "/api/cpp" && r.data?.action === "build").map(r => r.data);
    assert.deepEqual(builds, [
        {project: "fixture", action: "build", engine: "recoil_2026.11.06"},
        {project: "fixture", action: "build", engine: "recoil_2026.11.06"}
    ]);
});

test("Studio publishes a profile selection after loading it and keeps the prior selection on failure", async t => {
    const {fixture, page} = await workshop(t, {profiles: [{key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}]});
    assert.equal(fixture.preferences.workspace.profile, "hard");
    const profile = page.locator("#profile");
    fixture.unavailableProfile = "easy";
    await profile.selectOption("easy");
    await page.getByText("Fixture profile could not be loaded.", {exact: true}).waitFor();
    assert.equal(await profile.inputValue(), "hard");
    assert.equal(fixture.preferences.workspace.profile, "hard");
    fixture.unavailableProfile = "";
    await profile.selectOption("easy");
    await page.waitForFunction(() => document.querySelector("#profile").value === "easy");
    assert.equal(fixture.preferences.workspace.profile, "easy");
});

test("profile manager targets another profile and preserves unsaved editor work", async t => {
    const {fixture, page, requests} = await workshop(t, {profiles: [
        {key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}, {key: "test", name: "Test"}
    ]});
    await nav(page, "All files").click();
    const editor = page.locator("#content textarea");
    const draft = commander + "\n// unsaved change";
    await editor.fill(draft);
    await nav(page, "Project & profiles").click();
    const manager = page.locator("#content");
    await manager.getByRole("button", {name: /^Easy/}).click();
    await manager.getByRole("textbox", {name: "Profile display name"}).fill("Experiment");
    await manager.getByRole("button", {name: "Rename profile", exact: true}).click();
    await manager.getByRole("status").filter({hasText: "Profile renamed."}).waitFor();
    await manager.getByRole("button", {name: "Make default", exact: true}).click();
    await manager.getByRole("status").filter({hasText: "Default profile updated."}).waitFor();
    assert.equal(await manager.getByRole("button", {name: "Delete profile", exact: true}).isDisabled(), true);

    await page.setViewportSize({width: 375, height: 440});
    assert.equal(await manager.evaluate(node => node.scrollWidth <= node.clientWidth + 1), true);
    await manager.getByRole("button", {name: /^Test/}).click();
    page.once("dialog", dialog => dialog.accept());
    await manager.getByRole("button", {name: "Delete profile", exact: true}).click();
    await manager.getByRole("status").filter({hasText: "Profile deleted."}).waitFor();
    assert.equal(await manager.getByRole("button", {name: /^Test/}).count(), 0);
    await manager.getByRole("textbox", {name: "Project display name"}).fill("Renamed Project");
    await manager.getByRole("button", {name: "Rename project", exact: true}).click();
    await manager.getByRole("heading", {name: "Renamed Project", exact: true}).waitFor();
    await nav(page, "All files").click();
    assert.equal(await page.locator("#profile").inputValue(), "hard");
    assert.equal(await editor.inputValue(), draft);
    assert.deepEqual(requests.filter(item => item.pathname === "/api/project/manage").map(({data}) =>
        [data.action, data.profile]), [
        ["rename_profile", "easy"], ["set_default", "easy"], ["delete_profile", "test"], ["rename_project", undefined]
    ]);

    await nav(page, "Project & profiles").click();
    await manager.getByRole("button", {name: /^Experiment/}).click();
    page.once("dialog", dialog => dialog.dismiss());
    await manager.getByRole("button", {name: "Open in editor", exact: true}).click();
    assert.equal(await page.locator("#profile").inputValue(), "hard");

    fixture.unavailableProfile = "easy";
    page.once("dialog", dialog => dialog.accept());
    await manager.getByRole("button", {name: "Open in editor", exact: true}).click();
    await manager.getByRole("status").filter({hasText: "Fixture profile could not be loaded."}).waitFor();
    assert.equal(await page.locator("#profile").inputValue(), "hard");
    await nav(page, "All files").click();
    assert.equal(await editor.inputValue(), draft);

    await nav(page, "Project & profiles").click();
    await manager.getByRole("button", {name: /^Experiment/}).click();
    fixture.unavailableProfile = null;
    let enableProfileLoad;
    fixture.profileLoadGate = new Promise(resolve => { enableProfileLoad = resolve; });
    page.once("dialog", dialog => dialog.accept());
    try {
        await manager.getByRole("button", {name: "Open in editor", exact: true}).click();
        assert.equal(await page.locator("#profile").isDisabled(), true);
    } finally {
        enableProfileLoad();
    }
    await page.waitForFunction(() => document.querySelector("#profile").value === "easy");
    assert.equal(await editor.inputValue(), commander);

    await nav(page, "Project & profiles").click();
    await manager.getByRole("button", {name: /^Hard/}).click();
    await manager.getByRole("button", {name: "Make default", exact: true}).click();
    await manager.getByRole("status").filter({hasText: "Default profile updated."}).waitFor();
    await manager.getByRole("button", {name: /^Experiment/}).click();
    page.once("dialog", dialog => dialog.accept());
    await manager.getByRole("button", {name: "Delete profile", exact: true}).click();
    await page.waitForFunction(() => document.querySelector("#profile").value === "hard");
    assert.equal(await page.locator("#profile").inputValue(), "hard");
});

async function dragBelow(page, grip, row) {
    await row.scrollIntoViewIfNeeded();
    await grip.hover();
    const target = await row.boundingBox();
    const x = target.x + 20, y = target.y + target.height * 0.8;
    await page.mouse.down();
    await page.mouse.move(x, y, {steps: 12});
    await page.mouse.move(x + 1, y);
    await page.mouse.up();
}

test("production explains the income score and aligns each cutoff with its tier", async t => {
    const files = [{path: "config/factory.json", text: JSON.stringify({factory: {armlab: {
        income_tier: [10, 20, 30, 40, 50, 60], unit: ["armflea"],
        land: {tier0: [1], tier1: [2], tier3: [3], tier4: [4], tier5: [5], tier6: [6]}
    }}}), sha256: "fixture-factory"}];
    const {page} = await workshop(t, {files});
    await nav(page, "Production").click();
    await page.getByText("Income score = min(average metal income, average energy income) × economy factor", {exact: true}).waitFor();
    const table = page.getByRole("table").filter({has: page.getByRole("columnheader", {name: "Tier 3", exact: true})});
    const row = table.getByRole("row").filter({has: page.getByRole("rowheader", {name: "Minimum score", exact: true})});
    async function checkAlignment() {
        for (const [tier, score] of [[1, "10"], [3, "30"]]) {
            const cutoff = row.getByRole("spinbutton", {name: `Minimum score for Tier ${tier}`, exact: true});
            const weight = table.getByRole("spinbutton", {name: `armflea tier${tier} weight`, exact: true});
            assert.equal(await cutoff.inputValue(), score);
            assert.equal((await cutoff.boundingBox()).x, (await weight.boundingBox()).x);
        }
    }
    await checkAlignment();
    await page.setViewportSize({width: 390, height: 900});
    const scroll = await table.evaluate(node => {
        const wrap = node.parentElement;
        wrap.scrollLeft = wrap.scrollWidth;
        return {left: wrap.scrollLeft, available: wrap.clientWidth, content: wrap.scrollWidth};
    });
    assert.ok(scroll.left > 0, JSON.stringify(scroll));
    await checkAlignment();
    assert.equal(await page.getByRole("spinbutton", {name: "Minimum score for Tier 2", exact: true}).inputValue(), "20");
});

test("placement redraws the building area, clearance and offset and preserves a custom shape", async t => {
    const files = [{path: "config/block_map.json", text: JSON.stringify({building: {class_land: {
        fac_land_t1: {type: ["custom", "factory"], size: [8, 8], yard: [8, 10], offset: [0, 0], radius: 6}
    }}}), sha256: "fixture-placement"}];
    const {page, requests} = await workshop(t, {files});
    await nav(page, "Building placement").click();
    await page.getByText(/Spacing area and building category.*2/).click();
    const selection = page.getByRole("combobox", {name: "Area shape", exact: true});
    assert.equal(await selection.inputValue(), "custom");
    await selection.selectOption("rectangle");
    const preview = page.locator(".placement-preview");
    const footprint = preview.locator(".placement-footprint");
    const spacing = preview.locator(".placement-clearance");
    const initialFootprint = await footprint.boundingBox();
    const initialSpacing = await spacing.boundingBox();
    await page.locator("summary").filter({hasText: /^Building area size\s+·/}).click();
    await page.getByRole("spinbutton", {name: "Width", exact: true}).fill("10");
    assert.ok((await footprint.boundingBox()).width > initialFootprint.width);
    await page.locator("summary").filter({hasText: /^Extra clearance\s+·/}).click();
    await page.getByRole("spinbutton", {name: "Width of extra clearance"}).fill("12");
    await page.getByRole("spinbutton", {name: "Width of extra clearance"}).press("Tab");
    assert.ok((await spacing.boundingBox()).width > initialSpacing.width);
    const beforeOffset = await spacing.boundingBox();
    await page.locator("summary").filter({hasText: /^Position adjustment\s+·/}).click();
    await page.getByRole("spinbutton", {name: "Left/right shift"}).fill("3");
    await page.getByRole("spinbutton", {name: "Left/right shift"}).press("Tab");
    assert.ok((await spacing.boundingBox()).x > beforeOffset.x);
    await selection.selectOption("circle");
    assert.equal(await spacing.evaluate(node => getComputedStyle(node).borderRadius), "50%");
    await selection.selectOption("custom");
    assert.equal(await spacing.count(), 0);
    await page.getByRole("button", {name: "Save changes", exact: true}).click();
    const saved = requests.find(request => request.pathname === "/api/save")?.data;
    const rule = JSON.parse(saved.files[0].text).building.class_land.fac_land_t1;
    assert.deepEqual(rule, {type: ["custom", "factory"], size: [10, 8], yard: [12, 10], offset: [3, 0], radius: 6});
});

test("distance inputs show live comparisons and displayed distances retain tooltips", async t => {
    const files = [
        {path: "config/economy.json", text: '{"economy":{"cluster_range":20,"goal_exec":30}}', sha256: "fixture-economy"},
        {path: "config/block_map.json", text: JSON.stringify({building: {class_land: {
            fac_land_t1: {type: ["rectangle", "factory"], size: [6, 8], yard: [2, 2], offset: [0, 0]}
        }}}), sha256: "fixture-placement"},
    ];
    const {page} = await workshop(t, {files, content: {...content, maps: [
        {name: "Fixture Map", width: 4650, height: 12288},
    ]}});
    const tip = page.locator(".control-tooltip:visible");
    await nav(page, "Economy").click();
    const range = page.getByRole("spinbutton", {name: "Metal cluster range", exact: true});
    const readout = range.locator("xpath=following-sibling::*[1]").filter({hasText: /width of a Grunt .*20 elmos/});
    await readout.waitFor();
    assert.ok((await readout.boundingBox()).y >= (await range.boundingBox()).y + (await range.boundingBox()).height);
    await range.fill("");
    await range.locator("xpath=following-sibling::*[1]").waitFor({state: "hidden"});
    await range.fill("4650");
    await range.locator("xpath=following-sibling::*[1]").filter({hasText: /Basilica long-range plasma cannon .*4,650 elmos/}).waitFor();
    assert.match(await range.getAttribute("aria-description"), /Basilica/);
    const time = page.getByRole("spinbutton", {name: "Target construction time", exact: true});
    assert.equal(await time.locator("xpath=following-sibling::*[1]").count(), 0);
    await nav(page, "Building placement").click();
    const width = page.locator(".placement-footprint-label .distance-value").first();
    await width.focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    assert.equal(await isFocused(width), true);
    assert.match(await width.getAttribute("aria-description"), /width of a Juggernaut/);
    assert.equal(await width.evaluate(node => node.matches(":focus-visible")), true);
    await tip.filter({hasText: /width of a Juggernaut .*96 elmos/}).waitFor();
    await nav(page, "Test match").click();
    await page.getByRole("combobox", {name: "Primary map", exact: true}).hover();
    await tip.filter({hasText: /Width.*Basilica.*Height.*Supreme Isthmus.*12,288 elmos/}).waitFor();
    await nav(page, "Tournaments & sweeps").click();
    await page.locator(".experiment-map-list .distance-value:visible").filter({hasText: "Fixture Map"}).hover();
    await tip.filter({hasText: /Width.*Basilica.*Height.*Supreme Isthmus.*12,288 elmos/}).waitFor();
    await page.getByRole("combobox", {name: "Experiment type"}).selectOption("sweep");
    const source = files[0].text;
    await page.getByRole("combobox", {name: "Source file"}).selectOption(files[0].path);
    await page.getByRole("spinbutton", {name: "Literal column"}).fill(String(source.indexOf("20") + 2));
    const literal = page.locator(".literal-token.distance-value");
    await page.getByText("Each candidate replaces the full number 20.").waitFor();
    assert.match(await literal.getAttribute("aria-description"), /About the width of a Grunt .*20 elmos/);
    await literal.scrollIntoViewIfNeeded();
    await literal.hover();
    await tip.filter({hasText: /About the width of a Grunt .*20 elmos/}).waitFor();
    await page.setViewportSize({width: 390, height: 900});
    await nav(page, "Building placement").click();
    await page.locator("summary").filter({hasText: /^Position adjustment\s+·/}).click();
    const shift = page.getByRole("spinbutton", {name: "Front/back shift", exact: true});
    const shiftReadout = shift.locator("xpath=following-sibling::*[1]");
    await shiftReadout.filter({hasText: "No distance (0 elmos)."}).waitFor();
    await shift.fill("-5.5");
    const converted = shiftReadout.filter({hasText: /Juggernaut .*−80 elmos/});
    await converted.waitFor();
    const mobileReadout = await converted.boundingBox();
    assert.ok(mobileReadout.x >= 0 && mobileReadout.x + mobileReadout.width <= 390);
});

test("defense and script distance fields use the same inline readout", async t => {
    const files = [
        {path: "config/build_chain.json", text: "{}", sha256: "fixture-defense"},
        {path: "script/main.as", text: [
            '// @studio label="Guard radius" unit=elmos',
            "const float guardRadius = 145.0f;",
            "const uint waitSeconds = 60;",
        ].join("\n"), sha256: "fixture-script"},
    ];
    const {page} = await workshop(t, {files, unitNames: {armllt: "Sentry", armrad: "Radar Tower"}});
    const comparison = input => input.locator("xpath=following-sibling::*[1]");
    await nav(page, "Defense").click();
    const radius = page.getByRole("spinbutton", {name: "Nearby search radius (elmos)", exact: true});
    assert.equal(await radius.count(), 0);
    await page.getByRole("combobox", {name: "Count completions"}).selectOption("nearby");
    await radius.fill("1040");
    await comparison(radius).filter({hasText: /Smaller than the diameter of an Armada nuke blast/}).waitFor();
    await page.getByText("Add completed building", {exact: true}).click();
    const offset = page.getByRole("spinbutton", {name: "Offset distance (elmos)", exact: true});
    await comparison(offset).filter({hasText: /Juggernaut .*80 elmos/}).waitFor();
    await nav(page, "All files").click();
    await page.getByRole("combobox", {name: "Profile file"}).selectOption("script/main.as");
    const guard = page.getByRole("spinbutton", {name: "Guard radius", exact: true});
    await comparison(guard).filter({hasText: /Armada Commander's build range .*145 elmos/}).waitFor();
    await guard.fill("615");
    await comparison(guard).filter({hasText: /Overwatch's weapon range .*615 elmos/}).waitFor();
    assert.equal(await comparison(page.getByRole("spinbutton", {name: "waitSeconds", exact: true})).count(), 0);
});

test("first-run lookup error is announced inside its dialog", async t => {
    const {page} = await workshop(t, {newProject: true});
    await page.getByRole("heading", {name: "Create your first AI"}).waitFor();
    await page.locator("#new-project").press("Enter");
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", {name: "Find installed game versions"}).press("Enter");
    await dialog.getByRole("status").filter({hasText: "Fixture installation could not be inspected."}).waitFor();
});

test("keyboard opening edits preserve focus and save to the fixture profile", async t => {
    const {page, requests} = await workshop(t);
    await nav(page, "Opening").press("Enter");
    const factory = page.getByRole("combobox", {name: "Factory", exact: true});
    await factory.press("ArrowDown");
    assert.equal(await factory.inputValue(), "corlab");
    assert.equal(await isFocused(factory), true);
    const counts = page.getByRole("spinbutton", {name: "Count", exact: true});
    await page.getByRole("button", {name: "Add step", exact: true}).first().press("Enter");
    assert.equal(await isFocused(counts.last()), true);
    await page.getByRole("button", {name: "Save changes", exact: true}).press("Enter");
    await page.getByText("Profile changes saved.", {exact: false}).waitFor();
    const saved = requests.find(request => request.pathname === "/api/save")?.data;
    assert.equal(saved?.profile, "hard");
    assert.equal(saved.files[0].sha256, "fixture-original");
    assert.match(saved.files[0].text, /RT::SCOUT, 2\), SO\(RT::BUILDER\)/);
});

test("opening rows reorder by grip or keyboard and save the resulting sequence", async t => {
    const source = commander.replace("SQueue(1.0f, {SO(RT::BUILDER, 1)})",
        "SQueue(1.0f, {SO(RT::BUILDER, 1), SO(RT::SCOUT, 2), SO(RT::RAIDER, 3)}), SQueue(2.0f, {SO(RT::BUILDER)})")
        .replace("SO(RT::SCOUT, 2)})", "SO(RT::SCOUT, 2), /* Keep with this step */ SO(RT::RAIDER), SO(RT::BUILDER)})");
    const {page, requests} = await workshop(t, {files: [{path: openingPath, text: source, sha256: "original"}]});
    await page.setViewportSize({width: 1280, height: 1100});
    await nav(page, "Opening").press("Enter");
    const queues = page.locator(".opening-queue");
    const steps = queues.first().locator(".opening-step");
    const roles = steps.locator("select");
    const values = () => roles.evaluateAll(nodes => nodes.map(node => node.value));
    await dragBelow(page, steps.first().locator("[draggable=true]"), steps.last());
    assert.deepEqual(await values(), ["SCOUT", "RAIDER", "BUILDER"]);
    await steps.last().getByRole("button", {name: "Move step at position 3 up", exact: true}).press("Enter");
    assert.deepEqual(await values(), ["SCOUT", "BUILDER", "RAIDER"]);
    await dragBelow(page, queues.first().locator(".opening-queue-header [draggable=true]"), queues.last());
    assert.equal(await queues.last().getByRole("spinbutton", {name: "Relative weight"}).inputValue(), "1.0");
    await page.getByRole("combobox", {name: "Factory", exact: true}).selectOption("corlab");
    assert.equal(await queues.first().getByRole("button", {name: "Remove queue at position 1"}).isDisabled(), true);
    await dragBelow(page, steps.first().locator("[draggable=true]"), steps.last());
    await page.getByText("Cannot reorder entries with adjacent comments safely", {exact: false}).waitFor();
    assert.deepEqual(await values(), ["SCOUT", "RAIDER", "BUILDER"]);
    await steps.last().getByRole("button", {name: "Remove step at position 3"}).press("Enter");
    assert.deepEqual(await values(), ["SCOUT", "RAIDER"]);
    await page.getByRole("button", {name: "Save changes", exact: true}).press("Enter");
    await page.getByText("Profile changes saved.", {exact: false}).waitFor();
    const saved = requests.find(request => request.pathname === "/api/save").data.files[0].text;
    assert.match(saved, /SQueue\(2\.0f, \{SO\(RT::BUILDER\)\}\), SQueue\(1\.0f, \{SO\(RT::SCOUT, 2\), SO\(RT::BUILDER, 1\), SO\(RT::RAIDER, 3\)\}\)/);
    assert.match(saved, /SO\(RT::SCOUT, 2\), \/\* Keep with this step \*\/ SO\(RT::RAIDER\)\s*\}/);
});

test("startup and preview layer orders use the shared row controls", async t => {
    const files = [
        {path: "script/init.as", text: 'namespace Init { SInitInfo AiInit() { SInitInfo data; @data.profile = @(array<string> = {"build_chain", "build_chain_leg", "economy"}); return data; }}', sha256: "init"},
        {path: "config/build_chain.json", text: '{"porcupine":{"land":[0,1,2],"unit":{"armada":["armllt","armhlt","armguard"]}}}', sha256: "base"},
        {path: "config/build_chain_leg.json", text: "{}", sha256: "leg"},
        {path: "config/economy.json", text: "{}", sha256: "economy"}
    ];
    const {page, requests} = await workshop(t, {files});
    await page.setViewportSize({width: 1280, height: 1100});
    await page.getByText("Startup configuration layers (script/init.as)", {exact: true}).click();
    const startup = page.locator("#startup-layers-base");
    await dragBelow(page, startup.locator("[draggable=true]").first(), startup.locator("li").last());
    const layers = startup.locator(".grow");
    assert.deepEqual(await layers.allTextContents(), [
        "build_chain_leg (config/build_chain_leg.json)", "economy (config/economy.json)", "build_chain (config/build_chain.json)"
    ]);
    assert.equal(await isFocused(startup.getByRole("button", {name: "Move build_chain at position 3 up"})), true);
    await nav(page, "Defense").click();
    await page.getByRole("button", {name: "Preview combined layers"}).click();
    const dialog = page.getByRole("dialog");
    const preview = dialog.locator(".layer-order");
    await dialog.getByRole("combobox", {name: "Configuration file to add"}).selectOption("config/build_chain_leg.json");
    await dialog.getByRole("button", {name: "Add file", exact: true}).click();
    const original = await preview.locator(".grow").allTextContents();
    const up = preview.getByRole("button", {name: `Move ${original[1]} at position 2 up`, exact: true});
    await up.press("Enter");
    assert.deepEqual(await preview.locator(".grow").allTextContents(), [original[1], original[0], ...original.slice(2)]);
    await page.keyboard.press("Escape");
    await page.getByRole("button", {name: "Move defense at position 3 up", exact: true}).press("Enter");
    await page.getByRole("button", {name: "Save changes", exact: true}).press("Enter");
    await page.getByText("Profile changes saved.", {exact: false}).waitFor();
    const saved = requests.find(request => request.pathname === "/api/save").data.files;
    assert.match(saved.find(file => file.path === "script/init.as").text, /"build_chain_leg",\s*"economy",\s*"build_chain"/);
    assert.deepEqual(JSON.parse(saved.find(file => file.path === "config/build_chain.json").text).porcupine.land, [0, 2, 1]);
});

test("adding and removing a roster slot leaves focus with the team", async t => {
    const {page} = await workshop(t);
    await nav(page, "Test match").press("Enter");
    await page.getByRole("button", {name: /Add AI/}).first().press("Enter");
    const second = page.getByRole("combobox", {name: "Side 1 · Your team AI 2", exact: true});
    assert.equal(await isFocused(second), true);
    await page.getByRole("button", {name: "Remove Side 1 · Your team AI 2"}).press("Enter");
    assert.equal(await isFocused(page.getByRole("combobox", {name: "Side 1 · Your team AI 1", exact: true})), true);
});

test("log folding and inclusive range copying work with the keyboard", async t => {
    const {page} = await workshop(t);
    await nav(page, "Test match").press("Enter");
    await page.getByRole("button", {name: "View logs", exact: true}).press("Enter");
    await page.getByRole("button", {name: /lines folded/}).press("Enter");
    assert.equal(await isFocused(page.getByRole("button", {name: "▾ fold", exact: true})), true);
    await page.getByRole("button", {name: "Select lines", exact: true}).press("Enter");
    await page.getByRole("group", {name: "Log line range"}).getByRole("spinbutton", {name: "First line"}).fill("4");
    await page.getByRole("group", {name: "Log line range"}).getByRole("spinbutton", {name: "Last line"}).fill("5");
    await page.getByRole("button", {name: "Select range"}).press("Enter");
    await page.getByRole("button", {name: "Copy selected"}).press("Enter");
    await page.getByRole("status").filter({hasText: "Copied 2 lines."}).waitFor();
    assert.equal((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n"),
        "4  [t=00:00:01.000] [f=1] Needle A\n5  [t=00:00:01.000] [f=1] Needle B");
});

test("live progress retains focus on the experiment cancel control", async t => {
    const {fixture, page} = await workshop(t);
    fixture.snapshot = {id: "experiment-fixture", state: "running", operation: "experiment",
        active_games: 1, parallel_games: 1, experiment: {mode: "tournament", id: "experiment-fixture",
            minutes: 1, completed_games: 0, scheduled_games: 2, games: [], start_options: startOptions}};
    await nav(page, "Tournaments & sweeps").press("Enter");
    const cancel = page.getByRole("button", {name: "Cancel experiment"});
    await cancel.focus();
    fixture.snapshot.experiment.completed_games = 1;
    fixture.snapshot.experiment.games.push({index: 1, outcome: "timeout", map: "Fixture Map"});
    await page.getByRole("status").filter({hasText: "1 / 2 games"}).waitFor();
    assert.equal(await isFocused(cancel), true);
    await page.getByText(/650 metal.*1,700 energy/).waitFor();
});

test("live game results enable row controls at four games and retain them across updates", async t => {
    const {fixture, page} = await workshop(t);
    const games = Array.from({length: 5}, (_, index) => ({index: index + 1,
        map: index % 2 ? "Second Map" : "Fixture Map", outcome: "timeout", simulated_seconds: 60 - index}));
    fixture.snapshot = {id: "experiment-fixture", state: "running", operation: "experiment",
        active_games: 1, parallel_games: 1, experiment: {mode: "tournament", id: "experiment-fixture",
            minutes: 1, completed_games: 3, scheduled_games: 6, games: games.slice(0, 3)}};
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByText("Game results (3)", {exact: true}).waitFor();
    const results = page.locator('details[data-section="games"]');
    const filter = results.getByRole("searchbox", {name: "Filter game results"});
    await filter.waitFor({state: "hidden"});
    fixture.snapshot.experiment.completed_games = 4;
    fixture.snapshot.experiment.games.push(games[3]);
    await filter.fill("Second Map");
    const sort = results.getByRole("button", {name: "Sort by Game time", exact: true});
    await sort.click();
    assert.equal(await results.locator("tbody tr:visible td:first-child").first().textContent(), "4");
    await page.getByRole("button", {name: "Cancel experiment"}).focus();
    fixture.snapshot.experiment.completed_games = 5;
    fixture.snapshot.experiment.games.push(games[4]);
    await page.getByText("Game results (5)", {exact: true}).waitFor();
    assert.equal(await filter.inputValue(), "Second Map");
    assert.deepEqual(await results.locator("tbody tr:visible td:first-child").allTextContents(), ["4", "2"]);
});

test("deleting a selected result keeps the other result until delete all is confirmed", async t => {
    const {page, requests} = await workshop(t, {savedExperiments: [
        {id: "first", started_at: "2026-09-25"}, {id: "second", started_at: "2026-09-24"},
    ]});
    await nav(page, "Tournaments & sweeps").click();
    const saved = page.getByRole("combobox", {name: "Saved experiment"});
    await saved.selectOption("second");
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", {name: "Delete selected result"}).click();
    await page.getByRole("option", {name: /2026-09-24/}).waitFor({state: "detached"});
    assert.equal(await saved.inputValue(), "first");
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", {name: "Delete all results"}).click();
    await page.getByText("No saved experiments.").waitFor();
    assert.deepEqual(requests.filter(request => request.pathname === "/api/experiment/delete").map(request => request.data),
        [{id: "second"}, {all: true}]);
});

test("new tournament and sweep default to the highest installed BAR build", async t => {
    const legacy = "Beyond All Reason test-9999-abcdef0";
    const latest = "Beyond All Reason test-10010-0abcdef";
    const {page} = await workshop(t, {
        content: {...content, games: [legacy, "Beyond All Reason $VERSION", latest]},
        preferences: {tournament: {game: legacy}},
    });
    await nav(page, "Tournaments & sweeps").click();
    const game = page.getByRole("combobox", {name: "Game", exact: true});
    assert.equal(await game.inputValue(), latest);
    await page.getByRole("combobox", {name: "Experiment type"}).selectOption("sweep");
    assert.equal(await game.inputValue(), latest);
});

test("managed installation removal targets the selected engine for a deleted project", async t => {
    const {page, requests} = await workshop(t);
    await nav(page, "AI install / remove").press("Enter");
    await page.getByText("Fixture project metadata failed.", {exact: false}).waitFor();
    await page.getByRole("combobox", {name: "Managed installation"}).selectOption({label: "Retired AI (retired) · Older Engine"});
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", {name: "Remove managed installation"}).press("Enter");
    await page.getByRole("status").filter({hasText: "Retired AI removed"}).waitFor();
    assert.deepEqual(requests.find(request => request.pathname === "/api/remove")?.data, {
        project: "retired", engine: "Older Engine", bar_root: "Fixture BAR", confirmations: []
    });
});

test("sweep submits its own starting conditions and an optional schedule seed", async t => {
    const {page, requests} = await workshop(t, {files: [{path: "script/tuning.as", text: "const float delay = 150.0f;", sha256: "digest"}]});
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("spinbutton", {name: "Starting metal", exact: true}).fill("1200");
    const mode = page.getByRole("combobox", {name: "Experiment type"});
    await mode.selectOption("sweep");
    const metal = page.getByRole("spinbutton", {name: "Starting metal", exact: true});
    assert.equal(await metal.inputValue(), "2000");
    const startBoxes = page.getByRole("combobox", {name: "Start boxes", exact: true});
    assert.equal(await startBoxes.inputValue(), "default");
    await metal.fill("650");
    await page.getByRole("spinbutton", {name: "Starting energy", exact: true}).fill("1700");
    await page.getByRole("checkbox", {name: "Starter base", exact: true}).uncheck();
    await startBoxes.selectOption("nw_se");
    await page.getByRole("textbox", {name: "Candidate values (2–16)", exact: true}).fill("1, 2");
    await page.getByRole("combobox", {name: "Detected script parameter (optional)"}).selectOption("0");
    await page.getByRole("spinbutton", {name: "Schedule seed (optional)", exact: true}).fill("0");
    await page.getByRole("checkbox", {name: "Record replays", exact: true}).check();
    await page.getByRole("button", {name: "Start experiment", exact: true}).press("Enter");
    await page.getByText(/650 metal.*1,700 energy.*Start boxes: NW \/ SE/).waitFor();
    const sent = requests.find(request => request.pathname === "/api/experiment/start")?.data;
    assert.equal(sent?.mode, "sweep");
    assert.equal(sent?.seed, 0);
    assert.equal(sent?.record_demo, true);
    assert.equal(sent?.sweep.column, 21);
    assert.deepEqual(sent?.start_options, startOptions);
});

test("sweep preview shows the entered column and the full selected literal across workspace changes", async t => {
    const {page, requests} = await workshop(t, {
        files: [{path: "script/tuning.as", text: "// Tunable wait\nconst float delay = 150.0f;", sha256: "digest"}],
        profiles: [{key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}],
        experimentStartError: "The selected engine is unavailable.",
    });
    await nav(page, "Tournaments & sweeps").press("Enter");
    const mode = page.getByRole("combobox", {name: "Experiment type"});
    await mode.selectOption("sweep");
    await page.getByRole("combobox", {name: "Detected script parameter (optional)"}).selectOption("0");
    const line = page.getByRole("spinbutton", {name: "Literal line"});
    const column = page.getByRole("spinbutton", {name: "Literal column"});
    assert.equal(await line.inputValue(), "2");
    assert.equal(await column.inputValue(), "21");
    await column.fill("23");
    await page.getByText("Each candidate replaces the full number 150.0f.").waitFor();
    assert.equal(await page.locator(".literal-token").textContent(), "150.0f");
    assert.equal(await page.locator(".literal-column").textContent(), "0");

    const candidates = page.getByRole("textbox", {name: "Candidate values (2–16)"});
    const wallTime = page.getByRole("spinbutton", {name: "Real-time limit (minutes)"});
    await candidates.fill("20, 40");
    await wallTime.fill("1.25");
    await page.locator("#profile").selectOption("easy");
    await page.getByText(/Source profile Fixture Project \/ easy/).waitFor();
    assert.equal(await mode.inputValue(), "sweep");
    assert.equal(await candidates.inputValue(), "20, 40");
    assert.equal(await wallTime.inputValue(), "1.25");
    await page.locator("#profile").selectOption("hard");
    await page.getByText(/Source profile Fixture Project \/ hard/).waitFor();
    assert.equal(await line.inputValue(), "2");
    assert.equal(await column.inputValue(), "23");
    const start = page.getByRole("button", {name: "Start experiment", exact: true});
    await start.press("Enter");
    await page.getByRole("status").filter({hasText: "Could not start the experiment. The selected engine is unavailable."}).waitFor();
    assert.equal(requests.find(request => request.pathname === "/api/experiment/start")?.data.seconds_limit, 75);
    assert.equal(await isFocused(start), true);
});

test("both map pools survive reload and the tournament explains its short game budget", async t => {
    const {page} = await workshop(t, {content: {...content, maps: [...content.maps, {name: "Second Map"}]}});
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("checkbox", {name: "Fixture AI · Hard"}).check();
    await page.getByRole("checkbox", {name: "Fixture AI · Easy"}).check();
    await page.getByRole("button", {name: "Add Second Map", exact: true}).click();
    await page.getByRole("combobox", {name: "Game budget"}).selectOption("max_games");
    const cap = page.getByRole("spinbutton", {name: "Game limit", exact: true});
    const count = page.getByRole("region", {name: "Match count"});
    await cap.fill("1");
    await count.getByText("A 1-game cap allows one game with no starting-side swap.").waitFor();
    await count.getByRole("status").filter({hasText: "1 game scheduled · 3 unscheduled"}).waitFor();
    await cap.fill("3");
    await count.getByText("Round the 3-game cap down to 2 to keep starting-side swaps together.").waitFor();
    await count.getByRole("status").filter({hasText: "2 games scheduled · 2 unscheduled"}).waitFor();
    const mode = page.getByRole("combobox", {name: "Experiment type"});
    await mode.selectOption("sweep");
    const saved = page.waitForResponse(response => response.url().endsWith("/api/preferences") &&
        response.request().postDataJSON()?.sweep?.maps?.length === 0);
    await page.getByRole("button", {name: "Remove Fixture Map", exact: true}).click();
    await saved;
    await page.reload();
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("button", {name: "Remove Second Map", exact: true}).waitFor();
    await count.getByRole("status").filter({hasText: "2 games scheduled · 2 unscheduled"}).waitFor();
    await mode.selectOption("sweep");
    await page.getByRole("heading", {name: "Selected maps (0/32)"}).waitFor();
});

test("the game budget tooltip puts each bold option on its own line", async t => {
    const {page} = await workshop(t);
    await nav(page, "Tournaments & sweeps").press("Enter");
    const budget = page.getByRole("combobox", {name: "Game budget"});
    await budget.scrollIntoViewIfNeeded();
    await page.mouse.move(0, 0);
    await budget.hover();
    const tip = page.locator(".control-tooltip:visible");
    await tip.waitFor();
    const options = await budget.locator("option").allTextContents();
    const names = tip.locator("strong");
    assert.deepEqual(await names.allTextContents(), options);
    const positions = await names.evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().top));
    assert.ok(positions.every((top, index) => index === 0 || top > positions[index - 1]));
    const description = await budget.getAttribute("aria-description");
    for (const option of options) assert.ok(description.includes(option));
    await page.keyboard.press("Escape");
    await tip.waitFor({state: "hidden"});
});

test("tournament coverage and resolution preview the schedule and allow a blank wall-clock limit", async t => {
    const {page, requests} = await workshop(t, {content: {...content, maps: [...content.maps, {name: "Second Map"}]}});
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("checkbox", {name: "Fixture AI · Hard"}).check();
    await page.getByRole("checkbox", {name: "Fixture AI · Easy"}).check();
    await page.getByRole("button", {name: "Add Second Map", exact: true}).click();
    const count = page.getByRole("region", {name: "Match count"});
    const total = count.getByRole("status");
    await count.getByText(/2 × \(2 − 1\) ÷ 2 = 1 distinct matchup/).waitFor();
    await count.getByText("2 selected maps × 2 starting sides = 4 games per matchup for full map coverage.").waitFor();
    await total.filter({hasText: "1 matchup × 4 games per matchup = 4 games scheduled"}).waitFor();
    const controls = page.locator(".experiment-budget-fields");
    assert.equal(await controls.getByRole("checkbox", {name: "Record replays", exact: true}).count(), 1);
    assert.equal(await controls.getByRole("spinbutton", {name: "Schedule seed (optional)"}).count(), 1);
    const budget = page.getByRole("combobox", {name: "Game budget"});
    await budget.selectOption("max_games");
    await page.getByRole("spinbutton", {name: "Game limit", exact: true}).fill("0");
    await budget.selectOption("resolution");
    await total.filter({hasText: "1 matchup × 20 games per matchup = 20 games scheduled"}).waitFor();
    const saved = page.waitForResponse(response => response.url().endsWith("/api/preferences") &&
        response.request().postDataJSON()?.tournament?.win_rate_step === 20);
    await page.getByRole("spinbutton", {name: "Win-rate step (percentage points)"}).fill("20");
    await saved;
    await page.reload();
    await nav(page, "Tournaments & sweeps").press("Enter");
    await count.getByText(/100 ÷ 20.*5 decided games per matchup/).waitFor();
    await count.getByText(/5 games round up to 6.*starting sides/).waitFor();
    await total.filter({hasText: "1 matchup × 6 games per matchup = 6 games scheduled"}).waitFor();
    assert.equal(await page.getByRole("spinbutton", {name: "Real-time limit (minutes, optional)"}).inputValue(), "");
    const started = page.waitForResponse(response => response.url().endsWith("/api/experiment/start"));
    await page.getByRole("button", {name: "Start experiment", exact: true}).press("Enter");
    assert.equal((await started).status(), 200);
    const request = requests.find(request => request.pathname === "/api/experiment/start");
    assert.equal(request.data.limit_mode, "resolution");
    assert.equal(request.data.win_rate_step, 20);
    assert.equal("seconds_limit" in request.data, false);
    assert.equal("game_limit" in request.data, false);
});

test("a running experiment hides setup and then opens its completed result", async t => {
    const oldResult = {id: "older-result", mode: "tournament", seed: 123};
    const {page, fixture} = await workshop(t, {savedExperiment: oldResult});
    const id = "completing-experiment";
    const experiment = {id, mode: "tournament", minutes: 1, completed_games: 0, scheduled_games: 2, games: [], seed: 987};
    fixture.snapshot = {id, state: "running", operation: "experiment", active_games: 1, parallel_games: 1, experiment};
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByText("New experiment setup returns when the current operation ends.").waitFor();
    assert.equal(await page.getByRole("heading", {name: "New experiment"}).isVisible(), false);
    fixture.savedExperiments = [{...experiment, completed_games: 2}, oldResult];
    fixture.snapshot = {...fixture.snapshot, state: "completed", message: "Experiment complete.", result: {experiment: fixture.savedExperiments[0]}};
    await page.locator("#experiment-history").getByText(/Schedule seed 987/).waitFor();
    assert.equal(await page.getByRole("combobox", {name: "Saved experiment"}).inputValue(), id);
    await page.getByRole("heading", {name: "New experiment"}).waitFor();
});

test("an experiment failure before setup completes is visible on the page", async t => {
    const {page, fixture} = await workshop(t);
    fixture.snapshot = {id: "failed-experiment", state: "failed", operation: "experiment",
        message: "Could not create the experiment workspace."};
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("status").filter({hasText: "Experiment failed. Could not create the experiment workspace."}).waitFor();
});

test("queue errors remain next to the keyboard submit control", async t => {
    const {page} = await workshop(t);
    await nav(page, "Test match").press("Enter");
    const queue = page.getByRole("button", {name: "Queue match"});
    await queue.press("Enter");
    await page.getByRole("status").filter({hasText: "Fixture queue rejected this setup."}).waitFor();
    assert.equal(await isFocused(queue), true);
});

test("all faction pairings previews and saves exact counts across the selected maps", async t => {
    const {page, requests} = await workshop(t, {content: {...content, maps: [...content.maps, {name: "Second Map"}]}});
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("checkbox", {name: "Fixture AI · Hard"}).check();
    await page.getByRole("checkbox", {name: "Fixture AI · Easy"}).check();
    await page.getByRole("button", {name: "Add Second Map", exact: true}).click();
    const faction = page.getByRole("combobox", {name: "Faction for Fixture AI · Hard"});
    await faction.selectOption("Rotate");
    const budget = page.getByRole("combobox", {name: "Game budget"});
    await budget.selectOption({label: "All faction pairings"});
    await faction.waitFor({state: "hidden"});
    const saved = page.waitForResponse(response => response.url().endsWith("/api/preferences") &&
        response.request().postDataJSON()?.tournament?.games_per_faction_pair === 3);
    const games = page.getByRole("spinbutton", {name: "Games per faction pairing"});
    await games.fill("3");
    await saved;
    await page.reload();
    await nav(page, "Tournaments & sweeps").press("Enter");
    assert.equal(await budget.inputValue(), "faction_pairings");
    assert.equal(await games.inputValue(), "3");
    const count = page.getByRole("region", {name: "Match count"});
    await count.getByRole("status").filter({hasText: "27 games scheduled"}).waitFor();
    await count.getByText(/one extra game per faction pairing/).waitFor();
    await budget.selectOption("coverage");
    assert.equal(await faction.inputValue(), "Rotate");
    await budget.selectOption("faction_pairings");
    const started = page.waitForResponse(response => response.url().endsWith("/api/experiment/start"));
    await page.getByRole("button", {name: "Start experiment", exact: true}).press("Enter");
    assert.equal((await started).status(), 200);
    const {data} = requests.find(request => request.pathname === "/api/experiment/start");
    assert.equal(data.limit_mode, "faction_pairings");
    assert.equal(data.games_per_faction_pair, 3);
    assert.deepEqual(data.maps, ["Fixture Map", "Second Map"]);
    assert.equal(data.game_limit, undefined);
});

test("full coverage multiplies all faction pairings across selected maps and describes the budget", async t => {
    const {page, requests} = await workshop(t, {content: {...content, maps: [...content.maps, {name: "Second Map"}]}});
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByRole("checkbox", {name: "Fixture AI · Hard"}).check();
    await page.getByRole("checkbox", {name: "Fixture AI · Easy"}).check();
    const faction = page.getByRole("combobox", {name: "Faction for Fixture AI · Hard"});
    const budget = page.getByRole("combobox", {name: "Game budget"});
    await budget.selectOption({label: "Full coverage"});
    await faction.waitFor({state: "hidden"});
    const count = page.getByRole("region", {name: "Match count"});
    await count.getByText(/all 9 Armada, Cortex, and Legion faction pairings/i).waitFor();
    await count.getByRole("status").filter({hasText: "18 games scheduled"}).waitFor();
    await page.getByRole("button", {name: "Add Second Map", exact: true}).click();
    await count.getByRole("status").filter({hasText: "36 games scheduled"}).waitFor();
    const started = page.waitForResponse(response => response.url().endsWith("/api/experiment/start"));
    await page.getByRole("button", {name: "Start experiment", exact: true}).press("Enter");
    assert.equal((await started).status(), 200);
    const {data} = requests.find(request => request.pathname === "/api/experiment/start");
    assert.equal(data.limit_mode, "full_coverage");
    assert.deepEqual(data.maps, ["Fixture Map", "Second Map"]);
    assert.equal(data.games_per_faction_pair, undefined);
    assert.equal(data.game_limit, undefined);
});

test("a saved tournament loads its exact schedule from the paged summary", async t => {
    const {page} = await workshop(t, {savedExperiment: {
        id: "fixture-saved", mode: "tournament", seed: 4321, start_options: startOptions,
        coverage: {completed_pairs: 1, scheduled_pairs: 2, full_pairs: 3},
        schedule: [{index: 1, pair_index: 1, map: "Fixture map", players: [
            {short_name: "Fixture AI", profile: "hard", faction: "Legion", ally: 0},
            {short_name: "Other AI", profile: "easy", faction: "Cortex", ally: 1}
        ]}],
        provenance: {engine_sha256: "fixture-engine-digest"},
    }});
    await nav(page, "Tournaments & sweeps").press("Enter");
    await page.getByText("Schedule seed 4321", {exact: true}).waitFor();
    await page.getByText("Scheduled games", {exact: true}).press("Enter");
    await page.getByRole("cell", {name: "Fixture AI/hard (Legion)", exact: true}).waitFor();
    await page.getByText("Engine and content fingerprints", {exact: true}).press("Enter");
    await page.getByText("fixture-engine-digest", {exact: true}).waitFor();
});

test("experiment history game results copies a recorded replay to BAR demos when present", async t => {
    const {page, requests} = await workshop(t, {savedExperiment: {
        id: "fixture-replays", mode: "tournament", record_demo: true,
        rankings: [
            {id: "v1", label: "Fixture AI · hard · Armada"},
            {id: "v2", label: "Other AI · easy · Cortex"},
        ],
        games: [
            {index: 1, map: "Fixture Map", side1: "v1", side2: "v2", outcome: "side1",
                run_id: "match-recorded", replays: [{path: "demos/game1.sdfz", size_bytes: 128}]},
            {index: 2, map: "Fixture Map", side1: "v2", side2: "v1", outcome: "side2",
                run_id: "match-unrecorded", replays: []},
        ],
    }});
    await nav(page, "Tournaments & sweeps").press("Enter");
    const history = page.locator("#experiment-history");
    const table = history.getByRole("table", {name: "game results", exact: true});
    const copyButtons = table.getByRole("button", {name: "Copy to BAR demos", exact: true});
    await copyButtons.first().waitFor();
    assert.equal(await copyButtons.count(), 1);
    const copied = page.waitForResponse(response => response.url().endsWith("/api/match/replay/copy"));
    await copyButtons.first().click();
    assert.equal((await copied).status(), 200);
    await table.getByText("Copied to BAR demos", {exact: true}).waitFor();
    const request = requests.find(item => item.pathname === "/api/match/replay/copy");
    assert.deepEqual(request?.data, {run_id: "match-recorded", path: "demos/game1.sdfz"});
});

test("the saved leaderboard groups matchup headings and fits the available width", async t => {
    const {page} = await workshop(t, {savedExperiment: {
        id: "fixture-matchups", mode: "tournament",
        rankings: [
            {id: "v1", label: "Fixture AI · hard · Random"},
            {id: "v2", label: "Other AI · easy · Rotate"},
            {id: "v3", label: "Fixture AI · expert · Random"},
        ],
        games: [
            {index: 1, side1: "v1", side2: "v2", factions: ["Armada", "Cortex"], outcome: "side1"},
            {index: 2, side1: "v2", side2: "v1", factions: ["Cortex", "Armada"], outcome: "draw"},
            {index: 3, side1: "v1", side2: "v2", factions: ["Cortex", "Cortex"], outcome: "side2"},
            {index: 4, side1: "v1", side2: "v3", factions: ["Legion", "Armada"], outcome: "timeout"},
            {index: 5, side1: "v2", side2: "v3", factions: ["Legion", "Cortex"], outcome: "timeout"},
            {index: 6, side1: "v2", side2: "v3", factions: ["Armada", "Legion"], outcome: "timeout"},
        ],
    }});
    await nav(page, "Tournaments & sweeps").press("Enter");
    const history = page.locator("#experiment-history");
    await history.getByRole("heading", {name: "Leaderboard"}).waitFor();
    const ai = history.getByRole("table", {name: "AI vs. AI", exact: true});
    const factions = history.getByRole("table", {name: "Faction vs. faction", exact: true});
    const pairings = history.getByRole("table", {name: "AI + faction vs. AI + faction", exact: true});
    for (const matrix of [ai, factions, pairings]) {
        await matrix.getByText("Win rate for ↓", {exact: true}).waitFor();
        await matrix.getByText("Opponent →", {exact: true}).waitFor();
    }
    const cell = (table, row, column) => table.getByRole("row")
        .filter({has: page.getByRole("rowheader", {name: row, exact: true})}).getByRole("cell").nth(column);
    await cell(ai, "hard", 2).getByText("33.3%", {exact: true}).waitFor();
    await cell(ai, "hard", 2).getByText("1–1–1", {exact: true}).waitFor();
    await cell(factions, "Armada", 1).getByText("50.0%", {exact: true}).waitFor();
    await cell(factions, "Cortex", 1).getByText("1 mirror game", {exact: true}).waitFor();
    const win = pairings.getByRole("cell").filter({hasText: "100.0%"});
    assert.ok(await win.evaluate(node => node.classList.contains("more-wins")));
    const headings = await win.evaluate(node => node.headers.split(" ").map(id => document.getElementById(id).textContent));
    assert.deepEqual(headings, ["Other AI", "easy", "Cortex", "Fixture AI", "hard", "Cortex"]);
    const aiHeader = pairings.locator("thead th").getByText("Fixture AI", {exact: true});
    const rowHeader = pairings.locator("tbody th").getByText("Fixture AI", {exact: true});
    assert.equal(await aiHeader.getAttribute("colspan"), "6");
    assert.equal(await rowHeader.getAttribute("rowspan"), "6");
    const wrap = history.getByRole("region", {name: "AI + faction vs. AI + faction", exact: true});
    const fits = region => region.evaluate(node => node.scrollWidth === node.clientWidth);
    assert.ok(await fits(wrap));

    const matrixSort = history.getByRole("combobox", {name: "Sort AI + faction vs. AI + faction rows by"});
    await matrixSort.selectOption({label: "Win rate vs. Fixture AI · hard · Cortex"});
    assert.deepEqual(await pairings.locator("tbody tr").first().locator("th").allTextContents(), ["Other AI", "easy", "Cortex"]);
    const matrixFilter = history.getByRole("searchbox", {name: "Filter AI + faction vs. AI + faction rows"});
    await matrixFilter.fill("hard");
    assert.equal(await pairings.locator("tbody tr").count(), 3);
    await matrixFilter.fill("");
    await matrixSort.selectOption({label: "Name"});
    await history.getByRole("combobox", {name: "Sort direction for AI + faction vs. AI + faction rows"}).selectOption("asc");

    await page.setViewportSize({width: 375, height: 800});
    const columns = history.getByRole("combobox", {name: "Opponent columns for AI + faction vs. AI + faction"});
    await columns.waitFor();
    await columns.selectOption({index: (await columns.locator("option").count()) - 1});
    await pairings.locator("thead th").getByText("Other AI", {exact: true}).waitFor();
    assert.ok(await fits(wrap));
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375);
    await history.getByText("Matchup matrices", {exact: true}).press("Enter");
    assert.equal(await pairings.isVisible(), false);
});

test("legacy per-profile native project auto-opens migration dialog, supports do-nothing banner, and auto-upgrades on switch", async t => {
    const legacyInfo = {
        has_project_cpp: false,
        has_project_runtime: false,
        legacy_receipt: null,
        profile_cpp: [{key: "hard", name: "Hard", path: "profiles/hard/cpp", link: false}],
        profile_runtimes: [],
        stock_overrides: [],
        can_auto_upgrade: true,
        auto_upgrade_steps: ["Move profiles/hard/cpp to cpp"]
    };
    const {page, requests} = await workshop(t, {
        projects: [
            {
                key: "modern", name: "Modern AI", history_error: "Fixture history unavailable",
                default_profile: "hard", profiles: [{key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}]
            },
            {
                key: "legacy", name: "Legacy AI", history_error: "Fixture history unavailable",
                default_profile: "hard", profiles: [{key: "hard", name: "Hard"}, {key: "easy", name: "Easy"}],
                legacy_native: legacyInfo
            }
        ],
        preferences: {workspace: {project: "legacy", profile: "hard"}}
    });

    const dialog = page.locator("dialog#dialog");
    await dialog.getByRole("heading", {name: "Update project layout · Legacy AI"}).waitFor();
    await dialog.getByRole("button", {name: "Do nothing for now"}).click();
    assert.equal(await dialog.evaluate(node => node.open), false);

    const banner = page.locator(".legacy-native-banner");
    await banner.getByText("Legacy per-profile C++/DLL layout detected.", {exact: true}).waitFor();

    // Switching profiles inside the same project does not reopen the dismissed dialog.
    await page.locator("#profile").selectOption("easy");
    await page.waitForFunction(() => document.querySelector("#profile").value === "easy");
    assert.equal(await dialog.evaluate(node => node.open), false);

    // Reopening from the banner works.
    await banner.getByRole("button", {name: "Review & update layout"}).click();
    await dialog.getByRole("heading", {name: "Update project layout · Legacy AI"}).waitFor();
    await dialog.getByRole("button", {name: "Do nothing for now"}).click();

    // Switch to modern AI (no dialog), then reload on modern AI and switch to legacy AI via #project.
    await page.locator("#project").selectOption("modern");
    await page.waitForFunction(() => document.querySelector("#project").value === "modern");
    await page.locator(".legacy-native-banner").waitFor({state: "detached"});
    assert.equal(await page.locator(".legacy-native-banner").count(), 0);
    assert.equal(await dialog.evaluate(node => node.open), false);

    await page.reload();
    await page.getByRole("heading", {name: "Overview", exact: true}).waitFor();
    await page.waitForFunction(() => document.querySelector("#project").value === "modern");
    await page.locator("#project").selectOption("legacy");
    await dialog.getByRole("heading", {name: "Update project layout · Legacy AI"}).waitFor();
    await dialog.getByRole("button", {name: "Update project automatically"}).click();

    await dialog.getByRole("heading", {name: "Project updated · Legacy AI"}).waitFor();
    await dialog.getByText("Move profiles/hard/cpp to cpp", {exact: true}).waitFor();
    await dialog.getByRole("button", {name: "Done"}).click();
    assert.equal(await page.locator(".legacy-native-banner").count(), 0);

    const migrateReq = requests.find(item => item.pathname === "/api/project/migrate-native");
    assert.deepEqual(migrateReq?.data, {project: "legacy", action: "auto_upgrade"});
});

test("match history shows durations, replay copy buttons, integrated storage, and deletes artifacts", async t => {
    const historyEntries = [
        {
            id: "entry-newer", kind: "match", timestamp: "2026-12-17T12:00:00+00:00",
            state: "completed", map: "Fixture Map",
            outcome: "Smoke test passed: selected profiles loaded and no compilation errors were found.",
            summary: "Smoke test passed: selected profiles loaded and no compilation errors were found.\nWinner: side 1.",
            simulated_seconds: 1365, elapsed_seconds: 304.2, artifact_bytes: 2048,
            run_dir: "match-newer", replays: [{path: "demos/newer.sdfz", size_bytes: 512}],
            start_options: startOptions,
            sweep_source: {project: "Zathras", profile: "baseline"},
            players: [
                {short_name: "Zathras", version: "1", profile: "zathras", faction: "Armada", ally: 0},
                {short_name: "Zathras", version: "1", profile: "zathras", faction: "Cortex", ally: 0},
                {short_name: "Zathras", version: "1", profile: "zathras", faction: "Legion", ally: 0},
                {short_name: "Zathras", version: "1", profile: "zathras", faction: "Armada", ally: 0},
                {short_name: "BARbarianMK3", version: "1", profile: "practac", faction: "Armada", ally: 1},
                {short_name: "BARbarianMK3", version: "1", profile: "practac", faction: "Cortex", ally: 1},
                {short_name: "BARbarianMK3", version: "1", profile: "practac", faction: "Legion", ally: 1},
                {short_name: "BARbarianMK3", version: "1", profile: "practac", faction: "Armada", ally: 1},
            ],
            projects: [],
        },
        {
            id: "entry-sim-only", kind: "match", timestamp: "2026-12-17T11:30:00+00:00",
            state: "completed", map: "Sim Map", outcome: "Winner: side 2.",
            simulated_seconds: 2600, elapsed_seconds: null, artifact_bytes: 512,
            run_dir: "match-sim-only", replays: [],
            players: [], projects: [],
        },
        {
            id: "entry-older", kind: "match", timestamp: "2026-12-17T11:00:00+00:00",
            state: "failed", map: "Second Map", outcome: "Smoke test failed.",
            elapsed_seconds: 4.5, artifact_bytes: 1024,
            run_dir: "match-older", replays: [],
            players: [], projects: [],
        },
        {
            id: "entry-empty", kind: "match", timestamp: "2026-12-17T10:00:00+00:00",
            state: "failed", map: "Third Map", outcome: "Failed.",
            artifact_bytes: 256,
            run_dir: "match-empty", replays: [],
            players: [], projects: [],
        },
    ];
    const {page, requests} = await workshop(t, {history: historyEntries});
    await nav(page, "Test match").click();
    const panel = page.locator("#match-history-panel");
    await panel.getByText("Second Map").waitFor();

    // Artifact storage panel is removed
    assert.equal(await page.getByRole("button", {name: "Artifact storage"}).count(), 0);
    // Run column and noisy "Match (completed)" text are removed
    const headers = await panel.locator("thead th").allTextContents();
    assert.equal(headers.some(text => text.includes("Run")), false);
    assert.equal(await panel.getByText("Match (completed)").count(), 0);

    // Storage summary renders aggregated size
    await page.locator("#match-history-storage").filter({hasText: /4 runs · 3\.8 KiB on disk/}).waitFor();

    // Matchup column is compact and Outcome column shows team winners (never smoke test passed)
    const newerRow = panel.locator("tbody tr", {hasText: "Fixture Map"});
    const matchupCell = newerRow.locator("td").nth(2);
    assert.match(await matchupCell.textContent(), /4× Zathras\/zathras/);
    assert.match(await matchupCell.textContent(), /4× BARbarianMK3\/practac/);
    assert.doesNotMatch(await matchupCell.textContent(), /650 metal/);
    assert.equal(await newerRow.locator("td").nth(3).textContent(), "Team 1 won");
    assert.equal(await panel.getByText(/Smoke test passed/i).count(), 0);

    // Details dialog shows full rosters, winner tag, starting conditions, sweep source, and engine summary
    await matchupCell.getByRole("button", {name: /4v4 · Details|View match details for Fixture Map/}).click();
    const dialog = page.locator("#dialog");
    await dialog.getByRole("heading", {name: "Match details"}).waitFor();
    await dialog.getByRole("heading", {name: "Team 1 (4)"}).waitFor();
    await dialog.getByRole("heading", {name: "Team 2 (4)"}).waitFor();
    assert.equal(await dialog.getByText("Winner", {exact: true}).count(), 1);
    await dialog.getByText(/650 metal.*1,700 energy/).waitFor();
    await dialog.getByText("Zathras / baseline").waitFor();
    await dialog.getByText("Engine summary").waitFor();
    await page.locator("#dialog-close").click();

    // Duration column displays simulated time, optional wall time, and wall fallback
    assert.equal(await newerRow.locator("td").nth(4).textContent(), "22:455:04 wall");
    const simOnlyRow = panel.locator("tbody tr", {hasText: "Sim Map"});
    assert.equal(await simOnlyRow.locator("td").nth(3).textContent(), "Team 2 won");
    assert.equal(await simOnlyRow.locator("td").nth(4).textContent(), "43:20");
    const olderRow = panel.locator("tbody tr", {hasText: "Second Map"});
    assert.equal(await olderRow.locator("td").nth(3).textContent(), "Smoke test failed");
    assert.equal(await olderRow.locator("td").nth(4).textContent(), "0:05");
    const emptyRow = panel.locator("tbody tr", {hasText: "Third Map"});
    assert.equal(await emptyRow.locator("td").nth(3).textContent(), "Failed");

    // Sort by Size numerically ascending
    await panel.getByRole("button", {name: "Sort by Size", exact: true}).click();
    assert.match(await panel.locator("tbody tr").first().textContent(), /Third Map/);

    // Copy to BAR demos button appears only on the row with a replay
    const copyButtons = panel.getByRole("button", {name: "Copy to BAR demos", exact: true});
    assert.equal(await copyButtons.count(), 1);
    const copied = page.waitForResponse(response => response.url().endsWith("/api/match/replay/copy"));
    await copyButtons.first().click();
    assert.equal((await copied).status(), 200);
    await newerRow.getByText("Copied to BAR demos", {exact: true}).waitFor();
    assert.deepEqual(
        requests.find(item => item.pathname === "/api/match/replay/copy")?.data,
        {run_id: "match-newer", path: "demos/newer.sdfz"},
    );

    // Single delete prompt mentions logs and replays and updates storage summary
    let singlePrompt = "";
    page.once("dialog", dialog => { singlePrompt = dialog.message(); return dialog.accept(); });
    await olderRow.getByRole("button", {name: "Delete"}).click();
    await olderRow.waitFor({state: "detached"});
    assert.match(singlePrompt, /logs and replays/i);
    await page.locator("#match-history-storage").filter({hasText: /3 runs · 2\.8 KiB on disk/}).waitFor();

    // Delete all prompt mentions logs and replays and clears rows and storage summary
    let allPrompt = "";
    page.once("dialog", dialog => { allPrompt = dialog.message(); return dialog.accept(); });
    await page.locator("#match-history-delete-all").click();
    await panel.getByText("No recorded matches or benchmark series match the current filters.").waitFor();
    assert.match(allPrompt, /logs and replays/i);
    await page.locator("#match-history-storage").filter({hasText: /0 runs · 0 B on disk/}).waitFor();
    assert.equal(await page.locator("#match-history-delete-all").isDisabled(), true);

    assert.deepEqual(
        requests.filter(request => request.pathname === "/api/match/history/delete").map(request => request.data),
        [{id: "entry-older"}, {all: true}],
    );
});

test("test match auto-rebinds a multi-slot roster across native AI version hash changes", async t => {
    const staleVersion = "1-02ed7e17a3178610";
    const freshVersion = "1-d5aa2c5d5a9e6d0b";
    const customContent = {
        games: ["Fixture BAR"],
        maps: [{name: "Fixture Map", width: 512, height: 512}],
        ais: [
            {short_name: "Zathras", name: "Zathras", version: freshVersion,
                profiles: [{key: "zathras", name: "Zathras"}]},
            {short_name: "BARb", name: "BARbarIAn", version: "stable",
                profiles: [{key: "hard", name: "Hard"}]},
        ],
        warnings: [],
    };
    const oldSlot = ["Zathras", staleVersion, "zathras"];
    const oppSlot = ["BARb", "stable", "hard"];
    const {page, requests} = await workshop(t, {
        content: customContent,
        preferences: {
            match: {
                game: "Fixture BAR",
                map: "Fixture Map",
                first: oldSlot,
                second: oppSlot,
                faction1: "Armada",
                faction2: "Cortex",
                minutes: 60,
                skip_smoke: false,
                rosters: [
                    [
                        {ai: oldSlot, faction: "Armada"},
                        {ai: oldSlot, faction: "Cortex"},
                        {ai: oldSlot, faction: "Legion"},
                        {ai: oldSlot, faction: "Armada"},
                    ],
                    [{ai: oppSlot, faction: "Cortex"}],
                ],
            },
        },
    });
    await nav(page, "Test match").click();
    await page.getByRole("heading", {name: "Side 1 · Your team (4)"}).waitFor();
    const expectedChoice = JSON.stringify(["Zathras", freshVersion, "zathras"]);
    for (let i = 1; i <= 4; i++) {
        assert.equal(await page.locator(`#match-roster-1-${i}`).inputValue(), expectedChoice);
    }
    const prefSave = requests.find(item => item.pathname === "/api/preferences" && item.data?.match);
    assert.ok(prefSave, "expected rebound match preferences to be persisted");
    assert.equal(prefSave.data.match.rosters[0].length, 4);
    assert.deepEqual(prefSave.data.match.first, ["Zathras", freshVersion, "zathras"]);
});
