"use strict";

const $ = id => document.getElementById(id);
const C = window.StudioConfig;
const S = window.StudioScripts;
const QUICKSTART_DEFAULTS = Object.freeze({
    starting_metal: 2000, starting_energy: 5000, starter_base: true, build_turret: true
});
const START_BOX_OPTIONS = Object.freeze([
    ["default", "Default", "Use the map's default start positions in fixed team order."],
    ["north_south", "North / South", "Place Side 1 in the north edge box (top 25%) and Side 2 in the south edge box (bottom 25%)."],
    ["east_west", "East / West", "Place Side 1 in the east edge box (right 25%) and Side 2 in the west edge box (left 25%)."],
    ["nw_se", "NW / SE", "Place Side 1 in the northwest corner (35% × 35%) and Side 2 in the southeast corner."],
    ["ne_sw", "NE / SW", "Place Side 1 in the northeast corner (35% × 35%) and Side 2 in the southwest corner."],
    ["random", "Random", "Assign the map's default start positions in random order."],
    ["full_map", "Full map", "Allow both sides to spawn anywhere on the map."],
]);
const START_BOX_LABELS = new Map(START_BOX_OPTIONS.map(([value, label]) => [value, label]));
const DEATH_MODE_OPTIONS = Object.freeze([
    ["killall", "Kill all", "A side loses when all of its units are destroyed."],
    ["com", "Commander ends", "A team loses when its commander is destroyed."],
    ["neverend", "Never end", "Disable automatic defeat checks."],
]);
const DEATH_MODE_LABELS = new Map(DEATH_MODE_OPTIONS.map(([value, label]) => [value, label]));
const CUSTOM_START_DEFAULTS = Object.freeze({
    extra_units: false, deathmode: "killall", tweakdefs: "", tweakunits: "", modoptions: {}
});
const DEFAULT_START_OPTIONS = Object.freeze({...QUICKSTART_DEFAULTS, start_box: "default"});
const state = {
    projects: [], projectIssues: [], project: "", profile: "", files: [], page: "overview", lastEditorPage: "overview",
    dismissedLegacyNative: new Set(),
    layer: {}, factory: "", situation: "land", response: "", file: "",
    settings: null, defaultBarRoot: "", catalog: null, unitNames: new Map(), icons: {available: false, message: "", cache: new Map()}, saving: false, history: [], installStatus: null,
    experiments: {history: [], historyOffset: 0, historyNext: null, selected: "", error: "",
        mode: "tournament", tournament: null, sweep: null, sweepSources: new Map()},
    match: {
        content: null, cached: false, cacheKey: "", cacheError: "", game: "", map: "",
        first: "", second: "", faction1: "Armada", faction2: "Cortex",
        side1: [], side2: [], seriesGames: 1, swapSides: false, seriesMaps: [], factionPairs: [],
        minutes: 120, skip: false, startOptions: DEFAULT_START_OPTIONS, presets: [], snapshot: null, statusError: "", capacity: null,
        history: [], historyOffset: 0, historyNext: null, historyTotalEntries: 0, historyTotalRuns: 0,
        historyTotalBytes: 0, deletingHistory: false,
        historyFilters: {project: "", profile: "", map: "", checkpoint: ""}, historyError: ""
    }
};
const pages = {
    projects: ["Project & profiles", "Manage profiles, rename or remove the project, and clean up unused copies.", "▤"],
    runtime: ["AI runtime", "Configure native C++ or Rust sources, build the AI DLL, or attach a custom runtime.", "❖"],
    import: ["Import / Export", "Import or export saved profile and project ZIP archives.", "⇵"],
    manage: ["AI install & remove", "Choose a BAR installation, then install or remove the selected AI.", "⇄"],
    overview: ["Overview", "Your strategy, at a glance.", "◫"],
    opening: ["Opening", "Shape the first units a new factory queues.", "◷"],
    production: ["Production", "Set relative preferences for each factory and income tier.", "▦"],
    economy: ["Economy", "Guide expansion, resource production, and construction.", "◈"],
    defense: ["Defense", "Configure defenses, building chains, and commander behavior.", "◇"],
    combat: ["Combat & response", "Tune responses to enemy roles and combat priorities.", "⌁"],
    units: ["Unit behavior", "Explore roles, attributes, and individual unit settings.", "⬡"],
    placement: ["Building placement", "Choose how much room the AI leaves around buildings.", "▧"],
    advanced: ["All files", "Inspect every profile file, including custom scripts.", "⚙"],
    match: ["Test match", "Run a smoke test and a headless match with installed AIs.", "▶"],
    experiments: ["Tournaments & sweeps", "Compare installed AIs or test a range of values in an isolated copy of a profile.", "▥"],
    replays: ["Played games", "Review damage and resource use from local BAR replays.", "↻"],
    telemetry: ["Telemetry Inspector", "Inspect AI maps, squads, economy, and traceable decisions.", "◎"]
};
const groups = {
    production: ["factory.json", "factory_leg.json"],
    economy: ["economy.json", "economy_leg.json"],
    defense: ["build_chain.json", "build_chain_leg.json", "commander.json", "commander_leg.json"],
    combat: ["response.json", "behaviour.json", "behaviour_leg.json"],
    units: ["behaviour.json", "behaviour_leg.json", "behaviour_scav_units.json", "behaviour_extra_units.json"],
    placement: ["block_map.json"]
};
function element(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    if (tag === "summary") StudioTips.set(node, StudioTips.summary(text));
    return node;
}
function button(text, fn, cls = "action", help = StudioTips.action(text)) {
    const b = element("button", cls, text);
    b.type = "button"; b.addEventListener("click", fn);
    return StudioTips.set(b, help);
}
function describeControl(control, text) { return StudioTips.set(control, text); }
function distanceValue(text, elmos) {
    const value = element("span", "distance-value", text);
    value.tabIndex = 0;
    return StudioTips.dynamic(value, () => StudioTips.compareDistance(elmos));
}
function distanceCopy(tag, className, text) {
    const node = element(tag, className);
    let start = 0;
    for (const match of text.matchAll(/\b(\d+(?:\.\d+)?)(?=\s+(?:by\s+\d+(?:\.\d+)?\s+)?elmos?\b)/gi)) {
        node.append(text.slice(start, match.index), distanceValue(match[0], Number(match[0])));
        start = match.index + match[0].length;
    }
    node.append(text.slice(start));
    return node;
}
function distanceFactor(path) {
    const key = path.join("/");
    if (key === "porcupine/amount/map" || /^porcupine\/amount\/map\/\d+$/.test(key)) return 512;
    if (key === "defence/infl_rad") return 256;
    if (key === "terrain/lake_width_tiles") return 16;
    if (key === "terrain/areas_merge_altitude") return 2; // Eight altitude units per 16-elmo tile.
    if (/^building\/class_[^/]+\/[^/]+\/(?:radius|(?:size|yard|offset)(?:\/[01])?)$/.test(key)) return 16;
    if (key === "economy/cluster_range" || key === "porcupine/point_range" ||
        /^defence\/(?:base_rad|comm_rad)(?:\/[01])?$/.test(key) ||
        /^commander\/unit\/[^/]+\/hide\/task_rad(?:\/[01])?$/.test(key) ||
        /^behaviour\/[^/]+\/(?:range|midposoffset)(?:\/(?:[012]|air|surf|water))?$/.test(key) ||
        /^build_chain\/[^/]+\/[^/]+\/hub\/\d+\/\d+\/offset(?:\/[^/]+)?$/.test(key)) return 1;
    return 0;
}
function configDistanceInput(control, node) {
    const factor = node.kind === "number" && distanceFactor(node.path);
    if (!factor) return control;
    const section = node.path[0];
    return StudioTips.distance(control, factor, {
        disabledWhenNegative: section === "commander" && node.path.at(-2) === "task_rad" && node.path.at(-1) === 0,
        wholeUnits: section === "building" || section === "terrain"
    });
}
function mapSizeComparison({width, height} = {}) {
    if (!(width > 0 && height > 0)) return "";
    const across = StudioTips.compareDistance(width);
    return width === height ? `Width and height. ${across}` :
        `Width. ${across} Height. ${StudioTips.compareDistance(height)}`;
}
function notice(text, warning = false) { return element("div", "notice" + (warning ? " warning" : ""), text); }
let clientId = "";
function errorText(error) {
    if (error instanceof TypeError && /NetworkError|Failed to fetch|Load failed/i.test(error.message)) {
        return `Could not reach the local Studio server (${error.message}). Check that BAR AI Studio is still running or that a browser blocker did not intercept the request, then relaunch or reload this page.`;
    }
    return error instanceof Error ? error.message : String(error);
}
function message(text, error = false) {
    $("message").hidden = !text;
    $("message").className = "message" + (error ? " error" : "");
    $("message").textContent = text;
}
async function api(url, data, signal) {
    const options = {
        method: data === undefined ? "GET" : "POST",
        headers: {
            "X-Workshop-Token": window.WORKSHOP_TOKEN,
            ...(clientId ? {"X-Workshop-Client": clientId} : {}),
            ...(data === undefined ? {} : {"Content-Type": "application/json"})
        },
        ...(data === undefined ? {} : {body: JSON.stringify(data)}),
        ...(url === "/api/preferences" ? {keepalive: true} : {}),
        ...(signal ? {signal} : {})
    };
    let response;
    try {
        response = await fetch(url, options);
    } catch (error) {
        if (data === undefined && !signal && error instanceof TypeError) {
            response = await fetch(url, options);
        } else {
            throw error;
        }
    }
    const result = await response.json();
    if (!response.ok) throw Object.assign(Error(result.error || `Request failed (${response.status})`), {status: response.status});
    return result;
}
function selectedProject() { return state.projects.find(p => p.key === state.project); }
function dirty() { return state.files.filter(f => f.text !== f.original); }
function installBadgeInfo() {
    if (!state.project || !state.profile) return {hidden: true, text: "", cls: "install-badge"};
    if (dirty().length) return {hidden: false, text: "Unsaved edits", cls: "install-badge warn"};
    const pending = state.installStatus?.pending_profiles?.find(item => item.key === state.profile);
    const statusName = pending?.status || state.installStatus?.status;
    if (statusName === "up_to_date") return {hidden: false, text: "Installed · Up to date", cls: "install-badge ok"};
    if (statusName === "out_of_date") return {hidden: false, text: "Out of date · Saved changes not installed", cls: "install-badge warn"};
    if (statusName === "modified_externally") return {hidden: false, text: "Modified externally", cls: "install-badge error"};
    if (statusName === "build_required") return {hidden: false, text: "Native DLL needs a build", cls: "install-badge warn", action: "runtime"};
    if (statusName === "incompatible_engine") return {hidden: false, text: "Native DLL targets another engine", cls: "install-badge warn", action: "runtime"};
    if (statusName === "not_installed") return {hidden: false, text: "Not installed", cls: "install-badge neutral"};
    if (statusName === "not_configured") return {hidden: false, text: "Not configured", cls: "install-badge neutral"};
    return {hidden: true, text: "", cls: "install-badge"};
}
function status() {
    const count = dirty().length;
    $("save-status").textContent = !state.profile ? "No profile loaded" : count ? `${count} unsaved ${count === 1 ? "file" : "files"}` : "All changes saved";
    const badge = $("install-status");
    if (badge) {
        const info = installBadgeInfo();
        badge.hidden = info.hidden;
        badge.className = info.cls + (info.action ? " is-actionable" : "");
        badge.textContent = info.text;
        const baseTitle = state.installStatus?.pending_profiles?.find(item => item.key === state.profile)?.message ||
            state.installStatus?.message || "";
        if (info.action === "runtime") {
            badge.dataset.action = "runtime";
            badge.setAttribute("role", "button");
            badge.tabIndex = 0;
            badge.title = baseTitle ? `${baseTitle} — click to open AI runtime` : "Click to open AI runtime";
        } else {
            delete badge.dataset.action;
            badge.removeAttribute("role");
            badge.removeAttribute("tabindex");
            badge.title = baseTitle;
        }
    }
    $("save").disabled = !count || state.saving;
    window.StudioDefenseTemplates?.refreshSaveStatus();
    if ($("save-install")) $("save-install").disabled = state.saving || !state.project;
    $("undo").disabled = !state.history.length;
    $("project").disabled = state.saving;
    $("profile").disabled = state.saving;
    $("reload").disabled = state.saving || !state.profile;
    $("new-project").disabled = state.saving;
    $("clone").disabled = state.saving || !state.profile;
    $("review").disabled = !count;
    $("compare-profiles").disabled = state.saving || !state.profile;
    $("project-history").disabled = state.saving || !state.project;
    if ($("manage-project")) $("manage-project").disabled = state.saving;
    $("dialog-close").disabled = state.saving && $("dialog-content").firstElementChild?.classList.contains("workspace-manager");
}
function assign(file, text, record = true) {
    if (text === file.text) return;
    if (record) {
        state.history.push({path: file.path, before: file.text});
        if (state.history.length > 100) state.history.shift();
    }
    file.text = text;
    const source = document.querySelector("textarea[data-source]");
    if (source && state.file === file.path && source.value !== text) source.value = text;
    status();
}
function parse(file) { return C.parse(file.text); }
function find(path) { return state.files.find(f => f.path.replace(/\\/g, "/") === path); }
function selectOptions(select, choices, value) {
    select.replaceChildren();
    for (const [key, name] of choices) {
        const opt = element("option", "", name); opt.value = key; select.append(opt);
    }
    select.value = value;
}
function confirmDiscard() { return !dirty().length || confirm("Discard unsaved changes in this profile?"); }
function setSettings(settings) {
    if (state.settings?.bar_root !== settings?.bar_root || state.settings?.engine !== settings?.engine) {
        state.catalog = null; state.match.content = null;
        state.match.cached = false; state.match.cacheKey = ""; state.match.cacheError = "";
        if (state.match.snapshot?.operation === "scan" &&
            !["running", "cancelling"].includes(state.match.snapshot.state)) state.match.snapshot = null;
    }
    state.settings = settings;
}
function matchSettingsKey(settings) {
    return settings ? JSON.stringify([settings.bar_root, settings.engine]) : "";
}
async function loadCachedMatchContent() {
    const key = matchSettingsKey(state.settings);
    if (!key || key === state.match.cacheKey || isScanActive(state.match.snapshot)) return;
    state.match.cacheKey = key;
    state.match.cacheError = "";
    try {
        const result = await api("/api/match/cache", state.settings);
        if (matchSettingsKey(state.settings) !== key || state.match.cacheKey !== key ||
            isScanActive(state.match.snapshot)) return;
        state.match.content = result.content;
        state.match.cached = !!result.content;
        if (result.content && !state.match.snapshot) {
            state.match.snapshot = {
                operation: "scan", state: "completed", message: "Using saved scan results."
            };
        }
    } catch (error) {
        if (matchSettingsKey(state.settings) === key && state.match.cacheKey === key) {
            state.match.cacheError = errorText(error);
        }
    }
}
async function loadInstallStatus() {
    const project = state.project;
    if (!project) { state.installStatus = null; status(); return; }
    try {
        const result = await api(`/api/install-status?project=${encodeURIComponent(project)}`);
        if (state.project === project) state.installStatus = result;
    } catch (_) {
        if (state.project === project) state.installStatus = null;
    }
    status();
}
let preferenceWrites = Promise.resolve();
function writePreference(update) {
    const write = preferenceWrites.then(() => api("/api/preferences", update));
    preferenceWrites = write.catch(() => {});
    return write;
}
function rememberPreference(update) {
    writePreference(update).catch(error => message("Could not save Studio preferences. " + errorText(error), true));
}
function matchPreference(key, value) {
    const m = state.match;
    m[key] = value;
    rememberMatchPreferences();
}
function rememberMatchPreferences() {
    const m = state.match;
    const rosters = [m.side1, m.side2].map(team => team.map(slot => ({
        ai: JSON.parse(slot.ai), faction: slot.faction
    })));
    const [first, second] = rosters.map(team => team[0]);
    rememberPreference({match: {
        game: m.game, map: m.map, first: first.ai, second: second.ai, faction1: first.faction,
        faction2: second.faction, minutes: m.minutes, skip_smoke: m.skip, start_options: m.startOptions, rosters
    }});
}
async function refreshState(project, profile, {deferSelection = false} = {}) {
    const data = await api("/api/state");
    state.match.capacity = data.game_capacity;
    if (project === undefined) {
        project = data.preferences?.workspace?.project ?? "";
        profile = data.preferences?.workspace?.profile ?? "";
        state.experiments.tournament = data.preferences?.tournament ?? null;
        state.experiments.sweep = data.preferences?.sweep ?? null;
        const match = data.preferences?.match;
        if (match) {
            const teams = match.rosters?.map(team => team.map(slot => ({
                ai: JSON.stringify(slot.ai), faction: slot.faction
            })));
            Object.assign(state.match, {
                game: match.game, map: match.map, minutes: match.minutes, skip: match.skip_smoke,
                startOptions: match.start_options ? {...DEFAULT_START_OPTIONS, ...match.start_options} : DEFAULT_START_OPTIONS,
                first: JSON.stringify(match.first), second: JSON.stringify(match.second),
                faction1: match.faction1, faction2: match.faction2,
                side1: teams?.[0] || [], side2: teams?.[1] || []
            });
        }
    }
    state.projects = data.projects;
    state.projectIssues = data.project_issues || [];
    setSettings(data.settings);
    await loadIconStatus();
    state.defaultBarRoot = data.default_bar_root || "";
    try {
        const presetData = await api("/api/match/presets");
        state.match.presets = Array.isArray(presetData?.presets) ? presetData.presets : [];
    } catch {
        state.match.presets = [];
    }
    await loadCachedMatchContent();
    if (deferSelection) return workspaceSelection(project, profile);
    selectWorkspace(project, profile);
    await loadInstallStatus();
}
function workspaceSelection(project, profile) {
    const entry = state.projects.find(p => p.key === project) || state.projects[0];
    const next = entry?.profiles.some(p => p.key === profile) ? profile :
        entry?.profiles.find(p => p.key === entry.default_profile)?.key || entry?.profiles[0]?.key || "";
    return {project: entry?.key || "", profile: next};
}
const SHARED_PAGES = new Set(["projects", "runtime", "import", "manage", "match", "experiments", "replays", "telemetry"]);
const DEFAULT_DESIGN_NAV_ITEMS = [
    {page: "overview", icon: "◫", label: "Overview"},
    {page: "opening", icon: "◷", label: "Opening"},
    {page: "production", icon: "▦", label: "Production"},
    {page: "economy", icon: "◈", label: "Economy"},
    {page: "defense", icon: "◇", label: "Defense"},
    {page: "combat", icon: "⌁", label: "Combat & response"},
    {page: "units", icon: "⬡", label: "Unit behavior"},
    {page: "placement", icon: "▧", label: "Building placement"},
    {page: "advanced", icon: "⚙", label: "All files"},
];
function activeDesignUi() {
    return selectedProject()?.design_ui || "";
}
function getPageEntry(page) {
    return pages[page] || window.StudioCustomDesign?.getPageMeta(page) || ["Workspace", "", "◈"];
}
function getPageGuide(page) {
    return window.StudioGuides[page] || window.StudioCustomDesign?.getGuide(page) || {
        intro: "", brief: [], detail: [], glossary: []
    };
}
function syncDesignNavigation() {
    const container = $("design-nav-items");
    if (!container) return;
    const designUi = activeDesignUi();
    const customItems = window.StudioCustomDesign?.designNavItems(designUi);
    const items = customItems || DEFAULT_DESIGN_NAV_ITEMS;
    container.replaceChildren(...items.map(item => {
        const b = element("button");
        b.type = "button";
        b.dataset.page = item.page;
        b.append(element("span", "", item.icon), " " + item.label);
        b.addEventListener("click", () => navigate(item.page));
        return b;
    }));
    if (window.StudioCustomDesign) {
        const resolved = window.StudioCustomDesign.resolvePageForProject(state.page, designUi, SHARED_PAGES);
        if (resolved !== state.page) {
            state.page = resolved;
            state.lastEditorPage = resolved;
        }
    }
}
function selectWorkspace(project, profile) {
    ({project: state.project, profile: state.profile} = workspaceSelection(project, profile));
    const projectInfo = selectedProject();
    selectOptions($("project"), state.projects.map(p => [p.key, p.name]), state.project);
    selectOptions($("profile"), (projectInfo?.profiles || []).map(p => [p.key, p.name]), state.profile);
    $("clone").disabled = !state.profile;
    syncDesignNavigation();
}
let profileRequest = 0;
async function loadProfile(nextProfile, project = state.project) {
    const request = ++profileRequest;
    const {project: previousProject, profile: previous} = state;
    nextProfile ??= previous;
    let files = [];
    if (project && nextProfile) {
        const query = new URLSearchParams({project, profile: nextProfile});
        const result = await api(`/api/profile?${query}`);
        files = result.files.map(f => ({...f, original: f.text}));
    }
    const current = () => request === profileRequest && state.project === previousProject && state.profile === previous;
    if (!current()) return;
    await writePreference({workspace: {project, profile: nextProfile}});
    if (!current()) return;
    if (project === previousProject) {
        state.profile = nextProfile;
        $("profile").value = nextProfile;
    } else {
        selectWorkspace(project, nextProfile);
        void loadInstallStatus();
    }
    state.files = files; state.history = [];
    await refreshBaseline();
    if (request !== profileRequest || state.project !== project || state.profile !== nextProfile) return;
    status(); render();
}
async function refreshBaseline() {
    const {project, profile, files} = state;
    if (!files.length || selectedProject()?.history_error) return;
    try {
        const {paths} = await api("/api/history/diff", {project, names_only: true});
        const changed = new Set(paths);
        for (const file of files) file.baselineChanged = changed.has(`profiles/${profile}/${file.path}`);
    } catch (_) { /* History availability is reported in Project History. */ }
}
function baselineLabel(file, label) {
    return file?.baselineChanged ? label + " · Modified from baseline" : label;
}
function header(page) {
    const [title] = getPageEntry(page), head = element("div", "heading"), left = element("div");
    const guide = getPageGuide(page);
    left.append(element("div", "eyebrow", "Strategy workshop"), element("h1", "", title),
        element("p", "lead", guide.intro));
    const actions = element("div", "row guide-actions");
    actions.append(
        button("Brief guide", () => showGuide(page, false), "button subtle"),
        button("In-depth guide", () => showGuide(page, true), "button subtle")
    );
    left.append(actions);
    head.append(left); return head;
}
function showGuide(page, inDepth) {
    const guide = getPageGuide(page);
    const body = element("article", "section-guide");
    if (inDepth) {
        for (const [title, explanation] of guide.detail) {
            body.append(element("h3", "", title), distanceCopy("p", "", explanation));
        }
        const glossary = element("dl");
        for (const [term, definition] of guide.glossary) {
            glossary.append(element("dt", "", term), distanceCopy("dd", "", definition));
        }
        body.append(element("h3", "", "Glossary"), glossary);
    } else {
        const steps = element("ol");
        for (const step of guide.brief) steps.append(distanceCopy("li", "", step));
        body.append(steps);
    }
    showDialog(getPageEntry(page)[0] + " · " + (inDepth ? "In-depth guide" : "Brief guide"), body);
    $("dialog").querySelector(".dialog-inner").scrollTop = 0;
}
function showDialog(title, content) {
    const dialog = $("dialog"), heading = $("dialog-title");
    heading.textContent = title;
    $("dialog-content").replaceChildren(content);
    if (dialog.open) {
        heading.tabIndex = -1;
        heading.focus({preventScroll: true});
    } else {
        dialog.showModal();
    }
    dialog.querySelector(".dialog-inner").scrollTop = 0;
}
function textInput(label, value = "", placeholder = "") {
    const wrap = element("label", "field", label), input = element("input");
    input.value = value; input.placeholder = placeholder; wrap.append(input);
    describeControl(input, StudioTips.field(label));
    return [wrap, input];
}
function dropdown(label, options, value, change, help = StudioTips.field(label)) {
    const wrap = element("label", "field", label), select = element("select");
    selectOptions(select, options, value);
    select.addEventListener("change", () => change(select.value));
    wrap.append(describeControl(select, help)); return wrap;
}
function chooseFile(page) {
    const names = groups[page] || [];
    const families = [...new Set(names.map(name => name.replace(/(_leg|_scav_units|_extra_units)?\.json$/, "")))];
    const choices = state.files.filter(file => {
        const match = file.path.replace(/\\/g, "/").match(/^config\/([^/]+)\.json$/);
        return match && families.some(family => match[1] === family || match[1].startsWith(family + "_"));
    }).sort((a, b) => {
        const rank = file => {
            const name = file.path.replace(/\\/g, "/").split("/").pop();
            const exact = names.indexOf(name);
            return exact < 0 ? names.length : exact;
        };
        return rank(a) - rank(b) || a.path.localeCompare(b.path);
    });
    if (!choices.length) return null;
    let path = state.layer[page];
    if (!choices.some(f => f.path === path)) path = choices[0].path;
    state.layer[page] = path;
    return {file: choices.find(f => f.path === path), choices};
}
function layerControl(page, selected) {
    const wrapper = element("div", "row");
    const placement = page === "placement";
    const choices = selected.choices.map(f => [
        f.path,
        baselineLabel(f, placement ? "Building placement rules" : f.path.split("/").pop())
    ]);
    wrapper.append(dropdown(placement ? "Settings file to edit" : "Configuration layer", choices,
        selected.file.path, value => { state.layer[page] = value; state.factory = ""; state.response = ""; render(); }),
        button(placement ? "Preview settings from multiple files" : "Preview combined layers", () => layerPreview(selected.file, placement)));
    return wrapper;
}
function layerPreview(initial, placement = false) {
    const files = state.files.filter(file => /^config\/.+\.json$/i.test(file.path.replace(/\\/g, "/")));
    const order = [initial.path], box = element("div"), content = element("div");
    box.append(element("p", "muted", placement
        ? "Read-only preview of settings files combined in the order shown. Later files can replace earlier values. Unsaved edits are included."
        : "A read-only what-if preview. Add files in the exact order your script loads them; later files can override earlier ones. This includes unsaved edits."),
        notice(placement
            ? "This preview does not run the game startup rules. The game may load other files or choose different settings, so check the result in a game."
            : "Presets use static loads found in init.as. Game-side files, fallback files, and the active DLL can change what loads in the engine.", true), content);
    const name = initial.path.split("/").pop();
    const family = Object.values(groups).flat().map(item => item.replace(/(_leg|_scav_units|_extra_units)?\.json$/, ""))
        .filter(item => name === item + ".json" || name.startsWith(item + "_"))
        .sort((a, b) => b.length - a.length)[0];
    const stem = family ? "config/" + family : initial.path.replace(/\.json$/, "");
    const base = files.find(file => file.path === stem + ".json");
    const variants = files.filter(file => file.path.startsWith(stem + "_"))
        .map(file => [file.path.split("/").pop(), file.path]);
    const {presets, warnings} = S.layerPresets(state.files);
    const scopedPresets = new Map(), filesByPath = new Map(files.map(file => [file.path.replace(/\\/g, "/"), file.path]));
    const families = new Set(Object.values(groups).flat().map(item => item.replace(/(_leg|_scav_units|_extra_units)?\.json$/, "")));
    for (const preset of presets) {
        const custom = preset.name.startsWith("Detected custom branch:");
        const scoped = preset.order.filter(path => {
            if (path === stem + ".json" || path.startsWith(stem + "_")) return true;
            return custom && ![...families].some(family => path === "config/" + family + ".json" || path.startsWith("config/" + family + "_"));
        }).map(path => filesByPath.get(path));
        const key = JSON.stringify(scoped);
        if (scoped.length && !scopedPresets.has(key)) scopedPresets.set(key, {name: preset.name, order: scoped});
    }
    if (scopedPresets.size) {
        const suggested = element("div", "layer-example"), actions = element("div", "row");
        suggested.append(element("h3", "", "Presets from init.as"), actions);
        for (const preset of scopedPresets.values()) actions.append(button(preset.name, () => {
            order.splice(0, order.length, ...preset.order);
            draw();
        }, "action", "Preview the files the startup script lists for this condition, in their recorded order."));
        box.insertBefore(suggested, content);
    }
    if (warnings.length) {
        const details = element("details", "notice warning");
        details.append(element("summary", "", `${warnings.length} startup ${warnings.length === 1 ? "warning" : "warnings"}`));
        for (const item of warnings) {
            details.append(element("p", "", `${item.path}:${item.line} · ${item.message}`));
        }
        box.insertBefore(details, content);
    }
    if (!scopedPresets.size && base && variants.length) {
        const example = element("div", "layer-example"), options = element("div", "row");
        example.append(element("h3", "", "Quick example"),
        element("p", "muted", placement
            ? "Choose which settings files to combine. This example does not check which files the game actually loads."
            : "Choose candidate files from this family. Their listed order is only an example, not the order in your script; reorder them after adding."));
        const checkboxes = variants.map(([name, path]) => {
            const label = element("label", "option-check"), input = element("input");
            input.type = "checkbox"; input.checked = path === initial.path;
            describeControl(input, "Include this layer when you apply the example order. The example is only used in this preview.");
            label.append(input, document.createTextNode(name)); options.append(label);
            return {input, path};
        });
        example.append(options, button("Use example order", () => {
            order.splice(0, order.length, base.path, ...checkboxes.filter(item => item.input.checked).map(item => item.path));
            draw();
        }));
        box.insertBefore(example, content);
    }
    function draw(focusIndex) {
        content.replaceChildren();
        const list = element("ol", "layer-order");
        const editors = window.StudioEditors;
        const rowControls = editors.orderedRowControls(list, {
            count: order.length,
            move: (source, destination) => {
                const next = editors.moveItem(order, source, destination);
                order.splice(0, order.length, ...next);
                draw(destination);
            },
            remove: index => {
                order.splice(index, 1);
                draw(Math.min(index, order.length - 1));
            },
            tips: {
                up: "Load this file earlier in the preview. A file after it can override its values.",
                down: "Load this file later in the preview so it can override earlier values.",
                remove: "Exclude this file from the preview. The AI's actual startup files stay the same."
            }
        });
        order.forEach((path, index) => {
            const row = element("li", "layer-order-item");
            row.append(rowControls(row, index, `${path} at position ${index + 1}`), element("span", "grow", path));
            list.append(row);
        });
        const picker = element("select");
        picker.setAttribute("aria-label", placement ? "Settings file to add" : "Configuration file to add");
        describeControl(picker, "Choose a file to append to the preview. Adding it can replace values from earlier files in the preview.");
        selectOptions(picker, files.map(file => [file.path, file.path]), files[0]?.path || "");
        const row = element("div", "row");
        row.append(picker, button(placement ? "Add settings file" : "Add file", () => {if (picker.value) {order.push(picker.value); draw();}}));
        content.append(element("h3", "", placement ? "Settings order" : "Preview load order"), list, row);
        if (focusIndex !== undefined) {
            const control = list.children[focusIndex]?.querySelector("button:not(:disabled)") || picker;
            control.focus({preventScroll: true});
        }
        if (!order.length) { content.append(notice("Add a file to see the preview.")); return; }
        try {
            const preview = C.previewLayers(order.map(path => files.find(file => file.path === path)));
            content.append(element("h3", "", placement ? "Combined settings" : "Combined values"),
                element("p", "muted", placement
                    ? "Open a section to see which file supplies each setting. Lists are replaced as a whole by later files; this preview does not edit anything."
                    : "Open a section to see values and their supplying file. Arrays are replaced as a whole; this view does not edit files."));
            if (preview.ignored.length) {
                const warning = notice(placement
                    ? `${preview.ignored.length} ${preview.ignored.length === 1 ? "setting could" : "settings could"} not be combined because the files use different kinds of value for the same setting.`
                    : `${preview.ignored.length} incoming ${preview.ignored.length === 1 ? "value was" : "values were"} ignored because an existing object cannot be replaced by a non-object.`, true);
                const details = element("details"), summary = element("summary", "", placement ? "Show settings not combined" : "Show ignored values"), body = element("div", "tree-body");
                for (const item of preview.ignored) body.append(element("p", "path", `${item.path.join(" / ") || "(root)"}: ${item.source} did not replace ${item.retained}`));
                details.append(summary, body); warning.append(details); content.append(warning);
            }
            content.append(previewNode(preview.root, placement ? "Combined settings" : "Combined configuration", []));
        } catch (error) { content.append(notice("Cannot build preview: " + errorText(error), true)); }
    }
    draw(); showDialog(placement ? "Preview settings from multiple files" : "Preview combined layers", box);
}
function previewNode(node, title, path) {
    title = unitLabel(title);
    const origin = node.source + (node.previous.length ? " · replaces earlier values from " + node.previous.map(item => item.source).join(" → ") : "");
    function showValue(value, className) {
        const display = element("pre", className);
        const numeric = (entry, keys) => {
            const factor = distanceFactor(keys);
            return factor && Number.isFinite(entry) ? distanceValue(String(entry), entry * factor) : JSON.stringify(entry);
        };
        if (Array.isArray(value) && distanceFactor(path)) {
            display.append("[");
            value.forEach((entry, index) => {
                if (index) display.append(",");
                display.append(numeric(entry, path.concat(index)));
            });
            display.append("]");
        } else display.append(numeric(value, path));
        return display;
    }
    function previousValues() {
        const detail = element("details"), body = element("div", "tree-body");
        detail.append(element("summary", "", "Earlier values"), body);
        for (const item of node.previous) {
            body.append(element("div", "path", item.source), showValue(item.value, ""));
        }
        return detail;
    }
    if (node.kind === "object") {
        const detail = element("details"), body = element("div", "tree-body");
        detail.append(element("summary", "", `${title}  ·  ${node.children.size}`), body);
        detail.addEventListener("toggle", () => {
            if (detail.open && !body.childNodes.length) {
                if (node.previous.length) {
                    body.append(element("p", "path", `Object from ${node.source} replaced an earlier value.`), previousValues());
                }
                else if (!node.children.size) body.append(element("p", "path", "Empty object from " + node.source));
                for (const [key, child] of node.children) body.append(previewNode(child, key, path.concat(key)));
            }
        });
        return detail;
    }
    const row = element("div", "tree-field"), label = element("div", "grow");
    label.append(element("div", "", title), element("div", "path", path.join(" / ")),
        element("div", "path", "Source: " + origin));
    if (node.previous.length) label.append(previousValues());
    const value = showValue(node.value, "preview-value");
    row.append(label, value); return row;
}
function fieldInput(file, node, aria, callback, {preserveNumberText = false, help = "", choices} = {}) {
    const input = element(choices ? "select" : "input");
    input.setAttribute("aria-label", aria);
    const rawNumber = current => preserveNumberText ? file.text.slice(current.start, current.end) : current.value;
    if (choices) {
        const options = choices.some(([value]) => value === node.value) ? choices :
            [[node.value, `Custom (${node.value})`], ...choices];
        selectOptions(input, options, node.value);
    } else if (node.kind === "boolean") { input.type = "checkbox"; input.checked = node.value; }
    else {
        input.type = node.kind === "number" ? "number" : "text";
        if (node.kind === "number") input.step = "any";
        input.value = node.kind === "number" ? rawNumber(node) : node.value;
    }
    input.addEventListener("change", () => {
        try {
            let value;
            if (node.kind === "boolean") value = input.checked;
            else if (node.kind === "number") {
                if (!input.value.trim() || !Number.isFinite(Number(input.value))) throw Error("Enter a valid number.");
                value = Number(input.value);
            } else value = input.value;
            const current = C.at(parse(file), node.path);
            const validJsonNumber = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/;
            const text = preserveNumberText && validJsonNumber.test(input.value)
                ? C.patch(file.text, [{start: current.start, end: current.end, text: input.value}])
                : C.scalar(file.text, current, value);
            assign(file, text);
            message("");
            if (callback) callback(value);
        } catch (error) {
            message(errorText(error), true);
            const current = C.at(parse(file), node.path);
            if (node.kind === "boolean") input.checked = current.value;
            else input.value = current.kind === "number" ? rawNumber(current) : current.value;
        }
    });
    return describeControl(input, help || configValueTip(file, node));
}
function configValueTip(file, node) {
    const known = {
        vs: "Enter the enemy unit role this response reacts to. The AI must recognize the role name.",
        ratio: StudioTips.field("Investment ratio"),
        importance: StudioTips.field("Importance")
    };
    if (node.path[0] === "response" && Object.hasOwn(known, node.path[2])) return known[node.path[2]];
    if (node.path[0] === "building" || (node.path[0] === "terrain" && file.path.includes("block_map"))) {
        const info = placementInfo(node.path, node.value);
        if (info?.description) return [info.description, info.valueDescription].filter(Boolean).join(" ");
    }
    if (node.path[0] === "behaviour" && node.path.length >= 3) {
        const key = node.path[2];
        const unitSettings = {
            limit: "Cap how many of this unit the AI can have. A cap of zero prevents normal production even if the unit has a positive factory weight.",
            since: "Set the first time this unit can become available, in game seconds. Other requirements such as income and factory availability can still delay it.",
            threat: "Change how dangerous the AI thinks an enemy unit of this type is. Raising the multiplier can make the AI engage it more cautiously.",
            power: "Change how much strength the AI credits to its own units of this type. Higher values can make groups more willing to take on stronger enemies.",
            retreat: "Adjust when this unit leaves a fight based on its remaining health. This works with the default retreat setting for its unit type.",
            build_mod: "Adjust the building's target construction time and how many builders are assigned. A smaller value can bring more builders over from other work."
        };
        if (Object.hasOwn(unitSettings, key)) return unitSettings[key];
    }
    if (node.path[0] === "porcupine" && node.path[1] === "amount") {
        const budget = {
            factor: "Scale how much metal the AI can commit to a cluster's defenses based on its income. More budget can leave less metal for expansion or units.",
            map: "Set the reference map size for the multiplier in the same position. The AI blends the paired multipliers for sizes between these references.",
            offset: "Set a bound on the random adjustment to the income multiplier. A wider range can make defense spending vary more across clusters."
        };
        if (Object.hasOwn(budget, node.path[2])) return budget[node.path[2]];
    }
    const name = node.path.map(key => String(key).replace(/_/g, " ")).join(" › ");
    const format = {boolean: "Turn this setting on or off", number: "Enter a number", string: "Enter text or a game ID"}[node.kind];
    return `${format} for ${name || "the root value"} in this file. For custom settings, check the AI script that reads the value before changing it.`;
}
function treeNode(file, node, title, depth = 0, onChange = null, describe = null, onInput = null) {
    const info = describe ? describe(node.path, node.value, node.kind) : null;
    if (info && info.label) title = info.label;
    if (node.children) {
        const detail = element("details"), summary = element("summary", "", `${title}  ·  ${node.children.length}`);
        const body = element("div", "tree-body");
        describeControl(summary, info?.description ? `${info.description} Expand to see its settings.` :
            `Expand to see the settings inside ${title}.`);
        detail.append(summary, body);
        detail.addEventListener("toggle", () => {
            if (detail.open && !body.childNodes.length) {
                if (info && info.description) body.append(element("p", "muted", info.description));
                for (const child of node.children) {
                    const key = String(child.key), label = friendlyUnitName(key) ? unitLabel(key) : key.replace(/_/g, " ");
                    body.append(treeNode(file, child.node, label, depth + 1, onChange, describe, onInput));
                }
            }
        });
        return detail;
    }
    const row = element("div", "tree-field"), label = element("label");
    label.append(element("div", "", title));
    if (info && info.description) label.append(element("div", "muted", info.description));
    else label.append(element("div", "path", node.path.join(" / ")));
    if (node.kind === "null") row.append(label, element("span", "muted", info ? "Not set (game default)" : "null · source view only"));
    else {
        const input = fieldInput(file, node, info && info.label ? info.label : node.path.join(" / "), onChange,
            {help: [info?.description, info?.valueDescription].filter(Boolean).join(" "), choices: info?.choices});
        if (onInput && node.kind === "number") {
            input.addEventListener("input", () => onInput(node.path, input.valueAsNumber));
        }
        const id = "field-" + Math.random().toString(36).slice(2);
        input.id = id; label.htmlFor = id; row.append(label, configDistanceInput(input, node));
        if (describe && info && info.valueDescription !== undefined) {
            const valueDescription = element("div", "muted");
            const updateDescription = () => {
                const current = describe(node.path, input.type === "number" ? Number(input.value) : input.value, node.kind);
                valueDescription.textContent = current?.valueDescription || "";
            };
            input.addEventListener("change", updateDescription);
            updateDescription();
            label.append(valueDescription);
        }
        if (node.kind === "string") {
            const name = element("div", "muted");
            const updateName = () => { name.textContent = friendlyUnitName(input.value); };
            input.addEventListener("change", updateName); updateName(); label.append(name);
        }
    }
    return row;
}
function overview(target) {
    const info = element("div", "panel");
    info.append(element("div", "eyebrow", "CURRENT PROFILE"),
        element("h2", "", `${selectedProject()?.name || "No project"} / ${state.profile || "No profile"}`),
        element("p", "muted", "Start with a working profile, make one change, then save and test it in BAR."));
    const actions = element("div", "row");
    actions.append(
        button("Save, install & test", () => saveAndInstall({thenTest: true}), "button primary"),
        button("Create AI from this project", cloneProject),
        button("AI install & remove", () => navigate("manage")),
        button("Test match", () => navigate("match"))
    );
    info.append(actions);
    actions.append(button("Validate profile", () => showValidation(C.validateProfile(state.files, state.catalog))));
    if (selectedProject()?.history_error) info.append(notice("Project history unavailable: " + selectedProject().history_error, true));
    const legacyBanner = legacyNativeBanner(selectedProject());
    if (legacyBanner) info.append(legacyBanner);
    info.append(notice("Compatibility is not verified against the selected DLL. Settings and scripts can behave differently between AI versions."));
    target.append(info);
    const grid = element("div", "grid");
    for (const key of ["opening", "production", "economy", "defense", "combat", "units", "placement", "advanced"]) {
        const [title, description, icon] = pages[key];
        const card = button("", () => navigate(key), "card", StudioTips.page(key));
        card.append(element("span", "card-arrow", "↗"), element("span", "card-icon", icon), element("h3", "", title), element("p", "", description));
        grid.append(card);
    }
    target.append(grid);
    const layerSection = element("details", "script-inspector");
    layerSection.append(element("summary", "", "Startup configuration layers (script/init.as)"));
    const layerBody = element("div", "tree-body");
    initLayersView(layerBody);
    layerSection.append(layerBody);
    target.append(layerSection);
}
function opening(target) {
    let resolved;
    try { resolved = S.resolve(state.files, "script/misc/commander.as"); }
    catch (error) { target.append(notice(errorText(error), true)); return; }
    if (!resolved) { target.append(notice("This profile does not contain the supported opening script. Use All files to inspect its scripts.", true)); return; }
    const file = resolved.file;
    const panel = element("div", "panel");
    if (resolved.chain.length > 1) panel.append(notice(`Following a forwarding include: ${resolved.chain.join(" → ")}. This edits the included file; other scripts may also use it. Actual runtime behavior is not verified.`));
    catalogControls(panel);
    const editor = element("div");
    panel.append(editor);
    if (!window.StudioOpenings) panel.append(notice("Opening editor could not be loaded.", true));
    else window.StudioOpenings.mount(editor, {
        text: file.text, unitName: friendlyUnitName,
        unitIcon,
        onChange: text => { assign(file, text); message(""); }
    });
    panel.append(element("div", "source-bar", "Script source: " + file.path + " · Custom script that cannot be represented safely remains unchanged."));
    target.append(panel);
}
function catalogControls(panel) {
    const catalog = state.catalog;
    const row = element("div", "row");
    row.append(button(catalog ? "Change unit catalog" : "Load unit catalog", catalogDialog));
    if (catalog) row.append(element("p", "muted", `${catalog.game} · ${catalog.units.length} units`));
    panel.append(row);
    if (state.icons.message) panel.append(element("p", "muted", state.icons.message));
    if (catalog) {
        panel.append(notice("Names come from the last scanned game, not necessarily the current match or installation. This illustrative parse enables optional units in a simulated empty match and samples randomized definitions deterministically. Game options, runtime randomness, scripts and parser errors can change available units or build options.", true));
        if (catalog.warnings.length) {
            const details = element("details"), body = element("div", "tree-body");
            details.append(element("summary", "", `${catalog.warnings.length} catalog warning(s)`), body);
            for (const warning of catalog.warnings) body.append(element("p", "muted", warning));
            panel.append(details);
        }
    } else panel.append(element("p", "muted", "Load a selected installed game to browse unit names and its illustrative factory build options."));
}
function catalogUnit(id) {
    return state.catalog?.byId.get(String(id).toLowerCase());
}
function friendlyUnitName(id) {
    const key = String(id).toLowerCase();
    return catalogUnit(key)?.name || state.unitNames.get(key) || "";
}
function unitLabel(id) {
    const name = friendlyUnitName(id);
    return name ? `${name} · ${id}` : id;
}
function primaryUnitRoles(preferred) {
    const roles = new Map();
    const files = state.files.filter(file => /(?:^|\/)behaviour(?:_[^/]+)?\.json$/i.test(file.path));
    const roots = preferred ? [preferred] : [];
    for (const file of files) {
        try { roots.push(parse(file)); }
        catch { /* Other editor layers are optional role metadata. */ }
    }
    for (const root of roots) {
        for (const entry of C.at(root, ["behaviour"])?.children || []) {
            const role = C.at(entry.node, ["role", 0]), id = String(entry.key).toLowerCase();
            if (role?.kind === "string" && role.value && !roles.has(id)) roles.set(id, role.value);
        }
    }
    return roles;
}
let unitPickerSequence = 0;
function unitPicker(label, ids, selected, onSelect, preferredRoles, help) {
    const pickerHelp = {
        "Catalog build option": "Choose a buildable unit to add to this factory's production options.",
        "Unit ID": "Choose the unit whose roles, attributes, and individual settings you want to see.",
        "Completed building": "Choose which completed building contributes to the follow-up rule's count.",
        "Requested building": "Choose which building the AI requests when enough qualifying buildings are complete.",
        "Completed building ID": "Choose the completed building whose follow-up defense chains you want to edit.",
        "Unit to recruit": "Choose the unit the rule should maintain. The selected factory must be able to build it."
    };
    const control = element("div", "field unit-picker"), title = element("span", "", label);
    const id = `unit-picker-${++unitPickerSequence}`;
    title.id = id + "-title";
    const trigger = button("", () => panel.hidden ? open() : close(), "action unit-picker-trigger",
        help || pickerHelp[label]);
    trigger.dataset.unitPickerLabel = label;
    trigger.setAttribute("aria-label", `${label}: ${unitLabel(selected)}`);
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-controls", id);
    const triggerText = element("span", "", unitLabel(selected));
    trigger.append(triggerText, element("span", "unit-picker-indicator", "▾"));
    const panel = element("div", "unit-picker-panel"), filters = element("div", "unit-picker-filters");
    panel.id = id; panel.hidden = true;
    const search = window.StudioEditors.unitSearchInput(label);
    describeControl(search, "Filter the list by unit name or game ID. Use the arrow keys to highlight a result and Enter to choose it.");
    const list = element("div", "unit-picker-results"), count = element("div", "unit-picker-count muted");
    list.id = id + "-list";
    search.setAttribute("role", "combobox");
    search.setAttribute("aria-controls", list.id);
    search.setAttribute("aria-autocomplete", "list");
    search.setAttribute("aria-expanded", "true");
    list.setAttribute("role", "listbox"); list.setAttribute("aria-labelledby", title.id);
    count.setAttribute("role", "status");
    const factions = [["", "All factions"], ["arm", "Armada"], ["cor", "Cortex"], ["leg", "Legion"], ["other", "Other"]];
    let role = "", faction = "", choices = [], matching = [], nodes = [], active = -1, iconObserver;
    let rolesLoaded = false;
    filters.append(dropdown("Faction", factions, "", value => { faction = value; refresh(); },
        "Show units from one faction. This filters the picker and leaves the current selection in place."));
    panel.append(search, filters, count, list);
    control.append(title, trigger, panel);
    function open() {
        if (!rolesLoaded) {
            const roles = primaryUnitRoles(preferredRoles);
            choices = ids.map(id => {
                const key = id.toLowerCase(), prefix = key.slice(0, 3);
                return {id, name: friendlyUnitName(id), faction: ["arm", "cor", "leg"].includes(prefix) ? prefix : "other",
                    role: roles.get(key) || catalogUnit(id)?.role || ""};
            });
            const options = [...new Set(choices.map(entry => entry.role).filter(Boolean))].sort();
            if (options.length) {
                filters.append(dropdown("Primary role", [["", "All roles"], ...options.map(name => [name, name])], "",
                    value => { role = value; refresh(); },
                    "Filter by the unit's main role, such as a builder or fighter. The current unit stays selected."));
            }
            rolesLoaded = true;
        }
        panel.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        refresh(); search.focus();
    }
    function close(returnFocus = true) {
        if (panel.hidden) return;
        iconObserver?.disconnect();
        panel.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
        if (returnFocus) trigger.focus();
    }
    function choose(entry) {
        selected = entry.id;
        triggerText.textContent = unitLabel(selected);
        trigger.setAttribute("aria-label", `${label}: ${triggerText.textContent}`);
        close(); onSelect(selected);
        if (!trigger.isConnected) {
            const replacement = [...document.querySelectorAll("[data-unit-picker-label]")]
                .find(node => node.dataset.unitPickerLabel === label);
            replacement?.focus();
        }
    }
    function highlight(index, scroll) {
        nodes[active]?.classList.remove("active");
        active = index;
        if (active < 0) { search.removeAttribute("aria-activedescendant"); return; }
        const node = nodes[active];
        node.classList.add("active");
        search.setAttribute("aria-activedescendant", node.id);
        if (scroll) node.scrollIntoView({block: "nearest"});
    }
    function refresh() {
        iconObserver?.disconnect();
        matching = window.StudioEditors.filterUnits(choices, search.value, faction, role);
        count.textContent = matching.length ? `${matching.length} ${matching.length === 1 ? "unit" : "units"}` : "No matching units.";
        if (state.icons.available && typeof IntersectionObserver === "function") {
            iconObserver = new IntersectionObserver((entries, observer) => {
                for (const {target, isIntersecting} of entries) {
                    if (!isIntersecting || observer !== iconObserver || panel.hidden) continue;
                    target.prepend(unitIcon(target.dataset.unitId));
                    observer.unobserve(target);
                }
            }, {root: list});
        }
        active = -1;
        nodes = matching.map((entry, index) => {
            const option = element("div", "unit-picker-option"), name = element("span", "", entry.name || entry.id);
            option.id = `${list.id}-${index}`;
            option.dataset.unitId = entry.id;
            option.setAttribute("role", "option");
            option.setAttribute("aria-selected", String(entry.id === selected));
            describeControl(option, `Choose ${unitLabel(entry.id)} for ${label.toLowerCase()}.`);
            if (entry.name) name.append(element("small", "muted", entry.id));
            option.append(name);
            if (entry.role) option.append(element("span", "muted", entry.role));
            if (iconObserver) iconObserver.observe(option);
            else if (state.icons.available) option.prepend(unitIcon(entry.id));
            option.addEventListener("mousedown", event => event.preventDefault());
            option.addEventListener("click", () => choose(entry));
            return option;
        });
        list.replaceChildren(...nodes);
        list.scrollTop = 0;
        highlight(matching.length ? 0 : -1, false);
    }
    search.addEventListener("input", refresh);
    search.addEventListener("keydown", event => {
        const offset = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
        if (offset && matching.length) {
            event.preventDefault();
            highlight((active + offset + matching.length) % matching.length, true);
        } else if (event.key === "Enter" && active >= 0) {
            event.preventDefault(); choose(matching[active]);
        }
    });
    trigger.addEventListener("keydown", event => {
        if (event.key === "ArrowDown" && panel.hidden) { event.preventDefault(); open(); }
    });
    control.addEventListener("keydown", event => {
        if (event.key === "Escape" && !panel.hidden) {
            event.preventDefault(); event.stopPropagation(); close();
        }
    });
    control.addEventListener("focusout", event => { if (!control.contains(event.relatedTarget)) close(false); });
    return control;
}
async function loadIconStatus() {
    for (const promise of state.icons.cache.values()) {
        promise.then(url => { if (url) URL.revokeObjectURL(url); });
    }
    const icons = {available: false, message: "", cache: new Map()};
    state.icons = icons;
    try {
        const result = await api("/api/unit-icons");
        icons.available = result.available;
        icons.message = result.message;
    } catch (error) {
        icons.message = "Could not load unit icons: " + errorText(error);
    }
}
function unitIcon(id) {
    const key = String(id).toLowerCase();
    const image = element("img", "unit-icon");
    image.alt = "";
    image.hidden = true;
    if (!state.icons.available || !/^[a-z0-9_]{1,128}$/.test(key)) return image;
    if (!state.icons.cache.has(key)) {
        state.icons.cache.set(key, (async () => {
            const response = await fetch(`/api/unit-icon/${encodeURIComponent(key)}`, {
                headers: {"X-Workshop-Token": window.WORKSHOP_TOKEN}
            });
            if (response.status === 404) return null;
            if (!response.ok) {
                const result = await response.json();
                throw Error(result.error || `Request failed (${response.status})`);
            }
            return URL.createObjectURL(await response.blob());
        })().catch(error => {
            message(`Could not load icon for ${key}: ${errorText(error)}`, true);
            return null;
        }));
    }
    state.icons.cache.get(key).then(url => {
        if (url) { image.src = url; image.hidden = false; }
    });
    return image;
}
async function loadUnitNames() {
    const response = await fetch("/data/units.json");
    if (!response.ok) throw Error(`Could not load bundled unit names (${response.status}).`);
    const data = await response.json();
    const names = data?.units?.names;
    if (!names || typeof names !== "object" || Array.isArray(names) ||
        !Object.entries(names).every(([key, name]) => key && typeof name === "string")) {
        throw Error("Bundled unit names have an invalid format.");
    }
    state.unitNames = new Map(Object.entries(names).map(([key, name]) => [key.toLowerCase(), name]));
}
function setCatalog(catalog) {
    state.catalog = catalog ? {...catalog, byId: new Map(catalog.units.map(unit => [unit.id.toLowerCase(), unit]))} : null;
}
function installationDialog() {
    if ($("dialog").open) $("dialog").close();
    navigate("manage");
}
function catalogDialog() {
    const box = element("div"), feedback = element("p", "muted"), selection = element("div");
    box.append(element("p", "muted", "Choose an installed game. The engine reads its definitions in an isolated process; the first scan may take several minutes."),
        notice("This is not a match simulation. All optional units are requested in an empty simulated match, and randomized definitions are sampled deterministically. Missing definitions, game options and runtime changes can affect the result.", true));
    if (!state.settings) {
        box.append(notice("Choose and save a BAR installation and engine first.", true),
            button("Installation settings", installationDialog));
        showDialog("Unit catalog", box); return;
    }
    const settings = {...state.settings};
    box.append(selection, feedback);
    showDialog("Unit catalog", box);
    (async () => {
        try {
            feedback.textContent = "Finding installed games...";
            const data = await api("/api/sources", {bar_root: settings.bar_root});
            const games = [...new Set(data.sources.map(source => source.game_name).filter(Boolean))];
            if (!games.length) throw Error("No packaged games were found. Unpacked sources cannot currently be selected for this catalog.");
            const label = element("label", "field", "Installed game"), select = element("select");
            describeControl(select, "Choose the game version to read its units and build options. Other versions may supply different units.");
            selectOptions(select, [["", "Choose a game"], ...games.map(game => [game, game])], "");
            label.append(select);
            let job = null;
            const start = button("Read game units", async () => {
                if (!select.value) {feedback.textContent = "Choose an installed game."; return;}
                start.disabled = true; select.disabled = true;
                job = null;
                try {
                    job = await api("/api/catalog/start", {...settings, game: select.value});
                    feedback.textContent = "Reading unit definitions... You can cancel this operation.";
                    cancel.disabled = false;
                    for (;;) {
                        await new Promise(resolve => setTimeout(resolve, 1500));
                        const snapshot = await api("/api/match/status");
                        if (snapshot.id !== job.id) throw Error("Another operation started before catalog results were retrieved.");
                        feedback.textContent = `${snapshot.state}: ${snapshot.message || ""}`;
                        if (["running", "cancelling"].includes(snapshot.state)) continue;
                        if (snapshot.state !== "completed") throw Error(snapshot.error || snapshot.message || "Catalog did not complete.");
                        if (!state.settings || state.settings.bar_root !== settings.bar_root || state.settings.engine !== settings.engine) {
                            throw Error("Installation settings changed while the catalog was loading; scan again.");
                        }
                        const catalog = snapshot.result.catalog;
                        setCatalog(catalog);
                        await loadIconStatus();
                        render();
                        feedback.textContent = `Loaded ${catalog.units.length} units. ${catalog.warnings.length} warning(s).`;
                        use.disabled = false; break;
                    }
                } catch (error) { feedback.textContent = errorText(error); }
                finally { start.disabled = false; select.disabled = false; cancel.disabled = true; }
            }, "button primary");
            const cancel = button("Cancel catalog scan", async () => {
                try { await api("/api/catalog/cancel", {id: job.id}); cancel.disabled = true; }
                catch (error) { feedback.textContent = errorText(error); }
            });
            cancel.disabled = true;
            const use = button("Use catalog", () => { $("dialog").close(); render(); });
            use.disabled = true;
            selection.append(label, element("p", "muted", "If this dialog is closed while scanning, cancel from Test match."), start, cancel, use);
            feedback.textContent = "Choose the game version to inspect.";
        } catch (error) { feedback.textContent = errorText(error); }
    })();
}
function production(target, selected) {
    const file = selected.file, root = parse(file), factories = C.at(root, ["factory"]);
    const panel = element("div", "panel"); panel.append(layerControl("production", selected));
    panel.append(notice("Each percentage shows its share of positive weights in this tier. Later layers and runtime rules can change the effective selection."));
    catalogControls(panel);
    if (!factories || factories.kind !== "object" || !factories.children.length) {
        panel.append(notice("No factory definitions in this layer.", true)); target.append(panel); return;
    }
    if (!factories.children.some(e => e.key === state.factory)) state.factory = factories.children[0].key;
    const row = element("div", "row");
    row.append(unitPicker("Factory", factories.children.map(e => e.key), state.factory, value => { state.factory = value; render(); }, undefined,
            "Choose which factory's build preferences and income tiers you want to edit."),
        dropdown("Situation", [["land", "Land"], ["water", "Water"], ["air", "Enemy air"]], state.situation, value => { state.situation = value; render(); }));
    row.append(unitIcon(state.factory));
    panel.append(row);
    const fac = C.at(root, ["factory", state.factory]), units = C.at(fac, ["unit"]), group = C.at(fac, [state.situation]);
    const thresholds = C.at(fac, ["income_tier"]);
    const scores = new Map();
    if (thresholds?.kind === "array") {
        panel.append(element("h3", "", "Income thresholds"),
            element("p", "muted", "In BARb, the factory uses these cutoffs to choose which tier of production weights applies. Tier 0 is the starting tier."),
            element("p", "income-formula", "Income score = min(average metal income, average energy income) × economy factor"),
            element("p", "muted", "BARb averages recent income rates per game second, including received metal and BAR's energy overdrive adjustment. The economy factor is 1 in a one-player team and increases by economy.eps_step per additional teammate (0.25 by default). For example, 12 metal/s and 30 energy/s give a score of 12 in a one-player team or 15 with one teammate at the default factor."));
        for (const {key, node} of thresholds.children) {
            if (node.kind === "number") scores.set(key + 1, node);
        }
    }
    const scoreLabel = tier => `Minimum score for Tier ${tier}`;
    function scoreInput(tier, node) {
        return fieldInput(file, node, scoreLabel(tier), null, {
            help: "Set the minimum income score for these production weights. A higher cutoff requires a stronger economy before this tier can apply."
        });
    }
    function appendRemainingScores() {
        if (!scores.size) return;
        const inputs = element("div", "row");
        for (const [tier, node] of scores) {
            const label = element("label", "field", scoreLabel(tier));
            label.append(scoreInput(tier, node));
            inputs.append(label);
        }
        panel.append(inputs);
    }
    panel.append(element("h3", "", "Production preferences"));
    if (!units || units.kind !== "array" || !group || group.kind !== "object") {
        appendRemainingScores();
        panel.append(notice("This situation or unit list is not present in this layer. Inspect other layers or All files.", true));
        target.append(panel); return;
    }
    const tiers = group.children.filter(e => /^tier\d+$/.test(e.key) && e.node.kind === "array")
        .sort((a, b) => Number(a.key.slice(4)) - Number(b.key.slice(4)));
    if (!tiers.length || tiers.some(e => e.node.children.length !== units.children.length)) {
        appendRemainingScores();
        panel.append(notice("The tier lists are missing or do not align with the unit list. Use All files to inspect them.", true));
        target.append(panel); return;
    }
    const wrap = element("div", "table-wrap"), table = element("table");
    const header = element("thead"), head = element("tr"), body = element("tbody");
    const weightColumns = tiers.map(() => []);
    function refreshShares(column) {
        const shares = window.StudioEditors.weightShares(column.map(({input}) => input.valueAsNumber));
        column.forEach(({hint}, index) => { hint.textContent = window.StudioEditors.weightPercent(shares[index]); });
    }
    head.append(element("th", "", "Unit ID"));
    const tierNumbers = tiers.map(({key}) => Number(key.slice(4)));
    for (const tier of tierNumbers) {
        const heading = element("th", "", `Tier ${tier}`);
        heading.scope = "col";
        head.append(heading);
    }
    head.append(element("th", "", ""));
    header.append(head);
    if (tierNumbers.some(tier => scores.has(tier))) {
        const cutoffs = element("tr"), label = element("th", "", "Minimum score");
        label.scope = "row";
        cutoffs.append(label);
        for (const tier of tierNumbers) {
            const cell = element("td"), node = scores.get(tier);
            if (node) {
                const field = element("div", "weight");
                field.append(scoreInput(tier, node));
                cell.append(field);
                scores.delete(tier);
            } else if (tier === 0) cell.append(element("span", "muted", "Starting tier"));
            cutoffs.append(cell);
        }
        cutoffs.append(element("td"));
        body.append(cutoffs);
    }
    table.append(header, body);
    units.children.forEach((unit, i) => {
        const tr = element("tr"), name = element("td", "unit-name", unit.node.value);
        name.prepend(unitIcon(unit.node.value));
        const catalogEntry = catalogUnit(unit.node.value), factoryEntry = catalogUnit(state.factory);
        const friendlyName = friendlyUnitName(unit.node.value);
        if (friendlyName) name.append(element("div", "unit-sub", friendlyName));
        if (state.catalog && !catalogEntry) name.append(element("div", "unit-sub", "Not found in catalog"));
        else if (factoryEntry?.builds && !factoryEntry.builds.some(id => id.toLowerCase() === String(unit.node.value).toLowerCase())) {
            name.append(element("div", "unit-sub", "Not listed in this factory's catalog options"));
        }
        tr.append(name);
        tiers.forEach((tier, index) => {
            const td = element("td"), entry = tier.node.children[i].node;
            if (entry.kind === "number") {
                const weight = element("div", "weight"), hint = element("span", "weight-share");
                hint.id = `production-share-${index}-${i}`;
                const input = fieldInput(file, entry, `${unit.node.value} ${tier.key} weight`, null, {preserveNumberText: true,
                    help: "Set this unit's weight relative to the other units in this column. Raising it reduces their shares. A weight of zero gives this unit no share here."
                });
                StudioTips.addDescription(input, hint.id, weight);
                const column = weightColumns[index];
                column.push({input, hint});
                input.addEventListener("input", () => refreshShares(column));
                input.addEventListener("change", () => refreshShares(column));
                weight.append(input, hint); td.append(weight);
            } else td.append(element("span", "muted", "Unsupported"));
            tr.append(td);
        });
        const td = element("td");
        td.append(button("Remove", () => {
            if (!confirm(`Remove ${unit.node.value} from this factory and every tier in this file?`)) return;
            try { assign(file, C.changeFactoryUnit(file.text, state.factory, "", i)); render(); }
            catch (error) { message(errorText(error), true); }
        }, "action", "Remove this unit and its weights from every tier for this factory in the selected file. Other settings or layers can still request it."));
        tr.append(td); body.append(tr);
    });
    weightColumns.forEach(refreshShares);
    wrap.append(table);
    panel.append(gridTable(table, wrap, "production preferences", {isData: row => !row.querySelector("th[scope=row]")}).shell);
    appendRemainingScores();
    const factoryEntry = catalogUnit(state.factory);
    if (state.catalog && !factoryEntry) panel.append(notice("This factory was not found in the catalog; its build options are unknown.", true));
    else if (state.catalog && factoryEntry.builds === null) panel.append(notice("This factory's catalog build options could not be read.", true));
    else if (factoryEntry?.builds) {
        const available = factoryEntry.builds.filter(id => !units.children.some(item => String(item.node.value).toLowerCase() === id.toLowerCase()));
        if (available.length) {
            let choice = available[0];
            const add = element("div", "row");
            add.append(unitPicker("Catalog build option", available, choice, value => { choice = value; }), button("Add catalog unit", () => {
                try {
                    assign(file, C.changeFactoryUnit(file.text, state.factory, choice, null));
                    message("Unit added with zero weights. Confirm its availability for your match."); render();
                } catch (error) { message(errorText(error), true); }
            }));
            panel.append(add);
        } else panel.append(element("p", "muted", "No additional build options are listed for this factory in the catalog."));
    }
    const addRow = element("div", "row"), [label, input] = textInput("Add unit ID", "", "e.g. armpw");
    addRow.append(label, button("Add unit", () => {
        try {
            assign(file, C.changeFactoryUnit(file.text, state.factory, input.value.trim(), null));
            message("Unit added with zero weights in each existing tier. Verify that this factory can build it.");
            render();
        } catch (error) { message(errorText(error), true); }
    }));
    panel.append(addRow, element("p", "muted", "Catalog suggestions are not proof of runtime buildability. You can also enter an ID manually."));
    panel.append(element("div", "source-bar", "Editing: " + file.path));
    scriptSettings(panel, "script/manager/factory.as", "Factory switching", [
        ["Switch threshold lower bound", "AiRandom\\s*\\(\\s*", "\\s*,", "integer", 0, null],
        ["Switch threshold upper bound", "AiRandom\\s*\\(\\s*\\d+\\s*,\\s*", "\\s*\\)\\s*\\*\\s*SECOND", "integer", 0, null],
        ["Switch formula: frame exponent", "pow\\s*\\(\\s*\\(\\s*ai\\.frame\\s*-\\s*lastSwitchFrame\\s*\\)\\s*,\\s*", "\\s*\\)", "float", 0, 5],
        ["Switch formula: stored-metal multiplier", "aiEconomyMgr\\.metal\\.current\\s*\\*\\s*", "\\s*\\)", "float", 0, null]
    ]);
    recruitRulesView(panel);
    target.append(panel);
}
function responseView(panel, file, root) {
    const response = C.at(root, ["response"]);
    if (!response || response.kind !== "object") return false;
    const roles = response.children.filter(e => e.node.kind === "object");
    if (!roles.length) return false;
    if (!roles.some(e => e.key === state.response)) state.response = roles[0].key;
    panel.append(dropdown("Friendly response role", roles.map(e => [e.key, e.key]), state.response, value => {state.response = value; render();}));
    const current = C.at(response, [state.response]);
    const vs = C.at(current, ["vs"]), ratio = C.at(current, ["ratio"]), importance = C.at(current, ["importance"]);
    if (!vs || !ratio || !importance || [vs, ratio, importance].some(n => n.kind !== "array") ||
        vs.children.length !== ratio.children.length || vs.children.length !== importance.children.length) {
        panel.append(notice("Response lists are missing or misaligned. Inspect them in All files.", true)); return true;
    }
    const table = element("table"), row = table.createTHead().insertRow(), body = table.createTBody();
    for (const name of ["Enemy role", "Investment ratio", "Response importance", ""]) row.append(element("th", "", name));
    vs.children.forEach((entry, i) => {
        const tr = element("tr");
        for (const node of [entry.node, ratio.children[i].node, importance.children[i].node]) {
            const td = element("td");
            td.append(["string", "number"].includes(node.kind) ? fieldInput(file, node, node.path.join(" ")) : element("span", "muted", "Unsupported"));
            tr.append(td);
        }
        const remove = element("td");
        remove.append(button("Remove", () => {
            if (!confirm("Remove this enemy response from all three lists?")) return;
            try {
                assign(file, C.editArrays(file.text, ["vs", "ratio", "importance"].map(key =>
                    ({path: ["response", state.response, key], remove: i}))));
                render();
            } catch (error) { message(errorText(error), true); }
        }, "action", "Delete this enemy-role response and its ratio and importance together. The AI can still respond through other rules."));
        tr.append(remove);
        body.append(tr);
    });
    const wrap = element("div", "table-wrap");
    wrap.append(table);
    panel.append(gridTable(table, wrap, "response rules").shell);
    const add = element("div", "row");
    const [roleLabel, roleInput] = textInput("Enemy role", "", "e.g. air");
    const [ratioLabel, ratioInput] = textInput("Investment ratio", "1");
    const [importanceLabel, importanceInput] = textInput("Importance", "0");
    add.append(roleLabel, ratioLabel, importanceLabel, button("Add response", () => {
        try {
            const role = roleInput.value.trim(), investment = Number(ratioInput.value), weight = Number(importanceInput.value);
            const currentRoles = C.at(parse(file), ["response", state.response, "vs"]);
            if (!role || currentRoles.children.some(e => e.node.value === role)) throw Error("Enter a new enemy role.");
            if (!ratioInput.value.trim() || !importanceInput.value.trim() || !Number.isFinite(investment) || !Number.isFinite(weight)) throw Error("Enter valid numeric values.");
            assign(file, C.editArrays(file.text, [
                {path: ["response", state.response, "vs"], add: role},
                {path: ["response", state.response, "ratio"], add: investment},
                {path: ["response", state.response, "importance"], add: weight}
            ]));
            message("Response added. Verify this role exists in the selected runtime."); render();
        } catch (error) { message(errorText(error), true); }
    }));
    panel.append(add);
    panel.append(notice("Importance is a relative response weight, not a percentage. Ratios and other production rules also matter; exact behavior depends on your AI version."));
    return true;
}
function economyView(panel, file, root) {
    const quick = [
        [["economy", "mex_up"], "Simultaneous metal extractor upgrades", "Maximum upgrades the AI can attempt at once."],
        [["economy", "cluster_range"], "Metal cluster range", "Distance in elmos used when grouping metal spots."],
        [["economy", "goal_exec"], "Target construction time", "Target time in seconds used when assigning builders."],
        [["economy", "buildpower"], "Mobile buildpower ratio", "Target ratio of mobile buildpower to metal income."],
        [["economy", "eps_step"], "Team-size scaling", "Scales certain economy decisions with team size."],
        [["economy", "mex_max", 0], "Metal spot cap", "Fraction of the map's spots; the adjacent ally-cap flag is in the full settings."],
        [["economy", "energy", "min_income"], "Minimum generator income", "Used in generator filtering by the inspected source."],
        [["economy", "energy", "cost_ratio"], "Generator cost ratio", "Its practical effect depends on the selected AI version."]
    ];
    const found = quick.map(([path, label, help]) => ({node: C.at(root, path), label, help})).filter(x => x.node?.kind === "number");
    if (!found.length) return;
    panel.append(element("h3", "", "Common economy settings"));
    for (const item of found) {
        const row = element("div", "tree-field"), label = element("label");
        label.append(element("div", "", item.label), element("div", "muted", item.help));
        const input = fieldInput(file, item.node, item.label, null, {help: StudioTips.field(item.label) || item.help});
        row.append(label, configDistanceInput(input, item.node));
        panel.append(row);
    }
    panel.append(notice("Generator selection differs between BARb versions. A setting being present does not guarantee that the selected DLL uses it."));
}
function unitsView(panel, file, root) {
    const units = C.at(root, ["behaviour"]);
    if (!units || units.kind !== "object" || !units.children.length) return;
    catalogControls(panel);
    let selected = state.unit;
    if (!units.children.some(e => e.key === selected)) selected = units.children[0].key;
    state.unit = selected;
    panel.append(unitPicker("Unit ID", units.children.map(e => e.key), selected, value => { state.unit = value; render(); }, root));
    panel.append(unitIcon(selected));
    const unit = C.at(units, [selected]);
    if (!unit || unit.kind !== "object") return;
    for (const key of ["role", "attribute"]) {
        const list = C.at(unit, [key]);
        if (!list || list.kind !== "array" || list.children.some(e => e.node.kind !== "string")) continue;
        panel.append(element("h3", "", key === "role" ? "Roles" : "Attributes"));
        if (key === "role") panel.append(element("p", "muted", "The first role is the primary role; later entries describe additional enemy roles in the inspected loader."));
        const rows = element("div");
        list.children.forEach((entry, index) => {
            const row = element("div", "row");
            row.append(fieldInput(file, entry.node, `${selected} ${key} ${index + 1}`, null,
                    {help: key === "role" ? (index === 0 ?
                        "Set this unit's primary role. Rules that look for this type of unit may start or stop choosing it." :
                        "Set an additional role. The inspected AI uses these extra roles when classifying enemy units.") :
                        StudioTips.field("Add attribute")}),
                button("Remove", () => {
                    if (key === "role" && list.children.length === 1) { message("A unit needs a primary role.", true); return; }
                    try { assign(file, C.editArrays(file.text, [{path: ["behaviour", selected, key], remove: index}])); render(); }
                    catch (error) { message(errorText(error), true); }
                }, "action", key === "role" ?
                    "Remove this role. Removing the first role changes which role becomes primary. The unit must keep at least one role." :
                    "Remove this attribute. Rules that depend on it may stop matching this unit."));
            rows.append(row);
        });
        const [label, input] = textInput(`Add ${key === "role" ? "role" : "attribute"}`, "");
        rows.append(element("br"), label, button("Add", () => {
            const value = input.value.trim();
            const currentList = C.at(parse(file), ["behaviour", selected, key]);
            if (!value || currentList.children.some(e => e.node.value === value)) { message("Enter a new, non-duplicate value.", true); return; }
            try { assign(file, C.editArrays(file.text, [{path: ["behaviour", selected, key], add: value}])); message("Added. Verify the name exists in the selected runtime."); render(); }
            catch (error) { message(errorText(error), true); }
        }, "action", key === "role"
            ? "Add this role to the end of the list. Existing roles keep their order."
            : "Add this attribute. Rules that check it may begin matching this unit."));
        panel.append(rows);
    }
    panel.append(element("h3", "", "Selected unit settings"));
    for (const child of unit.children.filter(e => !["role", "attribute"].includes(e.key))) {
        panel.append(treeNode(file, child.node, String(child.key).replace(/_/g, " ")));
    }
}
function constructionRulesView(panel) {
    const section = element("section", "script-settings");
    section.append(element("h3", "", "Construction completion rules"));
    panel.append(section);
    let model;
    try { model = S.readConstructionRules(state.files); }
    catch (error) { section.append(notice(errorText(error))); return; }
    const {file, rules} = model;
    section.append(element("p", "muted", "Request a building near the one that just finished. The count can cover all completions by this AI or a group of nearby buildings. The AI still needs an available builder and a suitable site."),
        element("p", "muted", "These rules apply to the whole profile through its main script. Counts start fresh when a match starts or reloads."));
    const knownIds = [...new Set([...state.unitNames.keys(), ...(state.catalog?.byId.keys() || []),
        ...rules.flatMap(rule => [rule.trigger, rule.target])])];
    if (!knownIds.length) {
        section.append(notice("Load a unit catalog to choose buildings."));
        return;
    }

    function saveRules(updated) {
        try {
            assign(file, S.writeConstructionRules(state.files, updated));
            message("");
            render();
        } catch (error) { message(errorText(error), true); }
    }
    function ruleRow(rule, index) {
        const row = element("div", "row");
        let trigger = rule?.trigger || "", target = rule?.target || "", nearby = (rule?.radius || 0) > 0;
        const [countLabel, count] = textInput("Completion count", rule?.count ?? 1);
        count.type = "number"; count.min = "1"; count.step = "1";
        const [radiusLabel, radius] = textInput("Nearby search radius (elmos)", rule?.radius || 400);
        radius.type = "number"; radius.min = "1"; radius.step = "1";
        StudioTips.distance(radius);
        radiusLabel.hidden = !nearby;
        const unitChoices = ["", ...knownIds];
        row.append(unitPicker("Completed building", unitChoices, trigger, value => {trigger = value;}),
            unitPicker("Requested building", unitChoices, target, value => {target = value;}),
            dropdown("Count completions", [["all", "Across this AI"], ["nearby", "Within nearby groups"]],
                nearby ? "nearby" : "all", value => {nearby = value === "nearby"; radiusLabel.hidden = !nearby;}),
            countLabel, radiusLabel, button(rule ? "Update completion rule" : "Add completion rule", () => {
                const distance = nearby ? radius.valueAsNumber : 0;
                if (nearby && !(distance > 0)) { message("Enter a positive nearby search radius.", true); return; }
                const entry = {trigger, target, count: count.valueAsNumber, radius: distance};
                saveRules(rule ? rules.map((existing, i) => i === index ? entry : existing) : [...rules, entry]);
            }));
        if (rule) row.append(button("Remove completion rule", () => saveRules(rules.filter((_, i) => i !== index))));
        return row;
    }
    rules.forEach((rule, index) => section.append(ruleRow(rule, index)));
    section.append(ruleRow());
}
function defenseSlots(factions) {
    const slots = new Map();
    for (const [faction, units] of factions) {
        for (const {key: slot, node: unit} of units.children) {
            if (unit.kind !== "string") continue;
            if (!slots.has(slot)) slots.set(slot, new Map());
            slots.get(slot).set(faction, unitLabel(unit.value));
        }
    }
    return new Map([...slots].sort(([a], [b]) => a - b));
}
function defenseSlotPicker(label, slots, selected, change, {id, placeholder, unknown = "Unmapped slot"} = {}) {
    const columns = new Map([["armada", "ARM"], ["cortex", "COR"], ["legion", "LEG"]]);
    for (const units of slots.values()) {
        for (const faction of units.keys()) {
            if (!columns.has(faction)) columns.set(faction, faction.toUpperCase());
        }
    }
    const choices = selected !== null && !slots.has(selected) ? new Map([[selected, null], ...slots]) : slots;
    const picker = element("div", "defense-slot-picker");
    picker.style.setProperty("--faction-columns", columns.size);
    if (placeholder) picker.append(element("span", "defense-slot-label", label));
    const trigger = element("button", "defense-slot-trigger");
    trigger.type = "button";
    if (id) trigger.id = id;
    trigger.setAttribute("aria-haspopup", "listbox");
    const popup = element("div", "defense-slot-popup");
    popup.popover = "auto";
    trigger.popoverTargetElement = popup;
    picker.append(trigger, popup);
    const search = window.StudioEditors.unitSearchInput(label);
    search.className = "defense-slot-search";
    describeControl(search, "Filter slots by number or building name. Each slot can map to a different building for each faction.");
    search.autofocus = true;
    const count = element("div", "unit-picker-count muted");
    count.setAttribute("role", "status");
    const filters = element("div", "defense-slot-filters");
    filters.append(search, count);

    function cells(row, slot, units, showFactions) {
        row.append(element("span", "defense-slot-number", String(slot)));
        for (const [faction, short] of columns) {
            const cell = element("span", "defense-slot-unit");
            cell.dataset.faction = faction;
            if (showFactions) cell.append(element("strong", "", short), " ");
            const unit = units.get(faction);
            if (unit) cell.title = unit;
            cell.append(unit ?? "—");
            row.append(cell);
        }
    }
    function describeSlot(slot, units) {
        return [`Slot ${slot}`, ...[...columns].filter(([faction]) => units.has(faction))
            .map(([faction, short]) => `${short} ${units.get(faction)}`)].join(", ");
    }
    function showSelection(slot) {
        const units = choices.get(slot);
        const summary = element("span", units ? "defense-slot-grid" : "");
        const fallback = slot === null ? placeholder : `${unknown} ${slot}`;
        if (units) cells(summary, slot, units, true);
        else summary.textContent = fallback;
        const description = units ? describeSlot(slot, units) : fallback;
        const indicator = element("span", "defense-slot-indicator", "▾");
        indicator.setAttribute("aria-hidden", "true");
        trigger.setAttribute("aria-label", `${label}: ${description}`);
        describeControl(trigger, (id || label === "Defense to add")
            ? "Choose a defense slot for this order. Each faction builds the unit listed in its column."
            : "Choose the defense slot for this timed request. Each faction builds the unit listed in its column.");
        trigger.replaceChildren(summary, indicator);
    }
    showSelection(selected);

    function positionPopup() {
        const anchor = trigger.getBoundingClientRect();
        const {clientWidth: width, clientHeight: height} = document.documentElement;
        const popupWidth = Math.min(width - 16, Math.max(anchor.width, columns.size * 185 + 44));
        const below = height - anchor.bottom - 12, above = anchor.top - 12;
        const openAbove = below < 300 && above > below;
        popup.style.width = `${popupWidth}px`;
        popup.style.left = `${Math.max(8, Math.min(anchor.left, width - popupWidth - 8))}px`;
        popup.style.maxHeight = `${Math.min(420, openAbove ? above : below)}px`;
        popup.style.top = openAbove ? "auto" : `${anchor.bottom + 4}px`;
        popup.style.bottom = openAbove ? `${height - anchor.top + 4}px` : "auto";
    }
    let options, visibleOptions, positionEvents;
    function filterOptions() {
        visibleOptions = window.StudioEditors.filterUnits(options, search.value, "", "");
        const visible = new Set(visibleOptions);
        for (const entry of options) entry.option.hidden = !visible.has(entry);
        count.textContent = visibleOptions.length ? "" : "No matching units.";
        count.hidden = visibleOptions.length > 0;
    }
    search.addEventListener("input", filterOptions);
    popup.addEventListener("beforetoggle", event => {
        if (event.newState !== "open") {
            positionEvents?.abort();
            return;
        }
        if (!options) {
            const header = element("div", "defense-slot-grid defense-slot-header");
            header.setAttribute("aria-hidden", "true");
            header.append(element("span", "", "Slot"));
            for (const [faction, short] of columns) {
                const cell = element("span", "", short);
                cell.dataset.faction = faction;
                header.append(cell);
            }
            const list = element("div", "defense-slot-options");
            list.setAttribute("role", "listbox");
            list.setAttribute("aria-label", label);
            options = [...choices].map(([slot, units]) => {
                const option = button("", () => {
                    popup.hidePopover();
                    trigger.focus();
                    if (slot === selected) return;
                    selected = slot;
                    showSelection(slot);
                    change(slot);
                }, "defense-slot-option");
                option.setAttribute("role", "option");
                option.tabIndex = -1;
                describeControl(option, "Select this slot. The AI uses the building listed for its own faction.");
                if (units) {
                    option.classList.add("defense-slot-grid");
                    cells(option, slot, units, false);
                    option.setAttribute("aria-label", describeSlot(slot, units));
                } else option.textContent = `${unknown} ${slot}`;
                return {slot, option, id: String(slot), name: units ? describeSlot(slot, units) : option.textContent};
            });
            list.append(...options.map(({option}) => option));
            filters.append(header);
            popup.append(filters, list);
        }
        search.value = "";
        filterOptions();
        for (const {slot, option} of options) {
            option.setAttribute("aria-selected", String(slot === selected));
        }
        positionPopup();
        positionEvents = new AbortController();
        function reposition(event) {
            if (event.target === popup) return;
            if (!popup.matches(":popover-open")) {
                positionEvents.abort();
                return;
            }
            const anchor = trigger.getBoundingClientRect();
            if (anchor.bottom <= 0 || anchor.top >= document.documentElement.clientHeight) popup.hidePopover();
            else positionPopup();
        }
        window.addEventListener("scroll", reposition, {capture: true, signal: positionEvents.signal});
        window.addEventListener("resize", reposition, {signal: positionEvents.signal});
    });
    popup.addEventListener("toggle", event => {
        if (event.newState === "open") {
            options.find(({slot}) => slot === selected)?.option.scrollIntoView({block: "nearest"});
        }
    });
    trigger.addEventListener("keydown", event => {
        if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
        event.preventDefault();
        popup.showPopover({source: trigger});
    });
    popup.addEventListener("keydown", event => {
        if (event.key === "Escape" || (event.key === "Tab" && event.target !== search)) {
            popup.hidePopover();
            trigger.focus();
            if (event.key === "Escape") event.preventDefault();
            return;
        }
        if (event.target === search) {
            const entry = event.key === "ArrowUp" ? visibleOptions.at(-1) : visibleOptions[0];
            if (!entry || !["ArrowUp", "ArrowDown", "Enter"].includes(event.key)) return;
            event.preventDefault();
            if (event.key === "Enter") entry.option.click();
            else entry.option.focus();
            return;
        }
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            event.target.click();
            return;
        }
        const index = visibleOptions.findIndex(({option}) => option === event.target);
        const last = visibleOptions.length - 1;
        const next = {ArrowUp: index - 1, ArrowDown: Math.min(last, index + 1), Home: 0, End: last}[event.key];
        if (next === undefined) return;
        event.preventDefault();
        (visibleOptions[next]?.option ?? search).focus();
    });
    return picker;
}
function clusterDefenseView(panel, file, root) {
    const porcupine = C.at(root, ["porcupine"]);
    if (porcupine?.kind !== "object") return;

    const terrains = [["land", "Land"], ["water", "Water"]]
        .filter(([key]) => C.at(porcupine, [key])?.kind === "array");
    panel.append(element("h3", "", "Cluster defense order"));
    if (!terrains.length) {
        panel.append(element("p", "muted", "This layer has no editable land or water order. Choose a layer that supplies the order."));
        return;
    }

    const path = file.path.replace(/\\/g, "/");
    const factions = new Map();
    function addUnitLists(unitLists) {
        for (const {key: faction, node} of unitLists?.children || []) {
            if (node.kind === "array") factions.set(faction, node);
        }
    }
    function addReferenceLayer(reference) {
        if (!reference) return;
        try { addUnitLists(C.at(parse(reference), ["porcupine", "unit"])); }
        catch { /* A second layer is optional context for the slot labels. */ }
    }
    if (path !== "config/build_chain.json") addReferenceLayer(find("config/build_chain.json"));
    if (path === "config/build_chain.json") addReferenceLayer(find("config/build_chain_leg.json"));
    addUnitLists(C.at(porcupine, ["unit"]));

    const choices = defenseSlots(factions);
    const terrain = terrains.some(([key]) => key === state.clusterDefenseTerrain) ? state.clusterDefenseTerrain : terrains[0][0];
    const sequence = C.at(porcupine, [terrain]);
    const prevent = C.at(porcupine, ["prevent"]);
    const terrainPicker = dropdown("Cluster terrain", terrains, terrain, value => {state.clusterDefenseTerrain = value; render();});
    const controls = element("div", "row");
    controls.append(terrainPicker);
    if (prevent?.kind === "number") {
        const [label, input] = textInput("Preventive defenses (first slots)", prevent.value);
        input.type = "number"; input.min = "0"; input.max = String(0xffffffff); input.step = "1";
        input.addEventListener("change", () => {
            try {
                const count = input.valueAsNumber;
                if (!Number.isInteger(count) || count < 0 || count > 0xffffffff) throw Error("Enter a whole, nonnegative preventive count");
                assign(file, C.scalar(file.text, C.at(parse(file), prevent.path), count));
                message("");
            } catch (error) {
                input.value = C.at(parse(file), prevent.path).value;
                message(errorText(error), true);
            }
        });
        controls.append(label);
    }
    panel.append(element("p", "muted", "The AI tries these slots in order around metal clusters, subject to income, threat and builder availability. Repeat a slot to allow another copy."),
        element("p", "muted", "The order applies to all factions that load this layer. Each faction uses its own building for the slot. Check Preview combined layers for overrides."), controls);

    const amount = C.at(porcupine, ["amount"]);
    if (amount?.kind === "object") {
        const budget = element("details"), body = element("div", "tree-body");
        budget.append(element("summary", "", "Cluster defense budget"), body);
        body.append(element("p", "muted", "The income multiplier scales how much defense metal the AI can queue at a point. Factor and map-size pairs are interpolated together."));
        for (const [key, title] of [["factor", "Income multiplier"], ["map", "Map-size reference"], ["offset", "Random multiplier offset"]]) {
            const field = C.at(amount, [key]);
            if (field?.kind === "array") body.append(treeNode(file, field, title));
        }
        panel.append(budget);
    }
    if (sequence.children.some(({node}) => node.kind !== "number")) {
        panel.append(notice("This order contains nonnumeric entries. Inspect it in All files.", true));
        return;
    }

    function edit(index, action, focusId) {
        try {
            assign(file, C.editDefenseSequence(file.text, terrain, index, action));
            message("");
            render();
            if (focusId) $(focusId)?.focus();
        } catch (error) { message(errorText(error), true); }
    }
    const wrap = element("div", "table-wrap"), table = element("table", "cluster-defense-table");
    const head = element("thead"), header = element("tr"), body = element("tbody");
    for (const title of ["Actions", "Order", "Defense slot"]) header.append(element("th", "", title));
    head.append(header);
    table.append(head, body); wrap.append(table);

    const rowControls = window.StudioEditors.orderedRowControls(body, {
        count: sequence.children.length,
        move: (source, destination) => edit(source, {moveTo: destination}, `cluster-defense-slot-${destination}`),
        remove: index => edit(index, null, index < sequence.children.length - 1
            ? `cluster-defense-slot-${index}` : "cluster-defense-add"),
        tips: {
            up: "Move this defense earlier so the AI considers it sooner. This may move it into the preventive slots.",
            down: "Move this defense later so the AI considers it later. This may move it out of the preventive slots.",
            remove: "Remove this entry from the build order. Other entries may move into the preventive slots."
        }
    });

    for (const {key: index, node} of sequence.children) {
        const row = element("tr"), order = element("td", "cluster-defense-order", String(index + 1));
        const slot = element("td"), actions = element("td", "cluster-defense-actions");
        const pickerId = `cluster-defense-slot-${index}`;
        slot.append(defenseSlotPicker(`Defense slot at position ${index + 1}`, choices, node.value,
            value => edit(index, value, pickerId), {id: pickerId}));

        actions.append(rowControls(row, index, `defense at position ${index + 1}`));
        row.append(actions, order, slot);
        const names = [...(choices.get(node.value)?.values() || [])].join(" ");
        gridData(row, {1: index + 1, 2: node.value});
        row.dataset.gridSearch = `${index + 1} Slot ${node.value} ${names}`;
        body.append(row);
    }
    if (sequence.children.length) panel.append(gridTable(table, wrap, "cluster defense order", {
        actions: [0], searchText: row => row.dataset.gridSearch,
    }).shell);
    else panel.append(element("p", "muted", "This order is empty."));
    if (choices.size) {
        let slot = null;
        const picker = defenseSlotPicker("Defense to add", choices, slot, value => {
            slot = value;
            add.disabled = false;
        }, {placeholder: "Choose a defense slot"});
        const add = button("Add to order", () => edit(null, slot, `cluster-defense-slot-${sequence.children.length}`));
        add.id = "cluster-defense-add";
        add.disabled = true;
        const row = element("div", "row");
        row.append(picker, add);
        panel.append(row);
    }
}
function baseDefenseView(panel, file, root) {
    const porcupine = C.at(root, ["porcupine"]);
    const factions = C.at(porcupine, ["unit"]);
    const schedule = C.at(porcupine, ["base"]);
    if (factions?.kind !== "object" || (schedule && schedule.kind !== "array")) return;

    const choices = defenseSlots(factions.children.filter(({node}) => node.kind === "array")
        .map(({key, node}) => [key, node]));
    if (!choices.size) return;
    // The stock Legion layer contributes its unit list and can inherit the shared schedule.
    if (file.path === "config/build_chain.json") {
        const legion = find("config/build_chain_leg.json");
        if (legion) {
            try {
                const layer = C.at(parse(legion), ["porcupine"]);
                const units = C.at(layer, ["unit", "legion"]);
                if (!C.at(layer, ["base"]) && units?.kind === "array") {
                    for (const {key: slot, node: unit} of units.children) {
                        const buildings = choices.get(slot);
                        if (unit.kind === "string" && buildings && !buildings.has("legion")) {
                            buildings.set("legion", unitLabel(unit.value));
                        }
                    }
                }
            } catch { /* The selected schedule remains usable when another layer cannot be parsed. */ }
        }
    }
    panel.append(element("h3", "", "Scheduled base defenses"),
        element("p", "muted", "Choose a building and when the AI should attempt it. The AI needs a constructor that can build it at that time. A schedule in a later configuration layer can replace this one."));
    if (!schedule) {
        const shared = file.path === "config/build_chain.json";
        panel.append(element("p", "muted", shared
            ? "This layer has no base defense schedule yet."
            : "Adding a build here creates a schedule that can replace the shared schedule for all factions. Edit build_chain.json to add a build for all factions that inherit it."));
    }

    function edit(index, entry) {
        try {
            assign(file, C.editBaseDefense(file.text, index, entry));
            message("");
            render();
        } catch (error) { message(errorText(error), true); }
    }
    function buildRow(index, initialSlot, initialTime) {
        let slot = initialSlot ?? null;
        const row = element("div", "row");
        const picker = defenseSlotPicker("Defense building", choices, slot, value => {slot = value;},
            {placeholder: "Choose a building", unknown: "Unknown unit slot"});
        const [timeLabel, time] = textInput("Game time (seconds)", initialTime ?? "");
        time.type = "number"; time.min = "0"; time.step = "1";
        row.append(picker, timeLabel, button(index === null ? "Add scheduled build" : "Update scheduled build",
            () => edit(index, [slot ?? NaN, time.valueAsNumber])));
        if (index !== null) row.append(button("Remove scheduled build", () => edit(index, null)));
        return row;
    }
    for (const {key: index, node} of schedule?.children || []) {
        const slot = C.at(node, [0]), time = C.at(node, [1]);
        if (node.kind === "array" && node.children.length === 2 && slot?.kind === "number" && time?.kind === "number") {
            panel.append(buildRow(index, slot.value, time.value));
        } else {
            const row = element("div", "row");
            row.append(element("span", "muted", `Unsupported scheduled build (row ${index + 1})`),
                button("Remove scheduled build", () => edit(index, null)));
            panel.append(row);
        }
    }
    panel.append(buildRow(null));
}
function defenseActionForm(file, getTrigger, chains = []) {
    let direction = "front", chain = "";
    const [unitLabel, unit] = textInput("Defense building ID", "", "e.g. armgate");
    const [distanceLabel, distance] = textInput("Offset distance (elmos)", "80");
    const [chanceLabel, chance] = textInput("Chance (%)", "100");
    distance.type = chance.type = "number";
    distance.step = chance.step = "any";
    StudioTips.distance(distance);
    chance.min = "0"; chance.max = "100";
    const row = element("div", "row");
    if (chains.length) row.append(dropdown("Chain", [["", "As a new chain"], ...chains], chain, value => {chain = value;}));
    row.append(unitLabel, dropdown("Offset direction", [["front", "Front"], ["back", "Back"], ["left", "Left"], ["right", "Right"]],
        direction, value => {direction = value;}), distanceLabel, chanceLabel, button("Add defense action", () => {
        try {
            const [category, triggerId] = getTrigger();
            assign(file, C.addDefenseAction(file.text, category, triggerId, chain === "" ? null : Number(chain),
                unit.value.trim(), direction, distance.valueAsNumber, chance.valueAsNumber));
            state.chainCategory = category;
            state.chainUnit = triggerId;
            message("Defense action added.");
            render();
        } catch (error) { message(errorText(error), true); }
    }));
    return row;
}

function defenseView(panel, file, root) {
    baseDefenseView(panel, file, root);
    const chains = C.at(root, ["build_chain"]);
    if (!chains && !/^config\/build_chain(?:_.*)?\.json$/.test(file.path)) return;
    panel.append(element("h3", "", "On building completed"),
        element("p", "muted", "Choose a follow-up defense to build near the completed building. Chance is checked separately on each completion. Actions in an existing chain wait for earlier eligible actions, while a new chain can start independently."));
    if (chains && chains.kind !== "object") {
        panel.append(notice("This layer uses an unsupported build chain structure. Inspect it in All files.", true));
        return;
    }
    const categories = (chains?.children || []).filter(({node}) =>
        node.kind === "object" && node.children.some(entry => entry.node.kind === "object"));
    const addTrigger = element("details", "chain-card");
    const triggerControls = element("div", "row");
    const categoryOptions = C.completionBuildCategories.map(key => [key, key]);
    let triggerCategory = "";
    const [triggerLabel, trigger] = textInput("New completed building ID", "", "e.g. armafus");
    triggerControls.append(dropdown("New completed building category", [["", "Choose a category"], ...categoryOptions],
        triggerCategory, value => {triggerCategory = value;}), triggerLabel);
    addTrigger.append(element("summary", "", "Add completed building"), triggerControls,
        element("p", "muted", "Use the category under which the AI builds the trigger. Adding a chain in a later layer can replace chains inherited for that building."),
        defenseActionForm(file, () => [triggerCategory, trigger.value.trim()]));

    if (!categories.length) { panel.append(addTrigger); return; }
    if (!categories.some(e => e.key === state.chainCategory)) state.chainCategory = categories[0].key;
    const category = C.at(chains, [state.chainCategory]);
    const buildings = category.children.filter(e => e.node.kind === "object");
    if (!buildings.some(e => e.key === state.chainUnit)) state.chainUnit = buildings[0].key;
    const controls = element("div", "row");
    controls.append(dropdown("Completed building category", categories.map(e => [e.key, e.key]), state.chainCategory,
        value => {state.chainCategory = value; state.chainUnit = ""; render();}),
        unitPicker("Completed building ID", buildings.map(e => e.key), state.chainUnit,
            value => {state.chainUnit = value; render();}), unitIcon(state.chainUnit));
    panel.append(controls);
    const hub = C.at(chains, [state.chainCategory, state.chainUnit, "hub"]);
    if (hub && hub.kind !== "array") {
        panel.append(notice("Inspect this building's unsupported chain structure in All files.", true), addTrigger);
        return;
    }
    const options = [];
    (hub?.children || []).forEach((chain, index) => {
        const card = element("div", "chain-card");
        card.append(element("h3", "", `Chain ${index + 1}`));
        if (chain.node.kind !== "array") {card.append(notice("Unsupported chain; use the settings tree.", true)); panel.append(card); return;}
        options.push([String(index), `Append to chain ${index + 1}`]);
        chain.node.children.forEach((step, stepIndex) => {
            const action = element("div", "chain-step");
            action.append(element("div", "chain-number", String(stepIndex + 1)));
            const body = element("div", "grow");
            if (step.node.kind !== "object") body.append(notice("Unsupported action; use the settings tree.", true));
            else {
                for (const key of ["unit", "category", "offset", "condition", "priority"]) {
                    const value = C.at(step.node, [key]);
                    if (value) body.append(treeNode(file, value, key.replace(/_/g, " ")));
                }
            }
            action.append(body); card.append(action);
        });
        panel.append(card);
    });
    panel.append(defenseActionForm(file, () => [state.chainCategory, state.chainUnit], options), addTrigger);
}
const placementGroupNames = {
    fac_land: "Land factories",
    fac_land2: "Other land factories",
    fac_land_t1: "Basic land factories",
    fac_land_t2: "Advanced land factories",
    fac_air: "Air factories",
    fac_water: "Water factories",
    fac_strider: "Factories for very large units",
    solar: "Solar power plants",
    advsolar: "Advanced solar power plants",
    wind: "Wind and moving-water power plants",
    geo: "Power plants that use ground heat",
    geo2: "Advanced power plants that use ground heat",
    fusion: "Very high-output power plants",
    singu: "Top-tier power plants",
    pylon: "Power-sharing towers",
    store: "Resource storage buildings",
    mex: "Buildings that collect metal",
    mex2: "Advanced metal-collecting buildings",
    converter: "Buildings that turn power into metal",
    def_low: "Basic defensive buildings",
    def_mid: "Medium defensive buildings",
    def_hvy: "Strong defensive buildings",
    def_air: "Buildings that defend against aircraft",
    caretaker: "Buildings that help construction",
    superweapon: "Buildings with special attacks",
    protector: "Defenses that protect a wide area",
    strider: "Very large units",
    small: "Small buildings",
    wall: "Walls",
    _default_: "Other buildings"
};
const placementCategories = {
    factory: "Factories that build units",
    mex: "Buildings that collect metal",
    geo: "Power plants that use heat from the ground",
    pylon: "Towers that share power",
    convert: "Buildings that turn power into metal",
    engy_low: "Low-output power plants",
    engy_mid: "Medium-output power plants",
    engy_high: "High-output power plants",
    def_low: "Basic defensive buildings",
    def_mid: "Medium defensive buildings",
    def_high: "Strong defensive buildings",
    special: "Other special-purpose buildings",
    nano: "Units that help build",
    terra: "Terrain markers, including reserved factory lanes",
    unknown: "Other or unclassified buildings"
};
const placementShapes = [["rectangle", "Rectangle"], ["circle", "Circle"]];
function placementGroupLabel(key) {
    return placementGroupNames[key] || `Additional building group (${key.replace(/_/g, " ")})`;
}
function placementValueHelp(field, value) {
    if (field === "type" && value === "rectangle") return "A box-shaped area.";
    if (field === "type" && value === "circle") return "A round area.";
    if (field === "type" || field === "ignore" || field === "not_ignore") {
        return placementCategories[value] || (value === "all" ? "Applies to every building category." :
            value === "none" ? "Does not apply to any building category." : "An unrecognized building category; this may be a custom game value.");
    }
    if (field === "radius" && value === "explosion") return "Uses a radius based on the building's explosion area.";
    if (field === "radius" && value === "expl_ally") return "Uses a radius that scales with the number of allied players.";
    if (field === "radius" && typeof value === "number") return "Radius in steps; each step represents 16 units of in-game distance.";
    if (field === "radius") return "Use a number, or the game presets \"explosion\" and \"expl_ally\".";
    return "";
}
function placementInfo(path, value, kind) {
    const parts = path.map(String), buildingIndex = parts.indexOf("building");
    if (parts[0] === "terrain") {
        const terrainDescriptions = {
            analyze: ["Unit used to inspect terrain", "The game unit definition used to inspect the map."],
            lake_tiles: ["Lake size threshold", "Water-area size, measured in map squares, used to distinguish lakes from seas."],
            lake_width_tiles: ["Lake width threshold", "Water-area width, measured in map squares, used to distinguish lakes from seas."],
            area_min_tiles: ["Smallest recognized area", "A connected map region must contain at least this many map squares to count as an area."],
            areas_merge_size: ["When map areas join", "A threshold the game uses when deciding whether to combine nearby map areas."],
            areas_merge_altitude: ["Clearance threshold for joining areas", "The terrain analyzer uses this distance from the nearest edge when deciding whether to join a small area to a larger one."]
        };
        if (parts.length === 1) return {label: "Map terrain rules", description: "These settings help the AI classify land, lakes, and seas; they do not set the space around a building."};
        const info = terrainDescriptions[parts[1]];
        return info ? {label: info[0], description: info[1]} :
            {label: parts[parts.length - 1].replace(/_/g, " "), description: "A game setting that affects how the AI reads the map."};
    }
    if (buildingIndex < 0) return null;
    if (parts.length === buildingIndex + 1) {
        return {label: "Building placement settings", description: "Rules that help the AI decide where buildings can fit."};
    }
    const section = parts[buildingIndex + 1];
    if (section === "instance") {
        if (parts.length === buildingIndex + 2) {
            return {label: "Buildings in each group", description: "Connects each rule group to the names the game uses for those buildings."};
        }
        if (parts.length === buildingIndex + 3) {
            return {label: placementGroupLabel(parts[buildingIndex + 2]), description: "The game unit names assigned to this building group."};
        }
        return {label: "Game unit name", description: "This is the name the game uses for a building or unit."};
    }
    if (section !== "class_land" && section !== "class_water") {
        return {label: section.replace(/_/g, " "), description: "A game-specific building setting. Its exact effect may depend on the game version."};
    }
    if (parts.length === buildingIndex + 2) {
        return {
            label: section === "class_land" ? "Land building rules" : "Water building rules",
            description: section === "class_land"
                ? "Spacing rules for buildings placed on land."
                : "On maps BARb classifies as water maps, this rule takes priority over the matching land rule."
        };
    }
    const groupIndex = buildingIndex + 2;
    if (parts.length === groupIndex + 1) {
        const key = parts[groupIndex];
        return {label: placementGroupLabel(key), description: `Internal group name: "${key}". The rule is used by the game units listed above.`};
    }
    const field = parts[groupIndex + 1], index = parts[groupIndex + 2];
    const descriptions = {
        type: ["Spacing area and building category", "The first value chooses a box or round area. The second classifies the building so spacing rules can distinguish building types."],
        offset: ["Position adjustment", "Moves the spacing area while the building stays in place. In the south-facing preview, positive values move it right and toward the front (down)."],
        size: ["Building area size", "Sets the width and depth of the building area for spacing checks. When omitted, BARb uses each building's own dimensions."],
        yard: ["Extra clearance", "Adds to the total width and depth of a rectangular spacing area. A width of 4 adds 2 steps on each side when the area is centered. A circle uses its radius instead."],
        radius: ["Round area radius", "Sets the radius of a round spacing area. Use a number of steps or one of the game presets shown below."],
        ignore: ["Building types this rule can be close to", "The AI does not keep this building group apart from the listed types; it may place them close together. If absent, the game uses its default spacing behavior."],
        not_ignore: ["Building types to keep apart", "The AI checks spacing against only these types. Other building types are not considered by this rule."],
        terrain: ["Map terrain settings", "These settings help the AI classify land, lakes, and seas; they do not set the space around a building."]
    };
    if (field === "type" && index !== undefined) {
        if (index === "0") return {
            label: "Area shape",
            description: "Rectangles use the building area plus extra clearance. Circles use the round area radius.",
            choices: kind === "string" ? placementShapes : undefined,
            valueDescription: placementShapes.some(([shape]) => shape === value) ? "" : "Custom shape. Check support in the selected AI version."
        };
        return {
            label: index === "1" ? "Building category" : `Additional type value ${Number(index) + 1}`,
            description: index === "1" ? "Choose the category used by spacing rules." : `Game setting value: ${value}.`,
            valueDescription: placementValueHelp("type", value)
        };
    }
    if ((field === "size" || field === "yard" || field === "offset") && index !== undefined) {
        const labels = {
            size: ["Width", "Depth"],
            yard: ["Width of extra clearance", "Depth of extra clearance"],
            offset: ["Left/right shift", "Front/back shift"]
        };
        return {
            label: labels[field][Number(index)] || `Value ${Number(index) + 1}`,
            description: "Each step is 16 elmos of in-game distance."
        };
    }
    if ((field === "ignore" || field === "not_ignore") && index !== undefined) {
        return {
            label: `Building type ${Number(index) + 1}`,
            description: "The category this spacing rule should treat as described below.",
            valueDescription: placementValueHelp(field, value) || `Game building category "${value}".`
        };
    }
    const info = descriptions[field];
    if (info) {
        return {
            label: info[0],
            description: info[1],
            ...(field === "radius" ? {valueDescription: placementValueHelp(field, value)} : {})
        };
    }
    return {label: parts[parts.length - 1].replace(/_/g, " "), description: "A game-specific setting. Its exact effect may depend on the game version."};
}
function placementLaneControl(panel, file, path) {
    const rule = C.at(parse(file), path);
    const ignore = C.at(rule, ["ignore"]);
    const keepApart = C.at(rule, ["not_ignore"]);
    const includesLanes = list => list.children.some(({node}) => node.value === "terra" || node.value === "all");
    if (ignore?.children?.length) {
        if (ignore.kind === "array" && includesLanes(ignore)) {
            panel.append(element("p", "muted", "This rule ignores reserved factory lanes. Review its allowed building types to include lanes in spacing checks."));
        }
        return;
    }
    if (keepApart?.kind !== "array" || !keepApart.children.length) return;
    if (includesLanes(keepApart)) {
        panel.append(element("p", "muted", "This land rule includes reserved factory lanes in its spacing checks."));
        return;
    }
    const listPath = [...path, "not_ignore"];
    panel.append(element("p", "muted", "This rule checks only the building types listed below. Include reserved lanes to check for BARb's factory routes as well."),
        button("Include reserved lanes", () => {
            try {
                assign(file, C.appendArray(file.text, listPath, "terra"));
                message("");
                render();
            } catch (error) { message(errorText(error), true); }
        }));
}
function drawPlacementPreview(preview, rule, draftPath, draftValue) {
    const value = path => draftPath && path.length === draftPath.length && path.every((key, i) => key === draftPath[i])
        ? draftValue : C.at(rule, path)?.value;
    const integer = (path, fallback = 0) => {
        const number = value(path);
        return Number.isFinite(number) && Math.abs(number) < 2 ** 31 ? Math.trunc(number) : fallback;
    };
    const pair = key => [integer([key, 0]), integer([key, 1])];
    const sizeDefined = Boolean(C.at(rule, ["size"])?.children?.length);
    const size = sizeDefined ? pair("size").map(value => Math.max(0, value)) : [8, 8];
    const yard = pair("yard"), [x, z] = pair("offset");
    const shape = value(["type", 0]), radiusValue = value(["radius"]);
    const radius = typeof radiusValue === "number" ? integer(["radius"], null) : null;
    const {building, spacing, halfSpan} = window.StudioEditors.placementGeometry(shape, size, yard, [x, z], radius);

    const diagram = element("div", "placement-diagram");
    diagram.setAttribute("aria-hidden", "true");
    const position = number => `${(number + halfSpan) / (2 * halfSpan) * 100}%`;
    function layer(className, {left, top, width, depth}) {
        const node = element("div", className);
        node.style.left = position(left);
        node.style.top = position(top);
        node.style.width = `${width / (2 * halfSpan) * 100}%`;
        node.style.height = `${depth / (2 * halfSpan) * 100}%`;
        diagram.append(node);
    }
    if (spacing) layer(shape === "circle" ? "placement-clearance circle" : "placement-clearance", spacing);
    layer(sizeDefined ? "placement-footprint" : "placement-footprint illustrative", building);
    if (shape === "rectangle" || shape === "circle") {
        const center = element("div", "placement-center");
        center.style.left = position(x);
        center.style.top = position(z);
        diagram.append(center);
    }

    const info = element("div", "placement-preview-info");
    const step = value => distanceValue(String(value), value * 16);
    const dimensions = ([width, depth]) => [step(width), " × ", step(depth), " steps"];
    info.append(element("h3", "", "Spacing preview"),
        distanceCopy("p", "muted", "South-facing view. The front of the building points down. Each step is 16 elmos."));
    const footprint = element("p", "placement-footprint-label", "Building area · ");
    footprint.append(...(sizeDefined ? dimensions(size) : ["Illustrative size. BARb uses each building's own dimensions."]));
    info.append(footprint);
    if (shape === "rectangle") {
        const clearance = element("p", "placement-clearance-label", "Extra clearance · ");
        clearance.append(...dimensions(yard), " added");
        if (spacing) clearance.append(" · ", ...dimensions([spacing.width, spacing.depth]),
            sizeDefined ? " total" : " total in this illustration");
        info.append(clearance);
    } else if (shape === "circle") {
        const round = element("p", "placement-clearance-label", "Round spacing area · ");
        if (radius !== null) round.append("Radius ", step(radius), " steps");
        else round.append(radiusValue === "expl_ally" ? "Radius depends on the explosion area and team size" :
            "Radius depends on the building's explosion area");
        info.append(round);
    } else {
        info.append(element("p", "muted", "The spacing outline is unavailable for this shape."));
    }
    const axis = (value, negative, positive) => value ? [step(Math.abs(value)), " ", value < 0 ? negative : positive] : ["centered"];
    const center = element("p", "placement-center-label", "Spacing center · ");
    center.append(...axis(x, "left", "right"), " / ", ...axis(z, "back", "forward"));
    info.append(center);
    preview.replaceChildren(diagram, info);
}
function placementView(panel, file, root) {
    const classes = C.at(root, ["building", "class_land"]);
    if (!classes || classes.kind !== "object" || !classes.children.length) return;
    if (!classes.children.some(e => e.key === state.placement)) state.placement = classes.children[0].key;
    const selected = C.at(classes, [state.placement]);
    panel.append(element("h3", "", "Land building spacing"),
        element("p", "muted", "Choose a building group to set its clearance. BARb checks local spacing and may reserve routes from factories. Even with those checks, buildings can close a passage elsewhere on the map."),
        dropdown("Buildings covered by this rule", classes.children.map(e => [e.key, placementGroupLabel(e.key)]), state.placement,
            v => {state.placement = v; render();}));
    const instances = C.at(root, ["building", "instance", state.placement]);
    if (instances && instances.kind === "array") {
        if (instances.children.length) {
            panel.append(element("p", "muted", "This rule applies to these buildings:"));
            const list = element("div", "unit-icon-list");
            for (const entry of instances.children) {
                const id = String(entry.node.value), name = friendlyUnitName(id);
                const item = element("div", "unit-icon-item");
                item.append(unitIcon(id), element("span", "", name ? `${name} (${id})` : id));
                list.append(item);
            }
            panel.append(list);
        } else panel.append(element("p", "muted", "No buildings are listed for this group."));
    } else {
        panel.append(element("p", "muted", "This group has no explicit building list; the group name is an internal label from the settings file."));
    }
    const preview = element("div", "placement-preview"), laneControl = element("div");
    const rulePath = selected.path;
    function refresh() {
        drawPlacementPreview(preview, C.at(parse(file), rulePath));
        laneControl.replaceChildren();
        placementLaneControl(laneControl, file, rulePath);
    }
    function previewInput(path, value) {
        const relativePath = path.slice(rulePath.length);
        if (["size", "yard", "offset", "radius"].includes(relativePath[0])) {
            drawPlacementPreview(preview, C.at(parse(file), rulePath), Number.isFinite(value) ? relativePath : null, value);
        }
    }
    refresh(); panel.append(preview, laneControl);
    if (selected?.children) for (const item of selected.children) {
        panel.append(treeNode(file, item.node, item.key.replace(/_/g, " "), 0, refresh, placementInfo, previewInput));
    }
    return refresh;
}
function scriptSettings(panel, path, title, definitions) {
    const section = element("div", "script-settings");
    let resolved;
    try { resolved = S.resolve(state.files, path); }
    catch (error) { section.append(element("h3", "", title), notice(errorText(error), true)); panel.append(section); return; }
    if (!resolved) return;
    const file = resolved.file;
    section.append(element("h3", "", title), element("p", "muted", "These controls edit uniquely recognized expressions in one script file, independently of the selected configuration layer. Other code may affect the result; runtime behavior is not verified."),
        element("p", "muted", baselineLabel(file, `Script source: ${file.path}${resolved.chain.length > 1 ? " (forwarded from " + path + "; other scripts may also use this file)" : ""}`)));
    let matched = 0;
    for (const [label, prefix, suffix, kind, min, max] of definitions) {
        const number = "(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?[fF]?";
        const expression = new RegExp("(" + prefix + ")(" + number + ")(" + suffix + ")", "g");
        function locate() {
            const clean = S.mask(file.text);
            if (/(?:^|\n)\s*#\s*(?!include\b)/.test(clean)) return null;
            const matches = [...clean.matchAll(expression)];
            if (matches.length !== 1) return null;
            const match = matches[0], start = match.index + match[1].length;
            return {start, end: start + match[2].length, literal: file.text.slice(start, start + match[2].length)};
        }
        let current;
        try { current = locate(); } catch (error) { section.append(notice(errorText(error), true)); break; }
        if (!current) continue;
        matched++;
        const row = element("div", "tree-field"), labelNode = element("label", "", label), input = element("input");
        input.type = "number"; input.step = kind === "integer" ? "1" : "any";
        input.min = String(min); if (max !== null) input.max = String(max);
        input.value = Number(current.literal.replace(/[fF]$/, ""));
        input.setAttribute("aria-label", label);
        describeControl(input, StudioTips.field(label));
        input.addEventListener("change", () => {
            try {
                current = locate();
                if (!current) throw Error("The script no longer matches this control.");
                const value = Number(input.value);
                if (!input.value.trim() || !Number.isFinite(value) || value < min || (max !== null && value > max) ||
                    (kind === "integer" && !Number.isInteger(value))) throw Error("Enter a value within the indicated range.");
                let encoded = String(value);
                if (/[fF]$/.test(current.literal)) {
                    if (!/[.eE]/.test(encoded)) encoded += ".0";
                    encoded += current.literal.slice(-1);
                }
                const next = file.text.slice(0, current.start) + encoded + file.text.slice(current.end);
                if (path === "script/manager/factory.as") {
                    const ranges = [...S.mask(next).matchAll(/AiRandom\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*\*\s*SECOND/g)];
                    if (ranges.length !== 1 || Number(ranges[0][1]) > Number(ranges[0][2])) {
                        throw Error("The switching lower bound cannot exceed the upper bound.");
                    }
                }
                assign(file, next);
                message("");
            } catch (error) {
                message(errorText(error), true);
                if (current) input.value = Number(current.literal.replace(/[fF]$/, ""));
            }
        });
        row.append(labelNode, input); section.append(row);
    }
    if (!matched) section.append(notice("These script expressions are custom or unsupported. Use All files to inspect them."));
    panel.append(section);
}
function configPage(target, page, selected) {
    const {file} = selected, root = parse(file), panel = element("div", "panel");
    panel.append(layerControl(page, selected));
    panel.append(notice(page === "placement"
        ? "You are editing only the file selected above. The game may also load other files that replace these values."
        : "Editing the selected file only. Conditional layers may override base values; this view does not calculate the effective configuration."));
    if (page !== "units" && page !== "placement") catalogControls(panel);
    if (page === "combat" && file.path.endsWith("/response.json")) responseView(panel, file, root);
    if (page === "economy") economyView(panel, file, root);
    if (page === "units") unitsView(panel, file, root);
    if (page === "defense") {
        clusterDefenseView(panel, file, root);
        defenseView(panel, file, root);
        constructionRulesView(panel);
    }
    const updatePlacement = page === "placement" ? placementView(panel, file, root) : null;
    if (page === "economy") {
        scriptSettings(panel, "script/manager/economy.as", "Economy script thresholds", [
            ["Metal empty: fraction of storage", "aiEconomyMgr\\.isMetalEmpty\\s*=\\s*metal\\.current\\s*<\\s*metal\\.storage\\s*\\*\\s*", "\\s*;", "float", 0, 1],
            ["Metal full: fraction of storage", "aiEconomyMgr\\.isMetalFull\\s*=\\s*metal\\.current\\s*>\\s*metal\\.storage\\s*\\*\\s*", "\\s*;", "float", 0, 1],
            ["Early-game energy grace period (minutes)", "if\\s*\\(\\s*ai\\.frame\\s*<\\s*", "\\s*\\*\\s*MINUTE", "integer", 0, null],
            ["Early-game energy stall: fraction of storage", "aiEconomyMgr\\.isEnergyStalling\\s*=\\s*\\(\\s*energy\\.income\\s*<\\s*energy\\.pull\\s*\\)\\s*&&\\s*\\(\\s*energy\\.current\\s*<\\s*energy\\.storage\\s*\\*\\s*", "\\s*\\)", "float", 0, 1],
            ["Late-game energy empty: fraction of storage", "aiEconomyMgr\\.isEnergyEmpty\\s*=\\s*energy\\.current\\s*<\\s*energy\\.storage\\s*\\*\\s*", "\\s*;", "float", 0, 1],
            ["Late-game energy stall: fraction of storage", "aiEconomyMgr\\.isEnergyStalling\\s*=\\s*aiEconomyMgr\\.isEnergyEmpty\\s*\\|\\|\\s*\\(\\s*\\(\\s*energy\\.income\\s*<\\s*energy\\.pull\\s*\\)\\s*&&\\s*\\(\\s*energy\\.current\\s*<\\s*energy\\.storage\\s*\\*\\s*", "\\s*\\)\\s*\\)", "float", 0, 1],
            ["Energy full: fraction of storage", "aiEconomyMgr\\.isEnergyFull\\s*=\\s*energy\\.current\\s*>\\s*energy\\.storage\\s*\\*\\s*", "\\s*;", "float", 0, 1],
            ["Factory assist required: metal fraction", "aiFactoryMgr\\.isAssistRequired\\s*=\\s*\\(\\s*metal\\.current\\s*>\\s*metal\\.storage\\s*\\*\\s*", "\\s*\\)", "float", 0, 1]
        ]);
        scriptSettings(panel, "script/main.as", "Base energy script threshold", [
            ["Heavy energy base-build metal cost", "cdef\\.costM\\s*>=\\s*", "\\s*&&\\s*!cdef\\.IsMobile\\s*\\(", "float", 0, null]
        ]);
        scriptSettings(panel, "script/manager/builder.as", "Base builder script threshold", [
            ["T1/T2 base builder metal cost split", "if\\s*\\(\\s*cdef\\.costM\\s*<\\s*", "\\s*\\)", "float", 0, null]
        ]);
    }
    if (page === "defense") scriptSettings(panel, "script/manager/military.as", "Defense script conditions", [
        ["Defense may start after minutes (or other conditions)", "ai\\.frame\\s*>\\s*", "\\s*\\*\\s*MINUTE", "integer", 0, null],
        ["Defense may start above metal income (or other conditions)", "aiEconomyMgr\\.metal\\.income\\s*>\\s*", "\\s*\\)", "float", 0, null],
        ["Defense may start above enemy mobile threat (or other conditions)", "aiEnemyMgr\\.mobileThreat\\s*>\\s*", "\\s*\\)", "float", 0, null],
        ["Air production enemy-AA threat limit (legacy)", "GetEnemyThreat\\s*\\(\\s*Unit::Role::AA\\.type\\s*\\)\\s*<=\\s*", "\\s*;", "float", 0, null]
    ]);
    panel.append(element("h3", "", page === "placement" ? "More placement settings" : "Explore settings"),
        element("p", "muted", page === "placement"
            ? "The controls above explain land-building spacing. If the file contains water-building rules, they appear below along with settings that help the AI identify lakes and seas."
            : "Open a section to edit its existing values. IDs and unfamiliar fields are shown as written; check your runtime before assuming an effect."));
    const tree = treeNode(file, root, page === "placement" ? "All placement settings" : "All settings", 0, updatePlacement,
        page === "placement" ? placementInfo : null);
    panel.append(tree, element("div", "source-bar", page === "placement"
        ? "Settings file: building placement rules"
        : "Editing: " + file.path)); target.append(panel);
}
function recruitRulesView(panel) {
    const section = element("section", "script-settings");
    section.append(element("h3", "", "Unit reserve & recruitment rules"));
    panel.append(section);
    let model;
    try { model = S.readRecruitRules(state.files); }
    catch (error) { section.append(notice(errorText(error))); return; }
    const {file, rules} = model;
    section.append(element("p", "muted", "Ask a factory to recruit a unit until its active or queued count reaches a target, optionally gated by start time, cooldown, milestone buildings, or enemy investment."),
        element("p", "muted", "These rules live in the profile's factory script and apply independently of the selected configuration layer."));
    const knownIds = [...new Set([...state.unitNames.keys(), ...(state.catalog?.byId.keys() || []),
        ...rules.flatMap(rule => [rule.factory, rule.unit, ...rule.milestones])])];
    if (!knownIds.length) {
        section.append(notice("Load a unit catalog to choose factories and units."));
        return;
    }

    function saveRules(updated) {
        try {
            assign(file, S.writeRecruitRules(state.files, updated));
            message("");
            render();
        } catch (error) { message(errorText(error), true); }
    }

    const presets = element("div", "row");
    const fighterPreset = {
        factory: "armap", unit: "armfig", target: 30, startMinutes: 2,
        cooldownSeconds: 0, yieldNormal: false, requireMetal: false,
        milestones: [], enemyRole: "", enemyCost: 0
    };
    const bomberPreset = {
        factory: "armaap", unit: "armpnix", target: 50, startMinutes: 0,
        cooldownSeconds: 15, yieldNormal: true, requireMetal: true,
        milestones: ["armsilo", "armamd"], enemyRole: "", enemyCost: 0
    };
    presets.append(
        button("Preset: Fighter reserve (30)", () => saveRules([...rules, fighterPreset])),
        button("Preset: Bomber reserve (50)", () => saveRules([...rules, bomberPreset]))
    );
    section.append(presets);

    function ruleCard(rule, index) {
        const card = element("div", "recruit-rule-card");
        let factory = rule?.factory || "", unit = rule?.unit || "";
        const [targetLabel, targetInput] = textInput("Target count", rule?.target ?? 10);
        targetInput.type = "number"; targetInput.min = "1"; targetInput.max = "1000"; targetInput.step = "1";
        const [startLabel, startInput] = textInput("Start after (min)", rule?.startMinutes ?? 0);
        startInput.type = "number"; startInput.min = "0"; startInput.max = "1000"; startInput.step = "1";
        const [cooldownLabel, cooldownInput] = textInput("Cooldown (sec)", rule?.cooldownSeconds ?? 0);
        cooldownInput.type = "number"; cooldownInput.min = "0"; cooldownInput.max = "3600"; cooldownInput.step = "1";
        const yieldLabel = element("label", "option-check");
        const yieldInput = element("input");
        yieldInput.type = "checkbox"; yieldInput.checked = Boolean(rule?.yieldNormal);
        describeControl(yieldInput, "Skip the next eligible special order after each one placed, giving the factory's normal rules a chance to run. The group replenishes more slowly.");
        yieldLabel.append(yieldInput, document.createTextNode("Yield alternate turns"));
        const metalLabel = element("label", "option-check");
        const metalInput = element("input");
        metalInput.type = "checkbox"; metalInput.checked = Boolean(rule?.requireMetal);
        describeControl(metalInput, "Wait until the AI has enough stored metal to pay for a unit. This can delay recruitment when resources are tight.");
        metalLabel.append(metalInput, document.createTextNode("Require stored metal"));
        const [milestonesLabel, milestonesInput] = textInput("Milestone buildings (optional IDs)",
            rule?.milestones?.join(", ") || "", "e.g. armsilo, armamd");
        const [enemyRoleLabel, enemyRoleInput] = textInput("Enemy role gate (optional)",
            rule?.enemyRole || "", "e.g. air");
        const [enemyCostLabel, enemyCostInput] = textInput("Min enemy metal cost",
            rule?.enemyCost ?? 0);
        enemyCostInput.type = "number"; enemyCostInput.min = "0"; enemyCostInput.step = "any";
        const unitChoices = ["", ...knownIds];

        const top = element("div", "row");
        top.append(
            unitPicker("Factory", unitChoices, factory, value => { factory = value; }, undefined,
                "Choose the factory that receives the recruitment request. It must be able to build the selected unit."),
            unitPicker("Unit to recruit", unitChoices, unit, value => { unit = value; }),
            targetLabel, startLabel, cooldownLabel
        );
        const gates = element("div", "row");
        gates.append(milestonesLabel, enemyRoleLabel, enemyCostLabel);
        const checks = element("div", "row");
        checks.append(yieldLabel, metalLabel);
        const actions = element("div", "row");
        actions.append(button(rule ? "Update recruitment rule" : "Add recruitment rule", () => {
            const milestones = milestonesInput.value.split(/[\s,]+/).map(item => item.trim()).filter(Boolean);
            const entry = {
                factory, unit,
                target: targetInput.valueAsNumber,
                startMinutes: startInput.valueAsNumber,
                cooldownSeconds: cooldownInput.valueAsNumber,
                yieldNormal: yieldInput.checked,
                requireMetal: metalInput.checked,
                milestones,
                enemyRole: enemyRoleInput.value.trim(),
                enemyCost: enemyRoleInput.value.trim() ? enemyCostInput.valueAsNumber : 0
            };
            saveRules(rule ? rules.map((existing, i) => i === index ? entry : existing) : [...rules, entry]);
        }));
        if (rule) actions.append(button("Remove recruitment rule", () => saveRules(rules.filter((_, i) => i !== index))));
        card.append(top, gates, checks, actions);
        return card;
    }

    rules.forEach((rule, index) => section.append(ruleCard(rule, index)));
    section.append(ruleCard());
}
function initLayersView(panel) {
    let model;
    try { model = S.readInitLayers(state.files); }
    catch (error) { panel.append(notice(errorText(error))); return; }
    const availableLayers = state.files
        .map(f => f.path.replace(/\\/g, "/"))
        .filter(path => /^config\/.+\.json$/i.test(path))
        .map(path => path.slice("config/".length, -".json".length))
        .sort();

    function saveModel(next, listId, focusIndex) {
        try {
            assign(model.file, S.writeInitLayers(state.files, next));
            message("");
            render();
            const list = $(listId);
            const details = list?.closest("details");
            if (details) details.open = true;
            const row = list?.children[focusIndex];
            (row?.querySelector("button:not(:disabled)") || $(`${listId}-add`))?.focus({preventScroll: true});
        } catch (error) { message(errorText(error), true); }
    }

    function layerListSection(listId, title, description, items, allowEmpty, onUpdate) {
        panel.append(element("h3", "", title), element("p", "muted", description));
        const list = element("ol", "layer-order");
        list.id = listId;
        if (!items.length) panel.append(element("p", "muted", "No layers in this branch."));
        const editors = window.StudioEditors;
        const rowControls = editors.orderedRowControls(list, {
            count: items.length,
            canRemove: allowEmpty || items.length > 1,
            move: (source, destination) => onUpdate(editors.moveItem(items, source, destination), destination),
            remove: index => onUpdate(items.filter((_, i) => i !== index), Math.min(index, items.length - 2)),
            tips: {
                up: "Load this file earlier at startup, giving files after it a chance to override its values.",
                down: "Load this file later at startup so it can override settings from earlier files.",
                remove: "Take this file out of this startup list. The file remains in the profile and other branches may still load it."
            }
        });
        items.forEach((name, index) => {
            const row = element("li", "layer-order-item");
            row.append(rowControls(row, index, `${name} at position ${index + 1}`),
                element("span", "grow", `${name} (config/${name}.json)`));
            list.append(row);
        });
        panel.append(list);
        const candidates = availableLayers.filter(name => !items.includes(name));
        if (candidates.length) {
            const row = element("div", "row");
            const picker = element("select");
            picker.id = `${listId}-add`;
            picker.setAttribute("aria-label", `Layer to add to ${title}`);
            describeControl(picker, "Choose a settings file to load at the end of this startup list.");
            selectOptions(picker, candidates.map(name => [name, `config/${name}.json`]), candidates[0]);
            row.append(picker, button("Add layer", () => onUpdate([...items, picker.value], items.length)));
            panel.append(row);
        }
    }

    const baseListId = "startup-layers-base";
    layerListSection(
        baseListId,
        "Base configuration layers",
        "Loaded in order at startup. Later layers override earlier values.",
        model.base,
        false,
        (nextBase, index) => saveModel({base: nextBase, branches: model.branches}, baseListId, index)
    );
    for (const [branchIndex, branch] of model.branches.entries()) {
        const listId = `startup-layers-branch-${branchIndex}`;
        layerListSection(
            listId,
            `Conditional branch · ${branch.label}`,
            `Appended when game option "${branch.option}" is enabled.`,
            branch.layers,
            true,
            (nextLayers, index) => saveModel({
                base: model.base,
                branches: model.branches.map(item => item.option === branch.option ? {...item, layers: nextLayers} : item)
            }, listId, index)
        );
    }
    panel.append(element("p", "muted", "Startup script: " + model.file.path));
}
function resolveIncludeTarget(currentPath, includeName) {
    const parts = currentPath.replace(/\\/g, "/").split("/").slice(0, -1);
    for (const part of includeName.split("/")) {
        if (!part || part === ".") continue;
        if (part === "..") {
            if (!parts.length) return null;
            parts.pop();
        } else parts.push(part);
    }
    return find(parts.join("/"));
}
function focusSourceLine(textarea, line) {
    const lines = textarea.value.split("\n");
    const idx = Math.max(0, Math.min(line - 1, lines.length - 1));
    const offset = lines.slice(0, idx).reduce((total, text) => total + text.length + 1, 0);
    const end = offset + (lines[idx]?.length || 0);
    textarea.focus();
    textarea.setSelectionRange(offset, end);
}
function advanced(target) {
    const panel = element("div", "panel");
    catalogControls(panel);
    if (!state.files.length) { panel.append(notice("No files in this profile.", true)); target.append(panel); return; }
    if (!state.files.some(f => f.path === state.file)) state.file = state.files[0].path;
    panel.append(dropdown("Profile file", state.files.map(f => [f.path, baselineLabel(f, f.path)]), state.file, value => {state.file = value; render();}));
    const file = find(state.file);
    panel.append(notice("Source editing is an escape hatch for custom behavior. JSON syntax is checked before saving; scripts require an engine smoke test."));
    if (file.path.endsWith(".json")) {
        try { panel.append(treeNode(file, parse(file), "Visual configuration tree")); }
        catch (error) { panel.append(notice("Cannot show visual tree: " + errorText(error), true)); }
    }
    let sourceTextarea = null;
    if (file.path.endsWith(".as")) {
        try {
            const resolvedInit = S.resolve(state.files, "script/init.as");
            if (resolvedInit && resolvedInit.file.path === file.path) {
                const initDetails = element("details", "script-inspector");
                initDetails.open = true;
                initDetails.append(element("summary", "", "Startup configuration layers"));
                const initBody = element("div", "tree-body");
                initLayersView(initBody);
                initDetails.append(initBody);
                panel.append(initDetails);
            }
        } catch (_) { /* Unavailable init.as structure is handled by source editing. */ }
        try {
            const inspected = S.inspectScript(file.text);
            if (inspected.constants.length) {
                const details = element("details", "script-inspector");
                details.open = true;
                details.append(element("summary", "", `Adjustable script constants (${inspected.constants.length})`));
                const body = element("div", "tree-body");
                for (const item of inspected.constants) {
                    const row = element("div", "tree-field"), label = element("label");
                    const title = item.meta?.label || (item.namespace ? `${item.namespace}::${item.name}` : item.name);
                    label.append(element("div", "", title));
                    if (item.meta?.description) label.append(element("div", "muted", item.meta.description));
                    label.append(element("div", "path", `${item.type}${item.unit ? " × " + item.unit : ""} · line ${item.line}`));
                    const input = element("input");
                    const id = "script-const-" + Math.random().toString(36).slice(2);
                    input.id = id;
                    label.htmlFor = id;
                    input.setAttribute("aria-label", title);
                    describeControl(input, item.meta?.description ||
                        `Change the stored value of ${item.name}${item.unit ? ` in ${item.unit.toLowerCase()} units` : ""}. Other expressions that use this constant will use the new value.`);
                    if (item.type === "bool") {
                        input.type = "checkbox";
                        input.checked = item.value;
                    } else if (item.type === "string") {
                        input.type = "text";
                        input.value = item.value;
                    } else {
                        input.type = "number";
                        input.step = (item.type === "int" || item.type === "uint") ? "1" : "any";
                        if (item.meta?.min !== undefined) input.min = String(item.meta.min);
                        else if (item.type === "uint") input.min = "0";
                        if (item.meta?.max !== undefined) input.max = String(item.meta.max);
                        input.value = item.value;
                    }
                    input.addEventListener("change", () => {
                        try {
                            const current = S.inspectScript(file.text).constants.find(candidate =>
                                candidate.namespace === item.namespace && candidate.name === item.name && candidate.type === item.type);
                            if (!current) throw Error("This constant is no longer matched in the script.");
                            const rawValue = item.type === "bool" ? input.checked : input.value;
                            const next = S.patchScriptLiteral(file.text, current, rawValue);
                            assign(file, next);
                            message("");
                        } catch (error) {
                            message(errorText(error), true);
                            try {
                                const refreshed = S.inspectScript(file.text).constants.find(candidate =>
                                    candidate.namespace === item.namespace && candidate.name === item.name && candidate.type === item.type);
                                if (refreshed) {
                                    if (item.type === "bool") input.checked = refreshed.value;
                                    else input.value = refreshed.value;
                                }
                            } catch (_) { /* Keep current input when script has syntax errors. */ }
                        }
                    });
                    const inElmos = input.type === "number" && /^elmos?$/i.test(item.unit || item.meta?.unit || "");
                    row.append(label, inElmos ? StudioTips.distance(input) : input);
                    body.append(row);
                }
                details.append(body);
                panel.append(details);
            }
            if (inspected.includes.length || inspected.hooks.length) {
                const structure = element("details", "script-inspector");
                structure.append(element("summary", "", "Script structure (includes & hooks)"));
                const body = element("div", "tree-body");
                if (inspected.includes.length) {
                    body.append(element("h3", "", "Included scripts"));
                    const chipList = element("div", "script-chip-list");
                    for (const inc of inspected.includes) {
                        const targetFile = resolveIncludeTarget(file.path, inc.name);
                        chipList.append(button(inc.name, () => {
                            if (targetFile) { state.file = targetFile.path; render(); }
                            else if (sourceTextarea) focusSourceLine(sourceTextarea, inc.line);
                        }, "action", targetFile ? "Open the script that this file includes. Edits to it can affect any script that includes it." :
                            "Jump to the line that includes this script. The included file is unavailable in the current profile."));
                    }
                    body.append(chipList);
                }
                if (inspected.hooks.length) {
                    body.append(element("h3", "", "BARb callbacks & hooks"));
                    const hookList = element("div", "script-hook-list");
                    for (const hook of inspected.hooks) {
                        const title = `${hook.namespace ? hook.namespace + "::" : ""}${hook.name} · line ${hook.line}`;
                        hookList.append(button(title, () => {
                            if (sourceTextarea) focusSourceLine(sourceTextarea, hook.line);
                        }, "action", "Jump to this function in the source. The game can call it in response to an event."));
                    }
                    body.append(hookList);
                }
                structure.append(body);
                panel.append(structure);
            }
        } catch (error) {
            panel.append(notice("Cannot inspect script structure: " + errorText(error), true));
        }
    }
    const label = element("label", "field", "Source"), textarea = element("textarea");
    sourceTextarea = textarea;
    describeControl(textarea, "Edit this file directly. Check syntax before saving, especially for custom settings the visual editors cannot interpret.");
    textarea.value = file.text; textarea.spellcheck = false; textarea.dataset.source = "true";
    textarea.addEventListener("input", () => assign(file, textarea.value)); label.append(textarea);
    panel.append(label, element("div", "source-bar", "Changes are saved to this profile only. Unknown content is not rewritten."));
    target.append(panel);
}
function showMatchLogs(runId) {
    const sources = [["infolog.txt", "Engine log"], ["stdout.txt", "Console output"], ["result.json", "Result JSON"]];
    const viewer = window.StudioLogs.createViewer({
        runId, sources,
        fetchPage: (file, offset, signal) =>
            api("/api/match/logs?" + new URLSearchParams({run_id: runId, file, offset}), undefined, signal),
    });
    const dialog = $("dialog");
    showDialog(`Match logs · ${runId}`, viewer.element);
    dialog.classList.add("viewer");
    dialog.addEventListener("close", () => { viewer.destroy(); dialog.classList.remove("viewer"); }, {once: true});
    viewer.start();
}

function matchTelemetryView(telemetry) {
    const card = element("div", "tree-body");
    const frame = telemetry.end_frame;
    const timeLabel = telemetry.end_frame_source === "last_log_frame" ? "Last logged game time" : "Game time";
    const clock = frame == null ? "Game time unavailable" : `${timeLabel} ${telemetry.duration} · frame ${frame}`;
    card.append(element("p", "muted", `${clock} · AI script errors ${telemetry.ai_script_errors}`));
    for (const team of [...(telemetry.teams || []), telemetry.unassigned_ai].filter(Boolean)) {
        const items = [
            ["Profile loaded", team.profile_loaded], ["Script", team.script_path], ["Factory", team.factory],
            ["Opener", team.opener], ["Factory switches", team.factory_switches?.join(", ")],
            ["AI script errors", team.ai_script_errors || null],
            ["AI script warnings", team.ai_script_warnings || null],
            ...Object.entries(team.stats || {}).map(([name, amount]) => [
                name.replaceAll("_", " ").replace(/^./, char => char.toUpperCase()),
                /^(metal|energy|damage)(_|$)/.test(name) ? formatGameTotal(amount) : amount,
                true,
            ]),
        ].filter(([, value]) => value !== null && value !== undefined && value !== "");
        const details = element("details"), body = element("div", "tree-body");
        if (team.team === undefined && !items.length) continue;
        const title = team.team === undefined ? "AI events without a team" :
            `Side ${team.side} · Team ${team.team} · ${team.ai} · ${team.faction}`;
        details.append(element("summary", "", title));
        for (const [label, value, numeric] of items) {
            const line = element("p", "", `${label} · `);
            line.append(element("span", numeric || typeof value === "number" ? "game-number" : "", value));
            body.append(line);
        }
        if (!items.length) body.append(element("p", "muted", "This team emitted no recognized telemetry."));
        details.append(body);
        card.append(details);
    }
    return card;
}

const trackedGameStatuses = {
    queued: "Queued", starting: "Starting", smoke: "Smoke test", running: "Running",
    stopping: "Stopping", finalizing: "Processing result", completed: "Completed", draw: "Draw",
    timeout: "Timed out", failed: "Failed", cancelled: "Cancelled", not_run: "Not run",
};
const trackedGameActive = new Set(["starting", "smoke", "running", "stopping", "finalizing"]);
const matchComparisonMetrics = [
    ["damage_dealt", "Damage dealt"], ["metal_produced", "Metal produced"],
    ["energy_produced", "Energy produced"], ["units_killed", "Units killed"],
    ["units_produced", "Units produced"],
];
const matchStatFormat = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
const gameThousandsFormat = new Intl.NumberFormat(undefined, {maximumFractionDigits: 0});
let matchTracker = null;

function formatStorageBytes(bytes) {
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let value = bytes, unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
        value /= 1024;
        unit++;
    }
    return `${value.toLocaleString(undefined, {maximumFractionDigits: 1})} ${units[unit]}`;
}

function trackerClock(seconds) {
    if (!Number.isFinite(seconds)) return "—";
    const value = Math.max(0, Math.round(seconds));
    const hours = Math.floor(value / 3600);
    const minutes = Math.floor(value / 60) % 60;
    const padded = part => String(part).padStart(2, "0");
    return hours ? `${hours}:${padded(minutes)}:${padded(value % 60)}` : `${minutes}:${padded(value % 60)}`;
}

function formatGameTotal(value) {
    return Number.isFinite(value) ? gameThousandsFormat.format(value / 1000) + "k" : "—";
}

function matchupLine(label, marker = "") {
    const line = element("div", "game-matchup-line");
    if (marker) {
        const dot = element("span", `game-outcome-dot outcome-${marker.toLowerCase()}`);
        dot.setAttribute("role", "img");
        dot.setAttribute("aria-label", marker);
        dot.title = marker;
        line.append(dot);
    }
    const name = element("span", "", label);
    name.title = label;
    line.append(name);
    return line;
}

function liveBalance(label, values) {
    const [first, second] = values;
    const known = values.every(Number.isFinite);
    const total = known ? Math.max(0, first) + Math.max(0, second) : 0;
    const share = total > 0 ? Math.round(100 * Math.max(0, first) / total) : null;
    const row = element("div", "live-game-balance");
    row.append(element("span", "live-game-metric-label", label));
    const meter = element("div", "live-game-split");
    if (share !== null) {
        meter.classList.add("has-values");
        meter.style.setProperty("--first-share", share + "%");
    }
    meter.setAttribute("role", "img");
    const describe = side => `Side ${side + 1} ${formatGameTotal(values[side])}`;
    meter.setAttribute("aria-label", `${label}, ${describe(0)}, ${describe(1)}`);
    meter.title = `${describe(0)} · ${describe(1)}`;
    const noShare = known ? formatGameTotal(0) : "—";
    row.append(element("span", "live-game-share", share === null ? noShare : `${share}%`),
        meter, element("span", "live-game-share", share === null ? noShare : `${100 - share}%`));
    return row;
}

function renderLiveGames(container, games) {
    if (!container) return;
    container.hidden = !games.length;
    if (!games.length) return;
    if (!container.firstChild) {
        const wrap = element("div", "table-wrap");
        const table = element("table", "live-game-table");
        table.setAttribute("aria-label", "Games in progress");
        table.setAttribute("aria-live", "off");
        const header = table.createTHead().insertRow();
        for (const title of ["Game", "Matchup", "Side 1 / Side 2 balance", "Game time / limit"]) {
            const column = element("th", "", title);
            column.scope = "col";
            header.append(column);
        }
        table.createTBody();
        wrap.append(table);
        container.liveGrid = gridTable(table, wrap, "games in progress", {rows: () => container.liveRows || []});
        container.append(element("h3", "", "Games in progress"), container.liveGrid.shell);
    }
    const body = container.querySelector("tbody");
    body.replaceChildren();
    container.liveRows = [];
    for (const game of games) {
        const row = body.insertRow();
        const title = element("th", "live-game-title", "Game ");
        title.scope = "row";
        title.append(element("span", "game-number", game.index), element("div", "muted", game.map));
        const matchup = element("td", "game-matchup");
        matchup.append(matchupLine(game.side1), matchupLine(game.side2));
        matchup.children[0].classList.add("live-side-one");
        matchup.children[1].classList.add("live-side-two");
        const balance = element("td", "live-game-balances");
        const totals = game.live?.side_totals || [{}, {}];
        balance.append(liveBalance("Resources", totals.map(side => side.resources)),
            liveBalance("Damage", totals.map(side => side.damage)));
        const time = element("td", "live-game-clock");
        const elapsed = game.live?.simulated_seconds;
        time.append(element("strong", "", `${trackerClock(elapsed)} / ${trackerClock(game.limit)}`));
        const meter = element("progress", "live-game-time");
        meter.max = game.limit || 1;
        meter.value = Math.min(meter.max, elapsed ?? 0);
        meter.setAttribute("aria-label", `Game ${game.index} time against limit`);
        const phase = trackedGameStatuses[game.state] || game.state;
        const wall = element("div", "muted", `${phase} · `);
        wall.append(element("span", "game-number", trackerClock(game.elapsed_seconds)), " wall");
        time.append(meter, wall);
        row.append(title, matchup, balance, time);
        gridData(row, {0: game.index, 2: gridCombined(totals, "resources"), 3: elapsed});
        container.liveRows.push(row);
    }
    container.liveGrid.update();
}

function renderLiveTests(container, snapshot) {
    const active = snapshot?.operation === "match"
        ? (snapshot.games || []).filter(game => trackedGameActive.has(game.state)) : [];
    renderLiveGames(container, active.map(game => ({
        ...game, index: game.game_index, limit: game.game_time_limit_seconds,
        side1: game.players.filter(player => player.ally === 0).map(trackedProfile).join(", "),
        side2: game.players.filter(player => player.ally === 1).map(trackedProfile).join(", "),
    })));
}

function trackedProfile(player) {
    return `${player.name || player.short_name} ${player.version} · ${player.profile || "Default"}`;
}

function matchComparison(game) {
    const telemetry = game.telemetry?.teams || [];
    const sides = [0, 1].map(ally => game.players.flatMap((player, team) =>
        player.ally === ally ? [telemetry.find(row => row.team === team && row.side === ally + 1)?.stats] : []));
    const compute = (teams, metric) => teams.length && teams.every(stats => Number.isFinite(metric(stats)))
        ? teams.reduce((sum, stats) => sum + metric(stats), 0) : null;
    const metrics = [
        ["Total resources", stats => stats?.metal_produced + stats?.energy_produced / 60, formatGameTotal],
        ...matchComparisonMetrics.map(([key, label]) => [
            label, stats => stats?.[key],
            key.startsWith("units_") ? value => matchStatFormat.format(value) : formatGameTotal,
        ]),
    ];
    return metrics.flatMap(([label, metric, format]) => {
        const totals = sides.map(teams => compute(teams, metric));
        return totals.some(total => total !== null) ? [[label, format, ...totals]] : [];
    });
}

function trackedGameDetails(body, game) {
    const comparison = game.logs?.run_id?.startsWith("smoke-") ? [] : matchComparison(game);
    if (comparison.length) {
        const wrap = element("div", "table-wrap");
        const table = element("table", "match-comparison");
        table.setAttribute("aria-label", "Team totals by side");
        const head = element("tr");
        for (const label of ["Metric", "Side 1 total", "Side 2 total"]) {
            const column = element("th", "", label);
            column.scope = "col";
            head.append(column);
        }
        const thead = element("thead"), tbody = element("tbody");
        thead.append(head);
        for (const [label, format, first, second] of comparison) {
            const row = element("tr");
            const metric = element("th", "", label);
            metric.scope = "row";
            row.append(metric);
            for (const [value, other] of [[first, second], [second, first]]) {
                const cell = element("td");
                cell.append(element("span", "game-number", value === null ? "—" : format(value)));
                if (value !== null && other !== null && value > other) {
                    cell.append(element("span", "match-stat-lead", "Higher"));
                }
                row.append(cell);
            }
            gridData(row, {1: first, 2: second});
            tbody.append(row);
        }
        table.append(thead, tbody);
        wrap.append(table);
        body.append(gridTable(table, wrap, "team totals").shell);
    } else {
        body.append(element("p", "muted", "Match statistics unavailable for this game."));
    }
    if (game.telemetry) {
        const details = element("details");
        details.append(element("summary", "", "Team telemetry"), matchTelemetryView(game.telemetry));
        body.append(details);
    }
    if (game.summary) {
        const report = element("details");
        report.append(element("summary", "", "Engine report"), element("pre", "match-engine-report", game.summary));
        body.append(report);
    }
    const match = game.logs?.run_id?.startsWith("match-") ? game.logs.run_id : "";
    const smoke = game.logs?.smoke_run_id || (game.logs?.run_id?.startsWith("smoke-") ? game.logs.run_id : "");
    if (match || smoke) {
        const actions = element("div", "row");
        if (match) actions.append(matchLogButton(match, "View match logs"));
        if (smoke) actions.append(matchLogButton(smoke, "View smoke logs"));
        body.append(actions);
    }
    for (const replay of game.logs?.replays || []) {
        const {directory, run_id} = game.logs;
        if (!directory) continue;
        const separator = directory.includes("\\") ? "\\" : "/";
        const path = [directory, ...replay.path.split("/")].join(separator);
        const actions = element("div", "row");
        actions.append(button("Copy replay path", async () => {
            try { await navigator.clipboard.writeText(path); message("Replay path copied."); }
            catch (error) { message(errorText(error), true); }
        }));
        if (state.settings) actions.append(copyReplayButton(run_id, replay.path));
        body.append(element("p", "path", path), actions);
    }
}

function renderMatchTracker(container, snapshot) {
    if (!container) return;
    const games = snapshot?.operation === "match" && snapshot.games;
    container.hidden = !games?.length;
    if (container.hidden) {
        if (matchTracker?.id !== snapshot?.id) matchTracker = null;
        container.replaceChildren();
        return;
    }
    if (matchTracker?.id !== snapshot.id) {
        const section = element("section", "match-tracker");
        const wrap = element("div", "table-wrap");
        const table = element("table", "match-tracker-table");
        table.setAttribute("aria-label", "Test runs");
        const thead = element("thead"), head = element("tr"), tbody = element("tbody");
        for (const label of ["Game", "PID", "Status", "Run time", "Profiles under test", "Winner", "Details"]) {
            const column = element("th", "", label);
            column.scope = "col";
            head.append(column);
        }
        thead.append(head);
        table.append(thead, tbody);
        wrap.append(table);
        const toolbar = element("div", "match-tracker-toolbar");
        const filter = dropdown("Show games", [["all", "All games"], ["pending", "Active and queued"],
            ["finished", "Finished"]], "all", () => renderMatchTracker(section.parentNode, state.match.snapshot));
        toolbar.append(element("h3", "", "Test runs"), filter);
        const rows = new Map();
        const grid = gridTable(table, wrap, "test runs", {
            rows: () => [...rows.values()].map(entry => entry.row),
            eligible: row => row.matchesRunFilter,
            follows: row => row.detailRow,
            actions: [6],
        });
        section.append(toolbar, grid.shell);
        matchTracker = {id: snapshot.id, section, tbody, rows, grid, filter: filter.querySelector("select")};
    }
    const {section, tbody, rows, filter} = matchTracker;
    if (section.parentNode !== container) container.replaceChildren(section);
    for (const game of games) {
        const index = game.game_index;
        const players = [0, 1].map(ally => game.players.filter(player => player.ally === ally));
        if (!rows.has(index)) {
            const row = element("tr");
            const title = element("th", "match-tracker-game", `Game ${index}`);
            title.scope = "row";
            title.append(element("div", "muted", game.map), element("div", "muted", game.game));
            if (game.batch_size > 1) {
                const leg = `Series game ${game.batch_game}/${game.batch_size}`;
                title.append(element("div", "muted", game.swapped ? `${leg} · Sides swapped` : leg));
            }
            const pid = element("td", "match-tracker-number"), status = element("span");
            const statusCell = element("td");
            statusCell.append(status);
            const elapsed = element("td", "match-tracker-number");
            const profiles = element("td", "match-tracker-profiles");
            players.forEach((roster, side) => {
                const group = element("div", "match-tracker-side");
                group.append(element("strong", "", `Side ${side + 1}`));
                for (const player of roster) {
                    group.append(element("div", "", `${trackedProfile(player)} · ${player.faction}`));
                }
                profiles.append(group);
            });
            const winner = element("td", "match-tracker-winner", "—"), control = element("td");
            const cancel = button("Cancel", async () => {
                const current = state.match.snapshot;
                cancel.disabled = true;
                try {
                    const response = await api("/api/match/cancel-game", {id: snapshot.id, game_index: index});
                    if (state.match.snapshot === current) {
                        state.match.snapshot = response;
                        updateMatchStatus();
                    }
                    if (state.match.snapshot?.id === response.id) pollMatch(true);
                } catch (error) { message(errorText(error), true); }
                finally { cancel.disabled = false; }
            });
            cancel.setAttribute("aria-label", `Cancel game ${index}`);
            control.append(cancel);
            const detailRow = element("tr", "match-tracker-detail-row");
            detailRow.hidden = true;
            const detailCell = element("td", "match-tracker-detail");
            detailCell.colSpan = 7;
            detailCell.id = `match-tracker-game-${index}`;
            detailRow.append(detailCell);
            row.append(title, pid, statusCell, elapsed, profiles, winner, control);
            row.detailRow = detailRow;
            tbody.append(row, detailRow);
            rows.set(index, {row, pid, status, elapsed, winner, control, cancel, detailRow, detailCell, detailed: false});
        }
        const row = rows.get(index);
        const pending = game.state === "queued" || trackedGameActive.has(game.state);
        row.row.matchesRunFilter = filter.value === "pending" ? pending : filter.value !== "finished" || !pending;
        gridData(row.row, {0: index, 1: game.pid, 3: game.elapsed_seconds});
        const statusLabel = trackedGameStatuses[game.state] || game.state;
        if (row.status.textContent !== statusLabel) {
            row.status.textContent = statusLabel;
            row.status.className = `match-tracker-status status-${game.state}`;
        }
        const pid = String(game.pid ?? "—"), elapsed = trackerClock(game.elapsed_seconds);
        if (row.pid.textContent !== pid) row.pid.textContent = pid;
        if (row.elapsed.textContent !== elapsed) row.elapsed.textContent = elapsed;
        row.cancel.hidden = game.state !== "queued" &&
            (!trackedGameActive.has(game.state) || ["stopping", "finalizing"].includes(game.state));
        if (game.summary !== undefined && !row.detailed) {
            row.detailed = true;
            if (game.winner_side) {
                row.winner.replaceChildren(element("strong", "", `Side ${game.winner_side}`));
                for (const player of players[game.winner_side - 1]) {
                    row.winner.append(element("div", "", trackedProfile(player)));
                }
            } else {
                row.winner.textContent = game.state === "draw" ? "Draw" : "—";
            }
            const toggle = button("", () => {
                if (matchTracker.autoExpanded === setExpanded) matchTracker.autoExpanded = null;
                setExpanded(row.detailRow.hidden);
            });
            const setExpanded = expanded => {
                row.detailRow.hidden = !expanded;
                toggle.textContent = expanded ? "Hide" : "Show";
                toggle.setAttribute("aria-expanded", String(expanded));
                toggle.setAttribute("aria-label", `${toggle.textContent} details for game ${index}`);
            };
            toggle.setAttribute("aria-controls", row.detailCell.id);
            describeControl(toggle, "Show or hide this game's report, statistics, replay actions, and log links when available.");
            trackedGameDetails(row.detailCell, game);
            row.control.append(toggle);
            setExpanded(false);
            if (game.elapsed_seconds != null) {
                matchTracker.autoExpanded?.(false);
                matchTracker.autoExpanded = setExpanded;
                setExpanded(true);
            }
        }
    }
    matchTracker.grid.update();
}

function matchLogButton(runId, label = "View logs") {
    if (typeof runId === "string" && /^(?:match|smoke)-[A-Za-z0-9_-]+$/.test(runId)) {
        return button(label, () => showMatchLogs(runId), "action",
            "Open the log for this run to search messages and inspect warnings, errors, or a crash.");
    }
    return element("span", "muted", "—");
}

function copyReplayButton(runId, replayPath, {inlineFeedback = false, label = "Copy to BAR demos"} = {}) {
    const wrap = inlineFeedback ? element("div", "replay-copy-control") : null;
    const feedback = inlineFeedback ? element("div", "muted") : null;
    if (feedback) {
        feedback.setAttribute("role", "status");
        feedback.hidden = true;
    }
    const control = button(label, async event => {
        const action = event.currentTarget;
        action.disabled = true;
        if (feedback) {
            feedback.hidden = true;
            feedback.className = "muted";
            feedback.textContent = "";
        }
        try {
            const result = await api("/api/match/replay/copy", {run_id: runId, path: replayPath});
            message("Replay copied to " + result.path);
            if (feedback) {
                feedback.textContent = "Copied to BAR demos";
                feedback.title = result.path;
                feedback.hidden = false;
            }
        } catch (error) {
            const text = errorText(error);
            message(text, true);
            if (feedback) {
                feedback.className = "inline-error";
                feedback.textContent = text;
                feedback.hidden = false;
            }
        } finally {
            action.disabled = !state.settings;
        }
    }, "action", "Copy the recorded replay into BAR's demos folder so the replay can appear in BAR.");
    if (!state.settings) {
        control.disabled = true;
        control.title = "Save a BAR installation in AI install / remove before copying a replay.";
    }
    if (!wrap) return control;
    wrap.append(control, feedback);
    return wrap;
}

function renderSeriesScoreboard(container, scores = []) {
    if (!container) return;
    container.hidden = !scores.length;
    const key = JSON.stringify(scores);
    if (container.dataset.scores === key) return;
    container.dataset.scores = key;
    container.replaceChildren();
    for (const series of scores) {
        const {completed_games: completed, total_games: total, first_game, last_game, side1_wins, side2_wins} = series;
        const pct = wins => completed ? `${Math.round((wins / completed) * 100)}%` : "0%";
        const range = first_game === last_game ? `Game ${first_game}` : `Games ${first_game}–${last_game}`;
        const heading = `Benchmark series · ${range} · ${completed}/${total} games finished`;
        const grid = element("div", "scoreboard");
        const side = series.swap_sides ? "Original side" : "Side";
        for (const [label, value] of [
            [`${side} 1 wins`, `${side1_wins} (${pct(side1_wins)})`],
            [`${side} 2 wins`, `${side2_wins} (${pct(side2_wins)})`],
            ["Draws", String(series.draws)],
            ["Timeouts", String(series.timeouts)],
            ["Failures", String(series.failures)],
            ["Cancelled", String(series.cancelled)],
        ]) {
            const card = element("div", "score-card");
            card.append(element("small", "", label), element("div", "score-value", value));
            grid.append(card);
        }
        container.append(element("h3", "", heading), grid);
    }
}
function updateMatchHistoryStorageSummary() {
    const summary = $("match-history-storage");
    if (!summary) return;
    if (state.match.historyError) {
        summary.textContent = "";
        return;
    }
    const runs = state.match.historyTotalRuns || 0;
    const bytes = state.match.historyTotalBytes || 0;
    summary.textContent = `${runs} ${runs === 1 ? "run" : "runs"} · ${formatStorageBytes(bytes)} on disk`;
}
function updateMatchHistoryDeleteControls() {
    const deleteAll = $("match-history-delete-all");
    const m = state.match;
    const entries = m.history || [];
    const hasFilters = Object.values(m.historyFilters || {}).some(value => value && value.trim());
    if (deleteAll) {
        deleteAll.disabled = !!m.deletingHistory || (!entries.length && m.historyOffset === 0 && !hasFilters && !(m.historyTotalRuns > 0));
    }
    for (const btn of document.querySelectorAll("#match-history-body button.history-delete-entry")) {
        btn.disabled = !!m.deletingHistory || btn.dataset.missingId === "true";
    }
}
async function deleteMatchHistory({id = null, all = false, bytes = 0} = {}) {
    const m = state.match;
    if (m.deletingHistory) return;
    const feedback = $("match-history-delete-feedback");
    const setFeedback = (text, isError = false) => {
        if (!feedback) return;
        feedback.className = isError ? "inline-error" : "muted";
        feedback.textContent = text;
    };
    if (all && isMatchActive(m.snapshot) && ["match", "experiment"].includes(m.snapshot?.operation)) {
        setFeedback("Wait for the current match or experiment to finish before deleting all match history.", true);
        return;
    }
    if (!all && !id) return;
    const sizeNote = all
        ? (m.historyTotalBytes > 0 ? ` (${formatStorageBytes(m.historyTotalBytes)})` : "")
        : (bytes > 0 ? ` (${formatStorageBytes(bytes)})` : "");
    const promptText = all
        ? `Permanently delete all match history entries, their saved logs and replays, and all recorded telemetry traces${sizeNote}, including entries on other pages and local BAR traces?`
        : `Permanently delete this match history entry and its saved logs and replays${sizeNote}?`;
    if (!confirm(promptText)) return;
    m.deletingHistory = true;
    updateMatchHistoryDeleteControls();
    setFeedback("Deleting match history…");
    try {
        const result = await api("/api/match/history/delete", all ? {all: true} : {id});
        let traceRemoved = 0;
        const failures = Array.isArray(result.failed) ? [...result.failed] : [];
        if (all) {
            try {
                const traceRes = await api("/api/telemetry/trace/delete", {all: true});
                traceRemoved = typeof traceRes.removed_count === "number" ? traceRes.removed_count : 0;
                if (Array.isArray(traceRes.failed)) {
                    failures.push(...traceRes.failed);
                }
            } catch (traceErr) {
                failures.push({id: "recorded-traces", error: errorText(traceErr)});
            }
        }
        await loadMatchHistory(all ? 0 : m.historyOffset);
        window.StudioTelemetry?.refreshRecordedTraces?.().catch(() => {});
        if (failures.length) {
            const detail = failures.map(item => `${item.id}: ${item.error}`).join(" ");
            setFeedback(`Could not delete some artifacts. ${detail}`, true);
        } else {
            const count = typeof result.removed === "number" ? result.removed : 1;
            const traceNote = traceRemoved > 0
                ? ` and ${traceRemoved} recorded telemetry ${traceRemoved === 1 ? "trace" : "traces"}`
                : "";
            setFeedback(all
                ? `Deleted ${count} match history ${count === 1 ? "entry" : "entries"}${traceNote} and associated artifacts.`
                : "Match history entry and associated artifacts deleted.");
        }
    } catch (error) {
        setFeedback("Could not delete match history. " + errorText(error), true);
    } finally {
        m.deletingHistory = false;
        updateMatchHistoryDeleteControls();
    }
}
function showMatchHistoryDetails(entry, {when, mapLabel, matchupInfo, outcomeInfo}) {
    const content = element("div", "match-history-details");
    const metaParts = [when, mapLabel];
    if (entry.engine) metaParts.push(entry.engine);
    if (entry.game) metaParts.push(entry.game);
    if (typeof entry.simulated_seconds === "number") {
        let timing = trackerClock(entry.simulated_seconds);
        if (typeof entry.elapsed_seconds === "number") timing += ` (${trackerClock(entry.elapsed_seconds)} wall)`;
        metaParts.push(timing);
    } else if (typeof entry.elapsed_seconds === "number") {
        metaParts.push(`${trackerClock(entry.elapsed_seconds)} wall`);
    }
    content.append(element("p", "muted", metaParts.filter(Boolean).join(" · ")));

    const outcomeRow = element("div", "history-details-outcome");
    const outcomeBadge = element("span", `history-outcome-badge outcome-${outcomeInfo.tone}`, outcomeInfo.label);
    if (outcomeInfo.title) outcomeBadge.title = outcomeInfo.title;
    outcomeRow.append(outcomeBadge);
    if (outcomeInfo.sublabel) outcomeRow.append(element("span", "muted", outcomeInfo.sublabel));
    if (outcomeInfo.title && entry.kind === "series") outcomeRow.append(element("div", "muted", outcomeInfo.title));
    content.append(outcomeRow);

    if (matchupInfo.team1Players.length || matchupInfo.team2Players.length || matchupInfo.otherPlayers.length) {
        const grid = element("div", "roster-grid");
        const renderTeamCard = (teamNum, roster) => {
            const card = element("div", "roster-side");
            const head = element("div", "roster-side-head");
            const title = element("h3", "", `Team ${teamNum} (${roster.length})`);
            head.append(title);
            if (outcomeInfo.winnerTeam === teamNum) head.append(element("span", "tag", "Winner"));
            card.append(head);
            if (!roster.length) {
                card.append(element("p", "muted", "No recorded players."));
            } else {
                const list = element("ul", "history-roster-list");
                for (const player of roster) {
                    const item = element("li");
                    item.append(element("strong", "", StudioMatchHistory.formatPlayerLabel(player)));
                    const details = [];
                    if (player.faction) details.push(player.faction);
                    if (player.version) details.push(player.version);
                    if (details.length) item.append(element("span", "muted", ` · ${details.join(" · ")}`));
                    list.append(item);
                }
                card.append(list);
            }
            return card;
        };
        grid.append(renderTeamCard(1, matchupInfo.team1Players), renderTeamCard(2, matchupInfo.team2Players));
        content.append(grid);
        if (matchupInfo.otherPlayers.length) {
            const other = element("div", "roster-side");
            other.append(element("h3", "", `Other players (${matchupInfo.otherPlayers.length})`));
            const list = element("ul", "history-roster-list");
            for (const player of matchupInfo.otherPlayers) {
                const item = element("li");
                item.append(element("strong", "", StudioMatchHistory.formatPlayerLabel(player)));
                const details = [];
                if (player.faction) details.push(player.faction);
                if (player.version) details.push(player.version);
                if (details.length) item.append(element("span", "muted", ` · ${details.join(" · ")}`));
                list.append(item);
            }
            other.append(list);
            content.append(other);
        }
    }

    const metaRows = [];
    if (entry.start_options) metaRows.push(["Starting conditions", startingConditionsText(entry.start_options)]);
    if (typeof entry.minutes === "number") metaRows.push(["Game-time limit", `${entry.minutes} min`]);
    if (entry.sweep_source?.project && entry.sweep_source?.profile) {
        metaRows.push(["Sweep source", `${entry.sweep_source.project} / ${entry.sweep_source.profile}`]);
    }
    if (metaRows.length) {
        content.append(element("h3", "", "Match settings"));
        const dl = element("dl", "history-details-meta");
        for (const [term, desc] of metaRows) {
            dl.append(element("dt", "", term), element("dd", "", desc));
        }
        content.append(dl);
    }

    const projects = Array.isArray(entry.projects) ? entry.projects : [];
    if (projects.length) {
        content.append(element("h3", "", "Project checkpoints"));
        const projList = element("ul", "history-roster-list");
        for (const proj of projects) {
            const item = element("li");
            const shortCommit = proj.checkpoint ? proj.checkpoint.slice(0, 8) : "none";
            if (proj.clean) {
                item.append(element("span", "badge-clean", `${proj.project}: Clean · ${shortCommit}`));
            } else {
                const flags = [];
                if (!proj.checkpoint) flags.push("No checkpoint");
                if (proj.uncheckpointed_changes) flags.push("Uncheckpointed");
                if (proj.install_drift) flags.push(`Install: ${proj.install_status || "drift"}`);
                item.append(element("span", "badge-dirty", `${proj.project}: ${shortCommit} · ${flags.join(", ") || "Dirty"}`));
            }
            if (proj.checkpoint_description) {
                item.append(element("span", "muted", ` ${proj.checkpoint_description}`));
            }
            projList.append(item);
        }
        content.append(projList);
    }

    if (entry.kind === "series" && Array.isArray(entry.series?.games) && entry.series.games.length) {
        content.append(element("h3", "", "Series games"));
        const wrap = element("div", "table-wrap"), table = element("table");
        const head = table.createTHead().insertRow(), body = table.createTBody();
        for (const label of ["Game", "Map", "Sides", "Factions", "Outcome", "Duration"]) {
            head.append(element("th", "", label));
        }
        for (const game of entry.series.games) {
            const tr = element("tr");
            const factions = Array.isArray(game.factions) && game.factions.length ? game.factions.join(" vs ") : "—";
            const duration = typeof game.simulated_seconds === "number"
                ? trackerClock(game.simulated_seconds)
                : (typeof game.elapsed_seconds === "number" ? trackerClock(game.elapsed_seconds) : "—");
            tr.append(
                element("td", "", String(game.game_index ?? "—")),
                element("td", "", game.map || "—"),
                element("td", "", game.swapped ? "Swapped" : "Original"),
                element("td", "", factions),
                element("td", "", StudioMatchHistory.formatSeriesGameOutcome(game.outcome)),
                element("td", "", duration)
            );
            body.append(tr);
        }
        wrap.append(table);
        content.append(wrap);
    }

    if (entry.summary) {
        const report = element("details");
        report.append(element("summary", "", "Engine summary"), element("pre", "match-engine-report", entry.summary));
        content.append(report);
    }
    showDialog("Match details", content);
}
function renderMatchHistory(container) {
    if (!container) return;
    updateMatchHistoryStorageSummary();
    if (state.match.historyError) {
        container.replaceChildren(notice("Cannot load match history: " + state.match.historyError, true));
        updateMatchHistoryDeleteControls();
        return;
    }
    const entries = state.match.history || [];
    if (!entries.length) {
        container.replaceChildren(element("p", "muted", "No recorded matches or benchmark series match the current filters."));
        updateMatchHistoryDeleteControls();
        return;
    }
    const wrap = element("div", "table-wrap"), table = element("table", "match-history-table");
    const head = table.createTHead().insertRow(), body = table.createTBody();
    for (const label of ["When", "Map(s)", "Matchup", "Outcome", "Duration", "Checkpoint & Sync", "Size", "Logs", "Replay", "Actions"]) {
        head.append(element("th", "", label));
    }
    for (const entry of entries) {
        const tr = element("tr");
        const when = entry.timestamp ? entry.timestamp.replace("T", " ").replace("+00:00", " UTC") : "—";
        const mapLabel = (Array.isArray(entry.maps) && entry.maps.length) ? entry.maps.join(", ") : (entry.map || "—");
        const matchupInfo = StudioMatchHistory.summarizeMatchup(entry);
        const outcomeInfo = StudioMatchHistory.summarizeOutcome(entry);

        const matchup = element("td", "history-matchup-cell");
        if (matchupInfo.team1.count || matchupInfo.team2.count) {
            for (const [teamNum, teamSummary] of [[1, matchupInfo.team1], [2, matchupInfo.team2]]) {
                const line = element("div", "history-team-line");
                if (outcomeInfo.winnerTeam === teamNum) line.classList.add("is-winner");
                const tag = element("span", `history-team-tag team-${teamNum}`, `T${teamNum}`);
                const text = element("span", "history-team-text", teamSummary.compact);
                text.title = `Team ${teamNum}: ${teamSummary.full}`;
                line.append(tag, text);
                matchup.append(line);
            }
        } else {
            matchup.append(element("span", "muted", "—"));
        }
        if (matchupInfo.hasDetails) {
            const label = matchupInfo.format ? `${matchupInfo.format} · Details` : "Details";
            const detailsBtn = button(
                label,
                () => showMatchHistoryDetails(entry, {when, mapLabel, matchupInfo, outcomeInfo}),
                "history-matchup-details-btn",
                "View full team rosters, factions, starting conditions, checkpoints, and engine summary."
            );
            detailsBtn.setAttribute("aria-label", `View match details for ${mapLabel} (${when})`);
            matchup.append(detailsBtn);
        }

        const outcomeCell = element("td", "history-outcome-cell");
        const badge = element("span", `history-outcome-badge outcome-${outcomeInfo.tone}`, outcomeInfo.label);
        if (outcomeInfo.title) badge.title = outcomeInfo.title;
        outcomeCell.append(badge);
        if (outcomeInfo.sublabel) {
            outcomeCell.append(element("div", "muted history-outcome-sub", outcomeInfo.sublabel));
        }

        const durationCell = element("td");
        if (typeof entry.simulated_seconds === "number") {
            durationCell.textContent = trackerClock(entry.simulated_seconds);
            if (typeof entry.elapsed_seconds === "number") {
                durationCell.append(element("div", "muted", `${trackerClock(entry.elapsed_seconds)} wall`));
            }
        } else if (typeof entry.elapsed_seconds === "number") {
            durationCell.textContent = trackerClock(entry.elapsed_seconds);
        } else {
            durationCell.textContent = "—";
        }
        const durationSort = typeof entry.simulated_seconds === "number"
            ? entry.simulated_seconds
            : (typeof entry.elapsed_seconds === "number" ? entry.elapsed_seconds : null);
        const syncCell = element("td");
        const projects = Array.isArray(entry.projects) ? entry.projects : [];
        if (!projects.length) {
            syncCell.append(element("span", "muted", "Stock / unlinked"));
        } else {
            for (const proj of projects) {
                const shortCommit = proj.checkpoint ? proj.checkpoint.slice(0, 8) : "none";
                if (proj.clean) {
                    syncCell.append(element("span", "badge-clean", `${proj.project}: Clean · ${shortCommit}`));
                } else {
                    const flags = [];
                    if (!proj.checkpoint) flags.push("No checkpoint");
                    if (proj.uncheckpointed_changes) flags.push("Uncheckpointed");
                    if (proj.install_drift) flags.push(`Install: ${proj.install_status || "drift"}`);
                    syncCell.append(element("span", "badge-dirty", `${proj.project}: ${shortCommit} · ${flags.join(", ") || "Dirty"}`));
                }
            }
        }
        const bytes = typeof entry.artifact_bytes === "number" ? entry.artifact_bytes : null;
        const sizeCell = element("td", "", bytes != null && bytes > 0 ? formatStorageBytes(bytes) : "—");
        const logs = element("td");
        if (Array.isArray(entry.series?.games) && entry.series.games.length) {
            const details = element("details");
            details.append(element("summary", "", "Game logs"));
            for (const game of entry.series.games) {
                details.append(matchLogButton(game.run_dir, `Game ${game.game_index}`));
            }
            logs.append(details);
        } else {
            logs.append(matchLogButton(entry.run_dir));
        }
        const replayCell = element("td", "experiment-replay-cell");
        if (Array.isArray(entry.series?.games) && entry.series.games.length) {
            const gameReplays = [];
            for (const game of entry.series.games) {
                if (typeof game.run_dir !== "string" || !game.run_dir.startsWith("match-")) continue;
                for (const item of (game.replays || [])) {
                    if (typeof item?.path === "string" && item.path) {
                        gameReplays.push({runId: game.run_dir, path: item.path, gameIndex: game.game_index});
                    }
                }
            }
            if (gameReplays.length) {
                const details = element("details");
                details.append(element("summary", "", "Game replays"));
                for (const {runId, path, gameIndex} of gameReplays) {
                    details.append(copyReplayButton(runId, path, {inlineFeedback: true, label: `Game ${gameIndex} · Copy to BAR demos`}));
                }
                replayCell.append(details);
            } else {
                replayCell.append(element("span", "muted", "—"));
            }
        } else {
            const replays = typeof entry.run_dir === "string" && entry.run_dir.startsWith("match-")
                ? (entry.replays || []).filter(item => typeof item?.path === "string" && item.path) : [];
            if (replays.length) {
                for (const item of replays) replayCell.append(copyReplayButton(entry.run_dir, item.path, {inlineFeedback: true}));
            } else {
                replayCell.append(element("span", "muted", "—"));
            }
        }
        const entryId = entry.id || entry.run_dir || "";
        const actionsCell = element("td");
        const del = button(
            "Delete",
            () => deleteMatchHistory({id: entryId, bytes: bytes || 0}),
            "action history-delete-entry",
            "Permanently delete this entry from Match history along with its saved run logs and replays."
        );
        del.setAttribute("aria-label", `Delete match history entry from ${when}`);
        if (!entryId) del.dataset.missingId = "true";
        del.disabled = !entryId || !!state.match.deletingHistory;
        actionsCell.append(del);
        tr.append(
            element("td", "", when),
            element("td", "", mapLabel),
            matchup,
            outcomeCell,
            durationCell,
            syncCell,
            sizeCell,
            logs,
            replayCell,
            actionsCell
        );
        const rowSearch = [
            matchupInfo.searchText,
            outcomeInfo.title,
            entry.start_options ? startingConditionsText(entry.start_options) : "",
        ].filter(Boolean).join(" ");
        gridData(tr, {0: entry.timestamp || null, 2: matchupInfo.sortText, 3: outcomeInfo.sortValue, 4: durationSort, 6: bytes}, rowSearch);
        body.append(tr);
    }
    wrap.append(table);
    container.replaceChildren(gridTable(table, wrap, "match history", {actions: [7, 8, 9]}).shell);
    updateMatchHistoryDeleteControls();
}
function historyPagination(id, offset, nextOffset, load) {
    const row = element("div", "row");
    row.id = id;
    const move = async (to, control, fallback) => {
        const hadFocus = document.activeElement === control;
        await load(to);
        if (hadFocus && row.isConnected && document.activeElement === document.body) {
            (control.hidden || control.disabled ? fallback : control).focus();
        }
    };
    const previous = button("Previous page", () => move(Math.max(0, offset() - 25), previous, next));
    const next = button("Next page", () => move(nextOffset(), next, previous));
    row.append(previous, next);
    row.update = () => {
        previous.disabled = offset() === 0;
        next.disabled = nextOffset() == null;
        row.hidden = previous.disabled && next.disabled;
    };
    row.update();
    return row;
}
let matchHistoryRequest = 0;
async function loadMatchHistory(offset = state.match.historyOffset) {
    const request = ++matchHistoryRequest;
    const limit = 25;
    const filters = state.match.historyFilters || {};
    const params = new URLSearchParams({offset, limit});
    for (const [key, value] of Object.entries(filters)) {
        if (value && value.trim()) params.set(key, value.trim());
    }
    try {
        const result = await api("/api/match/history?" + params);
        if (request !== matchHistoryRequest) return;
        if (!result.history.length && offset > 0) return loadMatchHistory(Math.max(0, offset - limit));
        state.match.history = result.history || [];
        state.match.historyOffset = offset;
        state.match.historyNext = result.next_offset ?? null;
        state.match.historyTotalEntries = typeof result.total_entries === "number"
            ? result.total_entries : state.match.history.length;
        state.match.historyTotalRuns = typeof result.total_runs === "number"
            ? result.total_runs : state.match.history.length;
        state.match.historyTotalBytes = typeof result.total_bytes === "number"
            ? result.total_bytes
            : state.match.history.reduce((sum, item) => sum + (typeof item.artifact_bytes === "number" ? item.artifact_bytes : 0), 0);
        state.match.historyError = "";
    } catch (error) {
        if (request !== matchHistoryRequest) return;
        state.match.historyError = errorText(error);
    }
    renderMatchHistory($("match-history-body"));
    $("match-history-pagination")?.update?.();
}
const gameMemoryBytes = 6_000_000_000;

function gameMemoryWarning(games, memoryBytes) {
    if (!games || !memoryBytes || 4 * games * gameMemoryBytes <= 3 * memoryBytes) return "";
    const percent = games * gameMemoryBytes / memoryBytes * 100;
    return `${games} parallel games could use ${games * gameMemoryBytes / 1e9} GB of RAM, about ${percent.toFixed(1)}% of system memory. This exceeds 75%.`;
}

function gameParallelControl() {
    const capacity = state.match.capacity;
    const control = element("div");
    control.id = "game-parallel-control";
    if (!capacity) return control;
    const currentLimit = () => state.match.snapshot?.parallel_games ?? capacity.parallel_games;
    const label = element("label", "field", "Parallel game limit");
    const input = element("input");
    Object.assign(input, {type: "number", min: 0, max: capacity.processor_cores, step: 1, required: true, value: currentLimit()});
    describeControl(input, "Set how many games can run at once. More games can finish a batch sooner and use more memory. Zero holds new starts while active games finish.");
    label.append(input);
    const row = element("div", "row");
    const current = element("p", "muted");
    const warning = notice("", true);
    warning.setAttribute("role", "status");
    let lastLimit = currentLimit();
    const update = () => {
        const limit = currentLimit();
        if (Number(input.value) === lastLimit && input.value !== "") input.value = limit;
        lastLimit = limit;
        const currentText = `Current limit ${limit} · ${capacity.processor_cores} processor cores · 0 pauses new games`;
        if (current.textContent !== currentText) current.textContent = currentText;
        const draft = input.checkValidity() ? Number(input.value) : 0;
        const active = state.match.snapshot?.active_games ?? 0;
        const games = Math.max(draft, limit, active);
        const cpu = games * 5;
        const text = [gameMemoryWarning(games, capacity.memory_bytes),
            cpu > 75 ? `${games} parallel games could use about ${cpu}% of system CPU capacity.` : ""]
            .filter(Boolean).join(" ");
        if (warning.textContent !== text) warning.textContent = text;
        warning.hidden = !text;
    };
    input.addEventListener("input", update);
    const apply = button("Apply limit", async () => {
        if (!input.reportValidity()) return;
        apply.disabled = true;
        try {
            const previous = state.match.snapshot;
            const snapshot = await api("/api/match/parallel", {parallel_games: Number(input.value)});
            capacity.parallel_games = snapshot.parallel_games;
            if (state.match.snapshot === previous || state.match.snapshot?.id === snapshot.id) {
                state.match.snapshot = snapshot;
            }
            updateMatchStatus();
            if (isMatchActive(snapshot)) pollMatch(true);
        } catch (error) { message(errorText(error), true); }
        finally { apply.disabled = false; }
    });
    row.append(label, apply);
    control.append(row, current, warning);
    control.updateLimit = update;
    update();
    return control;
}

function formatModoptionsText(modoptions) {
    if (!modoptions || typeof modoptions !== "object") return "";
    return Object.entries(modoptions).map(([k, v]) => `${k}=${v}`).join("\n");
}

function parseModoptionsText(text) {
    const result = {};
    const lines = String(text || "").split(/\r?\n/);
    for (let i = 0; i < lines.length; i += 1) {
        const line = lines[i].trim();
        if (!line || line.startsWith("#")) continue;
        const eq = line.indexOf("=");
        if (eq <= 0) throw new Error(`Line ${i + 1}: expected key=value.`);
        const key = line.slice(0, eq).trim();
        const raw = line.slice(eq + 1).trim();
        if (!/^[A-Za-z0-9_]{1,64}$/.test(key)) throw new Error(`Line ${i + 1}: invalid key "${key}".`);
        if (raw === "true") result[key] = true;
        else if (raw === "false") result[key] = false;
        else if (/^-?\d+$/.test(raw)) result[key] = Number.parseInt(raw, 10);
        else if (/^-?\d+\.\d+$/.test(raw)) result[key] = Number.parseFloat(raw);
        else result[key] = raw;
    }
    return result;
}

function normalizeStartOptions(raw) {
    const out = {
        starting_metal: raw.starting_metal,
        starting_energy: raw.starting_energy,
        starter_base: Boolean(raw.starter_base),
        build_turret: Boolean(raw.build_turret),
        start_box: raw.start_box || "default",
    };
    if (raw.extra_units === true) out.extra_units = true;
    if (raw.deathmode && raw.deathmode !== "killall") out.deathmode = raw.deathmode;
    if (raw.tweakdefs && String(raw.tweakdefs).trim()) out.tweakdefs = String(raw.tweakdefs).trim();
    if (raw.tweakunits && String(raw.tweakunits).trim()) out.tweakunits = String(raw.tweakunits).trim();
    if (raw.modoptions && Object.keys(raw.modoptions).length) out.modoptions = {...raw.modoptions};
    return out;
}

function getPresetModOptionFields(preset) {
    if (!preset) return {...CUSTOM_START_DEFAULTS, modoptions: {}};
    const source = preset.mod_option_fields || preset.start_options || {};
    return {
        extra_units: Boolean(source.extra_units),
        deathmode: source.deathmode || "killall",
        tweakdefs: source.tweakdefs ? String(source.tweakdefs).trim() : "",
        tweakunits: source.tweakunits ? String(source.tweakunits).trim() : "",
        modoptions: source.modoptions && typeof source.modoptions === "object" ? {...source.modoptions} : {},
    };
}

function modOptionsMapsEqual(a, b) {
    const mapA = a && typeof a === "object" ? a : {};
    const mapB = b && typeof b === "object" ? b : {};
    const keysA = Object.keys(mapA);
    const keysB = Object.keys(mapB);
    if (keysA.length !== keysB.length) return false;
    for (const key of keysA) {
        if (!Object.prototype.hasOwnProperty.call(mapB, key)) return false;
        const va = mapA[key], vb = mapB[key];
        if (va === vb) continue;
        if (String(va) !== String(vb)) return false;
    }
    return true;
}

function modOptionsMatchPreset(options, preset) {
    if (!options || !preset) return false;
    const f = getPresetModOptionFields(preset);
    return (
        Boolean(options.extra_units) === f.extra_units &&
        (options.deathmode || "killall") === f.deathmode &&
        String(options.tweakdefs || "").trim() === f.tweakdefs &&
        String(options.tweakunits || "").trim() === f.tweakunits &&
        modOptionsMapsEqual(options.modoptions, f.modoptions)
    );
}

function hasCustomModOptions(options) {
    if (!options) return false;
    return Boolean(
        options.extra_units ||
        (options.deathmode && options.deathmode !== "killall") ||
        String(options.tweakdefs || "").trim() ||
        String(options.tweakunits || "").trim() ||
        (options.modoptions && typeof options.modoptions === "object" && Object.keys(options.modoptions).length)
    );
}

function detectModOptionsMode(options, presets) {
    for (const preset of presets || []) {
        if (modOptionsMatchPreset(options, preset)) return preset.id;
    }
    return hasCustomModOptions(options) ? "custom" : "none";
}

async function copyTextToClipboard(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        try {
            await navigator.clipboard.writeText(text);
            return;
        } catch (_err) {
            // Fall through to execCommand fallback
        }
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    ta.style.opacity = "0";
    document.body.append(ta);
    ta.select();
    try {
        if (!document.execCommand("copy")) {
            throw new Error("Could not copy text to clipboard.");
        }
    } finally {
        ta.remove();
    }
}

function startingConditions(options, changed) {
    options = {...DEFAULT_START_OPTIONS, ...CUSTOM_START_DEFAULTS, ...options};
    options.modoptions = options.modoptions ? {...options.modoptions} : {};
    const presets = state.match.presets || [];
    const fields = element("fieldset", "match-start-options");
    const startFields = element("div", "row");
    const resourceInputs = new Map();
    const toggleInputs = new Map();
    let modOptionsSelect = null;
    let copyRow = null;
    let copyTweakUnitsBtn = null;
    let copyTweakDefsBtn = null;
    function syncModOptionsSelect() {
        if (!modOptionsSelect) return;
        const mode = detectModOptionsMode(options, presets);
        let customOption = modOptionsSelect.querySelector('option[value="custom"]');
        if (mode === "custom") {
            if (!customOption) {
                customOption = document.createElement("option");
                customOption.value = "custom";
                customOption.textContent = "Custom";
                customOption.disabled = true;
                modOptionsSelect.append(customOption);
            }
        } else if (customOption) {
            customOption.remove();
        }
        modOptionsSelect.value = mode;
        const showVibesCopy = mode === "vibes";
        const showUnits = showVibesCopy && Boolean(options.tweakunits);
        const showDefs = showVibesCopy && Boolean(options.tweakdefs);
        if (copyTweakUnitsBtn) {
            copyTweakUnitsBtn.classList.toggle("hidden", !showUnits);
        }
        if (copyTweakDefsBtn) {
            copyTweakDefsBtn.classList.toggle("hidden", !showDefs);
        }
        if (copyRow) {
            copyRow.classList.toggle("hidden", !(showUnits || showDefs));
        }
    }
    function emitOptions() {
        syncModOptionsSelect();
        changed(normalizeStartOptions(options));
    }
    function updateStartOption(key, value) {
        options = {...options, [key]: value};
        emitOptions();
    }
    for (const [key, title] of [["starting_metal", "Starting metal"], ["starting_energy", "Starting energy"]]) {
        const label = element("label", "field", title), input = element("input");
        input.type = "number"; input.min = "0"; input.max = "10000"; input.step = "1";
        input.required = true; input.value = options[key];
        describeControl(input, key === "starting_metal" ?
            "Set each player's opening metal budget for buildings and units. Turning on the starter base takes 800 metal from this budget." :
            "Set each player's opening energy budget. Turning on the starter base takes 400 energy from this budget.");
        input.addEventListener("change", () => {
            if (input.reportValidity()) updateStartOption(key, input.valueAsNumber);
        });
        label.append(input);
        startFields.append(label);
        resourceInputs.set(key, input);
    }
    const toggleHelp = {
        starter_base: "Enable BAR's Quick Start buildings. BAR deducts 800 metal and 400 energy per player, leaving less to spend on later orders.",
        build_turret: "Give each player a construction turret near their start. The extra building power can speed up the opening and spend resources faster.",
        extra_units: "Enable BAR's Extra Units Pack (experimentalextraunits) for this match. The extra build options can change an AI's choices, so keep this setting fixed for comparisons.",
    };
    for (const [key, title] of [["starter_base", "Starter base"], ["build_turret", "Base Builder Turret"], ["extra_units", "Extra Units Pack"]]) {
        const label = element("label", "field", title), input = element("input");
        input.type = "checkbox"; input.checked = Boolean(options[key]);
        describeControl(input, toggleHelp[key]);
        input.addEventListener("change", () => updateStartOption(key, input.checked));
        label.append(input);
        startFields.append(label);
        toggleInputs.set(key, input);
    }
    const startBoxField = dropdown(
        "Start boxes",
        START_BOX_OPTIONS.map(([value, label]) => [value, label]),
        options.start_box || "default",
        value => updateStartOption("start_box", value),
        START_BOX_OPTIONS.map(([, label, text]) => [label, text])
    );
    const startBoxSelect = startBoxField.querySelector("select");
    startFields.append(startBoxField);

    const modOptionChoices = [["none", "None"], ...presets.map(p => [p.id, p.label])];
    const modOptionHelp = [
        ["None", "Use standard BAR rules without custom tweakdefs, tweakunits, extra units, or replay modoptions."],
        ...presets.map(p => [p.label, p.description || `Apply ${p.label} mod options.`]),
    ];
    const modOptionsField = dropdown(
        "Mod Options",
        modOptionChoices,
        "none",
        value => {
            if (value === "none") {
                applyValues({...options, ...CUSTOM_START_DEFAULTS, modoptions: {}});
                emitOptions();
                return;
            }
            const preset = presets.find(p => p.id === value);
            if (!preset) return;
            const modFields = getPresetModOptionFields(preset);
            applyValues({...options, ...modFields});
            emitOptions();
        },
        modOptionHelp
    );
    modOptionsSelect = modOptionsField.querySelector("select");
    startFields.append(modOptionsField);

    // Custom tweaks & modoptions disclosure
    const customDetails = element("details", "custom-modoptions");
    customDetails.append(element("summary", "", "Custom tweaks & modoptions"));
    const customRow = element("div", "row");
    const deathModeField = dropdown(
        "Death mode",
        DEATH_MODE_OPTIONS.map(([value, label]) => [value, label]),
        options.deathmode || "killall",
        value => updateStartOption("deathmode", value),
        DEATH_MODE_OPTIONS.map(([, label, text]) => [label, text])
    );
    const deathModeSelect = deathModeField.querySelector("select");
    customRow.append(deathModeField);
    customDetails.append(customRow);

    function makeCopyTweakButton(label, getValue, copiedMessage, helpText) {
        let timer = null;
        const btn = button(label, async () => {
            const value = String(getValue() || "").trim();
            if (!value) return;
            try {
                await copyTextToClipboard(value);
                message(copiedMessage);
                btn.textContent = "Copied!";
                if (timer) clearTimeout(timer);
                timer = setTimeout(() => { btn.textContent = label; timer = null; }, 1500);
            } catch (error) {
                message(errorText(error), true);
            }
        });
        describeControl(btn, helpText);
        return btn;
    }
    copyRow = element("div", "row");
    copyTweakUnitsBtn = makeCopyTweakButton(
        "Copy tweakunits (base64)",
        () => options.tweakunits,
        "Tweakunits base64 copied.",
        "Copy the URL-safe base64 tweakunits string to your clipboard for pasting into BAR."
    );
    copyTweakDefsBtn = makeCopyTweakButton(
        "Copy tweakdefs (base64)",
        () => options.tweakdefs,
        "Tweakdefs base64 copied.",
        "Copy the URL-safe base64 tweakdefs string to your clipboard for pasting into BAR."
    );
    copyRow.append(copyTweakUnitsBtn, copyTweakDefsBtn);
    customDetails.append(copyRow);

    const tdLabel = element("label", "field", "Tweakdefs (base64)");
    const tdInput = element("textarea");
    tdInput.rows = 2; tdInput.spellcheck = false; tdInput.value = options.tweakdefs || "";
    tdInput.addEventListener("change", () => updateStartOption("tweakdefs", tdInput.value.trim()));
    tdLabel.append(tdInput);
    const tuLabel = element("label", "field", "Tweakunits (base64)");
    const tuInput = element("textarea");
    tuInput.rows = 2; tuInput.spellcheck = false; tuInput.value = options.tweakunits || "";
    tuInput.addEventListener("change", () => updateStartOption("tweakunits", tuInput.value.trim()));
    tuLabel.append(tuInput);
    const moLabel = element("label", "field", "Additional modoptions (key=value per line)");
    const moInput = element("textarea");
    moInput.rows = 3; moInput.spellcheck = false; moInput.value = formatModoptionsText(options.modoptions);
    const moError = element("p", "error hidden", "");
    moInput.addEventListener("change", () => {
        try {
            const parsed = parseModoptionsText(moInput.value);
            moInput.setCustomValidity("");
            moError.textContent = ""; moError.classList.add("hidden");
            updateStartOption("modoptions", parsed);
        } catch (err) {
            moInput.setCustomValidity(err.message);
            moError.textContent = err.message; moError.classList.remove("hidden");
        }
    });
    moLabel.append(moInput);
    customDetails.append(tdLabel, tuLabel, moLabel, moError);

    function applyValues(next) {
        options = {...DEFAULT_START_OPTIONS, ...CUSTOM_START_DEFAULTS, ...next};
        options.modoptions = next?.modoptions ? {...next.modoptions} : {};
        for (const [key, input] of resourceInputs) input.value = options[key];
        for (const [key, input] of toggleInputs) input.checked = Boolean(options[key]);
        startBoxSelect.value = options.start_box || "default";
        deathModeSelect.value = options.deathmode || "killall";
        tdInput.value = options.tweakdefs || "";
        tuInput.value = options.tweakunits || "";
        moInput.value = formatModoptionsText(options.modoptions);
        moInput.setCustomValidity("");
        moError.textContent = ""; moError.classList.add("hidden");
        syncModOptionsSelect();
    }

    const buttonRow = element("div", "row");
    buttonRow.append(button("Apply Quickstart defaults", () => {
        applyValues({...QUICKSTART_DEFAULTS, ...CUSTOM_START_DEFAULTS, start_box: options.start_box || "default"});
        emitOptions();
    }));
    for (const preset of presets) {
        const label = preset.default_button_label || `${preset.label} default`;
        const presetBtn = button(label, () => {
            applyValues({...(preset.start_options || {}), start_box: options.start_box || "default"});
            emitOptions();
        });
        if (preset.description) describeControl(presetBtn, preset.description);
        buttonRow.append(presetBtn);
    }

    syncModOptionsSelect();

    fields.append(element("legend", "", "Starting conditions"), startFields, buttonRow, customDetails,
        element("p", "muted", "With Starter base on, BAR deducts up to 800 metal and 400 energy from these amounts."));
    const inputs = [...resourceInputs, ...toggleInputs];
    return {
        fields,
        reset(next) {
            applyValues(next);
        },
        read() {
            if (![...resourceInputs.values()].every(input => input.reportValidity())) return null;
            let parsedModoptions = {};
            try {
                parsedModoptions = parseModoptionsText(moInput.value);
                moInput.setCustomValidity("");
                moError.textContent = ""; moError.classList.add("hidden");
            } catch (err) {
                moInput.setCustomValidity(err.message);
                moError.textContent = err.message; moError.classList.remove("hidden");
                moInput.reportValidity();
                return null;
            }
            const values = Object.fromEntries(inputs.map(([key, input]) => [
                key, input.type === "checkbox" ? input.checked : input.valueAsNumber
            ]));
            values.start_box = startBoxSelect.value || "default";
            values.deathmode = deathModeSelect.value || "killall";
            values.tweakdefs = tdInput.value.trim();
            values.tweakunits = tuInput.value.trim();
            values.modoptions = parsedModoptions;
            return normalizeStartOptions(values);
        }
    };
}

function startingConditionsText(options) {
    if (!options) return "";
    const {starting_metal, starting_energy, starter_base, build_turret, start_box,
        extra_units, deathmode, tweakdefs, tweakunits, modoptions} = options;
    const boxLabel = START_BOX_LABELS.get(start_box || "default") || start_box || "Default";
    const parts = [
        `${starting_metal.toLocaleString()} metal`,
        `${starting_energy.toLocaleString()} energy`,
        `Starter base ${starter_base ? "on" : "off"}`,
        `Base Builder Turret ${build_turret ? "on" : "off"}`,
        `Start boxes: ${boxLabel}`,
    ];
    const presets = state.match.presets || [];
    const mode = detectModOptionsMode(options, presets);
    const matchedPreset = presets.find(p => p.id === mode);
    if (matchedPreset) {
        parts.push(`Mod Options: ${matchedPreset.label}`);
    } else {
        if (deathmode && deathmode !== "killall") {
            parts.push(`Death mode: ${DEATH_MODE_LABELS.get(deathmode) || deathmode}`);
        }
        if (extra_units) parts.push("Extra units");
        if (tweakdefs) parts.push("Tweakdefs");
        if (tweakunits) parts.push("Tweakunits");
        const extraCount = modoptions && typeof modoptions === "object" ? Object.keys(modoptions).length : 0;
        if (extraCount) parts.push(`${extraCount} modoption${extraCount === 1 ? "" : "s"}`);
    }
    return parts.join(" · ");
}

function matchView(target) {
    const m = state.match, panel = element("div", "panel");
    const info = state.settings;
    panel.append(element("h2", "", "Headless testing"));
    panel.append(gameParallelControl());
    if (info) {
        panel.append(element("p", "muted", `Using ${info.engine} · ${info.bar_root}`));
    } else {
        panel.append(element("p", "muted", "Configure a BAR installation and engine before scanning."),
            button("Installation settings", installationDialog),
            notice("Install saved changes before scanning. A successful smoke test verifies loading and script compilation, not playing strength."));
    }
    const controls = element("div", "row");
    const operationFeedback = element("p", "inline-error");
    operationFeedback.setAttribute("role", "status");
    const scanButton = button(m.content ? "Refresh installed content" : "Scan installed content", async () => {
        operationFeedback.textContent = "";
        try {
            if (!state.settings) throw Error("Choose and save an installation first.");
            if (dirty().length) throw Error("Save or discard profile changes before testing.");
            const settings = state.settings;
            m.scanStarting = true;
            updateMatchControls();
            m.snapshot = await api("/api/match/scan", settings);
            m.scanSettingsKey = matchSettingsKey(settings);
            m.content = null;
            m.cached = false;
            m.cacheError = "";
            m.cacheKey = "";
            m.statusError = "";
            pollMatch(true);
        } catch (error) { operationFeedback.textContent = errorText(error); }
        finally {
            m.scanStarting = false;
            if (state.page === "match" && m.snapshot?.operation === "scan" && isScanActive(m.snapshot)) render();
            else updateMatchControls();
        }
    });
    scanButton.id = "match-scan";
    scanButton.disabled = !info || m.scanStarting || isMatchActive(m.snapshot);
    const cancelButton = button(m.snapshot?.operation === "match" ? "Cancel queue" : "Cancel operation", async () => {
        const snapshot = m.snapshot;
        m.cancellingId = snapshot.id;
        updateMatchControls();
        try {
            operationFeedback.textContent = "";
            const result = await api("/api/match/cancel", {id: snapshot.id});
            if (m.snapshot === snapshot) m.snapshot = result;
        }
        catch (error) { operationFeedback.textContent = errorText(error); }
        finally {
            m.cancellingId = null;
            updateMatchStatus();
            pollMatch();
        }
    });
    cancelButton.id = "match-cancel";
    cancelButton.disabled = !canCancelMatch(m);
    controls.append(scanButton, cancelButton);
    if (state.project && (dirty().length || (state.installStatus && state.installStatus.status !== "up_to_date"))) {
        controls.append(button("Save & install active AI", () => saveAndInstall({thenTest: false}), "button primary"));
    }
    panel.append(controls, operationFeedback);
    const statusBox = element("div", "notice");
    statusBox.id = "match-status";
    statusBox.tabIndex = -1;
    statusBox.setAttribute("role", "status");
    statusBox.setAttribute("aria-live", "polite");
    statusBox.textContent = matchStatusText(m.snapshot, m.statusError, m.cacheError);
    const scanProgress = element("progress", "scan-progress");
    scanProgress.id = "scan-progress";
    scanProgress.setAttribute("aria-label", "Scanning installed content");
    setScanProgress(scanProgress, m.snapshot);
    panel.append(statusBox, scanProgress);
    if (m.cached) panel.append(notice("Showing saved scan results from a previous run. Refresh after changing the selected engine or installing, removing, or updating games, maps, or AIs."));
    const scoreboard = element("div");
    scoreboard.id = "series-scoreboard";
    renderSeriesScoreboard(scoreboard, m.snapshot?.series_scores);
    const tracker = element("div");
    tracker.id = "match-tracker";
    renderMatchTracker(tracker, m.snapshot);
    const liveGames = element("section", "live-game-tracker");
    liveGames.id = "live-test-games";
    renderLiveTests(liveGames, m.snapshot);
    if (m.content) {
        const content = m.content;
        if (!content.games.length || !content.maps.length || !content.ais.length) {
            panel.append(notice("The scan found no games, maps, or AIs to select.", true));
        } else {
            if (!content.games.includes(m.game)) m.game = preferredExperimentGame(content.games) || content.games[0];
            if (!content.maps.some(map => map.name === m.map)) m.map = content.maps[0].name;
            const shortNameCounts = countAiShortNames(content.ais);
            const orderedAis = [...content.ais].sort((a, b) => {
                if (a.short_name !== b.short_name) return 0;
                return (b.is_current ? 1 : 0) - (a.is_current ? 1 : 0);
            });
            const choices = orderedAis.flatMap(ai => (ai.profiles.length ? ai.profiles : [{key: "", name: "Default"}])
                .map(profile => ({
                    value: JSON.stringify([ai.short_name, ai.version, profile.key]),
                    label: formatAiChoiceLabel(ai, profile, shortNameCounts),
                    shortName: ai.short_name,
                    isCurrent: Boolean(ai.is_current),
                })));
            const choiceValues = choices.map(c => c.value);
            const currentChoiceValues = choices.filter(c => c.isCurrent).map(c => c.value);
            let rebound = false;
            const resolvedFirst = resolveInstalledAiChoice(m.first, choiceValues, currentChoiceValues);
            if (resolvedFirst) {
                if (resolvedFirst !== m.first) rebound = true;
                m.first = resolvedFirst;
            } else {
                m.first = (
                    choices.find(c => c.shortName === state.project && c.isCurrent)
                    || choices.find(c => c.shortName === state.project)
                    || choices[0]
                ).value;
            }
            const resolvedSecond = resolveInstalledAiChoice(m.second, choiceValues, currentChoiceValues);
            if (resolvedSecond) {
                if (resolvedSecond !== m.second) rebound = true;
                m.second = resolvedSecond;
            } else {
                m.second = choices[0].value;
            }
            const rebindRoster = slots => (Array.isArray(slots) ? slots : []).flatMap(slot => {
                const resolved = resolveInstalledAiChoice(slot?.ai, choiceValues, currentChoiceValues);
                if (!resolved) return [];
                if (resolved !== slot.ai) rebound = true;
                return [{...slot, ai: resolved}];
            });
            m.side1 = rebindRoster(m.side1);
            m.side2 = rebindRoster(m.side2);
            if (!m.side1.length) m.side1 = [{ai: m.first, faction: m.faction1 || "Armada"}];
            if (!m.side2.length) m.side2 = [{ai: m.second, faction: m.faction2 || "Cortex"}];
            m.first = m.side1[0].ai;
            m.second = m.side2[0].ai;
            if (rebound) rememberMatchPreferences();
            const row = element("div", "row");
            const mapField = dropdown("Primary map", content.maps.map(v => [v.name,
                    `${v.name} (${v.width && v.height ? `${v.width / 512} × ${v.height / 512}` : "size unknown"})`
                ]), m.map, v => matchPreference("map", v));
            const mapControl = mapField.querySelector("select");
            const installedMaps = new Map(content.maps.map(map => [map.name, map]));
            StudioTips.dynamic(mapControl, () => mapSizeComparison(installedMaps.get(mapControl.value)));
            row.append(dropdown("Game", content.games.map(v => [v, v]), m.game, v => matchPreference("game", v)), mapField);
            panel.append(row);

            const obsoleteManaged = content.ais.filter(ai =>
                ai.managed && !ai.is_current && (shortNameCounts.get(ai.short_name) || 0) > 1
            );
            if (obsoleteManaged.length) {
                const warnBox = element("div", "notice");
                for (const ai of obsoleteManaged) {
                    const itemRow = element("div", "row");
                    const tag = formatAiVersionTag(ai);
                    const desc = element("span", "grow",
                        `Older installed version detected: ${ai.name} (${ai.version}${tag ? ` · ${tag}` : ""}).`);
                    const removeOldBtn = button("Remove old version", async () => {
                        if (!state.settings || state.saving || isMatchActive(m.snapshot)) return;
                        const pinNote = ai.pinned ? " · Pinned" : "";
                        if (!confirm(`Remove ${ai.name} (${ai.version}${pinNote}) from ${state.settings.engine}? The current version will remain installed. Close BAR before removal.`)) return;
                        removeOldBtn.disabled = true;
                        try {
                            const result = await submitDeployment("remove", {
                                project: ai.short_name,
                                version: ai.version,
                                bar_root: state.settings.bar_root,
                                engine: state.settings.engine,
                            });
                            if (!result) {
                                removeOldBtn.disabled = false;
                                return;
                            }
                            await refreshDeploymentStatus(result);
                            state.match.cacheKey = "";
                            await loadCachedMatchContent();
                            render();
                        } catch (error) {
                            warnBox.append(notice("Removal failed. " + errorText(error), true));
                            removeOldBtn.disabled = false;
                        }
                    }, "action");
                    removeOldBtn.disabled = Boolean(state.saving || isMatchActive(m.snapshot));
                    itemRow.append(desc, removeOldBtn);
                    warnBox.append(itemRow);
                }
                panel.append(warnBox);
            }
            const factions = ["Armada", "Cortex", "Legion"].map(v => [v, v]);
            const aiChoices = choices.map(c => [c.value, c.label]);
            const rosterGrid = element("div", "roster-grid");
            const renderRosterSide = (title, side, slots, defaultAi, defaultFaction) => {
                const sideBox = element("div", "roster-side");
                const sideHead = element("div", "roster-side-head");
                const redrawRoster = index => {
                    render();
                    $(`match-roster-${side}-${index + 1}`)?.focus();
                };
                const add = button("＋ Add AI", () => {
                    slots.push({ai: defaultAi, faction: defaultFaction});
                    rememberMatchPreferences();
                    redrawRoster(slots.length - 1);
                });
                add.setAttribute("aria-label", `Add AI to ${title}`);
                add.disabled = m.side1.length + m.side2.length >= 16;
                sideHead.append(element("h3", "", `${title} (${slots.length})`), add);
                sideBox.append(sideHead);
                slots.forEach((slot, index) => {
                    const slotRow = element("div", "roster-slot");
                    const aiSelect = element("select");
                    aiSelect.id = `match-roster-${side}-${index + 1}`;
                    aiSelect.setAttribute("aria-label", `${title} AI ${index + 1}`);
                    describeControl(aiSelect, "Choose the installed AI and profile for this player. Install the latest edits before comparing runs.");
                    selectOptions(aiSelect, aiChoices, slot.ai);
                    aiSelect.addEventListener("change", () => {
                        slot.ai = aiSelect.value;
                        rememberMatchPreferences();
                    });
                    const factionSelect = element("select");
                    factionSelect.setAttribute("aria-label", `${title} AI ${index + 1} faction`);
                    describeControl(factionSelect, "Choose this player's faction. Different factions have different units and build options. A series can override this with faction rotation.");
                    selectOptions(factionSelect, factions, slot.faction);
                    factionSelect.addEventListener("change", () => {
                        slot.faction = factionSelect.value;
                        rememberMatchPreferences();
                    });
                    const removeBtn = button("Remove", () => {
                        if (slots.length <= 1) return;
                        slots.splice(index, 1);
                        rememberMatchPreferences();
                        redrawRoster(Math.min(index, slots.length - 1));
                    });
                    removeBtn.setAttribute("aria-label", `Remove ${title} AI ${index + 1}`);
                    removeBtn.disabled = slots.length <= 1;
                    describeControl(removeBtn, "Take this AI player off the team. Each team must keep at least one player.");
                    slotRow.append(aiSelect, factionSelect, removeBtn);
                    sideBox.append(slotRow);
                });
                return sideBox;
            };
            rosterGrid.append(
                renderRosterSide("Side 1 · Your team", 1, m.side1, m.side1[0].ai, m.side1[0].faction),
                renderRosterSide("Side 2 · Opponents", 2, m.side2, m.side2[0].ai, m.side2[0].faction)
            );
            panel.append(rosterGrid);

            const seriesPanel = element("div", "series-panel");
            const seriesHead = element("div", "row");
            const gamesInput = element("input");
            gamesInput.type = "number"; gamesInput.min = "1"; gamesInput.max = "100"; gamesInput.step = "1";
            gamesInput.value = m.seriesGames || 1;
            describeControl(gamesInput, "Run one match or repeat the setup across several games. More games take longer and let you compare results over sides, maps, or factions.");
            gamesInput.addEventListener("change", () => {
                const value = Number(gamesInput.value);
                m.seriesGames = Number.isInteger(value) && value >= 1 && value <= 100 ? value : 1;
                render();
            });
            const gamesLabel = element("label", "field", "Benchmark series games (1 = single match)");
            gamesLabel.append(gamesInput);
            seriesHead.append(gamesLabel);
            if ((m.seriesGames || 1) > 1) {
                const swapInput = element("input");
                swapInput.type = "checkbox"; swapInput.checked = !!m.swapSides;
                describeControl(swapInput, "Alternate which team gets each starting side. This helps reduce the influence of an easier starting position.");
                swapInput.addEventListener("change", () => { m.swapSides = swapInput.checked; });
                const swapLabel = element("label", "field", "Swap sides across games");
                swapLabel.append(swapInput);
                seriesHead.append(swapLabel);
            }
            seriesPanel.append(seriesHead);
            if ((m.seriesGames || 1) > 1) {
                const validMapNames = new Set(content.maps.map(item => item.name));
                m.seriesMaps = (Array.isArray(m.seriesMaps) ? m.seriesMaps : []).filter(name => validMapNames.has(name));
                if (!m.seriesMaps.length) m.seriesMaps = [m.map];
                seriesPanel.append(element("small", "muted", "Map pool rotation"));
                const mapChecks = element("div", "series-checks");
                for (const item of content.maps) {
                    const cb = element("input");
                    cb.type = "checkbox";
                    cb.checked = m.seriesMaps.includes(item.name);
                    describeControl(cb, "Include this map in the series rotation. If the pool is empty, the series uses the primary map.");
                    cb.addEventListener("change", () => {
                        if (cb.checked) {
                            if (!m.seriesMaps.includes(item.name)) m.seriesMaps.push(item.name);
                        } else {
                            m.seriesMaps = m.seriesMaps.filter(name => name !== item.name);
                        }
                    });
                    const lbl = element("label");
                    lbl.append(cb, document.createTextNode(item.name));
                    mapChecks.append(lbl);
                }
                seriesPanel.append(mapChecks, element("small", "muted", "Optional faction matchup rotation (leave unchecked to use roster factions)"));
                const pairChoices = [
                    ["Armada", "Cortex"], ["Cortex", "Armada"],
                    ["Armada", "Legion"], ["Legion", "Armada"],
                    ["Cortex", "Legion"], ["Legion", "Cortex"],
                ];
                if (!Array.isArray(m.factionPairs)) m.factionPairs = [];
                const pairChecks = element("div", "series-checks");
                for (const pair of pairChoices) {
                    const key = JSON.stringify(pair);
                    const cb = element("input");
                    cb.type = "checkbox";
                    cb.checked = m.factionPairs.some(p => JSON.stringify(p) === key);
                    describeControl(cb, "Include this faction pairing in the series rotation. Selecting pairings replaces the factions set on the roster for those games.");
                    cb.addEventListener("change", () => {
                        if (cb.checked) {
                            if (!m.factionPairs.some(p => JSON.stringify(p) === key)) m.factionPairs.push(pair);
                        } else {
                            m.factionPairs = m.factionPairs.filter(p => JSON.stringify(p) !== key);
                        }
                    });
                    const lbl = element("label");
                    lbl.append(cb, document.createTextNode(`${pair[0]} vs ${pair[1]}`));
                    pairChecks.append(lbl);
                }
                seriesPanel.append(pairChecks);
            }
            panel.append(seriesPanel);

            const starting = startingConditions(m.startOptions, options => matchPreference("startOptions", options));
            panel.append(starting.fields);

            const settings = element("div", "row"), minutes = element("input"), minuteLabel = element("label", "field", "Game-time limit (minutes)");
            minutes.type = "number"; minutes.min = "1"; minutes.max = String(Math.floor(2147483647 / 1800));
            minutes.required = true; minutes.step = "1"; minutes.value = m.minutes;
            describeControl(minutes, "Stop at this many simulated minutes if the game has not finished. Shorter games can miss slower strategies.");
            minutes.addEventListener("change", () => {
                if (minutes.reportValidity()) matchPreference("minutes", Number(minutes.value));
            });
            minuteLabel.append(minutes);
            const skipLabel = element("label", "field", "Skip smoke test"), skip = element("input");
            skip.type = "checkbox"; skip.checked = m.skip;
            describeControl(skip, "Start without the short engine and AI startup check. Problems that it would catch may show up during the full match.");
            skip.addEventListener("change", () => matchPreference("skip", skip.checked)); skipLabel.append(skip);
            const replay = element("input"), replayLabel = element("label", "field", "Record replay");
            replay.type = "checkbox"; replay.checked = m.recordDemo === true;
            describeControl(replay, "Save a replay file for watching the match later. Recording uses disk space and enables Copy to BAR demos when a replay is available.");
            replay.addEventListener("change", () => { m.recordDemo = replay.checked; });
            replayLabel.append(replay);
            const telemetry = element("input"), telemetryLabel = element("label", "field", "Telemetry");
            telemetry.type = "checkbox"; telemetry.checked = m.recordTelemetry === true;
            describeControl(telemetry, "Enable AI telemetry recording and live stream (Telemetry Inspector) for this match. Starts disabled to avoid extra disk and runtime overhead.");
            telemetry.addEventListener("change", () => { m.recordTelemetry = telemetry.checked; });
            telemetryLabel.append(telemetry);
            const startLabel = (m.seriesGames || 1) > 1 ? `Queue ${m.seriesGames}-game series` : "Queue match";
            const queueFeedback = element("p", "inline-error");
            queueFeedback.setAttribute("role", "status");
            const submit = button(startLabel, async () => {
                if (m.submitting) return;
                const hadFocus = document.activeElement === submit;
                queueFeedback.textContent = "";
                try {
                    if (dirty().length) throw Error("Save and install profile changes before testing.");
                    if (!minutes.reportValidity()) return;
                    const startOptions = starting.read();
                    if (!startOptions) return;
                    m.submitting = true;
                    updateMatchControls();
                    const player = (value, faction, ally) => {
                        const [short_name, version, profile] = JSON.parse(value);
                        return {short_name, version, profile, faction, ally};
                    };
                    const players = [
                        ...m.side1.map(slot => player(slot.ai, slot.faction, 0)),
                        ...m.side2.map(slot => player(slot.ai, slot.faction, 1)),
                    ];
                    const body = {
                        ...state.settings,
                        game: m.game,
                        map_name: m.map,
                        players,
                        minutes: m.minutes,
                        skip_smoke: m.skip,
                        record_demo: m.recordDemo === true,
                        record_telemetry: m.recordTelemetry === true,
                        extra_units: startOptions.extra_units === true,
                        start_options: startOptions,
                    };
                    if ((m.seriesGames || 1) > 1) {
                        const selectedMaps = m.seriesMaps.length ? m.seriesMaps : [m.map];
                        body.series = {
                            games: m.seriesGames,
                            swap_sides: !!m.swapSides,
                            maps: selectedMaps,
                            faction_pairs: m.factionPairs || [],
                        };
                    }
                    m.snapshot = await api("/api/match/start", body);
                    m.statusError = "";
                    if (state.page === "match") {
                        render();
                        if (hadFocus && document.activeElement === document.body) $("match-status")?.focus();
                    }
                    pollMatch(true);
                } catch (error) { queueFeedback.textContent = errorText(error); }
                finally {
                    m.submitting = false;
                    updateMatchControls();
                    if (hadFocus && submit.isConnected && document.activeElement === document.body) submit.focus();
                }
            }, "button primary");
            submit.id = "match-submit";
            describeControl(submit, "Add this match or series to the queue with the chosen settings. Studio runs it as soon as an engine slot is available.");
            submit.disabled = !canQueueMatch(m);
            settings.append(minuteLabel, skipLabel, replayLabel, telemetryLabel, submit);
            panel.append(settings, queueFeedback);
            if (content.warnings.length) panel.append(notice("Scan warnings: " + content.warnings.join("; "), true));
        }
    }
    panel.append(liveGames, tracker, scoreboard);
    const historyPanel = element("div", "panel");
    historyPanel.id = "match-history-panel";
    historyPanel.append(element("h2", "", "Match history"),
        element("p", "muted", "Persisted outcomes, logs, and replays linked to participating project checkpoints and install status. Deleting history also deletes its saved logs and replays."));
    const storageSummary = element("p", "muted");
    storageSummary.id = "match-history-storage";
    storageSummary.setAttribute("role", "status");
    const filterRow = element("div", "history-filters");
    const [projFilterLbl, projFilterInput] = textInput("Project", m.historyFilters.project, "e.g. MyAI");
    const [profFilterLbl, profFilterInput] = textInput("Profile", m.historyFilters.profile, "e.g. hard");
    const [mapFilterLbl, mapFilterInput] = textInput("Map", m.historyFilters.map, "Map name");
    const [ckptFilterLbl, ckptFilterInput] = textInput("Checkpoint", m.historyFilters.checkpoint, "Commit prefix");
    const syncFilters = () => {
        m.historyFilters = {
            project: projFilterInput.value,
            profile: profFilterInput.value,
            map: mapFilterInput.value,
            checkpoint: ckptFilterInput.value,
        };
    };
    filterRow.append(projFilterLbl, profFilterLbl, mapFilterLbl, ckptFilterLbl,
        button("Apply filters", () => { syncFilters(); loadMatchHistory(0); }),
        button("Clear", () => {
            m.historyFilters = {project: "", profile: "", map: "", checkpoint: ""};
            projFilterInput.value = profFilterInput.value = mapFilterInput.value = ckptFilterInput.value = "";
            loadMatchHistory(0);
        }));
    const historyActions = element("div", "row");
    const deleteAll = button(
        "Delete all history",
        () => deleteMatchHistory({all: true}),
        "action",
        "Permanently delete every saved match history entry along with all saved run logs and replays, including entries on other pages or hidden by filters."
    );
    deleteAll.id = "match-history-delete-all";
    const deleteFeedback = element("p", "muted");
    deleteFeedback.id = "match-history-delete-feedback";
    deleteFeedback.setAttribute("role", "status");
    historyActions.append(deleteAll, deleteFeedback);
    const historyBody = element("div");
    historyBody.id = "match-history-body";
    const pagination = historyPagination("match-history-pagination",
        () => m.historyOffset, () => m.historyNext, loadMatchHistory);
    historyPanel.append(storageSummary, filterRow, historyActions, historyBody, pagination);
    renderMatchHistory(historyBody);
    target.append(panel, historyPanel);
}
function isMatchActive(snapshot) {
    return ["running", "cancelling"].includes(snapshot?.state);
}
function isScanActive(snapshot) {
    return snapshot?.operation === "scan" && isMatchActive(snapshot);
}
function canCancelMatch(match) {
    return !!match.snapshot?.id && match.snapshot.state === "running" && !match.cancellingId;
}
function canQueueMatch(match) {
    return !match.submitting && !match.scanStarting &&
        (!isMatchActive(match.snapshot) || (match.snapshot.operation === "match" && match.snapshot.state === "running"));
}
function updateMatchControls() {
    const m = state.match, start = $("match-scan"), cancel = $("match-cancel"), submit = $("match-submit");
    if (start) start.disabled = !state.settings || m.scanStarting || isMatchActive(m.snapshot);
    if (cancel) {
        cancel.disabled = !canCancelMatch(m);
        cancel.textContent = m.snapshot?.operation === "match" ? "Cancel queue" : "Cancel operation";
    }
    if (submit) submit.disabled = !canQueueMatch(m);
}
function setScanProgress(node, snapshot) {
    node.hidden = !isScanActive(snapshot);
    const progress = snapshot?.scan_progress;
    if (progress?.total > 0) {
        node.max = progress.total;
        node.value = progress.checked;
    } else {
        node.removeAttribute("value");
    }
}
function matchStatusText(snapshot, error, cacheError = "") {
    if (error) return "Status unavailable: " + error + ". Retrying…";
    if (cacheError) return "Saved scan results unavailable: " + cacheError + ". Scan installed content to refresh.";
    if (!snapshot || snapshot.state === "idle") return "No scan or match started.";
    if (snapshot.operation === "match" && snapshot.games?.length) {
        const active = snapshot.games.filter(game => trackedGameActive.has(game.state)).length;
        const queued = snapshot.games.filter(game => game.state === "queued").length;
        const finished = snapshot.games.length - active - queued;
        const historyErrors = snapshot.history_errors || [];
        const historyError = historyErrors.length === 1 ? ` · ${historyErrors[0]}`
            : historyErrors.length ? ` · ${historyErrors.length} runs could not be saved to match history` : "";
        if (snapshot.state === "running") {
            if (snapshot.parallel_games === 0 && queued) {
                return `New launches paused · ${active} active · ${queued} queued · ${finished} finished${historyError}`;
            }
            return `${active} active · ${snapshot.parallel_games} parallel limit · ${queued} queued · ${finished} finished${historyError}`;
        }
        if (snapshot.state === "cancelling") return `Cancelling queue · ${active} stopping`;
        return `Test queue ${snapshot.state} · ${finished} resolved${historyError}`;
    }
    const status = snapshot.error || `${snapshot.state}: ${snapshot.message || ""}`;
    if (!isScanActive(snapshot)) return status;
    const seconds = Math.floor(snapshot.elapsed_seconds || 0);
    const elapsed = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    const progress = snapshot.scan_progress;
    const maps = progress && snapshot.state === "running" ? ` · ${progress.checked}/${progress.total} maps checked` : "";
    return `${status}${maps} · elapsed ${elapsed}`;
}
function updateMatchStatus() {
    const m = state.match, statusBox = $("match-status"), scanProgress = $("scan-progress");
    $("game-parallel-control")?.updateLimit?.();
    if (statusBox) {
        const status = matchStatusText(m.snapshot, m.statusError, m.cacheError);
        if (statusBox.textContent !== status) statusBox.textContent = status;
    }
    if (scanProgress) setScanProgress(scanProgress, m.snapshot);
    updateMatchControls();
    renderSeriesScoreboard($("series-scoreboard"), m.snapshot?.series_scores);
    renderMatchTracker($("match-tracker"), m.snapshot);
    renderLiveTests($("live-test-games"), m.snapshot);
    updateExperimentStatus();
}
let matchPoll = null;
async function pollMatch(restart = false) {
    if (matchPoll && !restart) return;
    const poll = {};
    matchPoll = poll;
    try {
        while (matchPoll === poll) {
            let snapshot;
            const controller = new AbortController();
            const timeout = setTimeout(() => controller.abort(), 5000);
            try {
                snapshot = await api("/api/match/status", undefined, controller.signal);
                if (matchPoll !== poll) return;
                state.match.statusError = "";
            } catch (error) {
                if (matchPoll !== poll) return;
                state.match.statusError = error.name === "AbortError" ? "request timed out" : errorText(error);
                updateMatchStatus();
                await new Promise(resolve => setTimeout(resolve, 1500));
                continue;
            } finally { clearTimeout(timeout); }
            if (snapshot.state === "idle" && state.match.cached) {
                updateMatchStatus();
                return;
            }
            const foundActiveScan = isScanActive(snapshot) && state.match.snapshot?.id !== snapshot.id;
            if (foundActiveScan) {
                state.match.content = null;
                state.match.cached = false;
                state.match.cacheError = "";
                state.match.cacheKey = "";
                state.match.scanSettingsKey = "";
            }
            const previous = state.match.snapshot;
            state.match.snapshot = snapshot;
            if (foundActiveScan && state.page === "match") render();
            else updateMatchStatus();
            if (!isMatchActive(snapshot)) {
                if (snapshot.operation === "scan") {
                    if (snapshot.state === "completed" &&
                        state.match.scanSettingsKey === matchSettingsKey(state.settings)) {
                        state.match.content = snapshot.result.content;
                        state.match.cached = false;
                        state.match.cacheError = "";
                        state.match.cacheKey = state.match.scanSettingsKey;
                    } else {
                        state.match.cacheKey = "";
                        await loadCachedMatchContent();
                    }
                } else if (snapshot.operation === "match") {
                    await loadMatchHistory();
                } else if (snapshot.operation === "experiment") {
                    const completed = snapshot.state === "completed" &&
                        previous?.id === snapshot.id && isMatchActive(previous);
                    if (completed) state.experiments.selected = snapshot.id;
                    await loadExperimentHistory(false, completed ? 0 : state.experiments.historyOffset);
                }
                if (matchPoll === poll && snapshot.operation === "scan" && ["match", "experiments"].includes(state.page)) render();
                break;
            }
            await new Promise(resolve => setTimeout(resolve, 1500));
        }
    } finally { if (matchPoll === poll) matchPoll = null; }
}
const EDITOR_PAGES = new Set(["overview", "opening", "production", "economy", "defense", "combat", "units", "placement", "advanced"]);
function navigate(page) {
    if (state.page === "telemetry" && page !== "telemetry" && typeof window.stopTelemetryLivePolling === "function") {
        window.stopTelemetryLivePolling();
    }
    if (EDITOR_PAGES.has(page) || window.StudioCustomDesign?.isDesignPage(page, activeDesignUi())) {
        state.lastEditorPage = page;
    }
    state.page = page;
    render();
    if (page === "match") {
        loadMatchHistory();
        pollMatch();
    }
    if (page === "experiments") loadExperimentHistory(true);
}
function render() {
    $("breadcrumb").textContent = getPageEntry(state.page)[0];
    document.querySelectorAll("#navigation button[data-page]").forEach(b => {
        b.classList.toggle("active", b.dataset.page === state.page);
        if (b.dataset.page === state.page) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    const target = $("content"); target.replaceChildren(header(state.page));
    if (state.page === "projects") {
        projectsView(target);
        return;
    }
    if (state.page === "runtime") {
        runtimeView(target);
        return;
    }
    if (state.page === "import") {
        importView(target);
        return;
    }
    if (state.page === "manage") {
        message("");
        manageAIs(target);
        return;
    }
    if (state.page === "experiments") {
        experimentView(target);
        return;
    }
    if (state.page === "replays") {
        playedGamesView(target);
        return;
    }
    if (state.page === "telemetry") {
        if (typeof window.telemetryInspectorView === "function") {
            window.telemetryInspectorView(target);
        } else {
            target.append(notice("Telemetry Inspector module is unavailable.", true));
        }
        return;
    }
    if (!state.profile && state.page !== "match") {
        const empty = element("div", "panel");
        const actions = element("div", "row");
        actions.append(
            button("New AI from BAR", () => createProject("", "bar"), "button primary"),
            button("New AI from scratch", () => createProject("", "scratch")),
            button("New Rust AI from scratch", () => createProject("", "rust"))
        );
        empty.append(element("h2", "", "Create your first AI"),
            element("p", "muted", "Start with a copy of the BARbarIAn hard profile from an installed game, or create a minimal from-scratch native C++ or Rust AI. The original game files stay unchanged."),
            actions);
        target.append(empty); return;
    }
    try {
        const customHandled = window.StudioCustomDesign?.renderPage(state.page, target, {
            project: selectedProject(),
            profile: selectedProject()?.profiles.find(p => p.key === state.profile) || null,
            profileKey: state.profile,
            files: state.files,
            find,
            assign,
            status,
            api,
            notice,
            button,
            navigate,
            validate: () => showValidation(C.validateProfile(state.files, state.catalog)),
            saveAndInstall: (thenTest = false) => saveAndInstall({thenTest: Boolean(thenTest)}),
            cloneProject,
            legacyNativeBanner: () => legacyNativeBanner(selectedProject()),
            setActiveFile: path => { state.file = path; },
            renderAdvanced: advanced,
        });
        if (customHandled) return;
        if (state.page === "overview") overview(target);
        else if (state.page === "opening") opening(target);
        else if (state.page === "advanced") advanced(target);
        else if (state.page === "match") matchView(target);
        else {
            const hasTemplates = state.page === "defense" && find("config/defense_templates.json");
            if (hasTemplates) defenseTemplatesView(target);
            const selected = chooseFile(state.page);
            if (!selected) {
                if (!hasTemplates) target.append(notice("No corresponding configuration file exists in this profile.", true));
            }
            else if (state.page === "production") production(target, selected);
            else configPage(target, state.page, selected);
        }
    } catch (error) {
        target.append(notice(state.page === "match"
            ? "Cannot display Test match: " + errorText(error)
            : "Cannot display this file: " + errorText(error) + ". Use All files to inspect the source.", true));
    }
}
function showValidation({errors, warnings}, title = "Validate profile", next = null) {
    const box = element("div");
    if (!errors.length && !warnings.length) box.append(notice("No static issues found."));
    for (const [heading, findings] of [["Blocking errors", errors], ["Advisory warnings", warnings]]) {
        if (!findings.length) continue;
        box.append(element("h3", "", `${heading} (${findings.length})`));
        const list = element("ul");
        for (const item of findings) {
            const row = element("li");
            row.append(button(`${item.path}:${item.line}`, () => {
                state.file = item.path;
                $("dialog").close();
                navigate("advanced");
                const textarea = document.querySelector("textarea[data-source]");
                if (textarea) {
                    const offset = textarea.value.split("\n").slice(0, item.line - 1)
                        .reduce((total, line) => total + line.length + 1, 0);
                    textarea.focus();
                    textarea.setSelectionRange(offset, offset);
                }
            }, "action", "Open this file at the reported line so you can inspect or fix the issue."), element("p", "", item.location ? `${item.location} · ${item.message}` : item.message));
            list.append(row);
        }
        box.append(list);
    }
    if (!state.catalog) box.append(element("p", "muted", "Load a unit catalog to check unit IDs and factory build options."));
    if (next) box.append(button("Save with warnings", next, "button primary"));
    showDialog(title, box);
}

function confirmValidation(report) {
    return new Promise(resolve => {
        const dialog = $("dialog");
        function finish(accepted) {
            dialog.removeEventListener("close", cancel);
            resolve(accepted);
        }
        function cancel() { if (!dialog.open) finish(false); }
        dialog.addEventListener("close", cancel);
        showValidation(report, "Review profile warnings", () => {
            finish(true);
            dialog.close();
        });
    });
}

async function save() {
    if (state.saving) return false;
    try {
        const changed = dirty();
        if (!changed.length) return true;
        const changedPaths = new Set(changed.map(file => file.path));
        const current = C.validateProfile(state.files, state.catalog);
        const previous = C.validateProfile(state.files.map(file => ({...file, text: file.original})), state.catalog);
        const findingKey = item => JSON.stringify([item.path, item.code, item.location, item.message]);
        const priorErrors = new Set(previous.errors.map(findingKey));
        const priorWarnings = new Set(previous.warnings.map(findingKey));
        const errors = current.errors.filter(item => !priorErrors.has(findingKey(item)) ||
            (item.code === "json-syntax" && changedPaths.has(item.path)));
        const warnings = current.warnings.filter(item => !priorWarnings.has(findingKey(item)));
        if (errors.length) {
            showValidation({errors, warnings}, "Fix errors before saving");
            return false;
        }
        state.saving = true; status();
        if (warnings.length && !await confirmValidation({errors, warnings})) return false;
        const submitted = changed.map(f => ({path: f.path, text: f.text, sha256: f.sha256}));
        const result = await api("/api/save", {project: state.project, profile: state.profile, files: submitted});
        for (const saved of result.files) {
            const file = find(saved.path);
            const snapshot = submitted.find(f => f.path === saved.path);
            if (file && snapshot) { file.original = snapshot.text; file.sha256 = saved.sha256; }
        }
        await refreshBaseline();
        await loadInstallStatus();
        render();
        message("Profile changes saved. Install the AI before testing in BAR." +
            (warnings.length ? ` Saved with ${warnings.length} advisory ${warnings.length === 1 ? "warning" : "warnings"}.` : ""), warnings.length > 0);
        return true;
    } catch (error) { message("Save failed: " + errorText(error), true); return false; }
    finally { state.saving = false; status(); }
}
async function installActiveProject() {
    if (!state.project) throw Error("Select an AI project first.");
    if (!state.settings) throw Error("Inspect and save a BAR installation selection first.");
    if (dirty().length) throw Error("Save or discard profile changes before installing.");
    const confirmations = [];
    let result;
    for (;;) {
        result = await api("/api/install", {
            project: state.project,
            bar_root: state.settings.bar_root,
            engine: state.settings.engine,
            confirmations
        });
        if (!result.confirmation) break;
        if (confirmations.includes(result.confirmation)) throw Error("The requested confirmation was not accepted.");
        if (!confirm(result.confirmation)) return {cancelled: true};
        confirmations.push(result.confirmation);
    }
    if (result.cache_updated) {
        state.match.cacheKey = "";
        await loadCachedMatchContent();
    }
    await loadInstallStatus();
    return {cancelled: false, result};
}
async function saveAndInstall({thenTest = false} = {}) {
    if (state.saving) return;
    try {
        if (dirty().length) {
            if (!await save()) return;
            if (dirty().length) return;
        }
        if (!state.settings) {
            message("Configure a BAR installation and engine before installing.", true);
            navigate("manage");
            return;
        }
        state.saving = true; status();
        const title = selectedProject()?.name || state.project;
        const outcome = await installActiveProject();
        if (outcome.cancelled) {
            message("Installation cancelled. No changes were made.");
            return;
        }
        const msg = outcome.result.changed
            ? `${title} saved and installed.${outcome.result.cache_updated ? " Test Match profiles updated." : ""}`
            : `${title} is already installed and up to date.`;
        message(msg);
        if (thenTest) navigate("match");
        else if (["match", "overview", "zathras_overview", "manage", "projects", "runtime"].includes(state.page)) render();
    } catch (error) {
        message("Save & install failed: " + errorText(error), true);
    } finally {
        state.saving = false; status();
    }
}
function review() {
    const box = element("div");
    box.append(button("Discard all unsaved changes", () => {
        if (!confirm("Discard every unsaved change in this profile?")) return;
        for (const file of dirty()) assign(file, file.original);
        $("dialog").close(); message("Unsaved changes discarded."); render();
    }));
    for (const file of dirty()) {
        const details = element("details"), before = file.original.split("\n"), after = file.text.split("\n");
        let start = 0, endBefore = before.length, endAfter = after.length;
        while (start < endBefore && start < endAfter && before[start] === after[start]) start++;
        while (endBefore > start && endAfter > start && before[endBefore - 1] === after[endAfter - 1]) { endBefore--; endAfter--; }
        details.append(element("summary", "", file.path),
            button("Restore this file", () => {
                if (!confirm(`Discard unsaved changes to ${file.path}?`)) return;
                assign(file, file.original); $("dialog").close(); render();
            }),
            element("pre", "", `From line ${start + 1}\n\nBEFORE\n${before.slice(start, endBefore).join("\n")}\n\nAFTER\n${after.slice(start, endAfter).join("\n")}`));
        box.append(details);
    }
    showDialog("Review changes", box);
}
function comparisonChanges(file, headings) {
    const wrap = element("div", "table-wrap"), table = element("table", "comparison-table"), row = element("tr");
    for (const name of ["JSON path", ...headings]) {
        const header = element("th", "", name);
        header.scope = "col"; row.append(header);
    }
    const head = element("thead"), body = element("tbody");
    head.append(row); table.append(head, body); wrap.append(table);
    for (const change of file.changes) {
        const row = element("tr"), pathCell = element("th", "comparison-path");
        pathCell.scope = "row";
        const path = change.path.reduce((result, key) => `${result}[${JSON.stringify(key)}]`, "$");
        pathCell.append(element("code", "", path));
        const units = new Set([...change.units, ...change.path.filter(key => typeof key === "string" && friendlyUnitName(key))]);
        for (const id of units) {
            const unit = element("span", "comparison-unit");
            unit.append(unitIcon(id), element("span", "", unitLabel(id)));
            pathCell.append(unit);
        }
        row.append(pathCell);
        for (const value of [change.left, change.right]) {
            const cell = element("td");
            cell.append(value === null ? element("span", "muted", "Absent") : element("pre", "", value));
            row.append(cell);
        }
        body.append(row);
    }
    return gridTable(table, wrap, `changes in ${file.path}`).shell;
}
function comparisonLines(file) {
    const diff = window.StudioEditors.lineDiff(file.left, file.right);
    if (!diff.length) return notice("Only line-ending characters differ.");
    const view = element("div", "comparison-lines"), table = element("table"), head = element("thead"), body = element("tbody"), row = element("tr");
    table.setAttribute("aria-label", `Line differences in ${file.path}`);
    ["Active", "Target", "Source"].forEach(name => {
        const label = element("th", "", name);
        label.scope = "col"; row.append(label);
    });
    head.append(row); table.append(head, body); view.append(table);
    for (const line of diff) {
        const row = element("tr", `comparison-${line.kind}`);
        if (line.kind === "hunk") {
            const label = element("td", "muted", "⋯ Unchanged lines ⋯");
            label.colSpan = 3; row.append(label);
        } else {
            const marker = line.kind === "added" ? "+" : line.kind === "removed" ? "−" : " ";
            row.append(element("td", "comparison-line-number", line.left ?? ""),
                element("td", "comparison-line-number", line.right ?? ""),
                element("td", "comparison-source", `${marker} ${line.text}`));
        }
        body.append(row);
    }
    return gridTable(table, view, `line differences in ${file.path}`, {
        isData: row => !row.classList.contains("comparison-hunk"),
        hideSeparators: true,
    }).shell;
}
function compareProfiles() {
    const activeProject = selectedProject();
    const active = activeProject?.profiles.find(profile => profile.key === state.profile);
    if (!active) return;
    const projects = state.projects.map(project => ({...project, profiles: project.profiles.filter(profile =>
        project.key !== activeProject.key || profile.key !== active.key)})).filter(project => project.profiles.length);
    const box = element("div"), activeName = `${activeProject.name} / ${active.name}`;
    box.append(element("p", "muted", `Active profile: ${activeName}. The comparison includes unsaved edits on the active side.`));
    if (!projects.length) {
        box.append(notice("Create another profile to compare with the active profile."));
        showDialog("Compare profiles", box);
        return;
    }
    const controls = element("div", "row comparison-controls"), feedback = element("p", "muted"), result = element("div");
    feedback.setAttribute("role", "status");
    const project = dropdown("Target project", projects.map(({key, name}) => [key, name]),
        (projects.find(project => project.key === state.project) || projects[0]).key, updateProfiles);
    const profile = dropdown("Target saved profile", [], "", clear);
    const projectInput = project.querySelector("select"), profileInput = profile.querySelector("select");
    const raw = element("input"), rawLabel = element("label", "option-check comparison-raw", "Show raw source differences");
    raw.type = "checkbox"; raw.hidden = false; rawLabel.hidden = true; rawLabel.prepend(raw);
    describeControl(raw, "Show exact source changes, including comments and formatting that the settings comparison may omit.");
    let request = 0, comparison = null;
    function clear() { request++; comparison = null; feedback.textContent = ""; result.replaceChildren(); rawLabel.hidden = true; }
    function updateProfiles() {
        const target = projects.find(item => item.key === projectInput.value);
        selectOptions(profileInput, target.profiles.map(({key, name}) => [key, name]), target.profiles[0].key);
        clear();
    }
    function showResults() {
        if (!comparison) return;
        const files = comparison.files.filter(file => raw.checked || file.kind !== "formatting");
        const formatted = comparison.files.length - files.length;
        const kinds = [["added", "Added"], ["removed", "Removed"], ["modified", "Modified"], ["formatting", "Text only"]];
        feedback.textContent = files.length
            ? kinds.map(([key, label]) => `${label} ${files.filter(file => file.kind === key).length}`).join(" · ")
            : "No differences found.";
        if (formatted) feedback.textContent += ` ${formatted} JSONC ${formatted === 1 ? "file has" : "files have"} text-only changes.`;
        result.replaceChildren();
        files.forEach((file, index) => {
            const details = element("details"), title = element("summary", "", file.path), body = element("div", "tree-body");
            title.append(element("span", "tag", kinds.find(([key]) => key === file.kind)[1]));
            details.append(title, body); result.append(details);
            function populate() {
                if (!details.open || body.childNodes.length) return;
                if (file.parseError) body.append(notice(`JSONC could not be parsed: ${file.parseError}`, true));
                body.append(!raw.checked && file.changes ? comparisonChanges(file, comparison.headings) : comparisonLines(file));
            }
            details.addEventListener("toggle", populate);
            if (!index) { details.open = true; populate(); }
        });
    }
    raw.addEventListener("change", showResults);
    controls.append(project, profile, button("Compare", async () => {
        clear();
        const thisRequest = request;
        const target = projects.find(item => item.key === projectInput.value);
        const saved = target.profiles.find(item => item.key === profileInput.value);
        const left = state.files.map(({path, text}) => ({path, text}));
        feedback.textContent = "Loading saved profile…";
        try {
            const query = new URLSearchParams({project: target.key, profile: saved.key});
            const response = await api(`/api/profile?${query}`);
            if (thisRequest !== request || !box.isConnected || !$('dialog').open) return;
            comparison = {files: window.StudioEditors.compareFiles(left, response.files),
                headings: [activeName, `${target.name} / ${saved.name}`]};
            rawLabel.hidden = !comparison.files.length;
            showResults();
        } catch (error) {
            if (thisRequest === request) feedback.textContent = `Comparison failed: ${errorText(error)}`;
        }
    }));
    updateProfiles();
    box.append(controls, rawLabel, feedback, result);
    showDialog("Compare profiles", box);
}
async function projectHistory() {
    const project = state.project, profile = state.profile;
    const box = element("div"), feedback = element("p", "muted"), list = element("div");
    const [label, input] = textInput("Checkpoint description", "", "e.g. Adjust swarm production");
    const diffView = element("div");
    let diffRequest = 0;
    async function showDiff(revisions) {
        const request = ++diffRequest;
        diffView.replaceChildren(element("p", "muted", "Loading checkpoint diff…"));
        try {
            const {paths, patch} = await api("/api/history/diff", {project, ...revisions});
            if (request !== diffRequest) return;
            const files = element("ul");
            for (const path of paths) files.append(element("li", "", path));
            diffView.replaceChildren(element("h3", "", "Changed files"),
                paths.length ? files : element("p", "muted", "No differences."),
                element("pre", "checkpoint-diff", patch));
        } catch (error) {
            if (request === diffRequest) diffView.replaceChildren(notice(errorText(error), true));
        }
    }
    box.append(element("p", "muted", "History covers the entire AI project, including every profile. Save is separate from creating a checkpoint. History is local and is not a backup."),
        label, feedback, list, diffView);
    showDialog("Project history", box);
    function draw(checkpoints) {
        list.replaceChildren(element("h3", "", "Checkpoints"));
        const choices = checkpoints.map(checkpoint => [checkpoint.id,
            `${checkpoint.description} · ${checkpoint.id.slice(0, 12)}`]);
        let base = checkpoints.at(-1)?.id;
        let commit = "";
        const compare = element("div", "row");
        compare.append(dropdown("From checkpoint", choices, base, value => { base = value; }),
            dropdown("To", [["", "Current saved files"], ...choices], commit, value => { commit = value; }),
            button("Compare", () => showDiff({base, ...(commit ? {commit} : {})}), "action",
                "Show the file changes between the selected snapshots. This leaves the current project as it is."));
        list.append(compare);
        for (const checkpoint of checkpoints) {
            const row = element("div", "chain-card"), details = element("div");
            details.append(element("strong", "", checkpoint.description),
                element("p", "muted", `${checkpoint.date} · ${checkpoint.id.slice(0, 12)}`));
            const restore = button("Restore this checkpoint", async () => {
                if (state.saving || state.project !== project) return;
                if (dirty().length) { feedback.textContent = "Save or discard this profile's unsaved edits before restoring."; return; }
                if (!confirm(`Restore "${checkpoint.description}" across the entire AI project? The project must have no uncheckpointed changes. This changes files but does not erase history.`)) return;
                state.saving = true; status(); restore.disabled = true;
                let restored = false;
                try {
                    await api("/api/history/restore", {project, commit: checkpoint.id, confirm: true});
                    restored = true;
                    await refreshState(project, profile);
                    await loadProfile();
                    $("dialog").close();
                    message("Checkpoint restored as project file changes. Create a checkpoint to record the restore.");
                } catch (error) {
                    feedback.textContent = (restored ? "Restore succeeded, but reloading failed: " : "Restore failed: ") + errorText(error);
                } finally { state.saving = false; status(); restore.disabled = false; }
            });
            row.append(details, button("View diff", () => showDiff({commit: checkpoint.id})), restore); list.append(row);
        }
    }
    const create = button("Create checkpoint", async () => {
        if (state.saving || state.project !== project) return;
        if (dirty().length) { feedback.textContent = "Save or discard this profile's unsaved edits before creating a checkpoint."; return; }
        state.saving = true; status(); create.disabled = true;
        try {
            const result = await api("/api/history/checkpoint", {project, description: input.value.trim()});
            input.value = ""; draw(result.checkpoints); feedback.textContent = "Checkpoint created.";
        } catch (error) { feedback.textContent = "Checkpoint failed: " + errorText(error); }
        finally { state.saving = false; status(); create.disabled = false; }
    }, "button primary");
    box.insertBefore(create, feedback);
    try {
        const result = await api("/api/history", {project});
        draw(result.checkpoints);
    } catch (error) { feedback.textContent = "History unavailable: " + errorText(error); }
}
function cloneProfile() {
    if (state.saving) { message("Wait for the save to finish.", true); return; }
    const box = element("div"), [label, input] = textInput("New profile name", state.profile + " copy");
    box.append(element("p", "muted", "Create an independent copy of the saved profile. Unsaved changes are not included."), label,
        button("Duplicate profile", async () => {
            try {
                if (!confirmDiscard()) return;
                const result = await api("/api/clone", {project: state.project, profile: state.profile, name: input.value});
                $("dialog").close(); await refreshState(state.project, result.profile); await loadProfile();
                message("Profile duplicated.");
            } catch (error) { message(errorText(error), true); }
        }, "button primary"));
    showDialog("Duplicate profile", box);
}
function cloneProject() {
    if (state.saving) { message("Wait for the save to finish.", true); return; }
    const box = element("div"), [label, input] = textInput("New AI name", "");
    box.append(element("p", "muted", "Copy this project's saved profiles into a new independent AI. The original remains unchanged."), label,
        button("Create AI", async () => {
            try {
                if (!confirmDiscard()) return;
                const result = await api("/api/clone-project", {project: state.project, name: input.value});
                $("dialog").close(); await refreshState(result.project, state.profile); await loadProfile();
                message("AI created from the selected project." + (result.history_error ? " Project history unavailable: " + result.history_error : ""), !!result.history_error);
            } catch (error) { message(errorText(error), true); }
        }, "button primary"));
    showDialog("Create an AI", box);
}
function createProject(project = "", initialTemplate = "bar") {
    if (state.saving) { message("Wait for the save to finish.", true); return; }
    const box = element("div"), [nameLabel, name] = textInput(project ? "Profile name" : "AI name");
    const [rootLabel, root] = textInput("BAR installation folder", state.settings?.bar_root || state.defaultBarRoot, "C:\\Games\\Beyond-All-Reason");
    const sourceBox = element("div"), feedback = element("p", "muted");
    feedback.setAttribute("role", "status");
    const description = element("p", "muted");
    const barSection = element("div");
    let source = null;
    let searchRequest = 0;
    let templateSelect = null;
    root.addEventListener("input", () => {
        searchRequest++;
        source = null;
        sourceBox.replaceChildren();
        feedback.textContent = "";
    });
    barSection.append(rootLabel, button("Find installed game versions", async () => {
        const request = ++searchRequest;
        source = null;
        sourceBox.replaceChildren();
        feedback.textContent = "Finding installed game versions…";
        try {
            const result = await api("/api/sources", {bar_root: root.value});
            if (request !== searchRequest) return;
            source = element("select");
            describeControl(source, "Choose the installed game to copy the Hard profile from. Different releases can ship different settings and scripts.");
            const choices = [["", "Choose a game version"], ...result.sources.map(item => [item.label, item.label])];
            selectOptions(source, choices, result.suggested || "");
            const label = element("label", "field", "Source game version"); label.append(source);
            sourceBox.replaceChildren(label);
            feedback.textContent = result.suggested ? "Suggested from the last game log; verify it is the version you want." :
                result.sources.length ? "Choose the game version to copy." : "No installed game sources were found.";
        } catch (error) {
            if (request === searchRequest) feedback.textContent = errorText(error);
        }
    }), sourceBox);
    const barCopy = "Select an installed game version to copy its working hard profile. The source and your existing AIs are not changed.";
    const scratchCopy = "Create a minimal native C++ SkirmishAI using Recoil's OOAICallback wrapper (no BARbarIAn code). Open AI runtime afterward to generate its DLL.";
    const rustCopy = "Create a minimal native Rust SkirmishAI using Recoil's C AI interface (no BARbarIAn code). Open AI runtime afterward to generate its DLL with Cargo.";
    if (!project) {
        templateSelect = element("select");
        selectOptions(templateSelect, [
            ["bar", "BARbarIAn hard profile (from installed BAR)"],
            ["scratch", "From-scratch native C++ AI (minimal Recoil template)"],
            ["rust", "From-scratch native Rust AI (minimal Recoil template)"]
        ], initialTemplate === "scratch" || initialTemplate === "rust" ? initialTemplate : "bar");
        const templateLabel = element("label", "field", "Starting point");
        templateLabel.append(templateSelect);
        const updateMode = () => {
            const mode = templateSelect.value;
            const isNative = mode === "scratch" || mode === "rust";
            description.textContent = mode === "rust" ? rustCopy : mode === "scratch" ? scratchCopy : barCopy;
            barSection.hidden = isNative;
            feedback.textContent = "";
        };
        templateSelect.addEventListener("change", updateMode);
        updateMode();
        box.append(description, templateLabel, nameLabel, barSection, feedback);
    } else {
        description.textContent = barCopy;
        box.append(description, nameLabel, barSection, feedback);
    }
    box.append(button(project ? "Create profile" : "Create AI", async event => {
        if (state.saving) return;
        const submit = event.currentTarget;
        let started = false;
        try {
            const selectedTemplate = !project ? templateSelect?.value : "bar";
            const isNative = selectedTemplate === "scratch" || selectedTemplate === "rust";
            if (!isNative && (!source || !source.value)) throw Error("Find and choose an installed game version first.");
            if (!confirmDiscard()) return;
            state.saving = started = true; status(); submit.disabled = true;
            let result;
            if (isNative) {
                result = await api("/api/create-project", {template: selectedTemplate, name: name.value});
            } else {
                const input = {bar_root: root.value, source: source.value, name: name.value};
                result = project
                    ? await api("/api/project/manage", {...input, project, action: "create_profile"})
                    : await api("/api/create-project", input);
            }
            await refreshState(result.project, result.profile || (isNative ? "default" : "hard")); await loadProfile(); $("dialog").close();
            const history = result.history_error ? "\nProject history unavailable: " + result.history_error : "";
            const note = selectedTemplate === "rust"
                ? "From-scratch Rust AI created. Open AI runtime to generate its DLL."
                : selectedTemplate === "scratch"
                    ? "From-scratch C++ AI created. Open AI runtime to generate its DLL."
                    : `${project ? "Profile" : "AI"} created from the selected game version.`;
            message(note + history, !!history);
        } catch (error) { feedback.textContent = errorText(error); }
        finally {
            if (started) { state.saving = false; status(); submit.disabled = false; }
        }
    }, "button primary"));
    showDialog(project ? "New profile from BAR" : "New AI", box);
}
async function projectArchiveRequest(url, file) {
    const response = await fetch(url, {
        headers: {
            "X-Workshop-Token": window.WORKSHOP_TOKEN,
            ...(clientId ? {"X-Workshop-Client": clientId} : {})
        },
        ...(file ? {method: "POST", body: file} : {})
    });
    if (!response.ok) {
        const detail = await response.json();
        throw Error(detail.error || `Request failed (${response.status})`);
    }
    return response;
}
async function downloadArchive(url, filename) {
    const response = await projectArchiveRequest(url);
    const link = element("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function workspaceFeedback() {
    const feedback = element("p", "muted");
    feedback.setAttribute("role", "status");
    return feedback;
}
function nativeRuntimePanel(project) {
    const panel = element("section", "panel workspace-manager native-runtime");
    const head = element("div", "panel-head native-runtime-head");
    const summaryLabel = element("h2", "", "AI runtime");
    const summaryBadge = element("span", "native-runtime-summary-badge");
    summaryBadge.hidden = true;
    head.append(summaryLabel, summaryBadge);
    const body = element("div", "native-runtime-body");
    const statusCard = element("div", "native-build-status");
    statusCard.hidden = true;
    const statusHead = element("div", "native-build-status-head");
    const statusSpinner = element("span", "native-build-indicator");
    statusSpinner.setAttribute("aria-hidden", "true");
    const statusBadge = element("span", "native-build-badge");
    const statusMeta = element("span", "native-build-meta");
    statusHead.append(statusSpinner, statusBadge, statusMeta);
    const progressBar = element("progress", "native-build-progress");
    progressBar.setAttribute("aria-label", "DLL build progress");
    progressBar.hidden = true;
    const feedback = workspaceFeedback();
    feedback.classList.add("native-build-message");
    const progressDetail = element("p", "native-build-detail path");
    progressDetail.hidden = true;
    const buildActions = element("div", "workspace-manager-actions native-build-actions");
    buildActions.hidden = true;
    statusCard.append(statusHead, progressBar, feedback, progressDetail, buildActions);
    const info = element("div"), controls = element("div", "workspace-manager-actions");
    controls.hidden = true;
    const log = element("pre", "native-runtime-log");
    log.hidden = true;
    log.tabIndex = 0;
    log.setAttribute("aria-label", "Native build log");
    const keys = {project};
    const query = new URLSearchParams(keys);
    const url = `/api/runtime?${query}`;
    const cppKeys = {project};
    const cppUrl = `/api/cpp?${query}`;
    const setup = element("div", "native-runtime-setup");
    let chosenBuildEngine = "";
    const buildEngineSelect = element("select");
    describeControl(buildEngineSelect, "Choose which Recoil engine version Studio builds the native DLL against. Match your selected BAR engine to install it.");
    const buildEngineField = element("label", "field", "Build target engine");
    buildEngineField.append(buildEngineSelect);
    buildEngineField.hidden = true;
    buildEngineSelect.addEventListener("change", () => {
        chosenBuildEngine = buildEngineSelect.value;
        renderRequirements();
    });
    const cpp = button("Enable C++", () => {
        const enabling = !cppStatus.enabled;
        return run(async () => {
            if (enabling) return api("/api/cpp", {...cppKeys, action: "enable"});
            const {build} = await api(cppUrl);
            const restart = build?.state === "running" ? build.id : "";
            const sourceLabel = cppStatus?.language === "rust" ? "Rust" : "C++";
            if (restart && !confirm(`Cancel the current compilation and restart it using the current ${sourceLabel} source files?`)) {
                return null;
            }
            const payload = {...cppKeys, action: "build", ...(restart ? {restart} : {})};
            if (hasSupportedBuildEngines()) {
                const targetEngine = preferredBuildEngine();
                if (targetEngine) payload.engine = targetEngine;
            }
            return api("/api/cpp", payload);
        }, false, enabling ? "Enabling C++…" : "Starting DLL build…", !enabling);
    }, "button primary native-runtime-build-btn");
    cpp.disabled = true;
    const attachment = element("details");
    const [engineLabel, engine] = textInput("Target engine", state.settings?.engine || "recoil_2026.09.03");
    const [repoLabel, repo] = textInput("Source repository URL");
    const [commitLabel, commit] = textInput("Source revision");
    const dll = element("input"), source = element("input");
    dll.type = source.type = "file";
    dll.accept = ".dll"; source.accept = ".zip,application/zip";
    const dllLabel = element("label", "field", "Windows x64 DLL");
    const sourceLabel = element("label", "field", "Native source ZIP");
    dllLabel.append(dll); sourceLabel.append(source);
    const attach = button("Save runtime attachment", () => run(async () => {
        const binary = dll.files[0], archive = source.files[0], target = engine.value.trim();
        if (!target || (!binary && !archive)) throw Error("Enter the target engine and choose a DLL or source ZIP.");
        if (ownsAttachment && !confirm("Replace this runtime’s saved DLL and source ZIP?")) return null;
        const knownEngines = supportedBuildEngines();
        const recipeEngines = knownEngines.length ? knownEngines : ["recoil_2026.09.03"];
        const recipe = archive && recipeEngines.includes(target)
            ? (cppStatus?.language === "rust" ? "rust-windows-x64" : "recoil-windows-x64")
            : "";
        const header = {
            engine: target, recipe,
            source_url: repo.value.trim(), source_revision: commit.value.trim(),
            dll_bytes: binary?.size || 0, source_bytes: archive?.size || 0
        };
        const upload = new Blob([JSON.stringify(header) + "\n", binary || "", archive || ""]);
        const response = await projectArchiveRequest(`/api/runtime/attach?${query}`, upload);
        dll.value = source.value = "";
        attachment.open = false;
        return response.json();
    }, true, "Saving runtime attachment…"), "button primary");
    attachment.append(element("summary", "", "Attach or replace runtime"), engineLabel, dllLabel, sourceLabel,
        repoLabel, commitLabel, attach);
    body.append(buildEngineField, cpp, statusCard, log, setup, info, controls, attachment);
    panel.append(head, body);
    let busy = false, refreshTimer, elapsedTimer, previousJob = "", completedJob = "", announcedBuildId = "";
    let ownsAttachment = false;
    let runtimeStatus, cppStatus, requirements, legacyBuild, prerequisiteError = "";
    let refreshId = 0, prerequisiteId = 0;
    const jobStarts = new Map();

    function visible() { return panel.isConnected; }
    function activeBuild() {
        if (cppStatus?.build?.state === "running") return cppStatus.build;
        if (runtimeStatus?.build?.state === "running") return runtimeStatus.build;
        return cppStatus?.build || runtimeStatus?.build;
    }
    function stopElapsedTimer() {
        if (elapsedTimer) {
            clearInterval(elapsedTimer);
            elapsedTimer = undefined;
        }
    }
    function pulseStatusCard() {
        statusCard.classList.remove("is-fresh");
        void statusCard.offsetWidth;
        statusCard.classList.add("is-fresh");
    }
    function showImmediateStart(pending, isBuildAction) {
        stopElapsedTimer();
        statusCard.hidden = false;
        statusCard.dataset.state = "starting";
        statusSpinner.hidden = false;
        statusBadge.textContent = isBuildAction ? "Starting" : "Working";
        statusMeta.textContent = "";
        progressBar.hidden = !isBuildAction;
        progressBar.removeAttribute("value");
        progressBar.removeAttribute("max");
        feedback.textContent = pending;
        progressDetail.textContent = "";
        progressDetail.hidden = true;
        buildActions.replaceChildren();
        buildActions.hidden = true;
        if (isBuildAction) {
            cpp.classList.add("is-building");
            cpp.setAttribute("aria-busy", "true");
            summaryBadge.dataset.state = "starting";
            summaryBadge.textContent = "In progress";
            summaryBadge.hidden = false;
        }
        pulseStatusCard();
        if (visible()) statusCard.scrollIntoView({block: "nearest"});
    }
    function showRequestError(error) {
        stopElapsedTimer();
        statusCard.hidden = false;
        statusCard.dataset.state = "failed";
        statusSpinner.hidden = true;
        statusBadge.textContent = "Error";
        statusMeta.textContent = "";
        progressBar.hidden = true;
        progressBar.removeAttribute("value");
        progressBar.removeAttribute("max");
        progressDetail.textContent = "";
        progressDetail.hidden = true;
        feedback.textContent = errorText(error);
        summaryBadge.dataset.state = "failed";
        summaryBadge.textContent = "Build failed";
        summaryBadge.hidden = false;
        if (visible()) statusCard.scrollIntoView({block: "nearest"});
    }
    function updateProgressDisplay(build) {
        if (!build) return;
        const stateName = build.state || "running";
        if (stateName === "running") {
            if (typeof build.elapsed_seconds === "number") {
                jobStarts.set(build.id, Date.now() - build.elapsed_seconds * 1000);
            } else if (build.id && !jobStarts.has(build.id)) {
                jobStarts.set(build.id, Date.now());
            }
            progressBar.hidden = false;
            const progress = build.progress;
            let metaPrefix = "";
            if (progress && Number.isFinite(progress.total) && progress.total > 0 && Number.isFinite(progress.current)) {
                const max = Math.round(progress.total);
                const value = Math.min(Math.max(0, Math.round(progress.current)), max);
                const pct = Math.round((value / max) * 100);
                progressBar.max = max;
                progressBar.value = value;
                metaPrefix = `${value} / ${max} (${pct}%) · `;
            } else {
                progressBar.removeAttribute("value");
                progressBar.removeAttribute("max");
            }
            const startedAt = (build.id && jobStarts.get(build.id)) || Date.now();
            const secs = Math.max(0, Math.floor((Date.now() - startedAt) / 1000));
            statusMeta.textContent = `${metaPrefix}${trackerClock(secs)}`;
            if (progress?.detail) {
                progressDetail.textContent = progress.detail;
                progressDetail.hidden = false;
            } else {
                progressDetail.textContent = "";
                progressDetail.hidden = true;
            }
        } else {
            progressBar.hidden = true;
            progressBar.removeAttribute("value");
            progressBar.removeAttribute("max");
            progressDetail.textContent = "";
            progressDetail.hidden = true;
            statusMeta.textContent = typeof build.elapsed_seconds === "number"
                ? `Finished in ${trackerClock(build.elapsed_seconds)}` : "";
        }
    }
    function startElapsedTimer() {
        if (elapsedTimer) return;
        elapsedTimer = setInterval(() => {
            const current = activeBuild();
            if (!visible() || current?.state !== "running") {
                stopElapsedTimer();
                return;
            }
            updateProgressDisplay(current);
        }, 1000);
    }
    async function refreshBuildLog(id) {
        try {
            const result = await api(`/api/runtime/job?id=${encodeURIComponent(id)}&output=tail`);
            if (!visible() || log.hidden || previousJob !== id) return;
            const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
            log.textContent = result.tail || "Build output will appear here.";
            if (nearBottom) log.scrollTop = log.scrollHeight;
        } catch (error) { feedback.textContent = errorText(error); }
    }
    function renderBuildStatus(build, {rebuildActions = false} = {}) {
        if (!build) {
            stopElapsedTimer();
            progressBar.hidden = true;
            progressBar.removeAttribute("value");
            progressBar.removeAttribute("max");
            progressDetail.textContent = "";
            progressDetail.hidden = true;
            buildActions.replaceChildren();
            buildActions.hidden = true;
            summaryBadge.hidden = true;
            if (cppStatus?.busy) {
                statusCard.hidden = false;
                statusCard.dataset.state = "busy";
                statusSpinner.hidden = true;
                statusBadge.textContent = "Busy";
                statusMeta.textContent = "";
                feedback.textContent = "Another native build is running.";
            } else {
                statusCard.hidden = true;
                delete statusCard.dataset.state;
                statusMeta.textContent = "";
                feedback.textContent = "";
            }
            return;
        }
        const stateName = build.state || "running";
        statusCard.hidden = false;
        statusCard.dataset.state = stateName;
        statusSpinner.hidden = stateName !== "running";
        if (stateName === "running") {
            if (build.restarting) statusBadge.textContent = "Restarting";
            else if (String(build.message || "").startsWith("Cancelling")) statusBadge.textContent = "Cancelling";
            else statusBadge.textContent = "In progress";
            summaryBadge.dataset.state = "running";
            summaryBadge.textContent = "In progress";
            summaryBadge.hidden = false;
        } else {
            statusBadge.textContent = stateName === "completed" ? "Completed"
                : stateName === "cancelled" ? "Cancelled" : "Failed";
            if (stateName === "failed") {
                summaryBadge.dataset.state = "failed";
                summaryBadge.textContent = "Build failed";
                summaryBadge.hidden = false;
            } else {
                summaryBadge.hidden = true;
            }
        }
        updateProgressDisplay(build);
        feedback.textContent = build.message || "";
        if (rebuildActions) {
            buildActions.replaceChildren();
            if (stateName === "running") buildActions.append(button("Cancel build", async event => {
                const control = event.currentTarget;
                control.disabled = true;
                try {
                    const result = await api("/api/runtime/job", {id: build.id});
                    if (cppStatus?.build?.id === build.id) cppStatus.build = result.build;
                    if (runtimeStatus?.build?.id === build.id) runtimeStatus.build = result.build;
                    renderBuildStatus(result.build);
                } catch (error) {
                    feedback.textContent = errorText(error);
                    control.disabled = false;
                }
            }));
            buildActions.append(button("View build log", async () => {
                try {
                    const result = await api(`/api/runtime/job?id=${encodeURIComponent(build.id)}&output=tail`);
                    log.textContent = result.tail || "Build output will appear here.";
                    log.hidden = false;
                } catch (error) { feedback.textContent = errorText(error); }
            }), button("Download full build log", async () => {
                try { await downloadArchive(`/api/runtime/job?id=${encodeURIComponent(build.id)}&output=download`, "build.log"); }
                catch (error) { feedback.textContent = errorText(error); }
            }));
            buildActions.hidden = !buildActions.childElementCount;
        }
        if (stateName === "running") {
            if (build.id && announcedBuildId !== build.id) {
                announcedBuildId = build.id;
                pulseStatusCard();
                if (visible()) statusCard.scrollIntoView({block: "nearest"});
            }
            startElapsedTimer();
        } else {
            stopElapsedTimer();
        }
    }

    async function refresh() {
        const request = ++refreshId;
        const current = () => request === refreshId && visible();
        const failed = error => { if (current()) showRequestError(error); };
        const runtime = api(url).then(result => {
            if (!current()) return;
            runtimeStatus = result;
            renderRuntime();
        }, failed);
        await Promise.all([runtime, api(cppUrl).then(result => {
            if (!current()) return;
            cppStatus = result;
            renderRuntime();
        }, failed)]);
    }
    async function checkRequirements() {
        const request = ++prerequisiteId;
        requirements = undefined;
        prerequisiteError = "";
        renderRequirements();
        updateLegacyBuild();
        try {
            const result = await api(`${cppUrl}&action=prerequisites`);
            if (request === prerequisiteId) requirements = result.prerequisites;
        } catch (error) {
            if (request === prerequisiteId) prerequisiteError = errorText(error);
        }
        if (request === prerequisiteId && visible()) {
            renderRequirements();
            updateLegacyBuild();
        }
    }
    function perform(action) {
        return () => {
            const changesAttachment = action === "remove";
            if (ownsAttachment && changesAttachment && !confirm("Remove this AI’s saved DLL and source ZIP?")) return;
            const pending = action === "build" ? "Starting DLL build…" : "Removing AI runtime…";
            return run(() => api("/api/runtime", {...keys, action}), changesAttachment, pending, action === "build");
        };
    }
    async function run(action, installs = false, pending = "Working…", isBuildAction = false) {
        if (busy) return;
        busy = true;
        attach.disabled = cpp.disabled = true;
        clearTimeout(refreshTimer);
        if (activeBuild()?.state !== "running") showImmediateStart(pending, isBuildAction);
        try {
            const result = await action();
            await refresh();
            if (installs && result) void loadInstallStatus();
        } catch (error) {
            await refresh();
            showRequestError(error);
        } finally {
            busy = false;
            attach.disabled = false;
            cpp.removeAttribute("aria-busy");
            updateCppButton();
            updateLegacyBuild();
        }
    }
    function supportedBuildEngines() {
        if (Array.isArray(requirements?.supported_engines) && requirements.supported_engines.length) {
            return requirements.supported_engines;
        }
        return [];
    }
    function hasSupportedBuildEngines() {
        return supportedBuildEngines().length > 0;
    }
    function preferredBuildEngine() {
        const supported = supportedBuildEngines();
        if (!supported.length) return requirements?.engine || "";
        if (chosenBuildEngine && supported.includes(chosenBuildEngine)) return chosenBuildEngine;
        if (state.settings?.engine && supported.includes(state.settings.engine)) return state.settings.engine;
        const runtimeEngine = runtimeStatus?.runtime?.engine;
        if (runtimeEngine && supported.includes(runtimeEngine)) return runtimeEngine;
        if (requirements?.engine && supported.includes(requirements.engine)) return requirements.engine;
        return supported[0];
    }
    function syncBuildEngineSelect() {
        const supported = supportedBuildEngines();
        const show = Boolean(cppStatus?.enabled && supported.length);
        buildEngineField.hidden = !show;
        buildEngineSelect.disabled = busy || !show;
        if (!show) return;
        const selected = preferredBuildEngine();
        const options = supported.map(value => {
            const note = value === state.settings?.engine ? " (selected BAR engine)" : "";
            return [value, `${value}${note}`];
        });
        selectOptions(buildEngineSelect, options, selected);
    }
    function updateCppButton() {
        const running = activeBuild()?.state === "running";
        cpp.textContent = cppStatus?.enabled ? "Generate DLL" : "Enable C++";
        cpp.classList.toggle("is-building", Boolean(cppStatus?.enabled && running));
        cpp.title = cppStatus?.enabled && running
            ? "A DLL build is running. Click to cancel and restart with the current source files."
            : "";
        cpp.disabled = busy || !cppStatus || (cppStatus.enabled &&
            (!cppStatus.valid || !requirements?.ready || cppStatus.busy || cppStatus.build?.restarting));
    }
    function renderRequirements() {
        syncBuildEngineSelect();
        updateCppButton();
        const isRust = cppStatus?.language === "rust";
        const directory = cppStatus?.directory || "cpp";
        const supported = supportedBuildEngines();
        const selectedEngine = state.settings?.engine;
        const runtime = runtimeStatus?.runtime;
        setup.replaceChildren();
        setup.append(element("p", "", isRust ? "Rust sources for this AI" : "C++ sources for this AI"));
        if (cppStatus?.enabled) {
            setup.append(element("p", "path", `projects/${project}/${directory}`),
                element("p", "muted", "A successful build replaces the DLL used by all profiles of this AI."));
        }
        if (runtime?.dll_sha256 && selectedEngine && runtime.engine !== selectedEngine) {
            const mismatchText = supported.includes(selectedEngine)
                ? `The current DLL targets ${runtime.engine}, but your BAR installation uses ${selectedEngine}. Build target engine is set to ${preferredBuildEngine()} — click Generate DLL to rebuild for ${selectedEngine}.`
                : `The current DLL targets ${runtime.engine}, but your BAR installation uses ${selectedEngine}, which is not a built-in build target. Use AI install / remove to switch engines, or attach a matching DLL under Attach or replace runtime.`;
            setup.append(element("p", "notice warning", mismatchText));
        }
        if (cppStatus?.dll_stale) {
            setup.append(element("p", "notice warning",
                `The built DLL is out of sync with the current ${isRust ? "Rust" : "C++"} sources. Generate the DLL again to apply these files.`));
        }
        if (cppStatus?.error) setup.append(element("p", "", cppStatus.error));
        const targetEngine = preferredBuildEngine() || requirements?.engine;
        if (targetEngine) {
            const detail = selectedEngine && selectedEngine !== targetEngine
                ? `The DLL will target ${targetEngine}. Your BAR installation selection uses ${selectedEngine}.`
                : `DLL target ${targetEngine}`;
            setup.append(element("p", "", detail));
        }
        if (prerequisiteError) setup.append(element("p", "", prerequisiteError));
        else if (!requirements) setup.append(element("p", "muted", isRust ? "Checking Rust (cargo/rustc)…" : "Checking Docker…"));
        else if (!requirements.ready) {
            const link = element("a", "", isRust ? "Rust installation instructions" : "Docker installation instructions");
            link.href = requirements.install_url;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            setup.append(element("p", "", requirements.message), link);
            if (requirements.install_command) setup.append(element("code", "path", requirements.install_command));
        }
        if (prerequisiteError || requirements?.ready === false || cppStatus?.error || cppStatus?.busy) {
            setup.append(button("Check again", () => { void refresh(); void checkRequirements(); }));
        }
    }
    function updateLegacyBuild() {
        const ready = requirements?.legacy_ready ?? requirements?.ready;
        if (legacyBuild) legacyBuild.disabled = busy || !ready || cppStatus?.busy;
    }
    function renderRuntime() {
        if (!visible()) return;
        renderRequirements();
        const {scope, runtime} = runtimeStatus || {};
        const build = activeBuild();
        clearTimeout(refreshTimer);
        const generated = runtime?.build?.source_kind === "studio-cpp" || runtime?.build?.source_kind === "studio-rust";
        const label = scope === "stock" ? "Stock BARbarian DLL" : generated ? "Generated DLL for all profiles"
            : "Custom AI runtime";
        ownsAttachment = scope === "project";
        if (runtimeStatus) info.replaceChildren(element("p", "", label));
        if (runtime) {
            info.append(element("p", "muted", `${runtime.engine} · ${runtime.dll_sha256 ? "DLL attached" : "Source only"}`));
            if (runtime.dll_sha256) info.append(element("p", "path", `DLL SHA-256 ${runtime.dll_sha256}`));
            if (runtime.source_url || runtime.source_revision) {
                const provenance = [runtime.source_url, runtime.source_revision].filter(Boolean).join(" · ");
                info.append(element("p", "path", generated ? `Template ${provenance}` : provenance));
            }
            if (runtime.build) {
                const inputs = element("details");
                inputs.append(element("summary", "", "Recorded build inputs"),
                    element("p", "muted", "These details travel with the package. They are supplied by its author."),
                    element("p", "path", `Recoil commit ${runtime.build.engine_revision}`),
                    element("p", "path", runtime.build.compiler_image),
                    element("p", "path", `Source ZIP SHA-256 ${runtime.source_sha256}`));
                info.append(inputs);
            }
        }
        controls.replaceChildren();
        if (ownsAttachment) controls.append(button("Remove AI runtime", perform("remove")));
        if (runtime?.dll_sha256) controls.append(download("dll", "Download DLL", "SkirmishAI.dll"));
        if (runtime?.source_sha256) controls.append(download("source", "Download native source", "source.zip"));
        legacyBuild = undefined;
        if (runtime?.recipe && runtime.source_sha256 && !runtime.dll_sha256 && build?.state !== "running") {
            legacyBuild = button("Build attached source ZIP", perform("build"));
            updateLegacyBuild();
            controls.append(legacyBuild);
        }
        controls.hidden = !controls.childElementCount;
        if (previousJob !== build?.id) log.hidden = true;
        previousJob = build?.id;
        renderBuildStatus(build, {rebuildActions: true});
        if (build?.state === "running") pollBuild(build.id, build.previous ? build.message : "");
        else if (build?.state === "completed" && build.id !== completedJob) {
            completedJob = build.id;
            void loadInstallStatus();
        }
    }
    function pollBuild(id, previous) {
        clearTimeout(refreshTimer);
        refreshTimer = setTimeout(async () => {
            if (!visible()) return;
            try {
                const current = (await api(`/api/runtime/job?id=${encodeURIComponent(id)}`)).build;
                if (busy || previousJob !== id) return;
                if (current.state === "running") {
                    if (cppStatus?.build?.id === id) cppStatus.build = current;
                    if (runtimeStatus?.build?.id === id) runtimeStatus.build = current;
                    updateCppButton();
                    const text = current.message.startsWith("Cancelling") ? current.message : previous || current.message;
                    renderBuildStatus({...current, message: text});
                    if (!log.hidden) void refreshBuildLog(id);
                    pollBuild(id, previous);
                } else {
                    await refresh();
                    if (!log.hidden) void refreshBuildLog(id);
                }
            } catch (error) { await refresh(); }
        }, 1200);
    }
    function download(kind, label, filename) {
        return button(label, async () => {
            try { await downloadArchive(`/api/runtime/file?${query}&kind=${kind}`, filename); }
            catch (error) { feedback.textContent = errorText(error); }
        });
    }
    return {
        panel,
        load() {
            void refresh();
            void checkRequirements();
        }
    };
}
function showWorkspaceFeedback(feedback, text) {
    feedback.textContent = text;
    if (feedback.isConnected) feedback.scrollIntoView({block: "nearest"});
}
async function openUpdatedWorkspace(result, success, feedback) {
    const profile = result.profile ?? state.profile;
    const retry = button("Reload workspace", async () => {
        if (state.saving) return;
        state.saving = true; status(); retry.disabled = true;
        try {
            await open();
        } finally {
            retry.disabled = false; state.saving = false; status();
        }
    });
    async function open() {
        feedback.textContent = `${success} Reloading workspace…`;
        try {
            await refreshState(result.project, profile);
            await loadProfile();
            if (feedback.isConnected && $("dialog").open) $("dialog").close();
            message(success);
        } catch (error) {
            const detail = `${success} Workspace reload failed. ${errorText(error)}`;
            if (feedback.isConnected) {
                feedback.textContent = detail;
                feedback.after(retry);
                retry.disabled = false;
                retry.focus();
            } else {
                message(detail, true);
            }
        }
    }
    await open();
}
function mergeProfiles(project, profile) {
    const selected = JSON.stringify([project.key, profile.key]);
    const profiles = state.projects.flatMap(target => target.profiles.map(item => ({
        value: JSON.stringify([target.key, item.key]),
        label: `${target.name} / ${item.name}`,
        key: `${target.key} / ${item.key}`
    })));
    const labelCounts = new Map();
    for (const {label} of profiles) labelCounts.set(label, (labelCounts.get(label) || 0) + 1);
    for (const item of profiles) {
        if (labelCounts.get(item.label) > 1) item.label += ` (${item.key})`;
    }
    const choices = profiles.filter(item => item.value !== selected);
    const box = element("div");
    if (!choices.length) {
        box.append(notice("Create or import a second profile before merging."));
        showDialog("Merge profiles", box);
        return;
    }
    const selectedName = profiles.find(item => item.value === selected).label;
    const otherLabel = dropdown("Merge with", choices.map(({value, label}) => [value, label]), choices[0].value, updateOther);
    const preferLabel = dropdown("Prefer on conflict", [], "", clearPreview);
    const other = otherLabel.querySelector("select"), prefer = preferLabel.querySelector("select");
    const [nameLabel, name] = textInput("New profile name", `${profile.name} merged`);
    const feedback = workspaceFeedback(), results = element("div", "profile-merge-results");
    let request = 0;
    let reviewed = null;
    const preview = button("Preview merge", previewMerge);
    const save = button("Create merged profile", createMergedProfile, "button primary");

    function clearPreview() {
        request++;
        reviewed = null;
        save.disabled = true;
        preview.disabled = false;
        feedback.textContent = "";
        results.replaceChildren();
    }
    function updateOther() {
        const previous = prefer.value || "selected";
        selectOptions(prefer, [["selected", selectedName], ["other", other.selectedOptions[0].textContent]], previous);
        clearPreview();
    }
    async function previewMerge() {
        clearPreview();
        const version = request;
        const [other_project, other_profile] = JSON.parse(other.value);
        const payload = {project: project.key, profile: profile.key, other_project, other_profile, prefer: prefer.value};
        feedback.textContent = "Preparing merge preview…";
        preview.disabled = true;
        try {
            const result = await api("/api/profile/merge-preview", payload);
            if (version !== request || !box.isConnected || !$("dialog").open) return;
            const chosen = prefer.selectedOptions[0].textContent;
            const {errors, warnings} = C.validateProfile(result.candidate, state.catalog);
            const count = result.files.reduce((sum, file) => sum + file.conflict_count, 0);
            feedback.textContent = result.files.length
                ? `${result.files.length} differing ${result.files.length === 1 ? "file" : "files"} · ${count} ${count === 1 ? "conflict" : "conflicts"}`
                : "The saved profiles have identical files.";
            if (errors.length) feedback.textContent += " Fix the validation errors before creating a merged profile.";
            if (result.runtime?.differs || result.runtime?.selected) {
                const runtime = result.runtime.selected;
                const detail = runtime ? `${runtime.engine} · ${runtime.dll_sha256 || "source only"}` : "Stock BARbarian DLL";
                results.append(element("p", "muted", `AI runtime · ${detail}`));
            }
            for (const [label, findings] of [["Validation errors", errors], ["Validation warnings", warnings]]) {
                if (!findings.length) continue;
                const details = element("details"), list = element("ul", "tree-body");
                details.open = findings === errors;
                for (const item of findings) {
                    list.append(element("li", "", `${item.path}:${item.line} · ${item.location ? item.location + " · " : ""}${item.message}`));
                }
                details.append(element("summary", "", `${label} (${findings.length})`), list);
                results.append(details);
            }
            const actions = {
                settings: "Combined settings", text: "Kept preferred formatting",
                preferred: "Kept preferred file", other: "Added from the other profile",
                omitted: "Skipped conflicting file", layer: "Kept preferred configuration layer"
            };
            for (const file of result.files) {
                const action = file.action === "preferred" && !file.conflict_count ? "Added from preferred profile" : actions[file.action];
                const description = file.conflict_count
                    ? `${action} · ${file.conflict_count} ${file.conflict_count === 1 ? "conflict" : "conflicts"}` : action;
                if (!file.conflict_count) {
                    results.append(element("p", "muted", `${file.path} · ${description}`));
                    continue;
                }
                const details = element("details"), summary = element("summary", "", `${file.path} · ${description}`);
                const body = element("div", "tree-body");
                details.append(summary, body);
                results.append(details);
                details.addEventListener("toggle", () => {
                    if (!details.open || body.childNodes.length) return;
                    for (const conflict of file.conflicts) {
                        if (conflict.reason) {
                            body.append(element("p", "", `${conflict.reason} Using ${chosen}.`));
                        } else {
                            const item = element("div");
                            const location = conflict.setting || "(whole file)";
                            item.append(element("code", "path", conflict.location ? `${location} · ${conflict.location}` : location),
                                element("pre", "", `Kept ${conflict.preferred}\nOther value ${conflict.other}`));
                            body.append(item);
                        }
                    }
                    if (file.conflict_count > file.conflicts.length) {
                        body.append(element("p", "muted", `Using ${chosen} for all ${file.conflict_count} conflicts.`));
                    }
                });
            }
            if (!errors.length) reviewed = {...payload, revision: result.revision};
            save.disabled = !reviewed;
        } catch (error) {
            if (version === request) feedback.textContent = errorText(error);
        } finally {
            if (version === request) preview.disabled = false;
        }
    }
    async function createMergedProfile() {
        if (!reviewed || state.saving) return;
        if (!name.value.trim()) { feedback.textContent = "Enter a name for the merged profile."; return; }
        if (!confirmDiscard()) return;
        state.saving = true;
        status();
        save.disabled = preview.disabled = other.disabled = prefer.disabled = true;
        let created = false;
        try {
            const result = await api("/api/profile/merge", {...reviewed, name: name.value});
            created = true;
            reviewed = null;
            name.disabled = true;
            await openUpdatedWorkspace(result, "Merged profile created.", feedback);
        } catch (error) {
            if (error.status === 409) clearPreview();
            feedback.textContent = errorText(error);
        } finally {
            save.disabled = !reviewed;
            preview.disabled = other.disabled = prefer.disabled = created;
            state.saving = false;
            status();
        }
    }
    updateOther();
    box.append(element("p", "muted", `Merge saved files from ${selectedName} into a new profile in ${project.name}.`),
        otherLabel, preferLabel,
        element("p", "muted", "The merge combines settings with different keys. Conflicting values, ordered lists, and scripts use the preferred profile. Factory and response layers stay together when their lists or load order may differ."),
        nameLabel);
    const actions = element("div", "row");
    actions.append(preview, save);
    box.append(actions, feedback, results);
    showDialog("Merge profiles", box);
}
async function workspaceMutate(event, submit, success, feedback, apply) {
    const control = event.currentTarget;
    if (state.saving || (!apply && !confirmDiscard())) return;
    state.saving = true; status(); control.disabled = true;
    let submitted = false;
    try {
        const result = await submit();
        if (apply) {
            apply();
            if (feedback.isConnected) showWorkspaceFeedback(feedback, success);
            else message(success);
        } else {
            submitted = true;
            await openUpdatedWorkspace(result, success, feedback);
        }
    } catch (error) {
        if (feedback.isConnected) showWorkspaceFeedback(feedback, errorText(error));
        else message(errorText(error), true);
    }
    finally { state.saving = false; status(); control.disabled = submitted; }
}
function workspaceExportZip(label, url, filename, success, feedback) {
    return button(label, async event => {
        const control = event.currentTarget;
        control.disabled = true;
        try {
            await downloadArchive(url, filename);
            showWorkspaceFeedback(feedback, success);
        } catch (error) {
            showWorkspaceFeedback(feedback, `Could not export ${filename}. ${errorText(error)}`);
        }
        finally { control.disabled = false; }
    }, "button");
}
function projectsView(target) {
    const project = selectedProject();
    if (!project) {
        const empty = element("section", "panel");
        const actions = element("div", "row");
        actions.append(
            button("New AI from BAR", () => createProject("", "bar"), "button primary"),
            button("Import / Export", () => navigate("import"))
        );
        empty.append(
            element("h2", "", "No AI project selected"),
            element("p", "muted", "Create a new AI project or import a saved project ZIP to manage profiles."),
            actions
        );
        target.append(empty);
        if (state.projectIssues.length) target.append(projectInventoryIssues());
        return;
    }
    const change = (event, action, fields, success, feedback, apply) => workspaceMutate(
        event,
        () => api("/api/project/manage", {project: project.key, action, ...fields}),
        success, feedback, apply
    );
    const byName = (a, b) => a.name.localeCompare(b.name, undefined, {sensitivity: "base"});
    const legacyBanner = legacyNativeBanner(project);
    if (legacyBanner) target.append(legacyBanner);

    const settingsPanel = element("section", "panel workspace-manager");
    const [projectLabel, projectName] = textInput("Project display name", project.name);
    const designUiLabel = element("label", "field", "Design workspace");
    const designUiSelect = element("select");
    const designUiOptions = window.StudioCustomDesign?.listOptions() || [{value: "", label: "Default (BARbarIAn)"}];
    designUiSelect.replaceChildren(...designUiOptions.map(opt => {
        const option = element("option", "", opt.label);
        option.value = opt.value;
        option.selected = opt.value === (project.design_ui || "");
        return option;
    }));
    designUiLabel.append(designUiSelect);
    const projectFeedback = workspaceFeedback();
    const projectActions = element("div", "workspace-manager-actions workspace-project-actions");
    let projectHeading = null;
    const applyDesignUi = button("Apply design workspace", event => {
        const nextDesignUi = designUiSelect.value;
        change(event, "set_design_ui", {design_ui: nextDesignUi}, "Design workspace updated.", projectFeedback, result => {
            project.design_ui = result?.design_ui || "";
            syncDesignNavigation();
        });
    }, "button");
    const renameProject = button("Rename project", event => {
        const name = projectName.value.trim();
        change(event, "rename_project", {name}, "Project renamed.", projectFeedback, () => {
            project.name = projectName.value = name;
            if (projectHeading) projectHeading.textContent = name;
            state.projects.sort(byName);
            selectOptions($("project"), state.projects.map(item => [item.key, item.name]), state.project);
            void loadInstallStatus();
        });
    }, "button");
    const deleteProject = button("Delete project", event => {
        if (!state.saving && confirm(`Permanently delete ${project.name}, its profiles, and its checkpoint history?`)) {
            change(event, "delete_project", {confirm: true}, "Project deleted.", projectFeedback);
        }
    }, "button danger");
    projectActions.append(renameProject, applyDesignUi, deleteProject);
    settingsPanel.append(element("h2", "", "Project settings"), projectLabel, designUiLabel, projectActions, projectFeedback);
    target.append(settingsPanel);

    const profilesPanel = element("section", "panel workspace-manager");
    const top = element("div", "workspace-manager-header");
    projectHeading = element("h2", "", project.name);
    const newProfileBtn = button("New profile from BAR", () => { if (!state.saving) createProject(project.key); }, "button");
    newProfileBtn.hidden = true;
    top.append(projectHeading, newProfileBtn);
    const list = element("div", "workspace-profile-list");
    list.setAttribute("role", "group");
    list.setAttribute("aria-label", "Profiles");
    const editor = element("section", "workspace-profile-editor");
    editor.setAttribute("aria-labelledby", "managed-profile-heading");
    const profiles = element("div", "workspace-profiles");
    const profileFeedback = workspaceFeedback();
    profiles.append(list, editor);
    let managedKey = state.profile || project.profiles[0]?.key;

    function showProfile() {
        const profile = project.profiles.find(item => item.key === managedKey);
        if (!profile) {
            profiles.hidden = true;
            return;
        }
        const isDefault = project.default_profile.toLowerCase() === profile.key.toLowerCase();
        const isOpen = state.profile === profile.key;
        const heading = element("h3", "", profile.name);
        heading.id = "managed-profile-heading";
        const [profileLabel, profileName] = textInput("Profile display name", profile.name);
        const rename = button("Rename profile", event => {
            const name = profileName.value.trim();
            change(event, "rename_profile", {profile: profile.key, name}, "Profile renamed.", profileFeedback, () => {
                profile.name = name;
                project.profiles.sort(byName);
                updateProfiles();
            });
        }, "button");
        rename.disabled = true;
        profileName.addEventListener("input", () => {
            const name = profileName.value.trim();
            rename.disabled = !name || name === profile.name;
        });
        const open = button("Open in editor", async event => {
            if (state.saving || !confirmDiscard()) return;
            const control = event.currentTarget;
            state.saving = true; status(); control.disabled = true;
            try {
                await loadProfile(profile.key);
                message("");
                navigate(state.lastEditorPage || "overview");
            } catch (error) { showWorkspaceFeedback(profileFeedback, errorText(error)); }
            finally { state.saving = false; status(); control.disabled = false; }
        }, "button primary");
        const setDefault = button("Make default", event => change(event, "set_default", {profile: profile.key},
            "Default profile updated. Install the AI to apply its new default in BAR.", profileFeedback, () => {
                project.default_profile = profile.key;
                updateProfiles();
            }), "button");
        setDefault.disabled = isDefault;
        const remove = button("Delete profile", event => {
            const next = isOpen ? " Studio will open the default profile." : "";
            if (state.saving || !confirm(`Permanently delete the ${profile.name} profile?${next}`)) return;
            change(event, "delete_profile", {profile: profile.key, confirm: true}, "Profile deleted.", profileFeedback, isOpen ? null : () => {
                project.profiles = project.profiles.filter(item => item.key !== profile.key);
                managedKey = state.profile;
                updateProfiles();
            });
        }, "button subtle workspace-manager-danger");
        remove.disabled = isDefault || project.profiles.length <= 1;
        const actions = element("div", "workspace-manager-actions");
        if (!isOpen) actions.append(open);
        actions.append(setDefault,
            button("Merge profiles", () => { if (!state.saving) mergeProfiles(project, profile); }, "button"));
        const nameRow = element("div", "workspace-manager-name");
        nameRow.append(profileLabel, rename);
        const deletion = element("div", "workspace-manager-delete");
        deletion.append(remove);
        if (remove.disabled) deletion.append(element("span", "muted", project.profiles.length <= 1
            ? "A project must keep at least one profile." : "Choose another default before deleting this profile."));
        editor.replaceChildren(heading, nameRow, actions, deletion);
    }
    function renderList() {
        const counts = new Map();
        for (const {name} of project.profiles) counts.set(name, (counts.get(name) || 0) + 1);
        const choices = project.profiles.map(profile => {
            const choice = button(profile.name, () => {
                if (state.saving || managedKey === profile.key) return;
                managedKey = profile.key;
                for (const item of list.children) item.setAttribute("aria-pressed", String(item === choice));
                profileFeedback.textContent = "";
                showProfile();
            }, "workspace-profile-choice");
            choice.textContent = "";
            choice.append(element("span", "workspace-profile-name", profile.name));
            if (counts.get(profile.name) > 1) choice.append(element("span", "path", profile.key));
            const badges = element("span", "workspace-profile-badges");
            if (profile.key === state.profile) badges.append(element("span", "tag", "Open"));
            if (profile.key.toLowerCase() === project.default_profile.toLowerCase()) badges.append(element("span", "tag", "Default"));
            if (badges.childElementCount) choice.append(badges);
            choice.setAttribute("aria-pressed", String(profile.key === managedKey));
            return choice;
        });
        list.replaceChildren(...choices);
    }
    function updateProfiles() {
        selectOptions($("profile"), project.profiles.map(item => [item.key, item.name]), state.profile);
        renderList();
        showProfile();
        if (profilesPanel.isConnected) list.querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
        void loadInstallStatus();
    }
    renderList();
    showProfile();
    profilesPanel.append(top, profiles, profileFeedback);
    target.append(profilesPanel);
    api(`/api/runtime?${new URLSearchParams({project: project.key})}`).then(result => {
        if (profilesPanel.isConnected) newProfileBtn.hidden = result?.scope !== "stock";
    }).catch(() => {});
    if (state.projectIssues.length) target.append(projectInventoryIssues());
}
function runtimeView(target) {
    const project = selectedProject();
    if (!project) {
        const empty = element("section", "panel");
        const actions = element("div", "row");
        actions.append(
            button("New AI from BAR", () => createProject("", "bar"), "button primary"),
            button("Import / Export", () => navigate("import"))
        );
        empty.append(
            element("h2", "", "No AI project selected"),
            element("p", "muted", "Create or select an AI project before configuring its native runtime."),
            actions
        );
        target.append(empty);
        if (state.projectIssues.length) target.append(projectInventoryIssues());
        return;
    }
    const legacyBanner = legacyNativeBanner(project);
    if (legacyBanner) target.append(legacyBanner);
    const {panel, load} = nativeRuntimePanel(project.key);
    target.append(panel);
    load();
    if (state.projectIssues.length) target.append(projectInventoryIssues());
}
function importView(target) {
    const project = selectedProject();
    const exportPanel = element("section", "panel workspace-manager");
    exportPanel.append(element("h2", "", "Export"));
    if (project) {
        const exportFeedback = workspaceFeedback();
        exportPanel.append(element("p", "muted", `Download saved ZIP archives for ${project.name}.`));
        const exportActions = element("div", "workspace-manager-actions");
        if (project.profiles.length) {
            let exportProfileKey = state.profile || project.profiles[0].key;
            const exportProfileField = dropdown(
                "Profile to export",
                project.profiles.map(item => [item.key, item.name]),
                exportProfileKey,
                value => {
                    exportProfileKey = value;
                    exportFeedback.textContent = "";
                }
            );
            exportPanel.append(exportProfileField);
            exportActions.append(button("Export profile ZIP", async event => {
                const selected = project.profiles.find(item => item.key === exportProfileKey) || project.profiles[0];
                const query = new URLSearchParams({project: project.key, profile: selected.key});
                const control = event.currentTarget;
                control.disabled = true;
                try {
                    await downloadArchive(`/api/profile/export?${query}`, selected.key + ".profile.zip");
                    showWorkspaceFeedback(exportFeedback, `Exported the saved ${selected.name} profile.`);
                } catch (error) {
                    showWorkspaceFeedback(exportFeedback, `Could not export ${selected.key}.profile.zip. ${errorText(error)}`);
                } finally {
                    control.disabled = false;
                }
            }, "button"));
        }
        exportActions.append(workspaceExportZip(
            "Export project ZIP",
            `/api/project/export?project=${encodeURIComponent(project.key)}`,
            project.key + ".zip",
            "Project ZIP exported.",
            exportFeedback
        ));
        exportPanel.append(exportActions, exportFeedback);
    } else {
        exportPanel.append(element("p", "muted", "Create or select a project to export its profiles or project ZIP."));
    }
    target.append(exportPanel);

    const profilePanel = element("section", "panel workspace-manager");
    profilePanel.append(element("h2", "", "Import a profile"));
    if (project) {
        const profileArchive = element("input");
        profileArchive.type = "file"; profileArchive.accept = ".zip,application/zip";
        describeControl(profileArchive, "Choose a Studio profile ZIP to import into this project. The archive supplies the new profile's files.");
        const profileArchiveLabel = element("label", "field", "Profile ZIP");
        const [nameLabel, name] = textInput("New profile name");
        const profileImportFeedback = workspaceFeedback();
        let nameEdited = false;
        name.addEventListener("input", () => { nameEdited = true; });
        profileArchiveLabel.append(profileArchive);
        profileArchive.addEventListener("change", () => {
            if (!nameEdited) {
                name.value = profileArchive.files[0]?.name.replace(/(?:\.profile)?\.zip$/i, "") || "";
            }
            profileImportFeedback.textContent = "";
        });
        const importProfile = button("Import profile ZIP", event => {
            if (!profileArchive.files.length || !name.value.trim()) {
                showWorkspaceFeedback(profileImportFeedback, "Choose a profile ZIP and enter a name for the new profile.");
                return;
            }
            const query = new URLSearchParams({project: project.key, name: name.value});
            workspaceMutate(event, async () => (await projectArchiveRequest(`/api/profile/import?${query}`, profileArchive.files[0])).json(),
                "Profile imported.", profileImportFeedback);
        }, "button primary");
        profilePanel.append(
            element("p", "muted", `Add a saved profile ZIP into ${project.name}.`),
            profileArchiveLabel, nameLabel, importProfile, profileImportFeedback
        );
    } else {
        profilePanel.append(element("p", "muted", "Create or import a project before importing a profile ZIP."));
    }
    target.append(profilePanel);

    const projectPanel = element("section", "panel workspace-manager");
    const archive = element("input");
    archive.type = "file"; archive.accept = ".zip,application/zip";
    describeControl(archive, "Choose a Studio project ZIP to import. The archive can include several profiles.");
    const archiveLabel = element("label", "field", "Project ZIP");
    archiveLabel.append(archive);
    const projectImportFeedback = workspaceFeedback();
    const importProject = button("Import project ZIP", event => {
        if (!archive.files.length) { showWorkspaceFeedback(projectImportFeedback, "Choose a project ZIP."); return; }
        workspaceMutate(event, async () => (await projectArchiveRequest("/api/project/import", archive.files[0])).json(),
            "Project imported with a fresh baseline checkpoint.", projectImportFeedback);
    }, "button primary");
    projectPanel.append(
        element("h2", "", "Import a project"),
        element("p", "muted", "Import a full Studio project ZIP as a new AI project with a fresh baseline checkpoint."),
        archiveLabel, importProject, projectImportFeedback
    );
    target.append(projectPanel);
    if (state.projectIssues.length) target.append(projectInventoryIssues());
}
function manageAIs(target) {
    const setup = element("div", "panel"), [rootLabel, root] = textInput(
        "BAR installation folder", state.settings?.bar_root || state.defaultBarRoot, "C:\\Games\\Beyond-All-Reason"
    );
    const currentSelection = element("p", "muted");
    currentSelection.append(document.createTextNode("Current selection: "));
    currentSelection.append(element("span", state.settings ? "" : "selection-none", state.settings
        ? `${state.settings.engine} · ${state.settings.bar_root}`
        : "None"));
    const engine = element("select"), engineLabel = element("label", "field", "Engine");
    describeControl(engine, "Choose which installed version of BAR's engine Studio will use. The engine determines where the AI is installed and which content Studio can test.");
    const feedback = element("p", "muted"), saveButton = button("Save installation selection", saveSelection);
    feedback.setAttribute("role", "status");
    let inspectedRoot = null, inspectTimer = null, editing = !state.settings;
    engine.disabled = true;
    selectOptions(engine, [["", "Enter a BAR installation folder"]], "");
    engineLabel.append(engine);

    async function inspectInstallation() {
        const requestedRoot = root.value.trim();
        inspectedRoot = null;
        engine.disabled = true;
        saveButton.disabled = true;
        if (!requestedRoot) {
            selectOptions(engine, [["", "Enter a BAR installation folder"]], "");
            feedback.textContent = "";
            return;
        }
        selectOptions(engine, [["", "Loading engines..."]], "");
        feedback.textContent = "Finding installed engines...";
        try {
            const info = await api("/api/inspect", {bar_root: requestedRoot});
            if (root.value.trim() !== requestedRoot) return;
            const choices = info.engines.map(value => [value, value]);
            if (!choices.length) throw Error("No engines were found in this installation.");
            selectOptions(engine, [["", "Choose an engine"], ...choices],
                state.settings?.bar_root === info.root && info.engines.includes(state.settings.engine)
                    ? state.settings.engine
                    : info.active_engine || info.engines[info.engines.length - 1]);
            inspectedRoot = requestedRoot;
            engine.disabled = false;
            saveButton.disabled = !engine.value;
            feedback.textContent = info.active_engine_message || "Installation found.";
        } catch (error) {
            if (root.value.trim() !== requestedRoot) return;
            selectOptions(engine, [["", "Engines unavailable"]], "");
            feedback.textContent = errorText(error);
        }
    }

    async function saveSelection() {
        try {
            if (!engine.value || inspectedRoot !== root.value.trim()) {
                throw Error("Choose a BAR installation and engine first.");
            }
            saveButton.disabled = true;
            const saved = await api("/api/settings", {bar_root: root.value.trim(), engine: engine.value});
            setSettings(saved);
            await loadIconStatus();
            await loadCachedMatchContent();
            await loadInstallStatus();
            render();
        } catch (error) {
            feedback.textContent = errorText(error);
            saveButton.disabled = !engine.value || inspectedRoot !== root.value.trim();
        }
    }

    function renderSetup() {
        setup.replaceChildren(element("h2", "", "1. BAR installation"), currentSelection);
        if (state.settings && !editing) {
            setup.append(button("Change BAR installation", () => {
                editing = true;
                renderSetup();
                inspectInstallation();
            }));
            return;
        }
        setup.append(rootLabel, engineLabel, feedback, saveButton);
    }

    root.addEventListener("input", () => {
        inspectedRoot = null;
        engine.disabled = true;
        saveButton.disabled = true;
        clearTimeout(inspectTimer);
        inspectTimer = setTimeout(inspectInstallation, 350);
    });
    engine.addEventListener("change", () => {
        saveButton.disabled = !engine.value || inspectedRoot !== root.value.trim();
    });
    renderSetup();
    if (editing) inspectInstallation();

    const actions = element("div", "panel");
    const project = selectedProject();
    const selectedEngine = state.settings;
    const managed = selectedEngine ? managedInstallsPanel(selectedEngine.bar_root) : null;
    const ready = !!(project && selectedEngine && !state.saving);
    actions.append(element("h2", "", "2. Manage the selected AI"),
        element("p", "muted", project
            ? `Target AI: ${project.name} (${project.key})`
            : "Create or select an AI project before installing or removing it."),
        element("p", "muted", selectedEngine
            ? `Target engine: ${selectedEngine.engine} · ${selectedEngine.bar_root}`
            : "Save an installation selection above to enable these actions."),
        notice("Install deploys the selected project's saved files. Remove only affects an installation previously managed by this editor. Close BAR before either action."));
    const deploymentStatus = element("p", "deployment-status");
    deploymentStatus.hidden = true;
    deploymentStatus.setAttribute("role", "status");
    deploymentStatus.setAttribute("aria-live", "polite");
    const installInfo = state.installStatus;
    const mismatchPending = installInfo?.pending_profiles?.find(item => item.status === "incompatible_engine");
    const hasEngineMismatch = Boolean(
        project && selectedEngine && (installInfo?.status === "incompatible_engine" || mismatchPending)
    );
    if (hasEngineMismatch) {
        const mismatchBanner = element("div", "notice warning legacy-native-banner");
        const mismatchCopy = element("div", "legacy-native-banner-copy");
        mismatchCopy.append(
            element("strong", "", "Native DLL targets another engine. "),
            document.createTextNode(mismatchPending?.message || installInfo.message || "")
        );
        const mismatchActions = element("div", "row");
        if (installInfo.can_rebuild && selectedEngine.engine) {
            mismatchActions.append(button(`Rebuild DLL for ${selectedEngine.engine}`, async event => {
                const control = event.currentTarget;
                control.disabled = true;
                deploymentStatus.hidden = false;
                deploymentStatus.className = "deployment-status";
                deploymentStatus.textContent = `Starting ${selectedEngine.engine} DLL build for ${project.name}...`;
                try {
                    await api("/api/cpp", {project: project.key, action: "build", engine: selectedEngine.engine});
                    navigate("runtime");
                } catch (error) {
                    deploymentStatus.className = "deployment-status error";
                    deploymentStatus.textContent = errorText(error);
                    control.disabled = false;
                }
            }, "button primary"));
        }
        mismatchActions.append(button("Open AI runtime", () => navigate("runtime")));
        if (installInfo.runtime_engine && installInfo.runtime_engine_installed && installInfo.runtime_engine !== selectedEngine.engine) {
            mismatchActions.append(button(`Switch BAR engine to ${installInfo.runtime_engine}`, async event => {
                const control = event.currentTarget;
                control.disabled = true;
                try {
                    const saved = await api("/api/settings", {bar_root: selectedEngine.bar_root, engine: installInfo.runtime_engine});
                    setSettings(saved);
                    await loadIconStatus();
                    await loadCachedMatchContent();
                    await loadInstallStatus();
                    render();
                } catch (error) {
                    deploymentStatus.hidden = false;
                    deploymentStatus.className = "deployment-status error";
                    deploymentStatus.textContent = errorText(error);
                    control.disabled = false;
                }
            }));
        }
        mismatchBanner.append(mismatchCopy, mismatchActions);
        actions.append(mismatchBanner);
    }
    const installButton = button("Install / update selected AI", () => manageSelectedAI(
        false, deploymentStatus, installButton, removeButton, managed?.load
    ), "button primary");
    const removeButton = button("Remove selected AI from BAR", () => manageSelectedAI(
        true, deploymentStatus, installButton, removeButton, managed?.load
    ), "action");
    installButton.disabled = !ready;
    removeButton.disabled = !ready;
    const controls = element("div", "row");
    controls.append(installButton, removeButton);
    actions.append(controls, deploymentStatus);
    if (state.projectIssues.length) target.append(projectInventoryIssues());
    target.append(setup, actions);
    if (managed) target.append(managed);
}

function projectInventoryIssues() {
    const panel = element("section", "panel");
    const list = element("ul");
    for (const {project, profile, message} of state.projectIssues) {
        const label = profile ? `${project} / ${profile}` : project;
        list.append(element("li", "", `${label}: ${message}`));
    }
    panel.append(element("h2", "", "Projects or profiles that could not be read"), list);
    return panel;
}

let legacyNativeDialogProject = "";

function maybeShowLegacyNativeDialog({force = false} = {}) {
    const project = selectedProject();
    if (!project?.legacy_native) return;
    if (!force && (state.dismissedLegacyNative.has(project.key) || $("dialog").open)) return;
    legacyNativeDialog(project);
}

function legacyNativeBanner(project) {
    const legacy = project?.legacy_native;
    if (!legacy) return null;
    const parts = [];
    if (legacy.legacy_receipt) parts.push("a legacy runtime receipt");
    if (legacy.profile_cpp.length) {
        parts.push(`${legacy.profile_cpp.length} per-profile C++ folder${legacy.profile_cpp.length === 1 ? "" : "s"}`);
    }
    if (legacy.profile_runtimes.length) {
        parts.push(`${legacy.profile_runtimes.length} per-profile native runtime${legacy.profile_runtimes.length === 1 ? "" : "s"}`);
    }
    if (legacy.stock_overrides.length) {
        parts.push(`${legacy.stock_overrides.length} stock DLL override${legacy.stock_overrides.length === 1 ? "" : "s"}`);
    }
    const banner = element("div", "notice warning legacy-native-banner");
    const copy = element("div", "legacy-native-banner-copy");
    copy.append(
        element("strong", "", "Legacy per-profile C++/DLL layout detected. "),
        document.createTextNode(
            `This project still has ${parts.join(", ")}. C++ sources and native DLLs now live at the AI project root.`
        )
    );
    const actions = element("div", "row");
    actions.append(button("Review & update layout", () => legacyNativeDialog(project), "button primary"));
    banner.append(copy, actions);
    return banner;
}

function legacyNativeDialog(project, {noticeText = "", createdProject = null} = {}) {
    const legacy = project?.legacy_native;
    if (!legacy) return;
    legacyNativeDialogProject = project.key;
    const box = element("div", "workspace-manager legacy-native-dialog");
    const feedback = workspaceFeedback();
    if (noticeText) showWorkspaceFeedback(feedback, noticeText);

    box.append(
        element("p", "",
            `This branch stores C++ sources (cpp/) and native DLL runtimes (runtime/) once per AI project (${project.key}/) instead of inside individual profiles. Update ${project.name} so builds, installs, and ZIP exports work cleanly.`),
        element("p", "muted",
            "Automatic updates create a Project History backup checkpoint when Git history is available, or you can choose Do nothing for now and update later from Overview.")
    );

    const actionButtons = [];
    async function runMigration(payload, confirmPrompt = "") {
        if (state.saving) return;
        if (confirmPrompt && !confirm(confirmPrompt)) return;
        state.saving = true;
        status();
        for (const control of actionButtons) control.disabled = true;
        showWorkspaceFeedback(feedback, "Updating project layout…");
        try {
            const result = await api("/api/project/migrate-native", {project: project.key, ...payload});
            const nextProfile = result.removed_profile === state.profile ? "" : state.profile;
            const selection = await refreshState(state.project, nextProfile, {deferSelection: true});
            selectWorkspace(selection.project, selection.profile);
            await loadInstallStatus();
            await loadProfile(selection.profile, selection.project);
            const updated = selectedProject();
            if (!updated?.legacy_native) {
                state.dismissedLegacyNative.delete(project.key);
                legacyNativeDialogProject = "";
                showLegacyMigrationComplete(project.name, result);
                return;
            }
            legacyNativeDialog(updated, {
                noticeText: result.checkpoint_error
                    ? `${result.summary} (Backup checkpoint skipped: ${result.checkpoint_error})`
                    : result.summary,
                createdProject: result.created_project || null
            });
        } catch (error) {
            showWorkspaceFeedback(feedback, errorText(error));
            for (const control of actionButtons) control.disabled = false;
        } finally {
            state.saving = false;
            status();
        }
    }

    function registerButton(label, handler, cls = "button") {
        const btn = button(label, handler, cls);
        actionButtons.push(btn);
        return btn;
    }

    if (createdProject) {
        const createdNotice = element("div", "notice legacy-native-created");
        createdNotice.append(
            document.createTextNode(`Created new AI project ${createdProject.name} (${createdProject.key}). `),
            registerButton(`Open ${createdProject.name}`, () => switchToCreatedProject(createdProject))
        );
        box.append(createdNotice);
    }

    if (legacy.can_auto_upgrade) {
        const auto = element("section", "panel legacy-native-auto");
        const steps = element("ul");
        for (const step of legacy.auto_upgrade_steps) steps.append(element("li", "", step));
        auto.append(
            element("h3", "", "Recommended automatic update"),
            element("p", "muted", "This project can be updated without conflicts:"),
            steps,
            registerButton("Update project automatically", () => runMigration({action: "auto_upgrade"}), "button primary")
        );
        box.append(auto);
    } else if (legacy.profile_cpp.length > 1 || legacy.profile_runtimes.length > 1 ||
            (legacy.profile_cpp.length && legacy.has_project_cpp) ||
            (legacy.profile_runtimes.length && legacy.has_project_runtime) ||
            (legacy.stock_overrides.length && (legacy.has_project_runtime || legacy.profile_runtimes.length))) {
        box.append(notice(
            "Multiple profiles have conflicting C++ sources, native DLLs, or stock overrides. Pick one profile to promote to the AI root or split differing profiles into separate AI projects.",
            true
        ));
    }

    function attachSplitForm(container, item, splitLabel) {
        const form = element("div", "legacy-split-form");
        form.hidden = true;
        const [nameLabel, nameInput] = textInput("New AI project name", `${project.name} ${item.name}`);
        const isDefault = project.default_profile.toLowerCase() === item.key.toLowerCase();
        const isOnly = project.profiles.length <= 1;
        const removeWrap = element("label", "legacy-split-checkbox");
        const removeCheck = element("input");
        removeCheck.type = "checkbox";
        removeCheck.disabled = isDefault || isOnly;
        removeWrap.append(removeCheck, document.createTextNode(`Remove profile "${item.name}" from ${project.name}`));
        const formRow = element("div", "workspace-manager-actions");
        const createBtn = registerButton("Create AI project", () => {
            const newName = nameInput.value.trim();
            if (!newName) {
                showWorkspaceFeedback(feedback, "Enter a name for the new AI project.");
                return;
            }
            void runMigration({
                action: "split_profile",
                profile: item.key,
                name: newName,
                remove_from_source: removeCheck.checked
            });
        }, "button primary");
        const cancelBtn = button("Cancel", () => { form.hidden = true; });
        formRow.append(createBtn, cancelBtn);
        form.append(nameLabel, removeWrap);
        if (isDefault || isOnly) {
            form.append(element("p", "muted", isOnly
                ? "Cannot remove the only profile in this project; its legacy items will be cleaned from the source profile instead."
                : "Cannot remove the default profile; its legacy items will be cleaned from the source profile instead."));
        }
        form.append(formRow);
        const toggleBtn = registerButton(splitLabel, () => {
            form.hidden = !form.hidden;
            if (!form.hidden) nameInput.focus();
        });
        container.append(form);
        return toggleBtn;
    }

    if (legacy.legacy_receipt) {
        const section = element("section", "legacy-native-section");
        section.append(element("h3", "", "Legacy runtime build receipt"));
        const card = element("div", "legacy-native-item");
        card.append(
            element("p", "path", `${project.key}/runtime/runtime.json`),
            element("p", "muted",
                `Contains legacy build.source_profile ("${legacy.legacy_receipt.source_profile || ""}"), which blocks reading the runtime on this branch.`),
            element("div", "workspace-manager-actions",
                ...(legacy.legacy_receipt.valid_without_source_profile
                    ? [registerButton("Update runtime receipt", () => runMigration({action: "clean_receipt"}))]
                    : [element("p", "muted", "The remaining runtime.json fields are invalid; remove or replace runtime/ in Project settings.")]))
        );
        section.append(card);
        box.append(section);
    }

    if (legacy.profile_cpp.length) {
        const section = element("section", "legacy-native-section");
        section.append(element("h3", "", "Per-profile C++ source folders"));
        for (const item of legacy.profile_cpp) {
            const card = element("div", "legacy-native-item");
            card.append(
                element("strong", "", item.name),
                element("p", "path", `${project.key}/${item.path}`)
            );
            if (item.link) {
                card.append(element("p", "muted", "This path is a symbolic link or junction. Remove or replace it manually outside Studio."));
            } else {
                const actions = element("div", "workspace-manager-actions");
                const moveLabel = legacy.has_project_cpp ? "Replace AI cpp/" : "Move to AI root (cpp/)";
                const moveConfirm = legacy.has_project_cpp
                    ? `Replace ${project.key}/cpp/ with ${item.path}? The existing ${project.key}/cpp/ folder will be overwritten.`
                    : "";
                actions.append(
                    registerButton(moveLabel, () => runMigration({
                        action: "promote_cpp",
                        profile: item.key,
                        replace: legacy.has_project_cpp
                    }, moveConfirm))
                );
                const splitBtn = attachSplitForm(card, item, "Split into new AI project");
                actions.append(
                    splitBtn,
                    registerButton("Remove legacy folder", () => runMigration(
                        {action: "remove_profile_cpp", profile: item.key, confirm: true},
                        `Permanently remove ${item.path}?`
                    ), "button subtle workspace-manager-danger")
                );
                card.append(actions);
            }
            section.append(card);
        }
        box.append(section);
    }

    if (legacy.profile_runtimes.length) {
        const section = element("section", "legacy-native-section");
        section.append(element("h3", "", "Per-profile native DLL runtimes"));
        for (const item of legacy.profile_runtimes) {
            const card = element("div", "legacy-native-item");
            card.append(
                element("strong", "", item.name),
                element("p", "path", `${project.key}/${item.path}`)
            );
            const detail = item.error
                ? `Cannot read runtime: ${item.error}`
                : `${item.engine || "Unknown engine"} · ${item.has_dll ? "DLL attached" : "Source only"}${item.has_source ? " · source.zip" : ""}`;
            card.append(element("p", "muted", detail));
            if (item.link) {
                card.append(element("p", "muted", "This path is a symbolic link or junction. Remove or replace it manually outside Studio."));
            } else {
                const actions = element("div", "workspace-manager-actions");
                if (!item.error) {
                    const moveLabel = legacy.has_project_runtime ? "Replace AI runtime/" : "Move to AI root (runtime/)";
                    const moveConfirm = legacy.has_project_runtime
                        ? `Replace ${project.key}/runtime/ with ${item.path}?`
                        : "";
                    actions.append(
                        registerButton(moveLabel, () => runMigration({
                            action: "promote_runtime",
                            profile: item.key,
                            replace: legacy.has_project_runtime
                        }, moveConfirm))
                    );
                    actions.append(attachSplitForm(card, item, "Split into new AI project"));
                }
                actions.append(
                    registerButton("Remove legacy runtime", () => runMigration(
                        {action: "remove_profile_runtime", profile: item.key, confirm: true},
                        `Permanently remove ${item.path}?`
                    ), "button subtle workspace-manager-danger")
                );
                card.append(actions);
            }
            section.append(card);
        }
        box.append(section);
    }

    if (legacy.stock_overrides.length) {
        const section = element("section", "legacy-native-section");
        section.append(element("h3", "", "Legacy stock DLL profile overrides"));
        for (const item of legacy.stock_overrides) {
            const card = element("div", "legacy-native-item");
            card.append(
                element("strong", "", item.name),
                element("p", "path", `${project.key}/${item.path}`),
                element("p", "muted",
                    `Declares "native": "${item.value}". Every profile in an AI project now shares the AI's DLL (or stock BARbarian if the AI has no runtime/).`)
            );
            const actions = element("div", "workspace-manager-actions");
            actions.append(
                registerButton("Use AI's runtime (clear flag)", () => runMigration({
                    action: "clear_stock_override",
                    profile: item.key
                })),
                attachSplitForm(card, item, "Split into stock-BARbarian AI")
            );
            card.append(actions);
            section.append(card);
        }
        box.append(section);
    }

    const manual = element("details", "workspace-manager-disclosure");
    const manualBody = element("div", "tree-body");
    const manualList = element("ol");
    if (legacy.legacy_receipt) {
        manualList.append(element("li", "",
            `Edit ${project.key}/runtime/runtime.json and remove the "source_profile" field inside "build".`));
    }
    for (const item of legacy.profile_cpp) {
        manualList.append(element("li", "",
            `Move ${project.key}/${item.path} to ${project.key}/cpp (or move it into a separate AI project if multiple profiles have distinct C++ sources).`));
    }
    for (const item of legacy.profile_runtimes) {
        manualList.append(element("li", "",
            `Move ${project.key}/${item.path} to ${project.key}/runtime (or split it into its own AI project if profiles use different DLLs).`));
    }
    for (const item of legacy.stock_overrides) {
        manualList.append(element("li", "",
            `Remove the "native" field from ${project.key}/${item.path}, or split that profile into its own stock AI project.`));
    }
    manualBody.append(manualList);
    manual.append(element("summary", "", "Manual update instructions"), manualBody);

    const footer = element("div", "workspace-manager-actions legacy-native-footer");
    const dismiss = button("Do nothing for now", () => {
        state.dismissedLegacyNative.add(project.key);
        legacyNativeDialogProject = "";
        $("dialog").close();
        if (state.page === "overview" || state.page === "zathras_overview") render();
    });
    footer.append(dismiss);

    box.append(manual, feedback, footer);
    showDialog(`Update project layout · ${project.name}`, box);
}

async function switchToCreatedProject(created) {
    if (state.saving) return;
    legacyNativeDialogProject = "";
    $("dialog").close();
    state.saving = true;
    status();
    try {
        const {project, profile} = await refreshState(created.key, created.profile, {deferSelection: true});
        await loadProfile(profile, project);
        message(`Opened ${created.name}.`);
        maybeShowLegacyNativeDialog();
    } catch (error) {
        message(errorText(error), true);
    } finally {
        state.saving = false;
        status();
    }
}

function showLegacyMigrationComplete(projectName, result) {
    const box = element("div", "workspace-manager legacy-native-dialog");
    box.append(element("p", "", result.summary));
    if (result.steps?.length) {
        const list = element("ul");
        for (const step of result.steps) list.append(element("li", "", step));
        box.append(list);
    }
    if (result.checkpoint_error) {
        box.append(notice(`Backup checkpoint skipped: ${result.checkpoint_error}`, true));
    }
    const actions = element("div", "workspace-manager-actions legacy-native-footer");
    if (result.created_project) {
        actions.append(button(`Open ${result.created_project.name}`, () => switchToCreatedProject(result.created_project)));
    }
    actions.append(button("Done", () => $("dialog").close(), "button primary"));
    box.append(actions);
    showDialog(`Project updated · ${projectName}`, box);
}

async function submitDeployment(action, target, onConfirmation = () => {}) {
    const confirmations = [];
    for (;;) {
        const result = await api(`/api/${action}`, {...target, confirmations});
        if (!result.confirmation) return result;
        if (confirmations.includes(result.confirmation)) throw Error("The requested confirmation was not accepted.");
        onConfirmation();
        if (!confirm(result.confirmation)) return null;
        confirmations.push(result.confirmation);
    }
}

async function refreshDeploymentStatus(result) {
    if (result?.cache_updated) {
        state.match.cacheKey = "";
        await loadCachedMatchContent();
    }
    await loadInstallStatus();
}

function managedInstallsPanel(barRoot) {
    const panel = element("section", "panel"), feedback = element("p", "deployment-status");
    const issues = element("ul"), path = element("p", "path");
    feedback.setAttribute("role", "status");
    const field = dropdown("Managed installation", [], "", updateSelection);
    const select = field.querySelector("select");
    let rows = [];
    function selection() { return select.value === "" ? null : rows[Number(select.value)]; }
    function updateSelection() {
        const item = selection();
        remove.disabled = !item;
        pinToggle.disabled = !item;
        pinToggle.textContent = item?.pinned ? "Unpin champion" : "Pin as champion";
        path.textContent = item?.path || "";
    }
    const pinToggle = button("Pin as champion", async () => {
        const item = selection();
        if (!item || state.saving) return;
        const nextPinned = !item.pinned;
        select.disabled = remove.disabled = pinToggle.disabled = reload.disabled = true;
        feedback.textContent = `${nextPinned ? "Pinning" : "Unpinning"} ${item.name} (${item.version})…`;
        try {
            await api("/api/installations/pin", {
                project: item.project,
                bar_root: barRoot,
                engine: item.engine,
                version: item.version,
                pinned: nextPinned,
            });
            state.match.cacheKey = "";
            await loadCachedMatchContent();
            await loadInstallStatus();
            await load(`${item.name} (${item.version}) ${nextPinned ? "pinned as champion" : "unpinned"}.`);
        } catch (error) {
            feedback.textContent = `${nextPinned ? "Pin" : "Unpin"} failed. ` + errorText(error);
        } finally {
            select.disabled = !rows.length;
            reload.disabled = false;
            updateSelection();
        }
    });
    const remove = button("Remove managed installation", async () => {
        const item = selection();
        if (!item || state.saving) return;
        if (!confirm(`Remove ${item.name} from ${item.engine}? Close BAR before removal.`)) return;
        select.disabled = remove.disabled = pinToggle.disabled = reload.disabled = true;
        feedback.textContent = `Removing ${item.name} from ${item.engine}…`;
        try {
            const result = await submitDeployment("remove", {project: item.project, bar_root: barRoot, engine: item.engine,
                ...(item.version ? {version: item.version} : {})});
            if (!result) { feedback.textContent = "Removal cancelled."; return; }
            await refreshDeploymentStatus(result);
            await load(`${item.name} removed from ${item.engine}. Restart BAR to refresh its AI list.`);
        } catch (error) {
            feedback.textContent = "Removal failed. " + errorText(error);
        } finally {
            select.disabled = !rows.length;
            reload.disabled = false;
            updateSelection();
            (remove.disabled ? reload : remove).focus();
        }
    });
    async function load(success = "") {
        reload.disabled = select.disabled = remove.disabled = pinToggle.disabled = true;
        if (!success) feedback.textContent = "Reading managed installations…";
        try {
            const result = await api("/api/installations/managed", {bar_root: barRoot});
            rows = result.installations;
            selectOptions(select, [["", "Choose an installation"], ...rows.map((item, index) => {
                const tag = formatAiVersionTag({...item, managed: true});
                const versionText = item.version && item.version !== "1" ? ` ${item.version}` : "";
                const tagText = tag ? ` · ${tag}` : "";
                return [String(index), `${item.name} (${item.project}${versionText}${tagText}) · ${item.engine}`];
            })], "");
            issues.replaceChildren(...result.issues.map(issue => element("li", "", issue)));
            feedback.textContent = success || (rows.length ? "" : "No managed installations were found.");
        } catch (error) {
            rows = [];
            selectOptions(select, [], "");
            issues.replaceChildren();
            feedback.textContent = (success ? success + " " : "") +
                "Could not load managed installations. " + errorText(error);
        } finally {
            reload.disabled = false;
            select.disabled = !rows.length;
            updateSelection();
        }
    }
    const reload = button("Refresh managed installations", () => load());
    const managedActions = element("div", "row");
    managedActions.append(pinToggle, remove, reload);
    panel.append(element("h2", "", "3. Managed installations"),
        element("p", "muted", "Pin champions, unpin older builds, or remove managed copies across engines, including copies of deleted projects."),
        field, path, managedActions, feedback, issues);
    load();
    panel.load = load;
    return panel;
}

async function manageSelectedAI(remove, feedback, installButton, removeButton, refreshManaged) {
    const focused = document.activeElement;
    const wasInstallDisabled = installButton.disabled, wasRemoveDisabled = removeButton.disabled;
    const setFeedback = (text, error = false) => {
        feedback.textContent = text;
        feedback.hidden = !text;
        feedback.className = "deployment-status" + (error ? " error" : "");
    };
    try {
        if (state.saving) throw Error("Wait for the save to finish.");
        if (!state.project) throw Error("Select an AI project first.");
        if (!state.settings) throw Error("Inspect and save a BAR installation selection first.");
        if (!remove && dirty().length) throw Error("Save or discard profile changes before installing.");
        const action = remove ? "remove" : "install";
        const title = selectedProject()?.name || state.project;
        setFeedback(`${remove ? "Removing" : "Installing"} ${title}...`);
        installButton.disabled = true;
        removeButton.disabled = true;
        if (remove && !confirm(`Remove ${title} from ${state.settings.engine}?\n\nOnly this editor-managed installation is removed. BAR must be restarted to refresh its AI list.`)) {
            setFeedback("Removal cancelled. No changes were made.");
            return;
        }
        const result = await submitDeployment(action, {project: state.project, ...state.settings},
            () => setFeedback("Waiting for confirmation..."));
        if (!result) {
            setFeedback(`${remove ? "Removal" : "Installation"} cancelled. No changes were made.`);
            return;
        }
        await refreshDeploymentStatus(result);
        await refreshManaged?.();
        const success = remove
            ? `${title} removed successfully. Restart BAR to refresh the AI list.`
            : result.changed
                ? `${title} installed or updated successfully. Restart BAR to refresh the AI list.`
                : `${title} is already installed and up to date; no changes were needed.`;
        const pending = remove ? [] : state.installStatus?.pending_profiles || [];
        setFeedback([success, ...pending.map(item => `${item.name}. ${item.message}`)].join(" "));
    } catch (error) {
        setFeedback(`${remove ? "Removal" : "Installation"} failed: ${errorText(error)}`, true);
    } finally {
        installButton.disabled = wasInstallDisabled;
        removeButton.disabled = wasRemoveDisabled;
        if (document.activeElement === document.body && [installButton, removeButton].includes(focused)) focused.focus();
    }
}
$("dialog-close").addEventListener("click", () => $("dialog").close());
$("dialog").addEventListener("cancel", event => {
    if ($("dialog-close").disabled) event.preventDefault();
});
$("dialog").addEventListener("close", () => {
    if (legacyNativeDialogProject) {
        state.dismissedLegacyNative.add(legacyNativeDialogProject);
        legacyNativeDialogProject = "";
        if (state.page === "overview" || state.page === "zathras_overview") render();
    }
});
$("new-project").addEventListener("click", () => createProject());
$("clone").addEventListener("click", cloneProfile);
$("reload").addEventListener("click", async () => {
    if (!confirmDiscard()) return;
    try { await loadProfile(); message("Profile reloaded from disk."); }
    catch (error) { message("Reload failed: " + errorText(error), true); }
});
$("save").addEventListener("click", save);
if ($("save-install")) $("save-install").addEventListener("click", () => saveAndInstall());
$("undo").addEventListener("click", () => {
    const previous = state.history.pop();
    const file = previous && find(previous.path);
    if (file) { assign(file, previous.before, false); message("Last edit undone."); render(); }
    status();
});
$("review").addEventListener("click", review);
$("compare-profiles").addEventListener("click", compareProfiles);
$("project-history").addEventListener("click", projectHistory);
$("project").addEventListener("change", async event => {
    const target = event.target.value;
    event.target.value = state.project;
    if (state.saving || !confirmDiscard()) return;
    state.saving = true; status();
    try {
        const {project, profile} = await refreshState(target, "", {deferSelection: true});
        await loadProfile(profile, project);
        message("");
        maybeShowLegacyNativeDialog();
    } catch (error) {
        message(errorText(error), true);
    } finally { state.saving = false; status(); }
});
$("profile").addEventListener("change", async event => {
    const target = event.target.value;
    event.target.value = state.profile;
    if (state.saving || !confirmDiscard()) return;
    state.saving = true; status();
    try { await loadProfile(target); message(""); }
    catch (error) { message(errorText(error), true); }
    finally { state.saving = false; status(); }
});
if ($("install-status")) {
    $("install-status").addEventListener("click", () => {
        if ($("install-status").dataset.action === "runtime") navigate("runtime");
    });
    $("install-status").addEventListener("keydown", event => {
        if ((event.key === "Enter" || event.key === " ") && $("install-status").dataset.action === "runtime") {
            event.preventDefault();
            navigate("runtime");
        }
    });
}
document.querySelectorAll("#navigation button[data-page]").forEach(b => b.addEventListener("click", () => navigate(b.dataset.page)));
window.addEventListener("beforeunload", event => { if (dirty().length) { event.preventDefault(); event.returnValue = ""; } });
clientId = crypto.randomUUID();
let sessionConnectionError = false;
async function heartbeat() {
    try {
        await api("/api/client/heartbeat", {client_id: clientId});
        if (sessionConnectionError) {
            sessionConnectionError = false;
            message("Connection to the local server restored.");
        }
    } catch (error) {
        if (!sessionConnectionError) message("Local server connection failed: " + errorText(error), true);
        sessionConnectionError = true;
    }
}
window.addEventListener("pageshow", event => { if (event.persisted) heartbeat(); });
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") heartbeat(); });
window.addEventListener("pagehide", event => {
    if (event.persisted) return;
    fetch("/api/client/close", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Workshop-Token": window.WORKSHOP_TOKEN},
        body: JSON.stringify({client_id: clientId}),
        keepalive: true
    }).catch(error => console.error("Could not notify the local server that the page closed.", error));
});
heartbeat();
setInterval(heartbeat, 30_000);
(async () => {
    try {
        try { await loadUnitNames(); }
        catch (error) { message("Could not load bundled unit names: " + errorText(error), true); }
        await refreshState();
        try { setCatalog((await api("/api/catalog/latest")).catalog); }
        catch (error) { message("Could not load saved unit catalog: " + errorText(error), true); }
        await loadProfile();
        maybeShowLegacyNativeDialog();
    }
    catch (error) { message("Could not load workshop: " + errorText(error), true); }
})();
