"use strict";

// Optional per-project custom DESIGN workspace registry.
// Projects without a matching design_ui flag fall back to Studio's default BARbarIAn pages.
window.StudioCustomDesign = (() => {
    const DEFAULT_DESIGN_PAGES = [
        "overview",
        "opening",
        "production",
        "economy",
        "defense",
        "combat",
        "units",
        "placement",
        "advanced",
    ];

    const packs = new Map();
    const pageMeta = new Map();
    const pageGuides = new Map();

    const terrainState = {
        projectKey: "",
        sourceMode: "bench", // "bench" | "trace"
        // T=0:00 Map Bench state
        maps: [],
        mapFilter: "",
        selectedMap: "",
        benchSurvey: null,
        benchSurveyStale: false,
        currentDllSha: "",
        barConfigured: false,
        installedReady: false,
        generatingSurvey: false,
        // Preview/height assets keyed by map name
        assetsMap: "",
        heightmap: null,
        minimapImg: null,
        heightmapImg: null,
        assetsError: "",
        background: "minimap", // "minimap" | "heightmap" | "dark"
        // Annotations for currently active map
        annotationsMap: "",
        annotationsRelpath: "",
        annotations: null,
        saveStatus: "",
        saveError: "",
        // Pick-2-points interactive tool & default domains for new chokepoints
        defaultDomains: ["bot", "vehicle", "hover", "amphibious"],
        pickMode: false,
        pickAnchor0: null,
        cursorWorld: null,
        // Recorded trace state
        traces: [],
        selectedTraceId: "",
        trace: null,
        loading: false,
        error: "",
        layer: "bot",
        overlays: {
            metal: true,
            geos: true,
            zones: true,
            chokepoints: true,
            manualChokepoints: true,
            startBoxes: true,
            units: true,
            threats: true,
            orders: true,
        },
        camera: {zoom: 1, panX: 0, panY: 0},
        frameIndex: -1,
    };
    const imageUrlCache = new Map();

    function register(id, pack) {
        const key = String(id || "").trim().toLowerCase();
        if (!key || !pack || !Array.isArray(pack.pages) || !pack.pages.length) {
            throw Error("Invalid custom design pack registration.");
        }
        packs.set(key, {
            id: key,
            label: pack.label || key,
            pages: pack.pages.map(item => ({
                page: item.page,
                icon: item.icon || "◈",
                label: item.label || item.page,
                subtitle: item.subtitle || "",
                guide: item.guide || null,
                render: item.render || null,
            })),
        });
        for (const item of packs.get(key).pages) {
            if (item.page === "advanced") continue;
            pageMeta.set(item.page, [item.label, item.subtitle, item.icon]);
            if (item.guide) pageGuides.set(item.page, item.guide);
        }
    }

    function getPack(designUi) {
        if (!designUi || typeof designUi !== "string") return null;
        return packs.get(designUi.trim().toLowerCase()) || null;
    }

    function listOptions() {
        const options = [{value: "", label: "Default (BARbarIAn)"}];
        for (const pack of packs.values()) {
            options.push({value: pack.id, label: pack.label});
        }
        return options;
    }

    function designNavItems(designUi) {
        const pack = getPack(designUi);
        if (!pack) return null;
        return pack.pages.map(({page, icon, label}) => ({page, icon, label}));
    }

    function allowedDesignPages(designUi) {
        const pack = getPack(designUi);
        return pack ? pack.pages.map(item => item.page) : DEFAULT_DESIGN_PAGES;
    }

    function isDesignPage(pageKey, designUi) {
        return allowedDesignPages(designUi).includes(pageKey);
    }

    function resolvePageForProject(currentPage, designUi, sharedPages) {
        const shared = sharedPages instanceof Set ? sharedPages : new Set(sharedPages || []);
        if (shared.has(currentPage)) return currentPage;
        const allowed = allowedDesignPages(designUi);
        if (allowed.includes(currentPage)) return currentPage;
        return allowed[0];
    }

    function getPageMeta(pageKey) {
        return pageMeta.get(pageKey) || null;
    }

    function getGuide(pageKey) {
        return pageGuides.get(pageKey) || null;
    }

    function renderPage(pageKey, target, ctx) {
        const pack = getPack(ctx?.project?.design_ui);
        if (!pack) return false;
        const entry = pack.pages.find(item => item.page === pageKey);
        if (!entry) return false;
        if (pageKey === "advanced") {
            ctx.renderAdvanced(target);
            return true;
        }
        if (typeof entry.render === "function") {
            entry.render(target, ctx);
            return true;
        }
        return false;
    }

    // ---- Shared JSONC helpers (source-preserving via StudioConfig) ----

    function humanizeKey(key) {
        return String(key || "")
            .replace(/_/g, " ")
            .replace(/\b\w/g, ch => ch.toUpperCase())
            .replace(/\b(T1|T2|T3|Aa|Hp|E|M|Ai|Bfs|Lrpc|Tml|Afus|Fob|Dgun|Nml)\b/g, m => {
                if (m === "Dgun") return "D-Gun";
                return m.toUpperCase();
            });
    }

    function extractKeyComments(text) {
        const map = new Map();
        const lines = String(text || "").split(/\r?\n/);
        let section = "";
        let depth = 0;
        let pendingComments = [];
        for (const rawLine of lines) {
            const line = rawLine.trim();
            if (!line) {
                pendingComments = [];
                continue;
            }
            if (line.startsWith("//")) {
                pendingComments.push(line.replace(/^\/\/\s?/, "").trim());
                continue;
            }
            const keyMatch = line.match(/^"([^"]+)"\s*:/);
            if (keyMatch) {
                const key = keyMatch[1];
                const rest = line.slice(keyMatch[0].length).trim();
                if (depth === 1 && rest.startsWith("{")) {
                    section = key;
                    pendingComments = [];
                } else if (depth === 2 && section && pendingComments.length) {
                    map.set(`${section}.${key}`, pendingComments.join(" "));
                    pendingComments = [];
                } else {
                    pendingComments = [];
                }
            } else {
                pendingComments = [];
            }
            // Update brace depth outside quoted strings and line comments.
            let inStr = false;
            for (let i = 0; i < line.length; i += 1) {
                const ch = line[i];
                if (inStr) {
                    if (ch === "\\") i += 1;
                    else if (ch === '"') inStr = false;
                } else if (ch === '"') {
                    inStr = true;
                } else if (ch === "/" && line[i + 1] === "/") {
                    break;
                } else if (ch === "{") {
                    depth += 1;
                } else if (ch === "}") {
                    depth = Math.max(0, depth - 1);
                    if (depth === 1) section = "";
                }
            }
        }
        return map;
    }

    function readAiJson(ctx) {
        const file = ctx.find("config/ai.json");
        if (!file) return {file: null, root: null, error: "config/ai.json not found in this profile.", comments: new Map()};
        try {
            const root = window.StudioConfig.parse(file.text);
            return {file, root, error: "", comments: extractKeyComments(file.text)};
        } catch (error) {
            return {file, root: null, error: `Cannot parse config/ai.json: ${error.message || error}`, comments: new Map()};
        }
    }

    function nodeValue(node) {
        if (!node || node.children) return undefined;
        return node.value;
    }

    function sectionEntries(root, sectionKey) {
        const sec = window.StudioConfig.at(root, [sectionKey]);
        if (!sec || sec.kind !== "object" || !Array.isArray(sec.children)) return [];
        return sec.children.map(({key, node}) => ({key, node, path: [sectionKey, key]}));
    }

    function createEl(tag, cls, text) {
        const el = document.createElement(tag);
        if (cls) el.className = cls;
        if (text !== undefined) el.textContent = text;
        return el;
    }

    function applyScalarEdit(ctx, file, path, nextValue, statusEl) {
        try {
            const root = window.StudioConfig.parse(file.text);
            const node = window.StudioConfig.at(root, path);
            if (!node) throw Error(`Key ${path.join(".")} is missing.`);
            const updated = window.StudioConfig.scalar(file.text, node, nextValue);
            ctx.assign(file, updated);
            ctx.status();
            if (statusEl) {
                statusEl.textContent = `Updated ${path.join(".")} (unsaved)`;
                statusEl.classList.remove("is-error");
            }
        } catch (error) {
            if (statusEl) {
                statusEl.textContent = error.message || String(error);
                statusEl.classList.add("is-error");
            }
        }
    }

    function renderSectionPanel(ctx, file, root, comments, sectionKey, title, description, filterText = "") {
        const entries = sectionEntries(root, sectionKey);
        const query = String(filterText || "").trim().toLowerCase();
        const filtered = entries.filter(({key}) => {
            if (!query) return true;
            const hint = comments.get(`${sectionKey}.${key}`) || "";
            return key.toLowerCase().includes(query)
                || humanizeKey(key).toLowerCase().includes(query)
                || hint.toLowerCase().includes(query);
        });
        if (!filtered.length && query) return null;

        const panel = createEl("section", "panel zathras-section-panel");
        const heading = createEl("div", "zathras-section-head");
        const titleWrap = createEl("div");
        titleWrap.append(createEl("h2", "", title));
        if (description) titleWrap.append(createEl("p", "muted", description));
        const feedback = createEl("span", "zathras-edit-status");
        heading.append(titleWrap, feedback);
        panel.append(heading);

        if (!filtered.length) {
            panel.append(createEl("p", "muted", `No "${sectionKey}" section found in config/ai.json.`));
            return panel;
        }

        const boolItems = filtered.filter(e => e.node.kind === "boolean");
        const otherItems = filtered.filter(e => e.node.kind !== "boolean");

        if (boolItems.length) {
            const toggleGrid = createEl("div", "zathras-toggle-grid");
            for (const {key, node, path} of boolItems) {
                const label = createEl("label", "zathras-toggle-item");
                const cb = createEl("input");
                cb.type = "checkbox";
                cb.checked = Boolean(node.value);
                cb.addEventListener("change", () => {
                    applyScalarEdit(ctx, file, path, cb.checked, feedback);
                });
                const copy = createEl("span", "zathras-toggle-copy");
                copy.append(createEl("strong", "", humanizeKey(key)));
                copy.append(createEl("code", "zathras-key-code", key));
                const hint = comments.get(`${sectionKey}.${key}`);
                if (hint) copy.append(createEl("small", "muted", hint));
                label.append(cb, copy);
                toggleGrid.append(label);
            }
            panel.append(toggleGrid);
        }

        if (otherItems.length) {
            const grid = createEl("div", "zathras-field-grid");
            for (const {key, node, path} of otherItems) {
                if (node.kind !== "number" && node.kind !== "string") continue;
                const wrap = createEl("label", "field zathras-field-card");
                const top = createEl("span", "zathras-field-title");
                top.append(createEl("span", "", humanizeKey(key)), createEl("code", "zathras-key-code", key));
                wrap.append(top);
                const input = createEl("input");
                if (node.kind === "number") {
                    input.type = "number";
                    input.step = Number.isInteger(node.value) ? "1" : "any";
                    input.value = String(node.value);
                    input.addEventListener("change", () => {
                        const raw = input.value.trim();
                        const parsed = Number(raw);
                        if (!raw || !Number.isFinite(parsed)) {
                            feedback.textContent = `Enter a valid number for ${key}.`;
                            feedback.classList.add("is-error");
                            input.value = String(nodeValue(window.StudioConfig.at(window.StudioConfig.parse(file.text), path)) ?? "");
                            return;
                        }
                        applyScalarEdit(ctx, file, path, parsed, feedback);
                    });
                } else {
                    input.type = "text";
                    input.value = node.value;
                    input.addEventListener("change", () => {
                        applyScalarEdit(ctx, file, path, input.value, feedback);
                    });
                }
                wrap.append(input);
                const hint = comments.get(`${sectionKey}.${key}`);
                if (hint) wrap.append(createEl("span", "muted zathras-hint", hint));
                grid.append(wrap);
            }
            panel.append(grid);
        }

        return panel;
    }

    function renderFilterableSections(target, ctx, sections) {
        const {file, root, error, comments} = readAiJson(ctx);
        if (error) {
            target.append(ctx.notice(error, true));
            return;
        }
        const toolbar = createEl("div", "panel zathras-filter-bar");
        const filterLabel = createEl("label", "field zathras-filter-field", "Filter settings");
        const filterInput = createEl("input");
        filterInput.type = "search";
        filterInput.placeholder = "Search by key name or comment (e.g. slope, fusion, cloak, aa)...";
        filterLabel.append(filterInput);
        const fileTag = createEl("span", "zathras-pill", file.path);
        const openAll = ctx.button("Open in All files", () => {
            ctx.setActiveFile(file.path);
            ctx.navigate("advanced");
        }, "button subtle");
        toolbar.append(filterLabel, fileTag, openAll);
        target.append(toolbar);

        const container = createEl("div", "zathras-sections-stack");
        target.append(container);

        function paint() {
            const nodes = [];
            for (const sec of sections) {
                const panel = renderSectionPanel(ctx, file, window.StudioConfig.parse(file.text), comments, sec.key, sec.title, sec.desc, filterInput.value);
                if (panel) nodes.push(panel);
            }
            if (!nodes.length) {
                nodes.push(ctx.notice("No settings match that filter."));
            }
            container.replaceChildren(...nodes);
        }
        filterInput.addEventListener("input", paint);
        paint();
    }

    // ---- Spatial summary & terrain brain canvas ----

    function resolveTraceMapName(trace, traceMeta = null) {
        const candidates = [
            trace?.init?.map_name,
            trace?.init?.map,
            traceMeta?.match?.map,
            traceMeta?.match?.scenario,
            traceMeta?.map_name,
            traceMeta?.group,
        ];
        for (const value of candidates) {
            const text = String(value || "").trim();
            if (text) return text;
        }
        return "Unknown map";
    }

    function formatTraceOptionLabel(item) {
        if (!item || typeof item !== "object") return "Trace";
        const primary = String(item.match?.map || item.match?.scenario || item.group || item.id || "Trace").trim();
        const parts = [primary];
        const group = String(item.group || "").trim();
        if (group && group !== primary) parts.push(group);
        const filename = String(item.filename || "").trim();
        if (filename) parts.push(filename);
        if (item.faction || item.selected_factory) {
            parts.push(`${item.faction || "?"}/${item.selected_factory || "?"}`);
        }
        return parts.join(" · ");
    }

    function extractSpatialSummary(trace, traceMeta = null) {
        const init = trace?.init || {};
        const survey = trace?.map_survey || {};
        const access = survey.access || {};
        const passages = Array.isArray(survey.passages) ? survey.passages : [];
        const deposits = Array.isArray(survey.deposits) ? survey.deposits : [];
        const geoSpots = Array.isArray(survey.geo_spots) ? survey.geo_spots : [];
        const clusters = Array.isArray(survey.clusters) ? survey.clusters : [];
        const deadEnds = passages.filter(p => Boolean(p && p.leads_nowhere)).length;
        const primaryPassages = passages.filter(p => Boolean(p && p.primary)).length;
        const mapSize = Array.isArray(init.map_size) && init.map_size.length === 2
            ? [Number(init.map_size[0]) || 0, Number(init.map_size[1]) || 0]
            : [0, 0];
        const tg = survey.terrain_grid || null;
        const availableLayers = [];
        if (tg && typeof tg === "object") {
            for (const [id, key] of [
                ["bot", "bot_rows"],
                ["vehicle", "vehicle_rows"],
                ["hover", "hover_rows"],
                ["climber", "climber_rows"],
                ["amphibious", "amphibious_rows"],
                ["sea_shallow", "sea_shallow_rows"],
                ["sea_deep", "sea_deep_rows"],
            ]) {
                if (Array.isArray(tg[key]) && tg[key].length > 0) availableLayers.push(id);
            }
        }
        const hasControlGrid = Boolean(
            (survey.control_grid && Array.isArray(survey.control_grid.rows) && survey.control_grid.rows.length)
            || (Array.isArray(trace?.snapshots) && trace.snapshots.some(s => s?.control_grid?.rows?.length)),
        );
        const tzZones = Array.isArray(survey.territory_zones?.zones) ? survey.territory_zones.zones : [];
        const landZoneCount = tzZones.filter(z => z && z.domain === "land").length;
        const vehicleZoneCount = tzZones.filter(z => z && z.domain === "vehicle").length;
        const seaZoneCount = tzZones.filter(z => z && z.domain === "sea").length;
        return {
            mapName: resolveTraceMapName(trace, traceMeta),
            mapSize,
            cellSize: tg ? Number(tg.cell_size) || 0 : 0,
            gridDims: tg ? [Number(tg.w) || 0, Number(tg.h) || 0] : [0, 0],
            accessSelected: access.selected || "—",
            accessPreferred: access.preferred || "—",
            wetStart: Boolean(access.wet_start),
            depositCount: deposits.length,
            geoCount: geoSpots.length,
            clusterCount: clusters.length,
            passageCount: passages.length,
            primaryPassages,
            deadEnds,
            landZoneCount,
            vehicleZoneCount,
            seaZoneCount,
            availableLayers,
            hasControlGrid,
            snapshotCount: Array.isArray(trace?.snapshots) ? trace.snapshots.length : 0,
            orderCount: Array.isArray(trace?.orders) ? trace.orders.length : 0,
        };
    }

    function terrainCellColor(ch) {
        if (ch === "1") return "rgba(94, 200, 229, 0.14)";
        if (ch === "2") return "rgba(250, 173, 20, 0.30)";
        return "rgba(240, 90, 90, 0.34)";
    }

    function controlCellColor(ch) {
        if (ch === "F" || ch === "1") return "rgba(74, 222, 128, 0.28)";
        if (ch === "H" || ch === "2") return "rgba(240, 90, 90, 0.28)";
        if (ch === "C" || ch === "3") return "rgba(250, 204, 21, 0.30)";
        return null;
    }

    function brainLegendItems(layerId, overlays = {}, heightMeta = null) {
        const items = [];
        if (layerId === "map_control") {
            items.push(
                {label: "Friendly", color: "rgba(74, 222, 128, 0.55)", shape: "cell"},
                {label: "Hostile", color: "rgba(240, 90, 90, 0.55)", shape: "cell"},
                {label: "Contested", color: "rgba(250, 204, 21, 0.6)", shape: "cell"},
            );
        } else if (layerId === "heightmap") {
            const minH = heightMeta ? Math.round(Number(heightMeta.min_height) || 0) : -200;
            const maxH = heightMeta ? Math.round(Number(heightMeta.max_height) || 0) : 600;
            items.push(
                {label: `Water (${minH}e)`, color: "#12325f", shape: "cell"},
                {label: "Sea level (0e)", color: "#428a5c", shape: "cell"},
                {label: "Midland", color: "#a69c66", shape: "cell"},
                {label: `High (${maxH}e)`, color: "#d6d8dc", shape: "cell"},
            );
        } else if (layerId && layerId !== "off") {
            items.push(
                {label: "Passable (1)", color: "rgba(94, 200, 229, 0.38)", shape: "cell"},
                {label: "Mixed boundary (2)", color: "rgba(250, 173, 20, 0.65)", shape: "cell"},
                {label: "Impassable (0)", color: "rgba(240, 90, 90, 0.65)", shape: "cell"},
            );
        }
        if (overlays.zones) {
            items.push({label: "Territory zones", color: "rgba(96, 165, 250, 0.45)", shape: "cell"});
        }
        if (overlays.metal) {
            items.push({label: "Metal", color: "#5eead4", shape: "dot"});
        }
        if (overlays.geos) {
            items.push({label: "Geothermal", color: "#fb923c", shape: "diamond"});
        }
        if (overlays.chokepoints) {
            items.push(
                {label: "Zathras choke", color: "#fde047", shape: "dot"},
                {label: "Dead-end", color: "#64748b", shape: "dot"},
            );
        }
        if (overlays.manualChokepoints) {
            items.push({label: "Manual choke", color: "#e879f9", shape: "dot"});
        }
        if (overlays.startBoxes) {
            items.push({label: "Enemy start box", color: "rgba(248, 113, 113, 0.7)", shape: "box"});
        }
        if (overlays.units) {
            items.push(
                {label: "Commander", color: "#38bdf8", shape: "dot"},
                {label: "Friendly unit", color: "#4ade80", shape: "dot"},
            );
        }
        if (overlays.threats) {
            items.push(
                {label: "Threat", color: "#f87171", shape: "dot"},
                {label: "Air threat", color: "#fb923c", shape: "dot"},
            );
        }
        if (overlays.orders) {
            items.push({label: "Build order", color: "rgba(196, 181, 253, 0.8)", shape: "box"});
        }
        return items;
    }

    function makeChokeKey(p) {
        const x = Math.round(Number(p?.x) || 0);
        const z = Math.round(Number(p?.z) || 0);
        const domain = String(p?.domain || "bot").trim().toLowerCase() || "bot";
        return `${domain}:${x}:${z}`;
    }

    function emptyAnnotations(mapName) {
        return {
            v: 1,
            map_name: mapName || "",
            updated_at: "",
            last_survey_algo_version: "",
            last_survey_dll_sha256: "",
            zathras_reviews: [],
            manual_chokepoints: [],
        };
    }

    const DOMAIN_ORDER = ["bot", "vehicle", "hover", "climber", "amphibious", "sea"];
    const DOMAIN_PRESETS = [
        ["Land", ["bot", "vehicle", "hover", "amphibious"]],
        ["Bot", ["bot"]],
        ["Veh", ["vehicle"]],
        ["Hover+Amph", ["hover", "amphibious"]],
        ["Sea", ["sea"]],
    ];
    const DOMAIN_SHORT = {
        bot: "bot",
        vehicle: "veh",
        hover: "hover",
        climber: "climb",
        amphibious: "amph",
        sea: "sea",
    };

    function normalizeDomains(rawDomains, fallbackDomain = "bot") {
        const chosen = new Set();
        if (Array.isArray(rawDomains)) {
            for (const entry of rawDomains) {
                const name = String(entry || "").trim().toLowerCase();
                if (DOMAIN_ORDER.includes(name)) chosen.add(name);
            }
        }
        if (!chosen.size) {
            const single = String(fallbackDomain || "bot").trim().toLowerCase();
            chosen.add(DOMAIN_ORDER.includes(single) ? single : "bot");
        }
        return DOMAIN_ORDER.filter(d => chosen.has(d));
    }

    function formatDomainsLabel(domains) {
        return normalizeDomains(domains).map(d => DOMAIN_SHORT[d] || d).join(", ");
    }

    function layerToDomain(layerId) {
        if (layerId === "sea_shallow" || layerId === "sea_deep") return "sea";
        return DOMAIN_ORDER.includes(layerId) ? layerId : "";
    }

    function reconcileChokepoints(passages, annotations, surveyMeta = null) {
        const activePassages = Array.isArray(passages) ? passages : [];
        const reviews = Array.isArray(annotations?.zathras_reviews) ? annotations.zathras_reviews : [];
        const manualsIn = Array.isArray(annotations?.manual_chokepoints) ? annotations.manual_chokepoints : [];
        const usedReviewIdx = new Set();

        const zathrasRows = activePassages.map(p => {
            const key = makeChokeKey(p);
            const domains = normalizeDomains(p?.domains, p?.domain || "bot");
            const domain = domains[0];
            const px = Number(p?.x) || 0;
            const pz = Number(p?.z) || 0;
            let matchedIdx = reviews.findIndex((r, i) => !usedReviewIdx.has(i) && r && r.key === key);
            if (matchedIdx < 0) {
                let bestDist = 160;
                for (let i = 0; i < reviews.length; i += 1) {
                    if (usedReviewIdx.has(i)) continue;
                    const r = reviews[i];
                    if (!r) continue;
                    const rDomains = normalizeDomains(r.domains, r.domain || "bot");
                    if (!rDomains.includes(domain)) continue;
                    const d = Math.hypot((Number(r.x) || 0) - px, (Number(r.z) || 0) - pz);
                    if (d <= bestDist) {
                        bestDist = d;
                        matchedIdx = i;
                    }
                }
            }
            let matched = null;
            if (matchedIdx >= 0) {
                usedReviewIdx.add(matchedIdx);
                matched = reviews[matchedIdx];
            }
            return {
                key,
                x: Math.round(px * 100) / 100,
                z: Math.round(pz * 100) / 100,
                width: Math.round((Number(p?.width) || 0) * 100) / 100,
                domain,
                domains,
                primary: Boolean(p?.primary),
                leads_nowhere: Boolean(p?.leads_nowhere),
                tier: typeof p?.tier === "string" ? p.tier : "",
                detour_ratio: Number.isFinite(Number(p?.detour_ratio)) ? Math.round(Number(p.detour_ratio) * 100) / 100 : null,
                group_detour_ratio: Number.isFinite(Number(p?.group_detour_ratio)) ? Math.round(Number(p.group_detour_ratio) * 100) / 100 : null,
                siblings: Array.isArray(p?.siblings) ? p.siblings : [],
                one_way_advantage: Number.isFinite(Number(p?.one_way_advantage)) ? Math.round(Number(p.one_way_advantage) * 10) / 10 : null,
                flank_overlook_delta: Number.isFinite(Number(p?.flank_overlook_delta)) ? Math.round(Number(p.flank_overlook_delta) * 10) / 10 : null,
                offensive_value: Number.isFinite(Number(p?.offensive_value)) ? Math.round(Number(p.offensive_value) * 100) / 100 : null,
                anchors: Array.isArray(p?.anchors) && p.anchors.length === 2
                    ? [[Number(p.anchors[0][0]) || 0, Number(p.anchors[0][1]) || 0], [Number(p.anchors[1][0]) || 0, Number(p.anchors[1][1]) || 0]]
                    : [],
                status: matched?.status === "bad" ? "bad" : "ok",
                notes: typeof matched?.notes === "string" ? matched.notes : "",
                algo_version: String(surveyMeta?.algo_version || matched?.algo_version || ""),
                dll_sha256: String(surveyMeta?.dll_sha256 || matched?.dll_sha256 || ""),
            };
        });

        const manualRows = manualsIn.map((m, idx) => {
            const a0 = Array.isArray(m?.anchors?.[0]) ? m.anchors[0] : [0, 0];
            const a1 = Array.isArray(m?.anchors?.[1]) ? m.anchors[1] : [0, 0];
            const x1 = Math.round((Number(a0[0]) || 0) * 100) / 100;
            const z1 = Math.round((Number(a0[1]) || 0) * 100) / 100;
            const x2 = Math.round((Number(a1[0]) || 0) * 100) / 100;
            const z2 = Math.round((Number(a1[1]) || 0) * 100) / 100;
            const cx = Math.round(((x1 + x2) * 0.5) * 100) / 100;
            const cz = Math.round(((z1 + z2) * 0.5) * 100) / 100;
            const width = Math.round(Math.hypot(x2 - x1, z2 - z1) * 100) / 100;
            const domains = normalizeDomains(m?.domains, m?.domain || "bot");
            const matchesZathras = zathrasRows.some(
                zr => zr.status !== "bad" && Math.hypot(zr.x - cx, zr.z - cz) <= 200,
            );
            return {
                id: String(m?.id || `m-${idx + 1}`),
                anchors: [[x1, z1], [x2, z2]],
                x: cx,
                z: cz,
                width,
                domain: domains[0],
                domains,
                notes: typeof m?.notes === "string" ? m.notes : "",
                matchesZathras,
            };
        });

        return {zathrasRows, manualRows};
    }

    function formatChokepointsForChat(mapName, surveyMeta, zathrasRows, manualRows, relpath = "") {
        const algo = surveyMeta?.algo_version || "unknown";
        const dll = surveyMeta?.dll_sha256 ? String(surveyMeta.dll_sha256).slice(0, 12) : "none";
        const lines = [
            `### Chokepoint Review — ${mapName || "Unknown map"}`,
            `- Algo: \`${algo}\` · DLL: \`${dll}\`${relpath ? ` · File: \`${relpath}\`` : ""}`,
        ];
        if (Array.isArray(zathrasRows) && zathrasRows.length) {
            lines.push("", "**Zathras-calculated chokepoints:**");
            for (const zr of zathrasRows) {
                const status = zr.status === "bad" ? "BAD" : "OK";
                const note = zr.notes ? ` — ${zr.notes}` : "";
                const domStr = normalizeDomains(zr.domains, zr.domain).join("+");
                lines.push(`- [${status}] (${Math.round(zr.x)}, ${Math.round(zr.z)}) w=${Math.round(zr.width)}e domains=${domStr}${note}`);
            }
        }
        if (Array.isArray(manualRows) && manualRows.length) {
            lines.push("", "**Manual chokepoints:**");
            manualRows.forEach((mr, i) => {
                const [[x1, z1], [x2, z2]] = mr.anchors;
                const overlap = mr.matchesZathras ? " (≈ Zathras)" : "";
                const note = mr.notes ? ` — ${mr.notes}` : "";
                const domStr = normalizeDomains(mr.domains, mr.domain).join("+");
                lines.push(`- #${i + 1} (${Math.round(x1)}, ${Math.round(z1)}) → (${Math.round(x2)}, ${Math.round(z2)}) [center (${Math.round(mr.x)}, ${Math.round(mr.z)}), w=${Math.round(mr.width)}e, ${domStr}]${overlap}${note}`);
            });
        }
        const compact = {
            map_name: mapName || "",
            algo_version: algo,
            dll_sha256: surveyMeta?.dll_sha256 || "",
            zathras_bad: (zathrasRows || []).filter(r => r.status === "bad").map(r => {
                const domains = normalizeDomains(r.domains, r.domain);
                return {x: r.x, z: r.z, width: r.width, domain: domains[0], domains, notes: r.notes};
            }),
            manual_chokepoints: (manualRows || []).map(m => {
                const domains = normalizeDomains(m.domains, m.domain);
                return {id: m.id, anchors: m.anchors, x: m.x, z: m.z, width: m.width, domain: domains[0], domains, notes: m.notes};
            }),
        };
        lines.push("", "```json", JSON.stringify(compact, null, 2), "```");
        return lines.join("\n");
    }

    function decodeBase64Bytes(b64) {
        if (!b64 || typeof b64 !== "string") return null;
        if (typeof atob === "function") {
            const raw = atob(b64);
            const out = new Uint8Array(raw.length);
            for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
            return out;
        }
        if (typeof Buffer !== "undefined") {
            return new Uint8Array(Buffer.from(b64, "base64"));
        }
        return null;
    }

    function decodeZoneCells(b64, expectedLen = 0) {
        if (!b64 || typeof b64 !== "string") return null;
        const bytes = decodeBase64Bytes(b64);
        if (!bytes || bytes.length < 2) return null;
        const count = Math.floor(bytes.length / 2);
        const len = expectedLen > 0 ? Math.min(expectedLen, count) : count;
        const out = new Uint16Array(len);
        for (let i = 0; i < len; i += 1) {
            out[i] = bytes[i * 2] | (bytes[i * 2 + 1] << 8);
        }
        return out;
    }

    function getCachedZoneGrid(tz, key) {
        if (!tz || typeof tz !== "object" || !tz.w || !tz.h) return null;
        const cacheKey = key === "sea" ? "_seaU16" : (key === "vehicle" ? "_vehicleU16" : "_landU16");
        const b64Key = key === "sea" ? "sea_cells_b64" : (key === "vehicle" ? "vehicle_cells_b64" : "land_cells_b64");
        if (tz[cacheKey] === undefined) {
            tz[cacheKey] = tz[b64Key] ? decodeZoneCells(tz[b64Key], tz.w * tz.h) : null;
        }
        return tz[cacheKey];
    }

    function zoneFillColor(zoneId, domain = "land", alpha = 0.24) {
        const golden = 0.618033988749895;
        let h = ((Number(zoneId) || 0) * golden + (domain === "sea" ? 0.55 : (domain === "vehicle" ? 0.28 : 0.08))) % 1.0;
        let s = 62;
        let l = 52;
        if (domain === "sea") {
            h = 0.50 + h * 0.18;
            s = 70;
            l = 48;
        }
        return `hsla(${Math.round(h * 360)}, ${s}%, ${l}%, ${alpha})`;
    }

    function zoneAtPoint(survey, wx, wz, mw, mh, layerId = "") {
        const tz = survey?.territory_zones;
        if (!tz || !tz.w || !tz.h || !Array.isArray(tz.zones) || !mw || !mh) return null;
        const gx = Math.max(0, Math.min(tz.w - 1, Math.floor((wx / mw) * tz.w)));
        const gz = Math.max(0, Math.min(tz.h - 1, Math.floor((wz / mh) * tz.h)));
        const wantSea = layerId === "sea_shallow" || layerId === "sea_deep";
        const wantVeh = layerId === "vehicle";
        const grids = wantSea
            ? [getCachedZoneGrid(tz, "sea"), getCachedZoneGrid(tz, "land")]
            : (wantVeh
                ? [getCachedZoneGrid(tz, "vehicle"), getCachedZoneGrid(tz, "land"), getCachedZoneGrid(tz, "sea")]
                : [getCachedZoneGrid(tz, "land"), getCachedZoneGrid(tz, "sea")]);
        for (const grid of grids) {
            if (!grid) continue;
            const val = grid[gz * tz.w + gx];
            if (val && val !== 0xFFFF) {
                const zid = val - 1;
                return tz.zones.find(z => z && z.id === zid) || null;
            }
        }
        return null;
    }

    function sampleHeightAt(heightmap, wx, wz, mw, mh) {
        if (!heightmap || !heightmap.w || !heightmap.h || !mw || !mh) return null;
        if (!heightmap._bytes && heightmap.values_b64) {
            heightmap._bytes = decodeBase64Bytes(heightmap.values_b64);
        }
        const bytes = heightmap._bytes;
        if (!bytes || !bytes.length) return null;
        const gx = Math.max(0, Math.min(heightmap.w - 1, Math.floor((wx / mw) * heightmap.w)));
        const gz = Math.max(0, Math.min(heightmap.h - 1, Math.floor((wz / mh) * heightmap.h)));
        const v = bytes[gz * heightmap.w + gx];
        if (v === undefined) return null;
        const minH = Number(heightmap.min_height) || 0;
        const maxH = Number(heightmap.max_height) || 0;
        return Math.round((minH + (v / 255) * (maxH - minH)) * 10) / 10;
    }

    function terrainLayerRows(survey, layerId) {
        const tg = survey?.terrain_grid;
        if (!tg || typeof tg !== "object") return null;
        const keys = {
            bot: "bot_rows",
            vehicle: "vehicle_rows",
            hover: "hover_rows",
            climber: "climber_rows",
            amphibious: "amphibious_rows",
            sea_shallow: "sea_shallow_rows",
            sea_deep: "sea_deep_rows",
        };
        const key = keys[layerId];
        return key && Array.isArray(tg[key]) && tg[key].length ? tg[key] : null;
    }

    function drawBrainCanvas(canvas, trace, readoutEl, traceMeta = null, options = {}) {
        if (!canvas) return;
        const rect = canvas.getBoundingClientRect();
        const cssW = Math.max(360, Math.round(rect.width || 720));
        const cssH = Math.max(320, Math.round(rect.height || 440));
        const dpr = window.devicePixelRatio || 1;
        if (canvas.width !== cssW * dpr || canvas.height !== cssH * dpr) {
            canvas.width = cssW * dpr;
            canvas.height = cssH * dpr;
        }
        const ctx = canvas.getContext("2d");
        ctx.save();
        ctx.scale(dpr, dpr);
        ctx.fillStyle = "#0b1118";
        ctx.fillRect(0, 0, cssW, cssH);

        const init = trace?.init || {};
        const survey = trace?.map_survey || {};
        const fallbackSize = options.mapSize || [4096, 4096];
        const mapSize = Array.isArray(init.map_size) && init.map_size.length === 2 ? init.map_size : fallbackSize;
        const mw = Math.max(1, Number(mapSize[0]) || 4096);
        const mh = Math.max(1, Number(mapSize[1]) || 4096);
        const pad = 18;
        const baseScale = Math.min((cssW - pad * 2) / mw, (cssH - pad * 2) / mh);
        const scale = baseScale * terrainState.camera.zoom;
        const ox = (cssW - mw * scale) * 0.5 + terrainState.camera.panX;
        const oy = (cssH - mh * scale) * 0.5 + terrainState.camera.panY;
        const toX = x => ox + Number(x || 0) * scale;
        const toY = z => oy + Number(z || 0) * scale;

        canvas._brainTransform = {ox, oy, scale, mw, mh};

        // 0. Base map background (full color minimap, height relief, or dark)
        ctx.fillStyle = "#111a24";
        ctx.fillRect(ox, oy, mw * scale, mh * scale);
        const bgImg = options.background === "minimap"
            ? options.minimapImg
            : (options.background === "heightmap" ? options.heightmapImg : null);
        if (bgImg && bgImg.complete && bgImg.naturalWidth > 0) {
            ctx.drawImage(bgImg, ox, oy, mw * scale, mh * scale);
        }
        ctx.strokeStyle = "#334455";
        ctx.lineWidth = 1;
        ctx.strokeRect(ox, oy, mw * scale, mh * scale);

        const snaps = Array.isArray(trace?.snapshots) ? trace.snapshots : [];
        const snap = snaps.length
            ? snaps[Math.min(Math.max(0, terrainState.frameIndex >= 0 ? terrainState.frameIndex : snaps.length - 1), snaps.length - 1)]
            : null;
        const hasBgImage = Boolean(bgImg && bgImg.complete && bgImg.naturalWidth > 0);

        // 1. Layer overlay (heightmap, map control, or passability grid)
        if (terrainState.layer === "heightmap") {
            if (options.heightmapImg && options.heightmapImg.complete && options.heightmapImg.naturalWidth > 0) {
                ctx.save();
                ctx.globalAlpha = options.background === "minimap" ? 0.62 : 1.0;
                ctx.drawImage(options.heightmapImg, ox, oy, mw * scale, mh * scale);
                ctx.restore();
            }
        } else if (terrainState.layer === "map_control") {
            const cg = snap?.control_grid || survey.control_grid || null;
            if (cg && Array.isArray(cg.rows) && cg.rows.length && cg.cell_size) {
                const cs = cg.cell_size * scale;
                for (let gz = 0; gz < cg.rows.length; gz += 1) {
                    const row = cg.rows[gz];
                    for (let gx = 0; gx < row.length; gx += 1) {
                        const color = controlCellColor(row[gx]);
                        if (!color) continue;
                        ctx.fillStyle = color;
                        ctx.fillRect(ox + gx * cs, oy + gz * cs, cs + 0.5, cs + 0.5);
                    }
                }
            }
        } else if (terrainState.layer !== "off" && survey.terrain_grid) {
            const rows = terrainLayerRows(survey, terrainState.layer);
            const cs = (Number(survey.terrain_grid.cell_size) || 0) * scale;
            if (rows && cs > 0) {
                ctx.save();
                ctx.globalAlpha = hasBgImage ? 0.65 : 1.0;
                for (let gz = 0; gz < rows.length; gz += 1) {
                    const row = rows[gz];
                    for (let gx = 0; gx < row.length; gx += 1) {
                        ctx.fillStyle = terrainCellColor(row[gx]);
                        ctx.fillRect(ox + gx * cs, oy + gz * cs, cs + 0.5, cs + 0.5);
                    }
                }
                ctx.restore();
            }
        }

        // 1b. Enclosed Territory Zones overlay (land &/or sea)
        if (terrainState.overlays.zones && survey.territory_zones && survey.territory_zones.w && survey.territory_zones.h) {
            const tz = survey.territory_zones;
            const zw = Number(tz.w) || 0;
            const zh = Number(tz.h) || 0;
            const zcsW = (mw / Math.max(1, zw)) * scale;
            const zcsH = (mh / Math.max(1, zh)) * scale;
            const zById = new Map();
            for (const z of (tz.zones || [])) {
                if (z && z.id !== undefined) zById.set(z.id, z);
            }
            const showSea = terrainState.layer === "sea_shallow" || terrainState.layer === "sea_deep" || terrainState.layer === "off" || terrainState.layer === "heightmap";
            const vg = terrainState.layer === "vehicle" ? getCachedZoneGrid(tz, "vehicle") : null;
            const showVehicle = Boolean(vg);
            const showLand = !showVehicle && terrainState.layer !== "sea_shallow" && terrainState.layer !== "sea_deep";
            const gridsToDraw = [];
            if (showVehicle) {
                gridsToDraw.push(["vehicle", vg, 0.24]);
            } else if (showLand) {
                const lg = getCachedZoneGrid(tz, "land");
                if (lg) gridsToDraw.push(["land", lg, 0.24]);
            }
            if (showSea) {
                const sg = getCachedZoneGrid(tz, "sea");
                if (sg) gridsToDraw.push(["sea", sg, 0.26]);
            }
            ctx.save();
            for (const [domDefault, cells, alpha] of gridsToDraw) {
                for (let gz = 0; gz < zh; gz += 1) {
                    const row = gz * zw;
                    for (let gx = 0; gx < zw; gx += 1) {
                        const val = cells[row + gx];
                        if (!val) continue;
                        if (val === 0xFFFF) {
                            ctx.fillStyle = "rgba(255, 255, 255, 0.42)";
                            ctx.fillRect(ox + gx * zcsW, oy + gz * zcsH, zcsW + 0.4, zcsH + 0.4);
                            continue;
                        }
                        const zid = val - 1;
                        const zObj = zById.get(zid);
                        const dom = zObj?.domain || domDefault;
                        const isBorder = (gx + 1 < zw && cells[row + gx + 1] && cells[row + gx + 1] !== val && cells[row + gx + 1] !== 0xFFFF)
                            || (gz + 1 < zh && cells[row + zw + gx] && cells[row + zw + gx] !== val && cells[row + zw + gx] !== 0xFFFF);
                        ctx.fillStyle = zoneFillColor(zid, dom, isBorder ? 0.72 : alpha);
                        ctx.fillRect(ox + gx * zcsW, oy + gz * zcsH, zcsW + 0.5, zcsH + 0.5);
                    }
                }
            }
            ctx.font = "bold 10px ui-monospace, Menlo, Consolas, monospace";
            const totalZones = (tz.zones || []).length;
            const minArea = totalZones > 25 ? (0.012 * mw * mh) / Math.max(1, terrainState.camera.zoom) : 0;
            for (const z of (tz.zones || [])) {
                if (!z || (z.domain === "sea" && !showSea) || (z.domain === "vehicle" && !showVehicle) || (z.domain === "land" && !showLand)) continue;
                if ((Number(z.area) || 0) < minArea) continue;
                const zx = toX(z.x);
                const zy = toY(z.z);
                const lbl = `Z${z.id}`;
                ctx.strokeStyle = "rgba(11, 17, 24, 0.9)";
                ctx.lineWidth = 2.6;
                ctx.strokeText(lbl, zx - 6, zy + 3);
                ctx.fillStyle = "rgba(248, 250, 252, 0.92)";
                ctx.fillText(lbl, zx - 6, zy + 3);
            }
            ctx.restore();
        }

        // 2. Enemy start boxes
        if (terrainState.overlays.startBoxes) {
            for (const box of (init.enemy_start_boxes || [])) {
                const [x0, z0, x1, z1] = box;
                ctx.save();
                ctx.strokeStyle = "rgba(248, 113, 113, 0.55)";
                ctx.fillStyle = "rgba(248, 113, 113, 0.08)";
                ctx.setLineDash([5, 4]);
                ctx.fillRect(toX(x0), toY(z0), (x1 - x0) * scale, (z1 - z0) * scale);
                ctx.strokeRect(toX(x0), toY(z0), (x1 - x0) * scale, (z1 - z0) * scale);
                ctx.restore();
            }
        }

        // 3. Metal clusters and deposits
        if (terrainState.overlays.metal) {
            for (const c of (survey.clusters || [])) {
                ctx.save();
                ctx.beginPath();
                ctx.arc(toX(c.x), toY(c.z), Math.max(10, (Number(c.width || 0) * 0.5 + 40) * scale), 0, Math.PI * 2);
                ctx.strokeStyle = c.opening ? "rgba(94, 234, 212, 0.72)" : "rgba(148, 163, 184, 0.34)";
                ctx.lineWidth = c.opening ? 1.8 : 1;
                ctx.setLineDash([4, 3]);
                ctx.stroke();
                ctx.restore();
            }
            for (const d of (survey.deposits || [])) {
                ctx.beginPath();
                ctx.arc(toX(d.x), toY(d.z), Math.max(2.6, Math.min(6, 2 + (Number(d.income) || 0) * 0.8)), 0, Math.PI * 2);
                ctx.fillStyle = "#5eead4";
                ctx.fill();
            }
        }

        // 3b. Geothermal spots
        if (terrainState.overlays.geos) {
            for (const g of (survey.geo_spots || [])) {
                const gx = toX(g.x);
                const gy = toY(g.z);
                const r = 6.5;
                ctx.save();
                ctx.beginPath();
                ctx.arc(gx, gy, r + 3.5, 0, Math.PI * 2);
                ctx.fillStyle = "rgba(251, 146, 60, 0.35)";
                ctx.fill();
                ctx.beginPath();
                ctx.moveTo(gx, gy - r);
                ctx.lineTo(gx + r, gy);
                ctx.lineTo(gx, gy + r);
                ctx.lineTo(gx - r, gy);
                ctx.closePath();
                ctx.fillStyle = "#f97316";
                ctx.fill();
                ctx.strokeStyle = "#0b1118";
                ctx.lineWidth = 1.6;
                ctx.stroke();
                ctx.beginPath();
                ctx.arc(gx, gy, 2.0, 0, Math.PI * 2);
                ctx.fillStyle = "#fff7ed";
                ctx.fill();
                ctx.restore();
            }
        }

        // 4. Zathras chokepoints (bad ones are hidden; non-matching domains dimmed when a domain layer is active!)
        if (terrainState.overlays.chokepoints) {
            const activeDomain = layerToDomain(terrainState.layer);
            const zRows = Array.isArray(options.zathrasRows)
                ? options.zathrasRows
                : (survey.passages || []).map(p => ({...p, status: "ok"}));
            for (const p of zRows) {
                if (p.status === "bad") continue;
                const pDomains = normalizeDomains(p.domains, p.domain);
                const matchesLayer = !activeDomain || pDomains.includes(activeDomain);
                const px = toX(p.x);
                const py = toY(p.z);
                const deadEnd = Boolean(p.leads_nowhere);
                const stroke = deadEnd
                    ? "rgba(148, 163, 184, 0.48)"
                    : p.domain === "hover"
                        ? "rgba(56, 189, 248, 0.9)"
                        : p.domain === "amphibious"
                            ? "rgba(45, 212, 191, 0.9)"
                            : "rgba(250, 204, 21, 0.95)";
                ctx.save();
                if (!matchesLayer) {
                    ctx.globalAlpha = 0.25;
                    ctx.setLineDash([4, 4]);
                }
                if (Array.isArray(p.anchors) && p.anchors.length === 2) {
                    ctx.beginPath();
                    ctx.moveTo(toX(p.anchors[0][0]), toY(p.anchors[0][1]));
                    ctx.lineTo(px, py);
                    ctx.lineTo(toX(p.anchors[1][0]), toY(p.anchors[1][1]));
                    ctx.strokeStyle = stroke;
                    ctx.lineWidth = matchesLayer ? 2.0 : 1.4;
                    ctx.stroke();
                }
                ctx.beginPath();
                ctx.arc(px, py, matchesLayer ? 4.5 : 3.2, 0, Math.PI * 2);
                ctx.fillStyle = deadEnd ? "#64748b" : "#fde047";
                ctx.fill();
                ctx.strokeStyle = "#0b1118";
                ctx.lineWidth = 1.4;
                ctx.stroke();
                ctx.restore();
            }
        }

        // 4b. Manual hand-drawn chokepoints (bright magenta for active domain, dimmed dashed otherwise)
        if (terrainState.overlays.manualChokepoints && Array.isArray(options.manualRows)) {
            const activeDomain = layerToDomain(terrainState.layer);
            options.manualRows.forEach((m, idx) => {
                const [[x1, z1], [x2, z2]] = m.anchors;
                const mDomains = normalizeDomains(m.domains, m.domain);
                const matchesLayer = !activeDomain || mDomains.includes(activeDomain);
                const ax = toX(x1);
                const ay = toY(z1);
                const bx = toX(x2);
                const by = toY(z2);
                const cx = toX(m.x);
                const cy = toY(m.z);
                ctx.save();
                if (!matchesLayer) ctx.setLineDash([4, 4]);
                ctx.beginPath();
                ctx.moveTo(ax, ay);
                ctx.lineTo(bx, by);
                ctx.strokeStyle = matchesLayer ? "#e879f9" : "rgba(232, 121, 249, 0.35)";
                ctx.lineWidth = matchesLayer ? 2.6 : 1.6;
                ctx.stroke();
                ctx.restore();
                for (const [ex, ey] of [[ax, ay], [bx, by]]) {
                    ctx.beginPath();
                    ctx.arc(ex, ey, matchesLayer ? 3.6 : 2.6, 0, Math.PI * 2);
                    ctx.fillStyle = matchesLayer ? "#f5d0fe" : "rgba(245, 208, 254, 0.35)";
                    ctx.fill();
                    ctx.strokeStyle = matchesLayer ? "#701a75" : "rgba(112, 26, 117, 0.35)";
                    ctx.lineWidth = 1;
                    ctx.stroke();
                }
                ctx.beginPath();
                ctx.arc(cx, cy, matchesLayer ? 4.8 : 3.6, 0, Math.PI * 2);
                ctx.fillStyle = matchesLayer ? "#e879f9" : "rgba(232, 121, 249, 0.38)";
                ctx.fill();
                ctx.strokeStyle = "#0b1118";
                ctx.lineWidth = 1.3;
                ctx.stroke();
                ctx.font = "bold 11px ui-monospace, Menlo, Consolas, monospace";
                ctx.fillStyle = matchesLayer ? "#ffffff" : "rgba(255, 255, 255, 0.5)";
                ctx.strokeStyle = "#0b1118";
                ctx.lineWidth = 3;
                const tag = `#${idx + 1}`;
                ctx.strokeText(tag, cx + 7, cy - 5);
                ctx.fillText(tag, cx + 7, cy - 5);
            });
        }

        // 4c. Live preview while picking 2 points for a manual chokepoint
        if (options.pickAnchor0) {
            const p0x = toX(options.pickAnchor0[0]);
            const p0y = toY(options.pickAnchor0[1]);
            if (options.cursorWorld) {
                ctx.save();
                ctx.setLineDash([5, 4]);
                ctx.beginPath();
                ctx.moveTo(p0x, p0y);
                ctx.lineTo(toX(options.cursorWorld[0]), toY(options.cursorWorld[1]));
                ctx.strokeStyle = "#f0abfc";
                ctx.lineWidth = 2;
                ctx.stroke();
                ctx.restore();
            }
            ctx.beginPath();
            ctx.arc(p0x, p0y, 5.5, 0, Math.PI * 2);
            ctx.fillStyle = "#f0abfc";
            ctx.fill();
            ctx.strokeStyle = "#0b1118";
            ctx.lineWidth = 1.5;
            ctx.stroke();
        }

        // 5. Recent build/factory orders (shows lab placements & facings)
        if (terrainState.overlays.orders && Array.isArray(trace?.orders)) {
            const maxF = snap ? Number(snap.frame || 0) : Infinity;
            for (const o of trace.orders) {
                if (!o || !Array.isArray(o.pos) || o.pos.length < 2) continue;
                if (Number(o.frame || 0) > maxF) continue;
                if (o.order_type !== "build") continue;
                const oxp = toX(o.pos[0]);
                const oyp = toY(o.pos[1]);
                ctx.beginPath();
                ctx.rect(oxp - 3, oyp - 3, 6, 6);
                ctx.strokeStyle = "rgba(196, 181, 253, 0.65)";
                ctx.lineWidth = 1.1;
                ctx.stroke();
            }
        }

        // 6. Snapshot threats
        if (terrainState.overlays.threats && snap && Array.isArray(snap.threats)) {
            for (const t of snap.threats) {
                if (t.x === undefined || t.z === undefined) continue;
                const tx = toX(t.x);
                const ty = toY(t.z);
                const range = Number(t.range) || 0;
                if (range > 0) {
                    ctx.beginPath();
                    ctx.arc(tx, ty, range * scale, 0, Math.PI * 2);
                    ctx.strokeStyle = "rgba(248, 113, 113, 0.25)";
                    ctx.lineWidth = 1;
                    ctx.stroke();
                }
                ctx.beginPath();
                ctx.arc(tx, ty, 3.2, 0, Math.PI * 2);
                ctx.fillStyle = t.airborne ? "#fb923c" : "#f87171";
                ctx.fill();
            }
        }

        // 7. Snapshot friendly units
        if (terrainState.overlays.units && snap && Array.isArray(snap.units)) {
            for (const u of snap.units) {
                if (u.x === undefined || u.z === undefined) continue;
                const ux = toX(u.x);
                const uy = toY(u.z);
                const isCom = String(u.def || "").includes("com");
                ctx.beginPath();
                ctx.arc(ux, uy, isCom ? 5.2 : 2.8, 0, Math.PI * 2);
                ctx.fillStyle = isCom ? "#38bdf8" : (u.ready === false ? "#94a3b8" : "#4ade80");
                ctx.fill();
                if (isCom) {
                    ctx.strokeStyle = "#f8fafc";
                    ctx.lineWidth = 1.2;
                    ctx.stroke();
                }
            }
        }

        ctx.restore();
        if (readoutEl) {
            const label = options.modeLabel || (snap
                ? `Frame ${snap.frame} (${Math.floor(snap.frame / 1800)}:${String(Math.floor((snap.frame / 30) % 60)).padStart(2, "0")})`
                : (trace?.map_survey ? "T=0:00 survey" : "Preview only"));
            readoutEl.textContent = `${resolveTraceMapName(trace, traceMeta)} · ${mw}×${mh}e · ${label} · Bg: ${options.background || "dark"} · Layer: ${terrainState.layer}`;
        }
    }

    function renderOverview(target, ctx) {
        const {file, root, error} = readAiJson(ctx);
        const grid = createEl("div", "zathras-grid");
        const projectName = ctx.project?.name || "Zathras";
        const profileName = ctx.profile?.name || ctx.profileKey || "zathras";

        const hero = createEl("section", "panel zathras-hero");
        hero.append(
            createEl("div", "eyebrow", "Custom Rust AI workspace"),
            createEl("h2", "", `${projectName} · ${profileName}`),
            createEl("p", "muted", "This AI uses a native Rust brain configured through config/ai.json and inspected via telemetry traces. The BARbarIAn AngelScript editors are replaced with Zathras-specific tuning and spatial diagnostics."),
        );
        const heroActions = createEl("div", "row");
        heroActions.append(
            ctx.button("Validate profile", () => ctx.validate(), "button"),
            ctx.button("Save & install", () => ctx.saveAndInstall(false), "button"),
            ctx.button("Save, install & test", () => ctx.saveAndInstall(true), "button primary"),
            ctx.button("Open Telemetry Inspector", () => ctx.navigate("telemetry"), "button subtle"),
        );
        if (typeof ctx.cloneProject === "function") {
            heroActions.append(ctx.button("Create AI from this project", () => ctx.cloneProject(), "button subtle"));
        }
        hero.append(heroActions);
        if (ctx.project?.history_error) {
            hero.append(ctx.notice("Project history unavailable: " + ctx.project.history_error, true));
        }
        const legacyBanner = typeof ctx.legacyNativeBanner === "function" ? ctx.legacyNativeBanner() : null;
        if (legacyBanner) hero.append(legacyBanner);
        target.append(hero);

        if (error) {
            target.append(ctx.notice(error, true));
            return;
        }

        const countKeys = sec => sectionEntries(root, sec).length;
        const endgameEntries = sectionEntries(root, "endgame");
        const enabledPlays = endgameEntries.filter(e => e.node.kind === "boolean" && e.node.value === true).length;
        const totalPlays = endgameEntries.filter(e => e.node.kind === "boolean").length;
        const dbg = key => nodeValue(window.StudioConfig.at(root, ["debug", key]));
        const cards = [
            {
                title: "Map & Terrain Brain",
                value: `${countKeys("expansion") + countKeys("start_position")} knobs`,
                detail: "Passability layers, choke/passage detection, slope & elevation-delta guards, and expansion leashes.",
                page: "zathras_terrain",
            },
            {
                title: "Economy & Production",
                value: `${countKeys("economy") + countKeys("production")} knobs`,
                detail: "Metal float, early-stall hysteresis, Wind/Solar/Fusion scaling, T2/T3 transition gates, and constructor caps.",
                page: "zathras_economy",
            },
            {
                title: "Combat, Micro & Plays",
                value: `${enabledPlays}/${totalPlays} plays on`,
                detail: `Engage/retreat ratios, commander cloak & hiding guards, scouting, teamplay, and ${countKeys("combat") + countKeys("micro")} combat/micro keys.`,
                page: "zathras_combat",
            },
            {
                title: "Telemetry & Runtime",
                value: dbg("enable_telemetry_inspector") ? "Inspector ON" : "Inspector OFF",
                detail: `Live trace server: ${dbg("telemetry_inspector_live") ? "enabled" : "disabled"} · Metrics every ${dbg("metrics_interval_frames") ?? "—"}f · Source: ${file.path}.`,
                page: "telemetry",
            },
        ];

        for (const card of cards) {
            const box = createEl("section", "panel zathras-stat-card");
            box.append(
                createEl("div", "zathras-stat-label", card.title),
                createEl("div", "zathras-stat-value", card.value),
                createEl("p", "muted", card.detail),
                ctx.button("Open →", () => ctx.navigate(card.page), "button subtle"),
            );
            grid.append(box);
        }
        target.append(grid);

        const quickPanel = createEl("section", "panel");
        quickPanel.append(
            createEl("h2", "", "Where everything lives"),
            createEl("p", "muted", "To edit raw JSONC files, inspect Rust runtime status, or switch back to the default BARbarIAn Design layout, use All files, AI runtime, or Project & profiles → Project settings."),
        );
        const quickRow = createEl("div", "row");
        quickRow.append(
            ctx.button("All files", () => ctx.navigate("advanced"), "button subtle"),
            ctx.button("AI runtime", () => ctx.navigate("runtime"), "button subtle"),
            ctx.button("Test match", () => ctx.navigate("match"), "button subtle"),
            ctx.button("Project settings", () => ctx.navigate("projects"), "button subtle"),
        );
        quickPanel.append(quickRow);
        target.append(quickPanel);
    }

    async function loadAuthedImage(url, onReady) {
        if (!url || typeof Image !== "function" || typeof fetch !== "function") return null;
        if (imageUrlCache.has(url)) {
            const cached = imageUrlCache.get(url);
            return cached.img;
        }
        const headers = window.WORKSHOP_TOKEN ? {"X-Workshop-Token": window.WORKSHOP_TOKEN} : {};
        const res = await fetch(url, {headers, cache: "no-store"});
        if (!res.ok) throw Error(`Image fetch failed (${res.status}).`);
        const blob = await res.blob();
        const objectUrl = URL.createObjectURL(blob);
        const img = new Image();
        img.onload = () => { if (typeof onReady === "function") onReady(img); };
        img.src = objectUrl;
        imageUrlCache.set(url, {objectUrl, img});
        if (imageUrlCache.size > 16) {
            const oldestKey = imageUrlCache.keys().next().value;
            const oldest = imageUrlCache.get(oldestKey);
            imageUrlCache.delete(oldestKey);
            if (oldest?.objectUrl && typeof URL.revokeObjectURL === "function") {
                try { URL.revokeObjectURL(oldest.objectUrl); } catch (_) { /* ignore */ }
            }
        }
        return img;
    }

    function renderTerrainBrain(target, ctx) {
        const projKey = ctx.project?.key || "";
        if (terrainState.projectKey !== projKey) {
            terrainState.projectKey = projKey;
            terrainState.maps = [];
            terrainState.selectedMap = "";
            terrainState.benchSurvey = null;
            terrainState.benchSurveyStale = false;
            terrainState.assetsMap = "";
            terrainState.heightmap = null;
            terrainState.minimapImg = null;
            terrainState.heightmapImg = null;
            terrainState.annotationsMap = "";
            terrainState.annotations = null;
            terrainState.pickMode = false;
            terrainState.pickAnchor0 = null;
            terrainState.traces = [];
            terrainState.selectedTraceId = "";
            terrainState.trace = null;
            terrainState.error = "";
            terrainState.camera = {zoom: 1, panX: 0, panY: 0};
            terrainState.frameIndex = -1;
        }

        function activeTrace() {
            if (terrainState.sourceMode === "bench") {
                if (terrainState.benchSurvey) {
                    return {
                        init: terrainState.benchSurvey.init || {},
                        map_survey: terrainState.benchSurvey.map_survey || {},
                        snapshots: [],
                        orders: [],
                    };
                }
                const info = terrainState.maps.find(m => m.name === terrainState.selectedMap);
                return {
                    init: {
                        map_name: terrainState.selectedMap || "",
                        map_size: info && info.width && info.height ? [info.width, info.height] : [4096, 4096],
                    },
                    map_survey: {},
                    snapshots: [],
                    orders: [],
                };
            }
            return terrainState.trace;
        }

        function selectedTraceMeta() {
            return terrainState.traces.find(t => t.id === terrainState.selectedTraceId) || null;
        }

        function activeMapName() {
            if (terrainState.sourceMode === "bench") return terrainState.selectedMap || "";
            if (!terrainState.trace) return "";
            const name = resolveTraceMapName(terrainState.trace, selectedTraceMeta());
            return (name && name !== "Unknown map" && !name.startsWith("match-")) ? name : "";
        }

        function activeSurveyMeta() {
            if (terrainState.sourceMode === "bench" && terrainState.benchSurvey) {
                return {
                    algo_version: terrainState.benchSurvey.algo_version || "legacy-v1",
                    dll_sha256: terrainState.benchSurvey.dll_sha256 || "",
                    generated_at: terrainState.benchSurvey.generated_at || "",
                };
            }
            const t = activeTrace();
            return {
                algo_version: t?.map_survey?.choke_algo_version || "legacy-v1",
                dll_sha256: terrainState.currentDllSha || "",
                generated_at: "",
            };
        }

        function activeMapSize() {
            const t = activeTrace();
            const s = t?.init?.map_size;
            if (Array.isArray(s) && s.length === 2 && Number(s[0]) > 0 && Number(s[1]) > 0) {
                return [Number(s[0]), Number(s[1])];
            }
            const info = terrainState.maps.find(m => m.name === activeMapName());
            if (info && info.width && info.height) return [info.width, info.height];
            return [4096, 4096];
        }

        function activeReconciled() {
            const t = activeTrace();
            const passages = t?.map_survey?.passages || [];
            const annots = terrainState.annotations || emptyAnnotations(activeMapName());
            return reconcileChokepoints(passages, annots, activeSurveyMeta());
        }

        const brainPanel = createEl("section", "panel zathras-brain-panel");
        const head = createEl("div", "zathras-section-head");
        const headLeft = createEl("div");
        headLeft.append(
            createEl("h2", "", "Map & Terrain Brain"),
            createEl("p", "muted", "Inspect full-color maps, terrain height, Zathras passability layers, and chokepoints. Mark bad chokes, draw manual chokepoints, and copy annotations straight to chat."),
        );
        const modeBar = createEl("div", "zathras-mode-switch");
        const benchModeBtn = ctx.button("T=0:00 Map Bench", () => {
            terrainState.sourceMode = "bench";
            terrainState.pickMode = false;
            terrainState.pickAnchor0 = null;
            terrainState.camera = {zoom: 1, panX: 0, panY: 0};
            syncModeVisibility();
            void ensureActiveContext();
        }, "button subtle");
        const traceModeBtn = ctx.button("Recorded Trace", () => {
            terrainState.sourceMode = "trace";
            terrainState.pickMode = false;
            terrainState.pickAnchor0 = null;
            terrainState.camera = {zoom: 1, panX: 0, panY: 0};
            syncModeVisibility();
            void loadTraces(false);
        }, "button subtle");
        modeBar.append(benchModeBtn, traceModeBtn);
        head.append(headLeft, modeBar);
        brainPanel.append(head);

        // Source toolbar: Bench controls
        const benchToolbar = createEl("div", "zathras-brain-toolbar");
        const mapFilterInput = createEl("input");
        mapFilterInput.type = "search";
        mapFilterInput.placeholder = "Filter maps...";
        mapFilterInput.value = terrainState.mapFilter;
        mapFilterInput.setAttribute("aria-label", "Filter maps");
        const mapSelect = createEl("select");
        mapSelect.setAttribute("aria-label", "Map");
        const generateBtn = ctx.button("Generate T=0:00", () => void runGenerateSurvey(), "button primary");
        const refreshMapsBtn = ctx.button("Refresh", () => void loadMaps(true), "button subtle");
        const surveyBadge = createEl("span", "zathras-pill", "No T=0:00 survey");
        benchToolbar.append(
            wrapInline("Filter", mapFilterInput),
            wrapInline("Map", mapSelect),
            generateBtn,
            refreshMapsBtn,
            surveyBadge,
        );
        brainPanel.append(benchToolbar);

        // Source toolbar: Recorded trace controls
        const traceToolbar = createEl("div", "zathras-brain-toolbar");
        const traceSelect = createEl("select");
        traceSelect.setAttribute("aria-label", "Recorded trace");
        const refreshTracesBtn = ctx.button("Refresh traces", () => void loadTraces(true), "button subtle");
        traceToolbar.append(wrapInline("Trace", traceSelect), refreshTracesBtn);
        brainPanel.append(traceToolbar);

        // Display toolbar: Background + Layer + Pick + Reset
        const displayToolbar = createEl("div", "zathras-brain-toolbar");
        const bgSelect = createEl("select");
        bgSelect.setAttribute("aria-label", "Background");
        for (const [val, label] of [
            ["minimap", "Full color map"],
            ["heightmap", "Terrain height"],
            ["dark", "Dark"],
        ]) {
            const o = createEl("option", "", label);
            o.value = val;
            o.selected = terrainState.background === val;
            bgSelect.append(o);
        }
        const layerSelect = createEl("select");
        layerSelect.setAttribute("aria-label", "Layer");
        let addDomain = null;
        let defaultDomainPicker = null;
        function setDefaultDomains(nextDomains) {
            const normalized = normalizeDomains(nextDomains, "bot");
            terrainState.defaultDomains = normalized;
            if (defaultDomainPicker) defaultDomainPicker.setDomains(normalized);
            if (addDomain) addDomain.setDomains(normalized);
        }
        defaultDomainPicker = createDomainPicker(terrainState.defaultDomains, setDefaultDomains);
        const pickBtn = ctx.button("Pick 2 points on map", () => togglePickMode(), "button subtle");
        const resetCamBtn = ctx.button("Reset view", () => {
            terrainState.camera = {zoom: 1, panX: 0, panY: 0};
            repaint();
        }, "button subtle");
        displayToolbar.append(
            wrapInline("Background", bgSelect),
            wrapInline("Layer", layerSelect),
            wrapInline("New choke domains", defaultDomainPicker.el),
            pickBtn,
            resetCamBtn,
        );
        brainPanel.append(displayToolbar);

        const overlayBar = createEl("div", "zathras-overlay-bar");
        for (const [key, label] of [
            ["zones", "Territory zones"],
            ["metal", "Metal & clusters"],
            ["geos", "Geothermal spots"],
            ["chokepoints", "Zathras chokes"],
            ["manualChokepoints", "Manual chokes"],
            ["startBoxes", "Enemy start boxes"],
            ["units", "Units"],
            ["threats", "Threat rings"],
            ["orders", "Build orders"],
        ]) {
            const lbl = createEl("label", "zathras-chip-toggle");
            const cb = createEl("input");
            cb.type = "checkbox";
            cb.checked = Boolean(terrainState.overlays[key]);
            cb.addEventListener("change", () => {
                terrainState.overlays[key] = cb.checked;
                repaint();
            });
            lbl.append(cb, createEl("span", "", label));
            overlayBar.append(lbl);
        }
        brainPanel.append(overlayBar);

        const frameRow = createEl("div", "zathras-frame-row");
        const frameSlider = createEl("input");
        frameSlider.type = "range";
        frameSlider.min = "0";
        frameSlider.max = "0";
        frameSlider.value = "0";
        const frameLabel = createEl("span", "muted zathras-frame-label", "No snapshots loaded");
        frameSlider.addEventListener("input", () => {
            terrainState.frameIndex = Number(frameSlider.value);
            repaint();
        });
        frameRow.append(createEl("span", "muted", "Snapshot"), frameSlider, frameLabel);
        brainPanel.append(frameRow);

        const statusLine = createEl("div", "zathras-brain-status muted", "");
        const canvas = createEl("canvas", "zathras-brain-canvas");
        canvas.tabIndex = 0;
        const legendBar = createEl("div", "zathras-brain-legend");
        legendBar.setAttribute("aria-label", "Map color legend");
        const readout = createEl("div", "zathras-brain-readout muted", "Select a map or recorded trace to inspect spatial data.");
        const hoverBox = createEl("div", "zathras-brain-hover muted", "Hover over map to inspect coordinates, elevation & cell info. Click to pin.");
        const pinnedBox = createEl("div", "zathras-brain-pinned muted", "");
        brainPanel.append(statusLine, canvas, legendBar, readout, hoverBox, pinnedBox);

        const summaryStrip = createEl("div", "zathras-brain-summary");
        brainPanel.append(summaryStrip);
        target.append(brainPanel);

        // Chokepoint Analysis editable table panel
        const tablePanel = createEl("section", "panel zathras-choke-panel");
        const tableHead = createEl("div", "zathras-section-head");
        const tableHeadLeft = createEl("div");
        tableHeadLeft.append(
            createEl("h2", "", "Chokepoint Analysis"),
            createEl("p", "muted", "Mark incorrect Zathras chokepoints as Bad (hidden from the map), or add manual 2-point chokepoints with defense notes. Changes auto-save per map."),
        );
        const tableActions = createEl("div", "row");
        const pickBtn2 = ctx.button("Pick 2 points", () => togglePickMode(), "button subtle");
        const copyBtn = ctx.button("Copy for Chat", () => void copyAnnotationsForChat(), "button primary");
        tableActions.append(pickBtn2, copyBtn);
        tableHead.append(tableHeadLeft, tableActions);
        const saveNote = createEl("div", "zathras-edit-status", "");
        const tableWrap = createEl("div", "zathras-choke-table-wrap");
        const addRow = createEl("div", "zathras-add-choke-row");
        const addX1 = createNumInput("x1");
        const addZ1 = createNumInput("z1");
        const addX2 = createNumInput("x2");
        const addZ2 = createNumInput("z2");
        addDomain = createDomainPicker(terrainState.defaultDomains, setDefaultDomains);
        const addNotes = createEl("input");
        addNotes.type = "text";
        addNotes.placeholder = "Notes (e.g. narrow ramp, defend with LLT + plasma)...";
        const addBtn = ctx.button("Add manual", () => {
            const x1 = Number(addX1.value);
            const z1 = Number(addZ1.value);
            const x2 = Number(addX2.value);
            const z2 = Number(addZ2.value);
            if (![x1, z1, x2, z2].every(Number.isFinite) || addX1.value === "" || addZ1.value === "" || addX2.value === "" || addZ2.value === "") {
                terrainState.saveError = "Enter all four coordinates (x1, z1, x2, z2) to add a chokepoint.";
                repaintSaveStatus();
                return;
            }
            addManualChokepoint([[x1, z1], [x2, z2]], terrainState.defaultDomains, addNotes.value.trim());
            addX1.value = "";
            addZ1.value = "";
            addX2.value = "";
            addZ2.value = "";
            addNotes.value = "";
        }, "button");
        addRow.append(
            wrapTiny("x1", addX1),
            wrapTiny("z1", addZ1),
            wrapTiny("x2", addX2),
            wrapTiny("z2", addZ2),
            wrapTiny("Domains", addDomain.el),
            addNotes,
            addBtn,
        );
        tablePanel.append(tableHead, saveNote, tableWrap, addRow);
        target.append(tablePanel);

        // Camera drag + wheel zoom + pick-2-points (pointer capture avoids leaking global listeners)
        let dragging = false;
        let lastX = 0;
        let lastY = 0;
        let downX = 0;
        let downY = 0;
        function inspectPoint(clientX, clientY) {
            const t = canvas._brainTransform;
            if (!t) return null;
            const rect = canvas.getBoundingClientRect();
            const wx = Math.round(((clientX - rect.left) - t.ox) / t.scale);
            const wz = Math.round(((clientY - rect.top) - t.oy) / t.scale);
            if (wx < 0 || wz < 0 || wx > t.mw || wz > t.mh) {
                return {inBounds: false, text: "Outside map bounds."};
            }
            const trace = activeTrace();
            const survey = trace?.map_survey || {};
            const hVal = sampleHeightAt(terrainState.heightmap, wx, wz, t.mw, t.mh);
            const hInfo = hVal !== null ? ` · H = ${hVal}e` : "";
            let cellInfo = "";
            if (terrainState.layer === "map_control") {
                const snaps = Array.isArray(trace?.snapshots) ? trace.snapshots : [];
                const snap = snaps.length
                    ? snaps[Math.min(Math.max(0, terrainState.frameIndex >= 0 ? terrainState.frameIndex : snaps.length - 1), snaps.length - 1)]
                    : null;
                const cg = snap?.control_grid || survey.control_grid || null;
                if (cg && cg.cell_size && Array.isArray(cg.rows)) {
                    const gx = Math.floor(wx / cg.cell_size);
                    const gz = Math.floor(wz / cg.cell_size);
                    const ch = cg.rows?.[gz]?.[gx];
                    if (ch !== undefined) {
                        const meaning = (ch === "F" || ch === "1")
                            ? "friendly"
                            : (ch === "H" || ch === "2")
                                ? "hostile"
                                : (ch === "C" || ch === "3")
                                    ? "contested"
                                    : "neutral";
                        cellInfo = ` · map_control[${gx},${gz}] = ${ch} (${meaning})`;
                    }
                }
            } else if (terrainState.layer !== "off" && terrainState.layer !== "heightmap") {
                const tg = survey.terrain_grid;
                if (tg && tg.cell_size) {
                    const rows = terrainLayerRows(survey, terrainState.layer);
                    const gx = Math.floor(wx / tg.cell_size);
                    const gz = Math.floor(wz / tg.cell_size);
                    const ch = rows?.[gz]?.[gx];
                    if (ch !== undefined) {
                        const meaning = ch === "1" ? "passable" : (ch === "2" ? "mixed boundary" : "blocked");
                        cellInfo = ` · ${terrainState.layer}[${gx},${gz}] = ${ch} (${meaning})`;
                    }
                }
            }
            const zInfoObj = zoneAtPoint(survey, wx, wz, t.mw, t.mh, terrainState.layer);
            const zInfo = zInfoObj
                ? ` · Zone #${zInfoObj.id} (${zInfoObj.domain}, ${((Number(zInfoObj.area) || 0) / 1e6).toFixed(2)}M e², ${zInfoObj.mex_count || 0} mex${zInfoObj.geo_count ? `, ${zInfoObj.geo_count} geo` : ""}, ${(zInfoObj.chokes || []).length} chokes)`
                : "";
            let geoInfo = "";
            const geoList = Array.isArray(survey.geo_spots) ? survey.geo_spots : [];
            let bestGeoD = 200;
            geoList.forEach((g, idx) => {
                const dg = Math.hypot((Number(g?.x) || 0) - wx, (Number(g?.z) || 0) - wz);
                if (dg <= bestGeoD) {
                    bestGeoD = dg;
                    geoInfo = ` · Geothermal #${g.id ?? idx}`;
                }
            });
            return {inBounds: true, wx, wz, text: `World (${wx}, ${wz})e${hInfo}${cellInfo}${zInfo}${geoInfo}`};
        }
        canvas.addEventListener("pointerdown", e => {
            dragging = true;
            lastX = e.clientX;
            lastY = e.clientY;
            downX = e.clientX;
            downY = e.clientY;
            if (typeof canvas.setPointerCapture === "function") {
                try { canvas.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
            }
        });
        canvas.addEventListener("pointerup", e => {
            const moved = Math.hypot(e.clientX - downX, e.clientY - downY);
            dragging = false;
            if (typeof canvas.releasePointerCapture === "function") {
                try { canvas.releasePointerCapture(e.pointerId); } catch (_) { /* ignore */ }
            }
            if (moved <= 3) {
                const info = inspectPoint(e.clientX, e.clientY);
                if (info && info.inBounds) {
                    if (terrainState.pickMode) {
                        if (!terrainState.pickAnchor0) {
                            terrainState.pickAnchor0 = [info.wx, info.wz];
                            terrainState.cursorWorld = [info.wx, info.wz];
                            pinnedBox.textContent = `Picking choke mouth: Anchor 1 = (${info.wx}, ${info.wz})e — click Anchor 2 (Esc to cancel).`;
                            repaint();
                        } else {
                            const a0 = terrainState.pickAnchor0;
                            terrainState.pickMode = false;
                            terrainState.pickAnchor0 = null;
                            terrainState.cursorWorld = null;
                            addManualChokepoint([a0, [info.wx, info.wz]], terrainState.defaultDomains, "");
                            pinnedBox.textContent = `Added manual choke (${a0[0]}, ${a0[1]}) → (${info.wx}, ${info.wz})e.`;
                        }
                    } else {
                        pinnedBox.textContent = `Pinned: ${info.text}`;
                    }
                }
            }
        });
        canvas.addEventListener("pointercancel", () => { dragging = false; });
        canvas.addEventListener("pointermove", e => {
            if (dragging && !terrainState.pickMode) {
                terrainState.camera.panX += e.clientX - lastX;
                terrainState.camera.panY += e.clientY - lastY;
                lastX = e.clientX;
                lastY = e.clientY;
                repaint();
                return;
            }
            const info = inspectPoint(e.clientX, e.clientY);
            if (info) {
                hoverBox.textContent = info.text;
                if (terrainState.pickMode && terrainState.pickAnchor0 && info.inBounds) {
                    terrainState.cursorWorld = [info.wx, info.wz];
                    repaintCanvasOnly();
                }
            }
        });
        canvas.addEventListener("wheel", e => {
            e.preventDefault();
            const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
            terrainState.camera.zoom = Math.max(0.6, Math.min(8, terrainState.camera.zoom * factor));
            repaintCanvasOnly();
        }, {passive: false});
        canvas.addEventListener("keydown", e => {
            if (e.key === "Escape" && terrainState.pickMode) {
                terrainState.pickMode = false;
                terrainState.pickAnchor0 = null;
                terrainState.cursorWorld = null;
                syncPickButtons();
                repaintCanvasOnly();
            }
        });
        if (typeof ResizeObserver === "function") {
            const observer = new ResizeObserver(() => {
                if (!canvas.isConnected) {
                    observer.disconnect();
                    return;
                }
                repaintCanvasOnly();
            });
            observer.observe(canvas);
        }

        function createNumInput(placeholder) {
            const inp = createEl("input");
            inp.type = "number";
            inp.step = "1";
            inp.placeholder = placeholder;
            return inp;
        }

        function createDomainPicker(initialDomains, onChange = null) {
            let selected = normalizeDomains(initialDomains, "bot");
            const details = createEl("details", "zathras-domain-picker");
            const summary = createEl("summary", "zathras-domain-summary", formatDomainsLabel(selected));
            const menu = createEl("div", "zathras-domain-menu");
            const boxes = [];

            function applySelection(nextDomains, notify = true) {
                selected = normalizeDomains(nextDomains, "bot");
                for (const b of boxes) b.checked = selected.includes(b.value);
                summary.textContent = formatDomainsLabel(selected);
                if (notify && typeof onChange === "function") onChange([...selected]);
            }

            const presets = createEl("div", "zathras-domain-presets");
            for (const [label, doms] of DOMAIN_PRESETS) {
                const pBtn = createEl("button", "zathras-domain-preset-btn", label);
                pBtn.type = "button";
                pBtn.addEventListener("click", () => applySelection(doms, true));
                presets.append(pBtn);
            }
            menu.append(presets);

            for (const d of DOMAIN_ORDER) {
                const lbl = createEl("label", "zathras-domain-option");
                const cb = createEl("input");
                cb.type = "checkbox";
                cb.value = d;
                cb.checked = selected.includes(d);
                cb.addEventListener("change", () => {
                    const next = boxes.filter(b => b.checked).map(b => b.value);
                    if (!next.length) {
                        // Keep at least one domain selected.
                        cb.checked = true;
                        return;
                    }
                    applySelection(next, true);
                });
                boxes.push(cb);
                lbl.append(cb, createEl("span", "", d));
                menu.append(lbl);
            }
            details.append(summary, menu);
            return {
                el: details,
                getDomains: () => [...selected],
                setDomains: nextDomains => applySelection(nextDomains, false),
            };
        }

        function wrapInline(labelText, control) {
            const w = createEl("label", "zathras-inline-field");
            w.append(createEl("span", "muted", labelText), control);
            return w;
        }

        function wrapTiny(labelText, control) {
            const w = createEl("label", "zathras-tiny-field");
            w.append(createEl("span", "muted", labelText), control);
            return w;
        }

        function syncPickButtons() {
            const text = terrainState.pickMode ? "Cancel pick (Esc)" : "Pick 2 points on map";
            pickBtn.textContent = text;
            pickBtn2.textContent = terrainState.pickMode ? "Cancel pick" : "Pick 2 points";
            if (pickBtn.classList?.toggle) pickBtn.classList.toggle("is-active", terrainState.pickMode);
            if (pickBtn2.classList?.toggle) pickBtn2.classList.toggle("is-active", terrainState.pickMode);
            if (canvas.style) canvas.style.cursor = terrainState.pickMode ? "crosshair" : "";
        }

        function togglePickMode() {
            terrainState.pickMode = !terrainState.pickMode;
            terrainState.pickAnchor0 = null;
            terrainState.cursorWorld = null;
            syncPickButtons();
            if (terrainState.pickMode) {
                pinnedBox.textContent = "Pick mode active: click Anchor 1 on the map, then click Anchor 2 to span a chokepoint.";
                if (typeof canvas.focus === "function") canvas.focus();
            }
            repaintCanvasOnly();
        }

        function syncModeVisibility() {
            const isBench = terrainState.sourceMode === "bench";
            benchToolbar.hidden = !isBench;
            traceToolbar.hidden = isBench;
            frameRow.hidden = isBench;
            if (benchModeBtn.classList?.toggle) benchModeBtn.classList.toggle("is-active", isBench);
            if (traceModeBtn.classList?.toggle) traceModeBtn.classList.toggle("is-active", !isBench);
        }

        function repaintSaveStatus() {
            if (terrainState.saveError) {
                saveNote.textContent = terrainState.saveError;
                saveNote.classList.add("is-error");
                return;
            }
            saveNote.classList.remove("is-error");
            saveNote.textContent = terrainState.saveStatus
                || (terrainState.annotationsRelpath ? `File: ${terrainState.annotationsRelpath}` : "");
        }

        function ensureAnnotationsObject() {
            const name = activeMapName();
            if (!terrainState.annotations || terrainState.annotations.map_name !== name) {
                terrainState.annotations = emptyAnnotations(name);
            }
            return terrainState.annotations;
        }

        let saveTimer = null;
        async function persistAnnotations() {
            const mapName = activeMapName();
            if (!mapName || !projKey) return;
            const annots = ensureAnnotationsObject();
            const meta = activeSurveyMeta();
            annots.last_survey_algo_version = meta.algo_version || annots.last_survey_algo_version || "";
            annots.last_survey_dll_sha256 = meta.dll_sha256 || annots.last_survey_dll_sha256 || "";
            terrainState.saveError = "";
            terrainState.saveStatus = "Saving...";
            repaintSaveStatus();
            try {
                const res = await ctx.api("/api/map-bench/annotations", {
                    project: projKey,
                    map_name: mapName,
                    annotations: annots,
                });
                terrainState.annotations = res.annotations || annots;
                terrainState.annotationsRelpath = res.relpath || terrainState.annotationsRelpath;
                terrainState.saveStatus = `Saved to ${terrainState.annotationsRelpath}`;
                // Refresh badge counts in the local map list
                const entry = terrainState.maps.find(m => m.name === mapName);
                if (entry) {
                    const revs = terrainState.annotations.zathras_reviews || [];
                    const mans = terrainState.annotations.manual_chokepoints || [];
                    entry.bad_count = revs.filter(r => r.status === "bad").length;
                    entry.manual_count = mans.length;
                    entry.has_annotations = entry.bad_count > 0 || entry.manual_count > 0;
                    syncSelectors();
                }
            } catch (error) {
                terrainState.saveError = `Save failed: ${error.message || error}`;
            }
            if (canvas.isConnected) repaintSaveStatus();
        }

        function scheduleSave(immediate = false) {
            if (saveTimer) {
                clearTimeout(saveTimer);
                saveTimer = null;
            }
            if (immediate) {
                void persistAnnotations();
            } else {
                saveTimer = setTimeout(() => { void persistAnnotations(); }, 350);
            }
        }

        function setZathrasReview(row, statusVal, notesVal) {
            const annots = ensureAnnotationsObject();
            const list = Array.isArray(annots.zathras_reviews) ? [...annots.zathras_reviews] : [];
            const meta = activeSurveyMeta();
            const idx = list.findIndex(r => r && r.key === row.key);
            const updated = {
                key: row.key,
                x: row.x,
                z: row.z,
                width: row.width,
                domain: row.domain,
                anchors: row.anchors,
                status: statusVal,
                notes: notesVal,
                algo_version: meta.algo_version || row.algo_version || "",
                dll_sha256: meta.dll_sha256 || row.dll_sha256 || "",
            };
            if (idx >= 0) list[idx] = updated;
            else list.push(updated);
            annots.zathras_reviews = list;
            repaintCanvasOnly();
            scheduleSave(statusVal !== row.status);
        }

        function addManualChokepoint(anchors, domainsIn, notes) {
            const annots = ensureAnnotationsObject();
            const list = Array.isArray(annots.manual_chokepoints) ? [...annots.manual_chokepoints] : [];
            const [[x1, z1], [x2, z2]] = anchors;
            const domains = Array.isArray(domainsIn) ? normalizeDomains(domainsIn) : normalizeDomains(null, domainsIn);
            const id = `m-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
            list.push({
                id,
                anchors: [[Math.round(x1), Math.round(z1)], [Math.round(x2), Math.round(z2)]],
                x: Math.round((x1 + x2) * 0.5),
                z: Math.round((z1 + z2) * 0.5),
                width: Math.round(Math.hypot(x2 - x1, z2 - z1)),
                domain: domains[0],
                domains,
                notes: notes || "",
            });
            annots.manual_chokepoints = list;
            repaint();
            scheduleSave(true);
        }

        function updateManualChokepoint(id, patch, immediate = false) {
            const annots = ensureAnnotationsObject();
            const list = Array.isArray(annots.manual_chokepoints) ? [...annots.manual_chokepoints] : [];
            const idx = list.findIndex(m => m && m.id === id);
            if (idx < 0) return;
            const item = {...list[idx], ...patch};
            const [[x1, z1], [x2, z2]] = item.anchors;
            item.x = Math.round((x1 + x2) * 0.5 * 100) / 100;
            item.z = Math.round((z1 + z2) * 0.5 * 100) / 100;
            item.width = Math.round(Math.hypot(x2 - x1, z2 - z1) * 100) / 100;
            list[idx] = item;
            annots.manual_chokepoints = list;
            repaintCanvasOnly();
            scheduleSave(immediate);
        }

        function deleteManualChokepoint(id) {
            const annots = ensureAnnotationsObject();
            annots.manual_chokepoints = (annots.manual_chokepoints || []).filter(m => m && m.id !== id);
            repaint();
            scheduleSave(true);
        }

        async function copyAnnotationsForChat() {
            const mapName = activeMapName() || "Unknown map";
            const {zathrasRows, manualRows} = activeReconciled();
            const text = formatChokepointsForChat(
                mapName,
                activeSurveyMeta(),
                zathrasRows,
                manualRows,
                terrainState.annotationsRelpath,
            );
            try {
                if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
                    await navigator.clipboard.writeText(text);
                } else {
                    throw Error("Clipboard API unavailable");
                }
                copyBtn.textContent = "Copied!";
                terrainState.saveStatus = "Copied chokepoint table & JSON for chat.";
                terrainState.saveError = "";
                repaintSaveStatus();
                setTimeout(() => { copyBtn.textContent = "Copy for Chat"; }, 1800);
            } catch (_) {
                terrainState.saveStatus = "Could not access clipboard; copy directly from the file path above.";
                repaintSaveStatus();
            }
        }

        function syncSelectors() {
            const q = terrainState.mapFilter.trim().toLowerCase();
            const filteredMaps = terrainState.maps.filter(m => !q || m.name.toLowerCase().includes(q));
            const mOpts = filteredMaps.length
                ? filteredMaps.map(m => {
                    const flags = [];
                    if (m.has_survey) flags.push(m.survey_stale ? "⚠ Stale" : "✓ T=0");
                    if (m.has_annotations) flags.push(`★ ${m.manual_count || 0}m/${m.bad_count || 0}b`);
                    const suffix = flags.length ? ` [${flags.join(" ")}]` : "";
                    return [m.name, `${m.name}${suffix}`];
                })
                : [["", terrainState.maps.length ? "No maps match filter" : "No cached maps (scan in Test match)"]];
            mapSelect.replaceChildren(...mOpts.map(([val, text]) => {
                const o = createEl("option", "", text);
                o.value = val;
                o.selected = val === terrainState.selectedMap;
                return o;
            }));

            if (terrainState.sourceMode === "bench") {
                if (terrainState.benchSurvey) {
                    const algo = terrainState.benchSurvey.algo_version || "legacy-v1";
                    const dllShort = terrainState.benchSurvey.dll_sha256 ? terrainState.benchSurvey.dll_sha256.slice(0, 8) : "none";
                    surveyBadge.textContent = `Algo ${algo} · DLL ${dllShort} · ${terrainState.benchSurveyStale ? "Stale (DLL updated)" : "Up to date"}`;
                    if (surveyBadge.classList?.toggle) surveyBadge.classList.toggle("is-stale", Boolean(terrainState.benchSurveyStale));
                    generateBtn.textContent = terrainState.generatingSurvey ? "Generating..." : "Regenerate T=0:00";
                } else {
                    surveyBadge.textContent = "No T=0:00 survey";
                    if (surveyBadge.classList?.toggle) surveyBadge.classList.toggle("is-stale", false);
                    generateBtn.textContent = terrainState.generatingSurvey ? "Generating..." : "Generate T=0:00";
                }
                generateBtn.disabled = terrainState.generatingSurvey || !terrainState.selectedMap;
            }

            const tOpts = terrainState.traces.length
                ? terrainState.traces.map(t => [t.id, formatTraceOptionLabel(t)])
                : [["", "No recorded traces for this AI"]];
            traceSelect.replaceChildren(...tOpts.map(([val, text]) => {
                const o = createEl("option", "", text);
                o.value = val;
                o.selected = val === terrainState.selectedTraceId;
                return o;
            }));

            const trace = activeTrace();
            const sum = extractSpatialSummary(trace, terrainState.sourceMode === "trace" ? selectedTraceMeta() : {match: {map: terrainState.selectedMap}});
            const layers = sum.availableLayers.length ? sum.availableLayers : ["bot", "vehicle", "hover"];
            const lOpts = layers.map(id => [id, humanizeKey(id)]);
            lOpts.push(["heightmap", "Terrain height"]);
            if (sum.hasControlGrid) lOpts.push(["map_control", "Map control"]);
            lOpts.push(["off", "Off"]);
            if (!lOpts.some(([id]) => id === terrainState.layer)) terrainState.layer = lOpts[0][0];
            layerSelect.replaceChildren(...lOpts.map(([val, text]) => {
                const o = createEl("option", "", text);
                o.value = val;
                o.selected = val === terrainState.layer;
                return o;
            }));

            const snaps = Array.isArray(trace?.snapshots) ? trace.snapshots : [];
            frameSlider.max = String(Math.max(0, snaps.length - 1));
            if (snaps.length) {
                if (terrainState.frameIndex < 0 || terrainState.frameIndex >= snaps.length) {
                    terrainState.frameIndex = snaps.length - 1;
                }
                frameSlider.disabled = false;
                frameSlider.value = String(terrainState.frameIndex);
                const f = snaps[terrainState.frameIndex].frame || 0;
                frameLabel.textContent = `${Math.floor(f / 1800)}:${String(Math.floor((f / 30) % 60)).padStart(2, "0")} (${terrainState.frameIndex + 1}/${snaps.length})`;
            } else {
                frameSlider.disabled = true;
                frameSlider.value = "0";
                frameLabel.textContent = "No snapshots";
            }
        }

        function repaintSummary() {
            const trace = activeTrace();
            if (!trace && !terrainState.selectedMap) {
                const msg = terrainState.loading
                    ? "Loading..."
                    : (terrainState.error || "Select a map or run a Test Match with Zathras to populate map & terrain telemetry.");
                summaryStrip.replaceChildren(createEl("p", "muted", msg));
                return;
            }
            const s = extractSpatialSummary(trace, terrainState.sourceMode === "trace" ? selectedTraceMeta() : {match: {map: terrainState.selectedMap}});
            const {zathrasRows, manualRows} = activeReconciled();
            const badCount = zathrasRows.filter(r => r.status === "bad").length;
            const [mw, mh] = activeMapSize();
            const items = [
                ["Map", `${s.mapName} (${mw}×${mh}e)`],
                ["Grid", s.cellSize ? `${s.gridDims[0]}×${s.gridDims[1]} @ ${s.cellSize}e` : "—"],
                ["Access", `${s.accessSelected} (pref: ${s.accessPreferred}${s.wetStart ? ", wet" : ""})`],
                ["Metal / Geo / Clusters", `${s.depositCount} / ${s.geoCount} / ${s.clusterCount}`],
                ["Zathras / Bad / Manual", `${zathrasRows.length} / ${badCount} / ${manualRows.length}`],
                ["Territory zones", (s.landZoneCount || s.vehicleZoneCount || s.seaZoneCount) ? `${s.landZoneCount}L${s.vehicleZoneCount ? ` / ${s.vehicleZoneCount}V` : ""} / ${s.seaZoneCount}S` : "—"],
                ["Elevation range", terrainState.heightmap ? `${terrainState.heightmap.min_height}..${terrainState.heightmap.max_height}e` : "—"],
            ];
            summaryStrip.replaceChildren(...items.map(([label, val]) => {
                const cell = createEl("div", "zathras-summary-cell");
                cell.append(createEl("span", "zathras-stat-label", label), createEl("strong", "", val));
                return cell;
            }));
        }

        function repaintLegend() {
            const items = brainLegendItems(terrainState.layer, terrainState.overlays, terrainState.heightmap);
            legendBar.replaceChildren(...items.map(item => {
                const entry = createEl("span", "zathras-legend-item");
                const shapeCls = item.shape === "dot" ? " is-dot" : (item.shape === "box" ? " is-box" : (item.shape === "diamond" ? " is-diamond" : ""));
                const swatch = createEl("span", `zathras-swatch${shapeCls}`);
                if (item.shape === "box") swatch.style.borderColor = item.color;
                else swatch.style.backgroundColor = item.color;
                entry.append(swatch, createEl("span", "", item.label));
                return entry;
            }));
        }

        function repaintChokeTable() {
            const {zathrasRows, manualRows} = activeReconciled();
            if (!zathrasRows.length && !manualRows.length) {
                tableWrap.replaceChildren(createEl("p", "muted", "No chokepoints yet. Generate a T=0:00 survey above or use Pick 2 points / Add manual below."));
                return;
            }
            const table = createEl("table", "zathras-choke-table");
            const thead = createEl("thead");
            const headRow = createEl("tr");
            for (const h of ["Source", "Coordinates", "Center / Width", "Domains", "Notes", "Actions"]) {
                headRow.append(createEl("th", "", h));
            }
            thead.append(headRow);
            const tbody = createEl("tbody");

            for (const zr of zathrasRows) {
                const tr = createEl("tr", zr.status === "bad" ? "is-bad-choke" : "");
                const srcTd = createEl("td");
                srcTd.append(createEl("span", `zathras-tag ${zr.status === "bad" ? "is-bad" : "is-zathras"}`, zr.status === "bad" ? "Zathras · BAD" : "Zathras"));
                if (zr.tier) srcTd.append(createEl("span", "zathras-tag is-subtle", zr.tier));
                if (zr.leads_nowhere) srcTd.append(createEl("span", "zathras-tag is-subtle", "dead-end"));
                if (zr.detour_ratio !== null && zr.detour_ratio > 1.05) {
                    const label = zr.detour_ratio >= 9.0 ? "cut" : `x${zr.detour_ratio.toFixed(1)}`;
                    srcTd.append(createEl("span", "zathras-tag is-subtle", `detour ${label}`));
                }
                if (zr.one_way_advantage !== null && Math.abs(zr.one_way_advantage) >= 25) {
                    const sign = zr.one_way_advantage > 0 ? "+" : "";
                    srcTd.append(createEl("span", "zathras-tag is-subtle", `1-way ${sign}${Math.round(zr.one_way_advantage)}e`));
                }
                if (Array.isArray(zr.siblings) && zr.siblings.length > 0) {
                    srcTd.append(createEl("span", "zathras-tag is-subtle", `${zr.siblings.length} sib`));
                }
                const coordText = zr.anchors.length === 2
                    ? `(${Math.round(zr.anchors[0][0])},${Math.round(zr.anchors[0][1])}) → (${Math.round(zr.anchors[1][0])},${Math.round(zr.anchors[1][1])})`
                    : `(${Math.round(zr.x)}, ${Math.round(zr.z)})`;
                const notesInput = createEl("input");
                notesInput.type = "text";
                notesInput.value = zr.notes;
                notesInput.placeholder = "Why bad / how to defend...";
                notesInput.addEventListener("input", () => {
                    setZathrasReview(zr, zr.status, notesInput.value);
                });
                const notesTd = createEl("td");
                notesTd.append(notesInput);
                const actionsTd = createEl("td");
                const toggleBtn = ctx.button(
                    zr.status === "bad" ? "Restore" : "Mark Bad",
                    () => {
                        setZathrasReview(zr, zr.status === "bad" ? "ok" : "bad", notesInput.value);
                        repaintChokeTable();
                        repaintSummary();
                    },
                    `button subtle${zr.status === "bad" ? "" : " is-bad-btn"}`,
                );
                actionsTd.append(toggleBtn);
                tr.append(
                    srcTd,
                    createEl("td", "zathras-mono", coordText),
                    createEl("td", "zathras-mono", `(${Math.round(zr.x)}, ${Math.round(zr.z)}) · ${Math.round(zr.width)}e`),
                    createEl("td", "", formatDomainsLabel(zr.domains || [zr.domain])),
                    notesTd,
                    actionsTd,
                );
                tbody.append(tr);
            }

            manualRows.forEach((mr, idx) => {
                const tr = createEl("tr", "is-manual-choke");
                const srcTd = createEl("td");
                srcTd.append(createEl("span", "zathras-tag is-manual", `Manual #${idx + 1}`));
                if (mr.matchesZathras) srcTd.append(createEl("span", "zathras-tag is-subtle", "≈ Zathras"));

                const coordTd = createEl("td");
                const pairWrap = createEl("div", "zathras-coord-edit");
                const x1 = createNumInput("x1"); x1.value = String(Math.round(mr.anchors[0][0]));
                const z1 = createNumInput("z1"); z1.value = String(Math.round(mr.anchors[0][1]));
                const x2 = createNumInput("x2"); x2.value = String(Math.round(mr.anchors[1][0]));
                const z2 = createNumInput("z2"); z2.value = String(Math.round(mr.anchors[1][1]));
                const commitCoords = () => {
                    const vals = [Number(x1.value), Number(z1.value), Number(x2.value), Number(z2.value)];
                    if (!vals.every(Number.isFinite)) return;
                    updateManualChokepoint(mr.id, {anchors: [[vals[0], vals[1]], [vals[2], vals[3]]]}, true);
                    centerCell.textContent = `(${Math.round((vals[0] + vals[2]) * 0.5)}, ${Math.round((vals[1] + vals[3]) * 0.5)}) · ${Math.round(Math.hypot(vals[2] - vals[0], vals[3] - vals[1]))}e`;
                };
                for (const inp of [x1, z1, x2, z2]) inp.addEventListener("change", commitCoords);
                pairWrap.append(x1, z1, createEl("span", "muted", "→"), x2, z2);
                coordTd.append(pairWrap);

                const centerCell = createEl("td", "zathras-mono", `(${Math.round(mr.x)}, ${Math.round(mr.z)}) · ${Math.round(mr.width)}e`);

                const domTd = createEl("td");
                const domPicker = createDomainPicker(mr.domains || [mr.domain], nextDomains => {
                    updateManualChokepoint(mr.id, {domain: nextDomains[0], domains: nextDomains}, true);
                });
                domTd.append(domPicker.el);

                const notesTd = createEl("td");
                const notesInput = createEl("input");
                notesInput.type = "text";
                notesInput.value = mr.notes;
                notesInput.placeholder = "Defense / terrain notes...";
                notesInput.addEventListener("input", () => {
                    updateManualChokepoint(mr.id, {notes: notesInput.value}, false);
                });
                notesTd.append(notesInput);

                const actionsTd = createEl("td");
                actionsTd.append(ctx.button("Delete", () => deleteManualChokepoint(mr.id), "button subtle is-bad-btn"));

                tr.append(srcTd, coordTd, centerCell, domTd, notesTd, actionsTd);
                tbody.append(tr);
            });

            table.append(thead, tbody);
            tableWrap.replaceChildren(table);
        }

        function repaintCanvasOnly() {
            const trace = activeTrace();
            const {zathrasRows, manualRows} = activeReconciled();
            const modeLabel = terrainState.sourceMode === "bench"
                ? (terrainState.benchSurvey ? "T=0:00 survey" : "Preview only")
                : undefined;
            drawBrainCanvas(
                canvas,
                trace,
                readout,
                terrainState.sourceMode === "trace" ? selectedTraceMeta() : {match: {map: terrainState.selectedMap}},
                {
                    mapSize: activeMapSize(),
                    background: terrainState.background,
                    minimapImg: terrainState.assetsMap === activeMapName() ? terrainState.minimapImg : null,
                    heightmapImg: terrainState.assetsMap === activeMapName() ? terrainState.heightmapImg : null,
                    zathrasRows,
                    manualRows,
                    pickAnchor0: terrainState.pickAnchor0,
                    cursorWorld: terrainState.cursorWorld,
                    modeLabel,
                },
            );
        }

        function repaint() {
            syncModeVisibility();
            syncPickButtons();
            syncSelectors();
            repaintLegend();
            repaintSummary();
            repaintChokeTable();
            repaintSaveStatus();
            statusLine.textContent = terrainState.assetsError || terrainState.error || "";
            if (statusLine.classList?.toggle) statusLine.classList.toggle("is-error", Boolean(terrainState.assetsError || terrainState.error));
            repaintCanvasOnly();
        }

        mapFilterInput.addEventListener("input", () => {
            terrainState.mapFilter = mapFilterInput.value;
            syncSelectors();
        });
        mapSelect.addEventListener("change", () => {
            terrainState.selectedMap = mapSelect.value;
            terrainState.camera = {zoom: 1, panX: 0, panY: 0};
            terrainState.pickAnchor0 = null;
            void ensureActiveContext();
        });
        traceSelect.addEventListener("change", () => {
            terrainState.selectedTraceId = traceSelect.value;
            terrainState.pickAnchor0 = null;
            void loadSelectedTrace();
        });
        bgSelect.addEventListener("change", () => {
            terrainState.background = bgSelect.value;
            repaintCanvasOnly();
        });
        layerSelect.addEventListener("change", () => {
            terrainState.layer = layerSelect.value;
            repaintLegend();
            repaintCanvasOnly();
        });

        async function loadAssetsAndAnnotations(mapName) {
            if (!mapName) {
                terrainState.heightmap = null;
                terrainState.minimapImg = null;
                terrainState.heightmapImg = null;
                terrainState.assetsMap = "";
                terrainState.annotations = emptyAnnotations("");
                terrainState.annotationsMap = "";
                terrainState.annotationsRelpath = "";
                return;
            }
            const tasks = [];
            if (terrainState.annotationsMap !== mapName) {
                tasks.push((async () => {
                    try {
                        const q = `project=${encodeURIComponent(projKey)}&map=${encodeURIComponent(mapName)}`;
                        const res = await ctx.api(`/api/map-bench/annotations?${q}`);
                        if (activeMapName() !== mapName) return;
                        terrainState.annotations = res.annotations || emptyAnnotations(mapName);
                        terrainState.annotationsRelpath = res.relpath || "";
                        terrainState.annotationsMap = mapName;
                        terrainState.saveError = "";
                        terrainState.saveStatus = "";
                    } catch (error) {
                        terrainState.saveError = error.message || String(error);
                    }
                })());
            }
            if (terrainState.assetsMap !== mapName) {
                terrainState.assetsError = "";
                tasks.push((async () => {
                    try {
                        const res = await ctx.api(`/api/map-bench/assets?map=${encodeURIComponent(mapName)}`);
                        if (activeMapName() !== mapName) return;
                        terrainState.heightmap = res.heightmap || null;
                        terrainState.assetsMap = mapName;
                        const [mImg, hImg] = await Promise.all([
                            loadAuthedImage(res.minimap_url, () => { if (canvas.isConnected) repaintCanvasOnly(); }),
                            loadAuthedImage(res.heightmap_url, () => { if (canvas.isConnected) repaintCanvasOnly(); }),
                        ]);
                        if (activeMapName() !== mapName) return;
                        terrainState.minimapImg = mImg;
                        terrainState.heightmapImg = hImg;
                    } catch (error) {
                        terrainState.assetsError = error.message || String(error);
                    }
                })());
            }
            await Promise.all(tasks);
        }

        async function ensureActiveContext() {
            const mapName = terrainState.selectedMap;
            if (!mapName) {
                repaint();
                return;
            }
            terrainState.loading = true;
            terrainState.error = "";
            repaint();
            try {
                const sq = `project=${encodeURIComponent(projKey)}&map=${encodeURIComponent(mapName)}`;
                const [sRes] = await Promise.all([
                    ctx.api(`/api/map-bench/survey?${sq}`),
                    loadAssetsAndAnnotations(mapName),
                ]);
                if (terrainState.selectedMap === mapName) {
                    terrainState.benchSurvey = sRes?.survey || null;
                    terrainState.benchSurveyStale = Boolean(sRes?.stale);
                    terrainState.currentDllSha = sRes?.current_dll_sha256 || terrainState.currentDllSha;
                }
            } catch (error) {
                terrainState.error = error.message || String(error);
            } finally {
                terrainState.loading = false;
                if (canvas.isConnected) repaint();
            }
        }

        async function runGenerateSurvey() {
            const mapName = terrainState.selectedMap;
            if (!mapName || terrainState.generatingSurvey) return;
            terrainState.generatingSurvey = true;
            terrainState.error = "";
            repaint();
            try {
                const res = await ctx.api("/api/map-bench/survey", {
                    project: projKey,
                    profile: ctx.profileKey || "",
                    map_name: mapName,
                });
                terrainState.benchSurvey = res?.survey || null;
                terrainState.benchSurveyStale = Boolean(res?.stale);
                terrainState.currentDllSha = res?.current_dll_sha256 || terrainState.currentDllSha;
                const entry = terrainState.maps.find(m => m.name === mapName);
                if (entry) {
                    entry.has_survey = true;
                    entry.survey_stale = false;
                }
            } catch (error) {
                terrainState.error = error.message || String(error);
            } finally {
                terrainState.generatingSurvey = false;
                if (canvas.isConnected) repaint();
            }
        }

        async function loadMaps(force = false) {
            if (!force && terrainState.maps.length && terrainState.selectedMap) {
                await ensureActiveContext();
                return;
            }
            terrainState.loading = true;
            terrainState.error = "";
            repaint();
            try {
                const res = await ctx.api(`/api/map-bench/maps?project=${encodeURIComponent(projKey)}`);
                terrainState.maps = Array.isArray(res?.maps) ? res.maps : [];
                terrainState.currentDllSha = res?.current_dll_sha256 || "";
                terrainState.barConfigured = Boolean(res?.bar_configured);
                terrainState.installedReady = Boolean(res?.installed_ready);
                if (!terrainState.maps.some(m => m.name === terrainState.selectedMap)) {
                    terrainState.selectedMap = terrainState.maps[0]?.name || "";
                }
                if (terrainState.selectedMap) {
                    await ensureActiveContext();
                    return;
                }
            } catch (error) {
                terrainState.error = error.message || String(error);
            } finally {
                terrainState.loading = false;
                if (canvas.isConnected) repaint();
            }
        }

        async function loadSelectedTrace() {
            if (!terrainState.selectedTraceId) {
                terrainState.trace = null;
                repaint();
                return;
            }
            terrainState.loading = true;
            terrainState.error = "";
            repaint();
            try {
                const res = await ctx.api(`/api/telemetry/trace/load?id=${encodeURIComponent(terrainState.selectedTraceId)}`);
                terrainState.trace = res.trace || null;
                terrainState.camera = {zoom: 1, panX: 0, panY: 0};
                terrainState.frameIndex = -1;
                const mapName = activeMapName();
                if (mapName) await loadAssetsAndAnnotations(mapName);
            } catch (error) {
                terrainState.trace = null;
                terrainState.error = error.message || String(error);
            } finally {
                terrainState.loading = false;
                if (canvas.isConnected) repaint();
            }
        }

        async function loadTraces(force = false) {
            if (!force && terrainState.traces.length && terrainState.trace) {
                repaint();
                return;
            }
            terrainState.loading = true;
            terrainState.error = "";
            repaint();
            try {
                const query = projKey ? `?project=${encodeURIComponent(projKey)}` : "";
                const res = await ctx.api(`/api/telemetry/traces${query}`);
                terrainState.traces = Array.isArray(res.traces) ? res.traces : [];
                if (!terrainState.traces.some(t => t.id === terrainState.selectedTraceId)) {
                    terrainState.selectedTraceId = terrainState.traces[0]?.id || "";
                }
                if (terrainState.selectedTraceId) {
                    await loadSelectedTrace();
                    return;
                }
                terrainState.trace = null;
            } catch (error) {
                terrainState.error = error.message || String(error);
            } finally {
                terrainState.loading = false;
                if (canvas.isConnected) repaint();
            }
        }

        // Render tuning sections right below the chokepoint table
        renderFilterableSections(target, ctx, [
            {key: "start_position", title: "Start position", desc: "Local metal radius, plateau multiplier, and encirclement buffer."},
            {key: "expansion", title: "Expansion, terrain & chokepoints", desc: "Slope/elevation-delta invariants, land reachability, fallback patrols, unbacked mex leashes, and nano airlift."},
        ]);

        syncModeVisibility();
        if (terrainState.sourceMode === "bench") void loadMaps(false);
        else void loadTraces(false);
    }

    function renderEconomy(target, ctx) {
        renderFilterableSections(target, ctx, [
            {key: "economy", title: "Economy & stall hysteresis", desc: "Metal float, energy reserve, wind vs solar efficiency, converters, Fusion/AFUS scaling, and build-power caps."},
            {key: "production", title: "Production & tech transitions", desc: "Counter solver weights, constructor replacement throttles, T2/T3 transition gates, AA, and island pivots."},
        ]);
    }

    function renderCombat(target, ctx) {
        renderFilterableSections(target, ctx, [
            {key: "combat", title: "Combat doctrine", desc: "Engage/retreat power ratios, flanking cadence, air intercept coverage, bomber staging, and ally crisis response."},
            {key: "micro", title: "Micro & commander safety", desc: "Damage cycling, commander retreat/cloak/hide thresholds, D-gun elevation guard, and cliff waypoint guards."},
            {key: "scouting", title: "Scouting & radar", desc: "Rescout intervals, radar gaps, pinpointers, and independent scout caps."},
            {key: "endgame", title: "Endgame plays & toggles", desc: "Enable or disable major strategic plays (breaches, nukes, LRPC, air capture, walls, ambush, hiding)."},
            {key: "teamplay", title: "Teamplay & allies", desc: "Hive coordination, external ally awareness, resource sharing, and frontline boundaries."},
            {key: "performance", title: "Performance & load shedding", desc: "Frame budget targets for dynamic AI load shedding."},
            {key: "debug", title: "Debug & telemetry", desc: "Metrics logging intervals and live Telemetry Inspector switches."},
        ]);
    }

    register("zathras", {
        label: "Zathras (Custom Rust AI)",
        pages: [
            {
                page: "zathras_overview",
                icon: "◫",
                label: "Zathras Overview",
                subtitle: "Strategy overview and quick jumps for the native Rust AI.",
                guide: {
                    intro: "Zathras Overview replaces the default BARbarIAn pages with a workspace built around Zathras's native Rust architecture and config/ai.json tuning file.",
                    brief: [
                        "Use Map & Terrain Brain to inspect recorded passability grids and chokepoints right above Zathras's slope, reachability, and expansion settings.",
                        "Use Economy & Production and Combat, Micro & Plays to tune ai.json safely without losing comments.",
                        "Use Validate profile, Save & install, or Save, install & test when you are ready to benchmark a change.",
                    ],
                    detail: [
                        ["Why a custom Design workspace?", "Zathras is a native Rust AI whose configuration lives in config/ai.json rather than BARbarIAn's layered factory.json/build_chain.json/AngelScript stack. Other AI projects continue using Studio's default Design pages unless their project.json sets design_ui."],
                        ["Switching layouts", "Open Project & profiles → Project settings to change the Design workspace between Default (BARbarIAn) and Zathras (Custom Rust AI)."],
                    ],
                    glossary: [
                        ["design_ui", "Optional metadata key in project.json selecting a custom Design workspace pack."],
                        ["ai.json", "Single JSONC file holding Zathras's tunable thresholds and strategic feature flags."],
                    ],
                },
                render: renderOverview,
            },
            {
                page: "zathras_terrain",
                icon: "◈",
                label: "Map & Terrain Brain",
                subtitle: "Passability grids, chokepoints, and terrain/expansion tuning.",
                guide: {
                    intro: "Map & Terrain Brain pairs Zathras's recorded map_survey telemetry directly with its start_position and expansion parameters in config/ai.json.",
                    brief: [
                        "Pick a recorded trace and toggle between bot, vehicle, hover, climber, amphibious, sea, and map_control layers.",
                        "Drag to pan, scroll to zoom, and hover over any cell to verify exact world coordinates and passability values.",
                        "Tune slope, elevation-delta, and expansion leash parameters directly below. Edits preserve JSONC comments.",
                    ],
                    detail: [
                        ["Passability encoding", "Cells show '1' as passable, '2' as partial/steep, and '0' as blocked for the selected movement domain."],
                        ["Chokepoints & anchors", "Yellow lines mark land/bot passages between anchor points; grey markers flag passages marked leads_nowhere."],
                    ],
                    glossary: [
                        ["map_survey", "Telemetry event emitted by Zathras at match start containing deposits, geo_spots, clusters, passages, access, and terrain_grid."],
                        ["Elmo", "One unit of in-game distance in Beyond All Reason."],
                    ],
                },
                render: renderTerrainBrain,
            },
            {
                page: "zathras_economy",
                icon: "▦",
                label: "Economy & Production",
                subtitle: "Metal/energy stall guards, scaling, and factory tech gates.",
                guide: {
                    intro: "Tune Zathras's economy and production parameters in config/ai.json with inline comment hints and instant search filtering.",
                    brief: [
                        "Use the filter box to jump straight to settings such as fusion, wind, stall, nano, or t2.",
                        "Every change patches only the edited scalar span in config/ai.json so all comments and formatting stay intact.",
                        "Click Save & install and test in Test match to measure income and tech timing changes.",
                    ],
                    detail: [
                        ["Source-preserving edits", "Studio uses StudioConfig span patching rather than JSON.stringify so your comments and trailing commas are never stripped."],
                    ],
                    glossary: [
                        ["Hysteresis", "Separate trigger and release thresholds that prevent rapid toggling between states."],
                        ["AFUS", "Advanced Fusion Reactor."],
                    ],
                },
                render: renderEconomy,
            },
            {
                page: "zathras_combat",
                icon: "⌁",
                label: "Combat, Micro & Plays",
                subtitle: "Combat ratios, commander safety, scouting, plays, and debug flags.",
                guide: {
                    intro: "Configure Zathras's combat doctrine, micro safeguards, scouting cadence, strategic endgame toggles, teamplay, performance budget, and debug flags.",
                    brief: [
                        "Toggle strategic plays under Endgame plays & toggles.",
                        "Adjust commander retreat, cloak, hiding, and cliff waypoint guards under Micro & commander safety.",
                        "Keep enable_telemetry_inspector enabled under Debug & telemetry to feed Map & Terrain Brain and Telemetry Inspector.",
                    ],
                    detail: [
                        ["Safety invariants", "Low commander_retreat_hp_ratio or loose ground_waypoint_max_elev_delta values can expose key assets on steep or cliff-rimmed maps."],
                    ],
                    glossary: [
                        ["Play", "A high-level strategic module or doctrine toggle in Zathras's endgame section."],
                        ["Load shedding", "Skipping lower-priority AI work when frame execution time exceeds load_shed_budget_us."],
                    ],
                },
                render: renderCombat,
            },
            {
                page: "advanced",
                icon: "⚙",
                label: "All files",
            },
        ],
    });

    return {
        DEFAULT_DESIGN_PAGES,
        register,
        getPack,
        listOptions,
        designNavItems,
        isDesignPage,
        resolvePageForProject,
        getPageMeta,
        getGuide,
        renderPage,
        extractKeyComments,
        extractSpatialSummary,
        resolveTraceMapName,
        formatTraceOptionLabel,
        brainLegendItems,
        makeChokeKey,
        normalizeDomains,
        reconcileChokepoints,
        formatChokepointsForChat,
        sampleHeightAt,
        decodeZoneCells,
        zoneAtPoint,
        humanizeKey,
    };
})();
