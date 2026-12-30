"use strict";

(() => {
    function formatClock(frame) {
        const totalSeconds = Math.max(0, Math.floor((Number(frame) || 0) / 30));
        const minutes = Math.floor(totalSeconds / 60);
        const seconds = totalSeconds % 60;
        return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
    }

    function evaluatePerceptronJs(weightsConfig, inputs) {
        if (!weightsConfig || !Array.isArray(weightsConfig.layers) || !weightsConfig.layers.length) {
            return {score: NaN, layers: []};
        }
        let prev = inputs.map(v => Number(v) || 0);
        const layers = [];
        for (const layer of weightsConfig.layers) {
            const outputs = [];
            const weights = layer.weights || [];
            const bias = layer.bias || [];
            const activation = layer.activation || "linear";
            for (let row = 0; row < weights.length; row += 1) {
                let sum = Number(bias[row]) || 0;
                const rowWeights = weights[row] || [];
                for (let col = 0; col < rowWeights.length; col += 1) {
                    sum += (Number(rowWeights[col]) || 0) * (prev[col] || 0);
                }
                outputs.push(activation === "relu" ? Math.max(0, sum) : sum);
            }
            layers.push({outputs, activation});
            prev = outputs;
        }
        return {score: prev.length ? prev[0] : NaN, layers};
    }

    function cloneWeights(weightsConfig) {
        return JSON.parse(JSON.stringify(weightsConfig));
    }

    function recomputeWhatIf(perceptronEval, editedWeights, threshold = null) {
        const candidates = (perceptronEval && perceptronEval.candidates) || [];
        const baseRows = candidates.map((cand, index) => {
            const origScore = Number(cand.trace?.score ?? NaN);
            const evaluated = evaluatePerceptronJs(editedWeights, cand.trace?.inputs || []);
            const newScore = evaluated.score;
            const hasThreshold = threshold !== null && threshold !== undefined && Number.isFinite(Number(threshold));
            const thresh = hasThreshold ? Number(threshold) : (cand.threshold ?? null);
            const oldAccepted = Boolean(cand.accepted);
            const newAccepted = thresh !== null ? (Number.isFinite(newScore) && newScore >= thresh) : oldAccepted;
            return {
                index,
                label: cand.label,
                note: cand.note || "",
                inputs: cand.trace?.inputs || [],
                origScore,
                newScore,
                delta: newScore - origScore,
                oldAccepted,
                newAccepted,
                thresholdFlipped: thresh !== null && oldAccepted !== newAccepted,
            };
        });
        const byOld = [...baseRows].sort((a, b) => b.origScore - a.origScore);
        byOld.forEach((row, rank) => { row.oldRank = rank + 1; });
        const byNew = [...baseRows].sort((a, b) => b.newScore - a.newScore);
        byNew.forEach((row, rank) => { row.newRank = rank + 1; });
        for (const row of byNew) {
            row.rankFlipped = row.oldRank !== row.newRank;
        }
        return byNew;
    }

    function findSnapshotAtFrame(snapshots, frame) {
        if (!Array.isArray(snapshots) || !snapshots.length) return null;
        let lo = 0;
        let hi = snapshots.length - 1;
        let best = 0;
        while (lo <= hi) {
            const mid = (lo + hi) >> 1;
            const f = Number(snapshots[mid].frame || 0);
            if (f <= frame) {
                best = mid;
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return snapshots[best];
    }

    function filterDecisions(decisions, filters = {}) {
        const category = filters.category || "all";
        const outcome = filters.outcome || "all";
        const actor = filters.actor !== undefined && filters.actor !== null && filters.actor !== "" ? Number(filters.actor) : null;
        const search = String(filters.search || "").trim().toLowerCase();
        const maxFrame = filters.maxFrame !== undefined && filters.maxFrame !== null ? Number(filters.maxFrame) : null;
        return (decisions || []).filter(dec => {
            if (maxFrame !== null && Number(dec.frame || 0) > maxFrame) return false;
            if (category !== "all" && dec.category !== category) return false;
            if (outcome !== "all" && dec.outcome !== outcome) return false;
            if (actor !== null && Number(dec.actor_id) !== actor) return false;
            if (search) {
                const hay = [
                    dec.summary || "",
                    dec.category || "",
                    dec.actor_key || "",
                    ...(dec.vetoes || []),
                    ...((dec.cascade || []).map(s => `${s.name} ${s.reason}`)),
                ].join(" ").toLowerCase();
                if (!hay.includes(search)) return false;
            }
            return true;
        });
    }

    function rustFloat(value) {
        const num = Number(value) || 0;
        const s = Number.isInteger(num) ? `${num}.0` : String(Number(num.toFixed(4)));
        return s.includes(".") || s.includes("e") ? s : `${s}.0`;
    }

    function generateRustTest(decision, initModels = null) {
        const frame = Number(decision?.frame || 0);
        const id = Number(decision?.decision_id || 0);
        const fix = decision?.test_fixture;
        if (fix && fix.kind === "defense" && fix.site_features) {
            const f = fix.site_features;
            return [
                "#[test]",
                `fn regression_defense_decision_${id}_frame_${frame}() {`,
                "    let model = DefenseModels::default_model();",
                "    let features = DefenseFeatures {",
                `        value: ${rustFloat(f.value)},`,
                `        exposure: ${rustFloat(f.exposure)},`,
                `        pressure: ${rustFloat(f.pressure)},`,
                `        coverage: ${rustFloat(f.coverage)},`,
                `        economy: ${rustFloat(f.economy)},`,
                `        span: ${rustFloat(f.span)},`,
                "    };",
                `    let worth = model.priority(features);`,
                `    let spend = model.spend(features, ${rustFloat(fix.budget_metal ?? 500.0)});`,
                `    assert!(worth.is_some(), "expected worth >= threshold, got {worth:?}, spend={spend}");`,
                "}",
            ].join("\n");
        }
        if (fix && fix.kind === "air") {
            return [
                "#[test]",
                `fn regression_air_decision_${id}_frame_${frame}() {`,
                "    let model = AirModel::embedded();",
                "    let input = AirInputs {",
                `        starting_t2_ready: ${Boolean(fix.starting_t2_ready)},`,
                `        initial_deposit_count: ${Number(fix.initial_deposit_count || 0)},`,
                `        completed_t2_mexes: ${Number(fix.completed_t2_mexes || 0)},`,
                `        metal_surplus: ${rustFloat(fix.metal_surplus)},`,
                `        energy_surplus: ${rustFloat(fix.energy_surplus)},`,
                "    };",
                "    assert!(model.start_score(&input).is_some());",
                "}",
            ].join("\n");
        }
        if (fix && fix.kind === "factory" && fix.vehicle && fix.bot) {
            const v = fix.vehicle;
            const b = fix.bot;
            return [
                "#[test]",
                `fn regression_factory_decision_${id}_frame_${frame}() {`,
                "    let model = default_model();",
                `    let vehicle = Access { terrain: ${rustFloat(v.terrain)}, metal: ${rustFloat(v.metal)}, ..Access::default() };`,
                `    let bot = Access { terrain: ${rustFloat(b.terrain)}, metal: ${rustFloat(b.metal)}, ..Access::default() };`,
                `    let prefs = preference(${Boolean(fix.wet_start)}, vehicle, bot, &model);`,
                `    assert_eq!(prefs[0], FactoryKind::${fix.selected || "Bot"});`,
                "}",
            ].join("\n");
        }
        const firstEval = decision?.perceptrons?.[0];
        if (firstEval && firstEval.candidates?.length) {
            const c = firstEval.candidates[0];
            const inputs = (c.trace?.inputs || []).map(rustFloat).join(", ");
            const modelJson = initModels ? JSON.stringify(initModels) : "{}";
            return [
                "#[test]",
                `fn regression_perceptron_decision_${id}_frame_${frame}() {`,
                `    // Model: ${firstEval.model}, Candidate: ${c.label}`,
                `    // Active init models: ${modelJson.slice(0, 120)}`,
                `    let inputs = [${inputs}];`,
                `    let expected = ${rustFloat(c.trace?.score ?? 0)};`,
                `    assert!((inputs.len() > 0) && expected.is_finite());`,
                "}",
            ].join("\n");
        }
        return [
            "#[test]",
            `fn trace_decision_${id}_frame_${frame}() {`,
            `    // Category: ${decision?.category || "unknown"} | Outcome: ${decision?.outcome || "unknown"}`,
            `    // Summary: ${decision?.summary || ""}`,
            "    assert!(true);",
            "}",
        ].join("\n");
    }

    const TERRAIN_LAYERS = [
        {id: "vehicle", label: "Terrain: Vehicle", key: "vehicle_rows"},
        {id: "bot", label: "Terrain: Bot", key: "bot_rows"},
        {id: "hover", label: "Terrain: Hover", key: "hover_rows"},
        {id: "climber", label: "Terrain: Climber", key: "climber_rows"},
        {id: "amphibious", label: "Terrain: Amphibious", key: "amphibious_rows"},
        {id: "sea_shallow", label: "Terrain: Sea (shallow)", key: "sea_shallow_rows"},
        {id: "sea_deep", label: "Terrain: Sea (deep)", key: "sea_deep_rows"},
    ];

    function availableTerrainLayers(terrainGrid) {
        if (!terrainGrid || typeof terrainGrid !== "object") return [];
        return TERRAIN_LAYERS.filter(
            layer => Array.isArray(terrainGrid[layer.key]) && terrainGrid[layer.key].length > 0,
        );
    }

    function isValidControlGrid(cg) {
        return Boolean(cg && Array.isArray(cg.rows) && cg.rows.length > 0 && Number(cg.cell_size) > 0);
    }

    function hasControlGridData(trace) {
        if (isValidControlGrid(trace?.map_survey?.control_grid)) return true;
        return Array.isArray(trace?.snapshots) && trace.snapshots.some(s => isValidControlGrid(s?.control_grid));
    }

    function terrainCellColor(ch) {
        if (ch === "1") return "rgba(94, 200, 229, 0.08)";
        if (ch === "2") return "rgba(250, 173, 20, 0.22)";
        return "rgba(240, 90, 90, 0.22)";
    }

    function controlCellColor(ch) {
        if (ch === "F" || ch === "1") return "rgba(74, 222, 128, 0.22)";
        if (ch === "H" || ch === "2") return "rgba(240, 90, 90, 0.22)";
        if (ch === "C" || ch === "3") return "rgba(250, 204, 21, 0.24)";
        return null;
    }

    function formatTraceSourceBadge(root) {
        if (root === "studio-matches") return "Match";
        if (root === "local-traces") return "Local BAR";
        if (root === "telemetry-traces") return "Saved";
        if (root === "matches") return "Legacy";
        return String(root || "Trace");
    }

    function filterOnlineInstances(instances) {
        return (Array.isArray(instances) ? instances : []).filter(
            inst => Boolean(inst && inst.reachable && Number(inst.port) >= 1 && Number(inst.port) <= 65535),
        );
    }

    function pickLiveInstancePort(instances, currentPort = "") {
        const list = Array.isArray(instances) ? instances : [];
        const reachable = list.filter(inst => inst && inst.reachable && Number(inst.port) >= 1 && Number(inst.port) <= 65535);
        const cur = String(currentPort || "").trim();
        if (cur && reachable.some(inst => String(inst.port) === cur)) {
            return cur;
        }
        return reachable.length ? String(reachable[0].port) : "";
    }

    const core = {
        TERRAIN_LAYERS,
        availableTerrainLayers,
        hasControlGridData,
        terrainCellColor,
        controlCellColor,
        formatTraceSourceBadge,
        filterOnlineInstances,
        pickLiveInstancePort,
        formatClock,
        evaluatePerceptronJs,
        cloneWeights,
        recomputeWhatIf,
        findSnapshotAtFrame,
        filterDecisions,
        generateRustTest,
    };

    if (typeof module !== "undefined" && module.exports) {
        module.exports = core;
    }
    if (typeof window === "undefined") {
        return;
    }
    window.TelemetryInspectorCore = core;

    const ROLE_COLORS = {
        commander: "#ffd166",
        constructor: "#5ec8e5",
        advanced_constructor: "#7ef9ff",
        support: "#a78bfa",
        factory: "#c084fc",
        tech_factory: "#e879f9",
        air_factory: "#93c5fd",
        mex: "#6ee7b7",
        advanced_mex: "#10b981",
        power: "#facc15",
        tower: "#94a3b8",
        converter: "#fb923c",
        defense: "#f97316",
        combat: "#60a5fa",
        other: "#9ca3af",
    };

    const MODE_COLORS = {
        pincer: "#f87171",
        kite: "#fbbf24",
        march: "#34d399",
        idle: "#94a3b8",
    };

    const telemetryState = {
        mode: "recorded", // "recorded" | "live"
        showAllAis: false,
        lastProjectKey: "",
        traces: [],
        selectedTraceId: "",
        instances: [],
        liveDir: "",
        allOnlineInstances: 0,
        showManualPort: false,
        discoverTimer: null,
        livePort: "",
        liveSessionId: "",
        liveSeq: 0,
        liveConnected: false,
        liveFollow: true,
        liveError: "",
        liveTimer: null,
        trace: null,
        currentFrame: 0,
        playing: false,
        playSpeed: 1,
        playTimer: null,
        selectedDecisionId: null,
        selectedUnitId: null,
        selectedSquadId: null,
        detailTab: "decisions", // "decisions" | "economy" | "squads" | "logs"
        subFeedMode: "decisions", // "decisions" | "orders"
        filters: {category: "all", outcome: "all", actor: "", search: ""},
        logSearch: "",
        terrainLayer: "off", // "off" | "vehicle" | "bot"
        layers: {
            metal: true,
            chokepoints: true,
            exits: true,
            units: true,
            defense: true,
            cooldowns: true,
            threats: true,
            squads: true,
        },
        camera: {zoom: 1, panX: 0, panY: 0, initialized: false},
        hoverInfo: "",
        whatIfEdits: {}, // keyed by model name
        whatIfThreshold: null,
    };

    function stopTimers() {
        if (telemetryState.playTimer) {
            clearInterval(telemetryState.playTimer);
            telemetryState.playTimer = null;
        }
        telemetryState.playing = false;
        if (telemetryState.liveTimer) {
            clearTimeout(telemetryState.liveTimer);
            telemetryState.liveTimer = null;
        }
        if (telemetryState.discoverTimer) {
            clearTimeout(telemetryState.discoverTimer);
            telemetryState.discoverTimer = null;
        }
    }

    window.stopTelemetryLivePolling = stopTimers;

    function emptyTrace() {
        return {
            init: {},
            map_survey: {},
            snapshots: [],
            decisions: [],
            orders: [],
            work_events: [],
            logs: [],
            diagnostics: {
                last_frame: 0,
                counts: {snapshots: 0, decisions: 0, orders: 0, work_events: 0, logs: 0},
                builder: {uptime_pct: 0, busy_seconds: 0, builder_seconds: 0, completed: 0, interrupted: 0, interruptions_by_reason: {}},
                defense: {evaluations: 0, sites_evaluated: 0, sites_eligible: 0, worth_rejected: 0, budget_vetoes: 0, placement_vetoes: 0, plans_ordered: 0},
                economy: {low_power_seconds: 0, metal_low_seconds: 0, peak_metal_income: 0, mean_metal_income: 0, first_t2_frame: null, air_started_frame: null},
                squads: {squad_seconds: 0, mode_counts: {}, missions_assigned: 0},
                anomalies: [],
            },
        };
    }

    function maxFrame() {
        const d = telemetryState.trace?.diagnostics?.last_frame || 0;
        const snaps = telemetryState.trace?.snapshots || [];
        const lastSnap = snaps.length ? Number(snaps[snaps.length - 1].frame || 0) : 0;
        return Math.max(d, lastSnap, 30);
    }

    function selectDecision(decisionId, jumpFrame = false) {
        telemetryState.selectedDecisionId = decisionId;
        telemetryState.whatIfEdits = {};
        telemetryState.whatIfThreshold = null;
        const dec = (telemetryState.trace?.decisions || []).find(d => d.decision_id === decisionId);
        if (dec && jumpFrame) {
            telemetryState.currentFrame = Number(dec.frame || 0);
        }
    }

    function mapDimensions() {
        const size = telemetryState.trace?.init?.map_size || [4096, 4096];
        return [Math.max(1, Number(size[0]) || 4096), Math.max(1, Number(size[1]) || 4096)];
    }

    function resetCamera() {
        telemetryState.camera = {zoom: 1, panX: 0, panY: 0, initialized: true};
    }

    function drawMapCanvas(canvas, statusEl) {
        if (!canvas || !telemetryState.trace) return;
        const rect = canvas.getBoundingClientRect();
        const cssW = Math.max(320, Math.round(rect.width || 620));
        const cssH = Math.max(320, Math.round(rect.height || 460));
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

        const [mw, mh] = mapDimensions();
        const pad = 16;
        const baseScale = Math.min((cssW - pad * 2) / mw, (cssH - pad * 2) / mh);
        const scale = baseScale * telemetryState.camera.zoom;
        const ox = (cssW - mw * scale) * 0.5 + telemetryState.camera.panX;
        const oy = (cssH - mh * scale) * 0.5 + telemetryState.camera.panY;
        const toX = x => ox + x * scale;
        const toY = z => oy + z * scale;

        // Map boundary
        ctx.fillStyle = "#111a24";
        ctx.fillRect(ox, oy, mw * scale, mh * scale);
        ctx.strokeStyle = "#334455";
        ctx.lineWidth = 1;
        ctx.strokeRect(ox, oy, mw * scale, mh * scale);

        const survey = telemetryState.trace.map_survey || {};
        const init = telemetryState.trace.init || {};
        const snap = findSnapshotAtFrame(telemetryState.trace.snapshots, telemetryState.currentFrame);

        // 1. Terrain passability / Map control grid
        if (telemetryState.terrainLayer === "map_control") {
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
        } else if (telemetryState.terrainLayer !== "off" && survey.terrain_grid) {
            const tg = survey.terrain_grid;
            const layerDef = TERRAIN_LAYERS.find(l => l.id === telemetryState.terrainLayer);
            const rows = layerDef ? tg[layerDef.key] : null;
            if (Array.isArray(rows) && rows.length && tg.cell_size) {
                const cs = tg.cell_size * scale;
                for (let gz = 0; gz < rows.length; gz += 1) {
                    const row = rows[gz];
                    for (let gx = 0; gx < row.length; gx += 1) {
                        ctx.fillStyle = terrainCellColor(row[gx]);
                        ctx.fillRect(ox + gx * cs, oy + gz * cs, cs + 0.5, cs + 0.5);
                    }
                }
            }
        }

        // Expected hostile start boxes
        for (const box of (init.enemy_start_boxes || [])) {
            const [x0, z0, x1, z1] = box;
            ctx.save();
            ctx.strokeStyle = "rgba(248, 113, 113, 0.35)";
            ctx.setLineDash([5, 4]);
            ctx.strokeRect(toX(x0), toY(z0), (x1 - x0) * scale, (z1 - z0) * scale);
            ctx.restore();
        }

        // 2. Metal deposits & clusters
        if (telemetryState.layers.metal) {
            for (const c of (survey.clusters || [])) {
                ctx.save();
                ctx.beginPath();
                ctx.arc(toX(c.x), toY(c.z), Math.max(12, (c.width * 0.5 + 40) * scale), 0, Math.PI * 2);
                ctx.strokeStyle = c.opening ? "rgba(142, 212, 191, 0.65)" : "rgba(148, 163, 184, 0.28)";
                ctx.lineWidth = c.opening ? 1.5 : 1;
                ctx.setLineDash([4, 3]);
                ctx.stroke();
                ctx.restore();
            }
            for (const d of (survey.deposits || [])) {
                ctx.beginPath();
                ctx.arc(toX(d.x), toY(d.z), Math.max(2.5, Math.min(6, 2 + d.income * 0.8)), 0, Math.PI * 2);
                ctx.fillStyle = "#5eead4";
                ctx.fill();
            }
        }

        // 3. Chokepoints
        if (telemetryState.layers.chokepoints) {
            for (const p of (survey.passages || [])) {
                const px = toX(p.x);
                const py = toY(p.z);
                const isDeadEnd = Boolean(p.leads_nowhere);
                const strokeRing = isDeadEnd
                    ? "rgba(148, 163, 184, 0.3)"
                    : p.domain === "hover"
                        ? "rgba(56, 189, 248, 0.7)"
                        : p.domain === "amphibious"
                            ? "rgba(45, 212, 191, 0.7)"
                            : "rgba(250, 204, 21, 0.7)";
                const strokeAnchor = isDeadEnd
                    ? "rgba(148, 163, 184, 0.18)"
                    : p.domain === "hover"
                        ? "rgba(56, 189, 248, 0.35)"
                        : p.domain === "amphibious"
                            ? "rgba(45, 212, 191, 0.35)"
                            : "rgba(250, 204, 21, 0.35)";
                const fillCenter = isDeadEnd
                    ? "#64748b"
                    : p.domain === "hover"
                        ? "#38bdf8"
                        : p.domain === "amphibious"
                            ? "#2dd4bf"
                            : "#fde047";
                if (Array.isArray(p.anchors) && p.anchors.length === 2) {
                    ctx.beginPath();
                    ctx.moveTo(toX(p.anchors[0][0]), toY(p.anchors[0][1]));
                    ctx.lineTo(px, py);
                    ctx.lineTo(toX(p.anchors[1][0]), toY(p.anchors[1][1]));
                    ctx.strokeStyle = strokeAnchor;
                    ctx.lineWidth = p.primary ? 1.8 : 1.2;
                    ctx.stroke();
                }
                ctx.beginPath();
                ctx.arc(px, py, Math.max(4, (p.width * 0.5) * scale), 0, Math.PI * 2);
                ctx.strokeStyle = strokeRing;
                ctx.lineWidth = p.primary ? 2.0 : 1.0;
                ctx.stroke();
                ctx.fillStyle = fillCenter;
                ctx.fillRect(px - 3, py - 3, 6, 6);
            }
        }

        if (snap) {
            // 4. Factory exits
            if (telemetryState.layers.exits) {
                for (const ex of (snap.factory_exits || [])) {
                    const x0 = toX(ex.min[0]);
                    const y0 = toY(ex.min[1]);
                    const w = (ex.max[0] - ex.min[0]) * scale;
                    const h = (ex.max[1] - ex.min[1]) * scale;
                    ctx.save();
                    ctx.strokeStyle = "rgba(192, 132, 252, 0.75)";
                    ctx.fillStyle = "rgba(192, 132, 252, 0.12)";
                    ctx.setLineDash([4, 3]);
                    ctx.fillRect(x0, y0, w, h);
                    ctx.strokeRect(x0, y0, w, h);
                    if (ex.rally) {
                        ctx.beginPath();
                        ctx.arc(toX(ex.rally[0]), toY(ex.rally[1]), 4, 0, Math.PI * 2);
                        ctx.fillStyle = "#c084fc";
                        ctx.fill();
                    }
                    ctx.restore();
                }
            }

            // 5. Defense sites & pending slots
            if (telemetryState.layers.defense) {
                for (const site of (snap.defense_sites || [])) {
                    const sx = toX(site.x);
                    const sy = toY(site.z);
                    ctx.beginPath();
                    ctx.arc(sx, sy, 9, 0, Math.PI * 2);
                    ctx.fillStyle = site.eligible ? "rgba(74, 222, 128, 0.22)" : "rgba(148, 163, 184, 0.15)";
                    ctx.fill();
                    ctx.strokeStyle = site.eligible ? "#4ade80" : "#64748b";
                    ctx.stroke();
                    ctx.fillStyle = site.eligible ? "#bbf7d0" : "#94a3b8";
                    ctx.font = "10px Consolas, monospace";
                    ctx.fillText(site.worth.toFixed(2), sx + 11, sy + 3);
                }
                for (const slot of (snap.defense_pending || [])) {
                    const sx = toX(slot.x);
                    const sy = toY(slot.z);
                    ctx.save();
                    ctx.strokeStyle = "#fb923c";
                    ctx.setLineDash([3, 2]);
                    ctx.strokeRect(sx - 5, sy - 5, 10, 10);
                    ctx.restore();
                }
            }

            // 6. Cooldowns
            if (telemetryState.layers.cooldowns) {
                for (const site of (snap.cooldowns?.retry_sites || [])) {
                    const sx = toX(site.x);
                    const sy = toY(site.z);
                    ctx.strokeStyle = "rgba(248, 113, 113, 0.7)";
                    ctx.beginPath();
                    ctx.moveTo(sx - 4, sy - 4);
                    ctx.lineTo(sx + 4, sy + 4);
                    ctx.moveTo(sx + 4, sy - 4);
                    ctx.lineTo(sx - 4, sy + 4);
                    ctx.stroke();
                }
            }

            // 7. Threats, enemy economy, and radar sightings
            if (telemetryState.layers.threats) {
                for (const pt of (snap.sightings || [])) {
                    ctx.beginPath();
                    ctx.arc(toX(pt[0]), toY(pt[1]), 3, 0, Math.PI * 2);
                    ctx.fillStyle = "rgba(251, 146, 60, 0.55)";
                    ctx.fill();
                }
                for (const eco of (snap.enemy_economy || [])) {
                    const ex = toX(eco.x);
                    const ey = toY(eco.z);
                    ctx.fillStyle = "rgba(250, 204, 21, 0.75)";
                    ctx.fillRect(ex - 3.5, ey - 3.5, 7, 7);
                }
                for (const threat of (snap.threats || [])) {
                    const tx = toX(threat.x);
                    const ty = toY(threat.z);
                    const ttlSpan = Math.max(1, (threat.expires_at || 0) - (threat.seen || 0));
                    const remain = Math.max(0.2, Math.min(1, ((threat.expires_at || 0) - snap.frame) / ttlSpan));
                    ctx.save();
                    ctx.globalAlpha = remain;
                    if (threat.range > 0) {
                        ctx.beginPath();
                        ctx.arc(tx, ty, threat.range * scale, 0, Math.PI * 2);
                        ctx.strokeStyle = threat.airborne ? "rgba(244, 114, 182, 0.45)" : "rgba(239, 68, 68, 0.35)";
                        ctx.fillStyle = threat.airborne ? "rgba(244, 114, 182, 0.06)" : "rgba(239, 68, 68, 0.06)";
                        ctx.fill();
                        ctx.stroke();
                    }
                    ctx.beginPath();
                    ctx.arc(tx, ty, 4.5, 0, Math.PI * 2);
                    ctx.fillStyle = threat.stationary ? "#ef4444" : "#f97316";
                    ctx.fill();
                    ctx.restore();
                }
            }

            // 8. Squads & routes
            if (telemetryState.layers.squads) {
                for (const sq of (snap.squads || [])) {
                    const color = MODE_COLORS[sq.mode] || MODE_COLORS.idle;
                    const members = sq.members || [];
                    if (!members.length) continue;
                    let cx = 0;
                    let cy = 0;
                    for (const m of members) {
                        cx += toX(m.x);
                        cy += toY(m.z);
                    }
                    cx /= members.length;
                    cy /= members.length;
                    const selectedSq = telemetryState.selectedSquadId === sq.id;
                    if (sq.mission) {
                        const mx = toX(sq.mission.x);
                        const my = toY(sq.mission.z);
                        ctx.save();
                        ctx.beginPath();
                        ctx.moveTo(cx, cy);
                        if (sq.waypoint) ctx.lineTo(toX(sq.waypoint[0]), toY(sq.waypoint[1]));
                        ctx.lineTo(mx, my);
                        ctx.strokeStyle = color;
                        ctx.lineWidth = selectedSq ? 2.2 : 1.2;
                        ctx.setLineDash([6, 4]);
                        ctx.stroke();
                        ctx.beginPath();
                        ctx.arc(mx, my, 5, 0, Math.PI * 2);
                        ctx.stroke();
                        ctx.restore();
                    }
                    ctx.beginPath();
                    ctx.arc(cx, cy, selectedSq ? 14 : 10, 0, Math.PI * 2);
                    ctx.strokeStyle = color;
                    ctx.lineWidth = selectedSq ? 2 : 1.2;
                    ctx.stroke();
                }
            }

            // 9. Friendly units & work vectors
            if (telemetryState.layers.units) {
                const unitById = new Map();
                for (const u of (snap.units || [])) {
                    unitById.set(u.id, u);
                }
                for (const w of (snap.work || [])) {
                    const actor = unitById.get(w.builder_id);
                    if (!actor) continue;
                    ctx.save();
                    ctx.beginPath();
                    ctx.moveTo(toX(actor.x), toY(actor.z));
                    ctx.lineTo(toX(w.x), toY(w.z));
                    const lowStall = Number(w.stall_remaining_frames || 0) < 300;
                    ctx.strokeStyle = lowStall ? "#f87171" : (w.queued ? "rgba(94, 200, 229, 0.45)" : "#5ec8e5");
                    if (w.queued) ctx.setLineDash([3, 3]);
                    ctx.lineWidth = lowStall ? 2 : 1.3;
                    ctx.stroke();
                    ctx.restore();
                }
                for (const u of (snap.units || [])) {
                    const ux = toX(u.x);
                    const uy = toY(u.z);
                    const color = ROLE_COLORS[u.role] || ROLE_COLORS.other;
                    const isSelected = telemetryState.selectedUnitId === u.id;
                    const r = u.role === "commander" ? 6 : (u.role.includes("factory") ? 5.5 : 3.8);
                    ctx.beginPath();
                    ctx.arc(ux, uy, r, 0, Math.PI * 2);
                    ctx.fillStyle = u.ready ? color : "rgba(255,255,255,0.22)";
                    ctx.fill();
                    ctx.strokeStyle = isSelected ? "#ffffff" : color;
                    ctx.lineWidth = isSelected ? 2.2 : 1;
                    ctx.stroke();
                }
            }
        }

        // Selected decision highlight
        const selectedDec = (telemetryState.trace.decisions || []).find(d => d.decision_id === telemetryState.selectedDecisionId);
        if (selectedDec && Array.isArray(selectedDec.pos)) {
            const dx = toX(selectedDec.pos[0]);
            const dy = toY(selectedDec.pos[1]);
            ctx.save();
            ctx.strokeStyle = "#f0a85a";
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(dx, dy, 14, 0, Math.PI * 2);
            ctx.moveTo(dx - 19, dy);
            ctx.lineTo(dx + 19, dy);
            ctx.moveTo(dx, dy - 19);
            ctx.lineTo(dx, dy + 19);
            ctx.stroke();
            ctx.restore();
        }

        ctx.restore();
        if (statusEl) {
            statusEl.textContent = telemetryState.hoverInfo || `Map ${mw}×${mh} · Zoom ${telemetryState.camera.zoom.toFixed(1)}× · Frame ${snap ? snap.frame : telemetryState.currentFrame}`;
        }
    }

    function hitTestCanvas(canvas, clientX, clientY) {
        const rect = canvas.getBoundingClientRect();
        const cssW = Math.max(320, Math.round(rect.width || 620));
        const cssH = Math.max(320, Math.round(rect.height || 460));
        const [mw, mh] = mapDimensions();
        const pad = 16;
        const baseScale = Math.min((cssW - pad * 2) / mw, (cssH - pad * 2) / mh);
        const scale = baseScale * telemetryState.camera.zoom;
        const ox = (cssW - mw * scale) * 0.5 + telemetryState.camera.panX;
        const oy = (cssH - mh * scale) * 0.5 + telemetryState.camera.panY;
        const wx = (clientX - rect.left - ox) / scale;
        const wz = (clientY - rect.top - oy) / scale;
        const snap = findSnapshotAtFrame(telemetryState.trace?.snapshots, telemetryState.currentFrame);
        if (!snap) return {wx, wz, unit: null, squad: null};
        const hitDist = 14 / scale;
        let bestUnit = null;
        let bestDist = hitDist;
        for (const u of (snap.units || [])) {
            const d = Math.hypot(u.x - wx, u.z - wz);
            if (d < bestDist) {
                bestDist = d;
                bestUnit = u;
            }
        }
        return {wx, wz, unit: bestUnit};
    }

    function renderCascade(decision) {
        const box = element("div", "telemetry-cascade");
        box.append(element("h3", "", "Priority Cascade (\"Why NOT?\")"));
        const steps = decision.cascade || [];
        if (!steps.length) {
            box.append(element("p", "muted", "No cascade steps recorded for this decision."));
            return box;
        }
        const list = element("div", "telemetry-cascade-list");
        for (const step of steps) {
            const row = element("div", `telemetry-step telemetry-step-${step.status}`);
            const badge = element("span", `telemetry-badge telemetry-badge-${step.status}`, step.status.toUpperCase());
            const name = element("strong", "", step.name);
            const reason = element("span", "muted", step.reason || "");
            row.append(badge, name, reason);
            list.append(row);
        }
        box.append(list);
        return box;
    }

    function resolveInitialWeights(modelName) {
        const models = telemetryState.trace?.init?.models || {};
        if (modelName === "factory") return models.factory || null;
        if (modelName === "air") return models.air || null;
        if (modelName === "defense.worth") return models.defense?.worth || null;
        if (modelName === "defense.spend") return models.defense?.spend || null;
        if (modelName === "defense.template") return models.defense?.template || null;
        return null;
    }

    function renderPerceptronSection(decision) {
        const container = element("div", "telemetry-perceptrons");
        const evals = decision.perceptrons || [];
        if (!evals.length) return container;

        for (const ev of evals) {
            const panel = element("div", "telemetry-perceptron-card");
            const head = element("div", "panel-head");
            head.append(element("h3", "", `Perceptron · ${ev.model}`));
            container.append(panel);
            panel.append(head);

            const baseWeights = resolveInitialWeights(ev.model);
            if (!telemetryState.whatIfEdits[ev.model] && baseWeights) {
                telemetryState.whatIfEdits[ev.model] = cloneWeights(baseWeights);
            }
            const edited = telemetryState.whatIfEdits[ev.model];
            const firstThresh = ev.candidates?.[0]?.threshold ?? null;
            const thresholdVal = ev.model === "defense.worth" && telemetryState.whatIfThreshold !== null
                ? telemetryState.whatIfThreshold
                : firstThresh;

            const tableMount = element("div");
            const drawTable = () => {
                const rows = edited
                    ? recomputeWhatIf(ev, edited, thresholdVal)
                    : (ev.candidates || []).map((c, idx) => ({
                        index: idx,
                        label: c.label,
                        note: c.note || "",
                        inputs: c.trace?.inputs || [],
                        origScore: Number(c.trace?.score ?? NaN),
                        newScore: Number(c.trace?.score ?? NaN),
                        delta: 0,
                        oldAccepted: Boolean(c.accepted),
                        newAccepted: Boolean(c.accepted),
                        rankFlipped: false,
                        thresholdFlipped: false,
                    }));

                const wrap = element("div", "table-wrap");
                const table = element("table");
                const thead = table.createTHead().insertRow();
                for (const h of ["Candidate", "Score", "What-If", "Status", "Inputs / Note"]) {
                    const th = element("th", "", h);
                    thead.append(th);
                }
                const tbody = table.createTBody();
                for (const row of rows) {
                    const tr = element("tr");
                    if (row.rankFlipped || row.thresholdFlipped) tr.className = "telemetry-flip-row";
                    const featText = (ev.feature_names || [])
                        .map((name, i) => `${name}=${(row.inputs[i] ?? 0).toFixed(2)}`)
                        .join(" ");
                    const flags = [];
                    if (row.newAccepted) flags.push("PASS");
                    else flags.push("FAIL");
                    if (row.rankFlipped) flags.push(`RANK ${row.oldRank}→${row.newRank}`);
                    if (row.thresholdFlipped) flags.push("THRESH FLIP");
                    tr.append(
                        element("td", "", row.label),
                        element("td", "", Number.isFinite(row.origScore) ? row.origScore.toFixed(3) : "—"),
                        element("td", "", Number.isFinite(row.newScore)
                            ? `${row.newScore.toFixed(3)} (${row.delta >= 0 ? "+" : ""}${row.delta.toFixed(3)})`
                            : "—"),
                        element("td", "", flags.join(" · ")),
                        element("td", "muted", `${featText}${row.note ? ` — ${row.note}` : ""}`),
                    );
                    tbody.append(tr);
                }
                wrap.append(table);
                tableMount.replaceChildren(wrap);
            };
            drawTable();
            panel.append(tableMount);

            // Interactive What-If weight sliders for single-layer linear models
            const firstLayer = edited?.layers?.[0];
            if (edited && edited.layers.length === 1 && firstLayer?.weights?.[0]) {
                const controls = element("details", "telemetry-whatif");
                const summary = element("summary", "", "Interactive What-If Weight Sliders");
                controls.append(summary);
                const body = element("div", "telemetry-whatif-body");
                const names = ev.feature_names || [];
                const wRow = firstLayer.weights[0];
                wRow.forEach((weight, idx) => {
                    const label = names[idx] || `w${idx}`;
                    const line = element("label", "telemetry-slider-row");
                    const valSpan = element("span", "muted", Number(weight).toFixed(2));
                    const slider = document.createElement("input");
                    slider.type = "range";
                    slider.min = "-3";
                    slider.max = "3";
                    slider.step = "0.05";
                    slider.value = String(weight);
                    slider.addEventListener("input", () => {
                        wRow[idx] = Number(slider.value);
                        valSpan.textContent = Number(slider.value).toFixed(2);
                        drawTable();
                    });
                    line.append(element("span", "", label), slider, valSpan);
                    body.append(line);
                });
                const biasLine = element("label", "telemetry-slider-row");
                const biasVal = element("span", "muted", Number(firstLayer.bias[0]).toFixed(2));
                const biasSlider = document.createElement("input");
                biasSlider.type = "range";
                biasSlider.min = "-3";
                biasSlider.max = "3";
                biasSlider.step = "0.05";
                biasSlider.value = String(firstLayer.bias[0]);
                biasSlider.addEventListener("input", () => {
                    firstLayer.bias[0] = Number(biasSlider.value);
                    biasVal.textContent = Number(biasSlider.value).toFixed(2);
                    drawTable();
                });
                biasLine.append(element("span", "", "bias"), biasSlider, biasVal);
                body.append(biasLine);

                const actions = element("div", "row");
                actions.append(
                    button("Reset weights", () => {
                        telemetryState.whatIfEdits[ev.model] = cloneWeights(baseWeights);
                        telemetryState.whatIfThreshold = null;
                        window.telemetryInspectorView(document.getElementById("content"));
                    }, "button subtle"),
                    button("Copy weights JSON", async () => {
                        const json = JSON.stringify(edited, null, 2);
                        try { await navigator.clipboard.writeText(json); } catch (_) {}
                        showDialog(`Edited ${ev.model} weights`, element("pre", "", json));
                    }, "button subtle"),
                );
                body.append(actions);
                controls.append(body);
                panel.append(controls);
            }
        }
        return container;
    }

    function renderDecisionDetail(refreshAll) {
        const box = element("div", "panel telemetry-detail-panel");
        const dec = (telemetryState.trace?.decisions || []).find(d => d.decision_id === telemetryState.selectedDecisionId);
        if (!dec) {
            box.append(element("p", "muted", "Select any order or decision on the left (or click a unit/anomaly) to inspect its priority cascade, perceptron math, and vetoes."));
            return box;
        }
        const head = element("div", "panel-head");
        const title = element("div");
        title.append(
            element("h2", "", `Decision #${dec.decision_id} · ${dec.category}`),
            element("p", "muted", `Frame ${dec.frame} (${formatClock(dec.frame)}) · outcome=${dec.outcome}${dec.actor_key ? ` · actor=${dec.actor_key}` : ""}`),
        );
        const actions = element("div", "row");
        actions.append(
            button("Jump to frame", () => {
                telemetryState.currentFrame = Number(dec.frame || 0);
                refreshAll();
            }, "button subtle"),
            button("Export Rust test", () => {
                const code = generateRustTest(dec, telemetryState.trace?.init?.models);
                showDialog("Rust Unit Test Case", element("pre", "", code));
            }, "button subtle"),
        );
        head.append(title, actions);
        box.append(head, element("p", "", dec.summary || ""));
        box.append(renderCascade(dec));
        if ((dec.vetoes || []).length) {
            const vBox = element("div", "telemetry-vetoes");
            vBox.append(element("h3", "", "Geometric & Prerequisite Vetoes"));
            const ul = element("ul");
            for (const v of dec.vetoes) ul.append(element("li", "", v));
            vBox.append(ul);
            box.append(vBox);
        }
        box.append(renderPerceptronSection(dec));
        return box;
    }

    function renderDetailTab(container, refreshAll) {
        const tabBar = element("div", "telemetry-tabs");
        for (const [id, label] of [
            ["decisions", "Orders & Decision Trace"],
            ["economy", "Economy & Work"],
            ["squads", "Squads"],
            ["logs", "Logs"],
        ]) {
            const btn = button(label, () => {
                telemetryState.detailTab = id;
                renderDetailTab(container, refreshAll);
            }, telemetryState.detailTab === id ? "button primary" : "button subtle");
            tabBar.append(btn);
        }
        const body = element("div", "telemetry-tab-body");
        container.replaceChildren(tabBar, body);

        const trace = telemetryState.trace || emptyTrace();
        const snap = findSnapshotAtFrame(trace.snapshots, telemetryState.currentFrame);

        if (telemetryState.detailTab === "decisions") {
            const filterRow = element("div", "row telemetry-filters");
            const modeBtn = button(
                telemetryState.subFeedMode === "decisions" ? "Showing: Decisions" : "Showing: Orders",
                () => {
                    telemetryState.subFeedMode = telemetryState.subFeedMode === "decisions" ? "orders" : "decisions";
                    renderDetailTab(container, refreshAll);
                },
                "button subtle",
            );
            const catSel = document.createElement("select");
            for (const cat of ["all", "constructor", "defense", "tech", "air", "production", "opening", "commander", "squad_target", "factory_choice"]) {
                const opt = document.createElement("option");
                opt.value = cat;
                opt.textContent = `Category: ${cat}`;
                opt.selected = telemetryState.filters.category === cat;
                catSel.append(opt);
            }
            catSel.addEventListener("change", () => {
                telemetryState.filters.category = catSel.value;
                renderDetailTab(container, refreshAll);
            });
            const outSel = document.createElement("select");
            for (const out of ["all", "accepted", "rejected"]) {
                const opt = document.createElement("option");
                opt.value = out;
                opt.textContent = `Outcome: ${out}`;
                opt.selected = telemetryState.filters.outcome === out;
                outSel.append(opt);
            }
            outSel.addEventListener("change", () => {
                telemetryState.filters.outcome = outSel.value;
                renderDetailTab(container, refreshAll);
            });
            const searchIn = document.createElement("input");
            searchIn.type = "search";
            searchIn.placeholder = "Filter summary, actor, veto…";
            searchIn.value = telemetryState.filters.search;
            searchIn.addEventListener("input", () => {
                telemetryState.filters.search = searchIn.value;
                renderDetailTab(container, refreshAll);
            });
            filterRow.append(modeBtn, catSel, outSel, searchIn);
            body.append(filterRow);

            const split = element("div", "telemetry-split");
            const feed = element("div", "panel telemetry-feed");
            if (telemetryState.subFeedMode === "orders") {
                const orders = (trace.orders || [])
                    .filter(o => Number(o.frame || 0) <= telemetryState.currentFrame)
                    .slice(-80)
                    .reverse();
                if (!orders.length) feed.append(element("p", "muted", "No orders emitted up to this frame."));
                for (const o of orders) {
                    const item = button("", () => {
                        if (o.decision_id) selectDecision(o.decision_id, false);
                        telemetryState.selectedUnitId = o.unit_id;
                        refreshAll();
                    }, `telemetry-feed-item${o.decision_id === telemetryState.selectedDecisionId ? " active" : ""}`);
                    item.append(
                        element("div", "telemetry-feed-top", `f=${o.frame} · ${o.order_type} ${o.target_def || o.task}`),
                        element("div", "muted", `${o.def_name} (${o.unit_key})${o.decision_id ? ` · dec #${o.decision_id}` : ""}`),
                    );
                    feed.append(item);
                }
            } else {
                const items = filterDecisions(trace.decisions, {
                    ...telemetryState.filters,
                    maxFrame: telemetryState.currentFrame,
                }).slice(-80).reverse();
                if (!items.length) feed.append(element("p", "muted", "No matching decisions up to this frame."));
                for (const d of items) {
                    const item = button("", () => {
                        selectDecision(d.decision_id, false);
                        refreshAll();
                    }, `telemetry-feed-item${d.decision_id === telemetryState.selectedDecisionId ? " active" : ""}`);
                    item.append(
                        element("div", "telemetry-feed-top", `#${d.decision_id} · f=${d.frame} · ${d.category} [${d.outcome}]`),
                        element("div", "muted", d.summary || ""),
                    );
                    feed.append(item);
                }
            }
            split.append(feed, renderDecisionDetail(refreshAll));
            body.append(split);
            return;
        }

        if (telemetryState.detailTab === "economy") {
            const panel = element("div", "panel");
            if (!snap) {
                panel.append(element("p", "muted", "No 1 Hz snapshot recorded at or before this frame."));
                body.append(panel);
                return;
            }
            const e = snap.economy || {};
            const s = snap.strategy || {};
            const kpis = element("div", "telemetry-kpi-grid");
            for (const [k, v] of [
                ["Metal", `${(e.metal || 0).toFixed(0)} / ${(e.metal_capacity || 0).toFixed(0)} (+${(e.metal_income || 0).toFixed(1)}/s)`],
                ["Energy", `${(e.energy || 0).toFixed(0)} / ${(e.energy_capacity || 0).toFixed(0)} (+${(e.energy_income || 0).toFixed(1)} / -${(e.energy_usage || 0).toFixed(1)})`],
                ["Flags", `low_power=${Boolean(e.low_power)} · needs_power=${Boolean(e.needs_power)}`],
                ["Targets", `workers=${e.workers_target} · towers=${e.tower_limit} · conv=${e.converter_limit} · force=${e.force_limit}`],
                ["Strategy", `opening=${s.opening} · hostile_dist=${Math.round(s.hostile_distance || 0)} · tech_slope=${(s.tech_slope || 0).toFixed(2)} · pressure=${(s.military_pressure || 0).toFixed(2)} · tech=${s.tech_approved ? "go" : (s.tech_score || 0).toFixed(2)}`],
                ["Air Gate", s.air_eval ? `score=${Number(s.air_eval.score).toFixed(2)} · t2_ready=${s.air_eval.starting_t2_ready} · mex=${s.air_eval.completed_t2_mexes}/${s.air_eval.initial_deposit_count}` : `air_started=${Boolean(s.air_started)}`],
            ]) {
                const card = element("div", "telemetry-kpi-card");
                card.append(element("div", "muted", k), element("strong", "", v));
                kpis.append(card);
            }
            panel.append(element("h3", "", `Economy & Policy @ Frame ${snap.frame} (${formatClock(snap.frame)})`), kpis);

            const work = snap.work || [];
            panel.append(element("h3", "", `Active Work & Commander Queue (${work.length})`));
            if (!work.length) {
                panel.append(element("p", "muted", "All builders idle or resting."));
            } else {
                const wrap = element("div", "table-wrap");
                const table = element("table");
                const head = table.createTHead().insertRow();
                for (const col of ["Builder", "Task", "Def", "Progress", "Stall Countdown", "Decision"]) {
                    head.append(element("th", "", col));
                }
                const tb = table.createTBody();
                for (const w of work) {
                    const tr = element("tr");
                    const decCell = element("td");
                    if (w.decision_id) {
                        decCell.append(button(`#${w.decision_id}`, () => {
                            selectDecision(w.decision_id, false);
                            telemetryState.detailTab = "decisions";
                            renderDetailTab(container, refreshAll);
                        }, "button subtle"));
                    } else {
                        decCell.textContent = "—";
                    }
                    tr.append(
                        element("td", "", `${w.builder_key}${w.queued ? " (queued)" : ""}`),
                        element("td", "", w.task),
                        element("td", "", w.def),
                        element("td", "", `${Math.round((w.build_progress || 0) * 100)}%`),
                        element("td", "", `${Math.round((w.stall_remaining_frames || 0) / 30)}s`),
                        decCell,
                    );
                    tb.append(tr);
                }
                wrap.append(table);
                panel.append(wrap);
            }
            body.append(panel);
            return;
        }

        if (telemetryState.detailTab === "squads") {
            const panel = element("div", "panel");
            const squads = snap?.squads || [];
            panel.append(element("h3", "", `Assault Squads (${squads.length}) @ Frame ${snap ? snap.frame : telemetryState.currentFrame}`));
            if (!squads.length) {
                panel.append(element("p", "muted", "No active combat squads at this frame."));
            } else {
                const wrap = element("div", "table-wrap");
                const table = element("table");
                const head = table.createTHead().insertRow();
                for (const col of ["Squad", "Unit", "Size", "Mode", "Depart", "Mission", "Actions"]) {
                    head.append(element("th", "", col));
                }
                const tb = table.createTBody();
                for (const sq of squads) {
                    const tr = element("tr");
                    const mission = sq.mission
                        ? `${sq.mission.source} (${Math.round(sq.mission.x)}, ${Math.round(sq.mission.z)}) val=${Number(sq.mission.value || 0).toFixed(1)}`
                        : "none";
                    const act = element("td");
                    act.append(button("Focus", () => {
                        telemetryState.selectedSquadId = sq.id;
                        if (sq.decision_id) selectDecision(sq.decision_id, false);
                        refreshAll();
                    }, "button subtle"));
                    tr.append(
                        element("td", "", `#${sq.id}`),
                        element("td", "", sq.def),
                        element("td", "", String((sq.members || []).length)),
                        element("td", "", sq.mode),
                        element("td", "", `f=${sq.depart_at}`),
                        element("td", "", mission),
                        act,
                    );
                    tb.append(tr);
                }
                wrap.append(table);
                panel.append(wrap);
            }
            body.append(panel);
            return;
        }

        // Logs tab
        const logPanel = element("div", "panel");
        const search = document.createElement("input");
        search.type = "search";
        search.placeholder = "Search AI | logs…";
        search.value = telemetryState.logSearch;
        search.addEventListener("input", () => {
            telemetryState.logSearch = search.value;
            renderDetailTab(container, refreshAll);
        });
        logPanel.append(search);
        const q = telemetryState.logSearch.trim().toLowerCase();
        const logs = (trace.logs || [])
            .filter(l => Number(l.frame || 0) <= telemetryState.currentFrame)
            .filter(l => !q || String(l.message || "").toLowerCase().includes(q))
            .slice(-150)
            .reverse();
        const list = element("div", "telemetry-log-list");
        for (const l of logs) {
            const row = element("div", "telemetry-log-row");
            row.append(
                button(`f=${l.frame}`, () => {
                    telemetryState.currentFrame = Number(l.frame || 0);
                    refreshAll();
                }, "button subtle"),
                element("span", "", l.message || ""),
            );
            list.append(row);
        }
        if (!logs.length) list.append(element("p", "muted", "No logs recorded up to this frame."));
        logPanel.append(list);
        body.append(logPanel);
    }

    function activeProjectKey() {
        return typeof state !== "undefined" && state.project ? String(state.project) : "";
    }

    function activeProjectLabel() {
        if (typeof selectedProject === "function") {
            const p = selectedProject();
            if (p && p.name) return p.name;
        }
        return activeProjectKey() || "Active AI";
    }

    function projectQuery() {
        const key = activeProjectKey();
        return !telemetryState.showAllAis && key ? `?project=${encodeURIComponent(key)}` : "";
    }

    async function loadTraceList() {
        const res = await api(`/api/telemetry/traces${projectQuery()}`);
        telemetryState.traces = res.traces || [];
        if (!telemetryState.traces.some(t => t.id === telemetryState.selectedTraceId)) {
            telemetryState.selectedTraceId = telemetryState.traces.length ? telemetryState.traces[0].id : "";
        }
    }

    async function loadSelectedTrace() {
        if (!telemetryState.selectedTraceId) return;
        const res = await api(`/api/telemetry/trace/load?id=${encodeURIComponent(telemetryState.selectedTraceId)}`);
        telemetryState.trace = res.trace || emptyTrace();
        telemetryState.currentFrame = maxFrame();
        telemetryState.selectedDecisionId = telemetryState.trace.decisions?.[0]?.decision_id ?? null;
        telemetryState.whatIfEdits = {};
        telemetryState.whatIfThreshold = null;
        resetCamera();
    }

    function applyLiveEvents(events, diagnostics) {
        if (!telemetryState.trace) telemetryState.trace = emptyTrace();
        const t = telemetryState.trace;
        for (const ev of events) {
            const kind = ev.kind;
            if (kind === "init") t.init = ev;
            else if (kind === "map_survey") t.map_survey = ev;
            else if (kind === "snapshot") t.snapshots.push(ev);
            else if (kind === "decision") t.decisions.push(ev);
            else if (kind === "order") t.orders.push(ev);
            else if (kind === "work_event") t.work_events.push(ev);
            else if (kind === "log") t.logs.push(ev);
        }
        if (diagnostics) t.diagnostics = diagnostics;
        if (telemetryState.liveFollow) {
            telemetryState.currentFrame = maxFrame();
        }
    }

    let activeRefreshTraces = null;
    window.StudioTelemetry = {
        refreshRecordedTraces: () => (activeRefreshTraces ? activeRefreshTraces() : Promise.resolve()),
    };

    window.telemetryInspectorView = async function telemetryInspectorView(target) {
        stopTimers();
        const curKey = activeProjectKey();
        if (curKey !== telemetryState.lastProjectKey) {
            telemetryState.lastProjectKey = curKey;
            if (telemetryState.mode === "recorded") {
                telemetryState.selectedTraceId = "";
                telemetryState.trace = null;
            }
            if (!telemetryState.liveSessionId) {
                telemetryState.instances = [];
                telemetryState.livePort = "";
            }
        }
        const shell = element("div", "telemetry-shell");
        target.append(shell);

        const sourcePanel = element("div", "panel telemetry-source-bar");
        const diagStrip = element("div", "panel telemetry-diag-strip");
        const scrubberPanel = element("div", "panel telemetry-scrubber");
        const mapPanel = element("div", "panel telemetry-map-panel");
        const detailHost = element("div", "telemetry-detail-host");
        shell.append(sourcePanel, diagStrip, scrubberPanel, mapPanel, detailHost);

        let canvasEl = null;
        let canvasStatusEl = null;
        let terrainSelEl = null;
        let terrainOptionsSig = "";

        const syncTerrainSelector = () => {
            const available = availableTerrainLayers(telemetryState.trace?.map_survey?.terrain_grid);
            const hasControl = hasControlGridData(telemetryState.trace);
            if (
                telemetryState.terrainLayer !== "off"
                && !(telemetryState.terrainLayer === "map_control" && hasControl)
                && !available.some(l => l.id === telemetryState.terrainLayer)
            ) {
                telemetryState.terrainLayer = "off";
            }
            if (!terrainSelEl) return;
            const sig = [hasControl ? "map_control" : "", ...available.map(l => l.id)].join(",");
            if (sig !== terrainOptionsSig || terrainSelEl.options.length === 0) {
                terrainOptionsSig = sig;
                const opts = [];
                const offOpt = document.createElement("option");
                offOpt.value = "off";
                offOpt.textContent = "Off";
                opts.push(offOpt);
                if (hasControl) {
                    const ctrlOpt = document.createElement("option");
                    ctrlOpt.value = "map_control";
                    ctrlOpt.textContent = "Map: Control";
                    opts.push(ctrlOpt);
                }
                for (const layer of available) {
                    const opt = document.createElement("option");
                    opt.value = layer.id;
                    opt.textContent = layer.label;
                    opts.push(opt);
                }
                terrainSelEl.replaceChildren(...opts);
            }
            terrainSelEl.value = telemetryState.terrainLayer;
        };

        const refreshAll = () => {
            syncTerrainSelector();
            renderDiagnostics();
            renderScrubber();
            if (canvasEl) drawMapCanvas(canvasEl, canvasStatusEl);
            renderDetailTab(detailHost, refreshAll);
        };

        const scheduleLivePoll = () => {
            if (telemetryState.liveTimer) clearTimeout(telemetryState.liveTimer);
            if (telemetryState.mode !== "live" || !telemetryState.liveSessionId) return;
            telemetryState.liveTimer = setTimeout(async () => {
                if (typeof state !== "undefined" && state.page !== "telemetry") {
                    stopTimers();
                    return;
                }
                try {
                    const res = await api(
                        `/api/telemetry/live/poll?session=${encodeURIComponent(telemetryState.liveSessionId)}&since=${telemetryState.liveSeq}`,
                    );
                    telemetryState.liveSeq = res.next_seq || telemetryState.liveSeq;
                    telemetryState.liveConnected = Boolean(res.connected);
                    telemetryState.liveError = res.error || "";
                    if (res.events?.length) {
                        applyLiveEvents(res.events, res.diagnostics);
                        refreshAll();
                    }
                    if (telemetryState.liveConnected) {
                        scheduleLivePoll();
                    } else {
                        renderSourceBar();
                    }
                } catch (err) {
                    telemetryState.liveError = errorText(err);
                    telemetryState.liveConnected = false;
                    renderSourceBar();
                }
            }, 500);
        };

        const discoverLiveInstances = async () => {
            const res = await api(`/api/telemetry/live/instances${projectQuery()}`);
            const nextInstances = filterOnlineInstances(res.instances);
            const nextDir = String(res.live_dir || "");
            const nextAllOnline = Number.isFinite(Number(res.all_online_count))
                ? Number(res.all_online_count)
                : nextInstances.filter(inst => inst && inst.reachable).length;
            const prevSig = JSON.stringify([telemetryState.instances, telemetryState.liveDir, telemetryState.allOnlineInstances, telemetryState.livePort]);
            telemetryState.instances = nextInstances;
            telemetryState.liveDir = nextDir;
            telemetryState.allOnlineInstances = nextAllOnline;
            if (!telemetryState.showManualPort) {
                telemetryState.livePort = pickLiveInstancePort(telemetryState.instances, telemetryState.livePort);
            }
            if (telemetryState.instances.some(inst => inst && inst.reachable)) {
                telemetryState.liveError = "";
            }
            const nextSig = JSON.stringify([telemetryState.instances, telemetryState.liveDir, telemetryState.allOnlineInstances, telemetryState.livePort]);
            return prevSig !== nextSig;
        };

        const scheduleLiveDiscover = () => {
            if (telemetryState.discoverTimer) clearTimeout(telemetryState.discoverTimer);
            if (telemetryState.mode !== "live" || telemetryState.liveSessionId) return;
            telemetryState.discoverTimer = setTimeout(async () => {
                if (typeof state !== "undefined" && state.page !== "telemetry") {
                    stopTimers();
                    return;
                }
                if (telemetryState.mode !== "live" || telemetryState.liveSessionId) return;
                try {
                    const changed = await discoverLiveInstances();
                    if (changed) renderSourceBar();
                } catch (_) {}
                if (telemetryState.mode === "live" && !telemetryState.liveSessionId) {
                    scheduleLiveDiscover();
                }
            }, 2000);
        };

        function renderSourceBar() {
            const row = element("div", "row");
            let liveHelpEl = null;
            row.append(
                button("Recorded trace", () => {
                    telemetryState.mode = "recorded";
                    telemetryState.liveError = "";
                    stopTimers();
                    renderSourceBar();
                }, telemetryState.mode === "recorded" ? "button primary" : "button subtle"),
                button("Live AI tap", async () => {
                    telemetryState.mode = "live";
                    telemetryState.liveError = "";
                    try {
                        await discoverLiveInstances();
                    } catch (err) {
                        telemetryState.liveError = errorText(err);
                    }
                    renderSourceBar();
                    if (!telemetryState.liveSessionId) scheduleLiveDiscover();
                }, telemetryState.mode === "live" ? "button primary" : "button subtle"),
            );
            if (activeProjectKey()) {
                row.append(button(
                    telemetryState.showAllAis ? "Scope: All AIs" : `Scope: ${activeProjectLabel()}`,
                    async () => {
                        telemetryState.showAllAis = !telemetryState.showAllAis;
                        try {
                            if (telemetryState.mode === "recorded") {
                                await loadTraceList();
                                if (telemetryState.selectedTraceId) {
                                    await loadSelectedTrace();
                                } else {
                                    telemetryState.trace = null;
                                }
                            } else {
                                await discoverLiveInstances();
                                if (!telemetryState.liveSessionId) scheduleLiveDiscover();
                            }
                        } catch (err) {
                            sourcePanel.append(notice(errorText(err), true));
                        }
                        renderSourceBar();
                        refreshAll();
                    },
                    "button subtle",
                ));
            }

            if (telemetryState.mode === "recorded") {
                const select = document.createElement("select");
                select.className = "grow";
                if (!telemetryState.traces.length) {
                    const opt = document.createElement("option");
                    opt.value = "";
                    opt.textContent = (!telemetryState.showAllAis && activeProjectKey())
                        ? `No recorded traces found for ${activeProjectLabel()}`
                        : "No recorded traces found yet";
                    select.append(opt);
                } else {
                    for (const item of telemetryState.traces) {
                        const opt = document.createElement("option");
                        opt.value = item.id;
                        const badge = formatTraceSourceBadge(item.root);
                        const aiTag = item.ai_name ? `${item.ai_name} · ` : "";
                        const rawRes = String(item.match?.result || "").split(/\r?\n/)[0].trim();
                        const resLabel = rawRes.length > 48 ? `${rawRes.slice(0, 47)}…` : (rawRes || "?");
                        const tag = item.match?.scenario
                            ? `${item.match.scenario} (${resLabel})`
                            : (item.match?.map ? `${item.match.map} (${resLabel})` : item.group);
                        opt.textContent = `[${badge}] ${aiTag}${tag} · ${item.filename} · ${item.faction || "?"}/${item.selected_factory || "?"} · f=${item.last_frame}`;
                        opt.selected = item.id === telemetryState.selectedTraceId;
                        select.append(opt);
                    }
                }
                const deleteBtn = button("Delete", async () => {
                    if (!telemetryState.selectedTraceId) return;
                    if (!confirm("Permanently delete the selected recorded trace?")) return;
                    try {
                        const res = await api("/api/telemetry/trace/delete", {id: telemetryState.selectedTraceId});
                        const failures = Array.isArray(res.failed) ? res.failed : [];
                        await loadTraceList();
                        if (telemetryState.selectedTraceId) {
                            await loadSelectedTrace();
                        } else {
                            telemetryState.trace = null;
                        }
                        renderSourceBar();
                        refreshAll();
                        if (failures.length) {
                            sourcePanel.append(notice(failures.map(f => `${f.id}: ${f.error}`).join(" "), true));
                        }
                    } catch (err) {
                        sourcePanel.append(notice(errorText(err), true));
                    }
                }, "button subtle");
                deleteBtn.disabled = !telemetryState.selectedTraceId;
                const clearBtn = button("Clear all", async () => {
                    if (!telemetryState.traces.length) return;
                    const scopedProject = (!telemetryState.showAllAis && activeProjectKey()) ? activeProjectKey() : "";
                    const promptMsg = scopedProject
                        ? `Permanently delete all recorded traces for ${activeProjectLabel()} (including local BAR and saved snapshots)?`
                        : "Permanently delete all recorded traces across all AIs (including match, local BAR, and saved snapshots)?";
                    if (!confirm(promptMsg)) return;
                    try {
                        const body = scopedProject ? {all: true, project: scopedProject} : {all: true};
                        const res = await api("/api/telemetry/trace/delete", body);
                        const failures = Array.isArray(res.failed) ? res.failed : [];
                        await loadTraceList();
                        if (telemetryState.selectedTraceId) {
                            await loadSelectedTrace();
                        } else {
                            telemetryState.trace = null;
                        }
                        renderSourceBar();
                        refreshAll();
                        if (failures.length) {
                            sourcePanel.append(notice(failures.map(f => `${f.id}: ${f.error}`).join(" "), true));
                        }
                    } catch (err) {
                        sourcePanel.append(notice(errorText(err), true));
                    }
                }, "button subtle");
                clearBtn.disabled = !telemetryState.traces.length;
                select.addEventListener("change", () => {
                    telemetryState.selectedTraceId = select.value;
                    deleteBtn.disabled = !telemetryState.selectedTraceId;
                });
                row.append(
                    select,
                    button("Load trace", async () => {
                        try {
                            await loadSelectedTrace();
                            refreshAll();
                        } catch (err) {
                            sourcePanel.append(notice(errorText(err), true));
                        }
                    }, "button primary"),
                    button("Refresh", async () => {
                        try {
                            await loadTraceList();
                            renderSourceBar();
                        } catch (err) {
                            sourcePanel.append(notice(errorText(err), true));
                        }
                    }, "button subtle"),
                    deleteBtn,
                    clearBtn,
                );
            } else {
                const instSel = document.createElement("select");
                instSel.className = "grow";
                const onlineCount = telemetryState.instances.filter(inst => inst && inst.reachable).length;
                if (!telemetryState.instances.length) {
                    const opt = document.createElement("option");
                    opt.value = "";
                    opt.textContent = "Searching for live AIs… (auto-refreshing every 2s)";
                    instSel.append(opt);
                } else {
                    for (const inst of telemetryState.instances) {
                        const opt = document.createElement("option");
                        opt.value = String(inst.port);
                        const aiLabel = inst.ai || "AI";
                        const profileLabel = inst.profile || "default";
                        opt.textContent = `${aiLabel} #${inst.ai_id} (${profileLabel}) · pid ${inst.pid} · :${inst.port} · online`;
                        opt.selected = String(inst.port) === String(telemetryState.livePort);
                        instSel.append(opt);
                    }
                }
                const isValidPort = value => {
                    const trimmed = String(value || "").trim();
                    if (!trimmed) return false;
                    const n = Number(trimmed);
                    return Number.isInteger(n) && n >= 1 && n <= 65535;
                };
                let portInput = null;
                let connectBtn = null;
                const syncConnectDisabled = () => {
                    if (connectBtn) {
                        connectBtn.disabled = !isValidPort(telemetryState.livePort);
                    }
                };
                instSel.addEventListener("change", () => {
                    telemetryState.livePort = instSel.value;
                    if (portInput) portInput.value = instSel.value;
                    syncConnectDisabled();
                });
                row.append(instSel);
                if (telemetryState.showManualPort) {
                    portInput = document.createElement("input");
                    portInput.type = "number";
                    portInput.min = "1";
                    portInput.max = "65535";
                    portInput.placeholder = "Port";
                    portInput.value = telemetryState.livePort || "";
                    portInput.addEventListener("input", () => {
                        telemetryState.livePort = portInput.value;
                        syncConnectDisabled();
                    });
                    row.append(portInput);
                }
                if (!telemetryState.liveSessionId) {
                    connectBtn = button("Connect", async () => {
                        try {
                            const port = Number(telemetryState.livePort);
                            if (!isValidPort(telemetryState.livePort)) {
                                telemetryState.liveError = "No reachable live AI selected yet.";
                                renderSourceBar();
                                return;
                            }
                            const res = await api("/api/telemetry/live/connect", {port});
                            telemetryState.liveSessionId = res.session_id;
                            telemetryState.livePort = String(res.port);
                            telemetryState.liveSeq = 0;
                            telemetryState.liveConnected = true;
                            telemetryState.liveError = "";
                            telemetryState.trace = emptyTrace();
                            if (telemetryState.discoverTimer) {
                                clearTimeout(telemetryState.discoverTimer);
                                telemetryState.discoverTimer = null;
                            }
                            resetCamera();
                            renderSourceBar();
                            refreshAll();
                            scheduleLivePoll();
                        } catch (err) {
                            telemetryState.liveError = errorText(err);
                            renderSourceBar();
                        }
                    }, "button primary");
                    syncConnectDisabled();
                    row.append(connectBtn);
                } else {
                    row.append(
                        button("Disconnect", async () => {
                            try {
                                await api("/api/telemetry/live/disconnect", {session_id: telemetryState.liveSessionId});
                            } catch (_) {}
                            telemetryState.liveSessionId = "";
                            telemetryState.liveConnected = false;
                            stopTimers();
                            try {
                                await discoverLiveInstances();
                            } catch (_) {}
                            renderSourceBar();
                            scheduleLiveDiscover();
                        }, "button subtle"),
                        button(telemetryState.liveFollow ? "Follow: ON" : "Follow: OFF", () => {
                            telemetryState.liveFollow = !telemetryState.liveFollow;
                            renderSourceBar();
                        }, "button subtle"),
                        button("Save buffer", async () => {
                            try {
                                const saved = await api("/api/telemetry/live/save", {session_id: telemetryState.liveSessionId});
                                await loadTraceList();
                                sourcePanel.append(notice(`Saved ${saved.lines} events to ${saved.filename}`));
                            } catch (err) {
                                sourcePanel.append(notice(errorText(err), true));
                            }
                        }, "button subtle"),
                    );
                }
                row.append(
                    button(telemetryState.showManualPort ? "Hide port" : "Manual port", () => {
                        telemetryState.showManualPort = !telemetryState.showManualPort;
                        if (!telemetryState.showManualPort) {
                            telemetryState.livePort = pickLiveInstancePort(telemetryState.instances, telemetryState.livePort);
                        }
                        renderSourceBar();
                    }, "button subtle"),
                    button("Discover", async () => {
                        try {
                            await discoverLiveInstances();
                            renderSourceBar();
                            if (!telemetryState.liveSessionId) scheduleLiveDiscover();
                        } catch (err) {
                            telemetryState.liveError = errorText(err);
                            renderSourceBar();
                        }
                    }, "button subtle"),
                );
                if (!telemetryState.liveSessionId && onlineCount === 0) {
                    if (!telemetryState.showAllAis && activeProjectKey() && telemetryState.allOnlineInstances > 0) {
                        const otherRow = element("div", "row");
                        otherRow.append(
                            notice(`${telemetryState.allOnlineInstances} live AI(s) are running under other projects.`),
                            button("Show all AIs", async () => {
                                telemetryState.showAllAis = true;
                                try {
                                    await discoverLiveInstances();
                                } catch (err) {
                                    telemetryState.liveError = errorText(err);
                                }
                                renderSourceBar();
                                if (!telemetryState.liveSessionId) scheduleLiveDiscover();
                            }, "button subtle"),
                        );
                        liveHelpEl = otherRow;
                    } else {
                        const dirHint = telemetryState.liveDir || "%LOCALAPPDATA%\\Telemetry\\live";
                        liveHelpEl = element(
                            "p",
                            "muted",
                            `Ports are auto-discovered (no port entry needed) from ${dirHint} once a match is running with live telemetry enabled. Studio match: enable "Record AI telemetry" when queueing. BAR game: enable enable_telemetry_inspector and telemetry_inspector_live in the AI's config/ai.json.`,
                        );
                    }
                }
            }

            sourcePanel.replaceChildren(row);
            if (liveHelpEl) {
                sourcePanel.append(liveHelpEl);
            }
            if (telemetryState.liveError) {
                sourcePanel.append(notice(telemetryState.liveError, true));
            }
        }

        function renderDiagnostics() {
            const d = telemetryState.trace?.diagnostics;
            if (!d) {
                diagStrip.replaceChildren(element("p", "muted", "Load a recorded trace or connect to a live AI to inspect telemetry."));
                return;
            }
            const b = d.builder || {};
            const def = d.defense || {};
            const eco = d.economy || {};
            const sq = d.squads || {};
            const cards = element("div", "telemetry-kpi-grid");
            for (const [k, v] of [
                ["Builder Uptime", `${b.uptime_pct ?? 0}% (${b.completed ?? 0} done / ${b.interrupted ?? 0} intr)`],
                ["Defense Funnel", `${def.evaluations ?? 0} evals · ${def.worth_rejected ?? 0} worth-rej · ${def.placement_vetoes ?? 0} place-veto · ${def.plans_ordered ?? 0} ordered`],
                ["Economy", `low_power=${eco.low_power_seconds ?? 0}s · peak=${eco.peak_metal_income ?? 0}M/s · T2=${eco.first_t2_frame ?? "—"}`],
                ["Squads", `${sq.missions_assigned ?? 0} missions · P:${sq.mode_counts?.pincer ?? 0} K:${sq.mode_counts?.kite ?? 0} M:${sq.mode_counts?.march ?? 0}`],
            ]) {
                const c = element("div", "telemetry-kpi-card");
                c.append(element("div", "muted", k), element("strong", "", v));
                cards.append(c);
            }
            const anomalies = d.anomalies || [];
            const chips = element("div", "telemetry-anomaly-chips");
            for (const item of anomalies.slice(0, 18)) {
                const chip = button(
                    `${formatClock(item.frame)} · ${item.title}`,
                    () => {
                        telemetryState.currentFrame = Number(item.frame || 0);
                        if (item.decision_id) selectDecision(item.decision_id, false);
                        refreshAll();
                    },
                    `telemetry-chip telemetry-chip-${item.severity}`,
                    item.detail,
                );
                chips.append(chip);
            }
            if (!anomalies.length) {
                chips.append(element("span", "muted", "No anomalies detected in this trace."));
            }
            diagStrip.replaceChildren(cards, chips);
        }

        function renderScrubber() {
            const top = maxFrame();
            if (telemetryState.currentFrame > top) telemetryState.currentFrame = top;
            const controls = element("div", "row telemetry-scrubber-row");
            const playBtn = button(telemetryState.playing ? "Pause" : "Play", () => {
                if (telemetryState.playing) {
                    stopTimers();
                    renderScrubber();
                } else {
                    telemetryState.playing = true;
                    telemetryState.playTimer = setInterval(() => {
                        const limit = maxFrame();
                        telemetryState.currentFrame = Math.min(limit, telemetryState.currentFrame + 30 * telemetryState.playSpeed);
                        if (telemetryState.currentFrame >= limit) stopTimers();
                        refreshAll();
                    }, 250);
                    renderScrubber();
                }
            }, "button primary");
            const speedSel = document.createElement("select");
            for (const sp of [1, 4, 10]) {
                const opt = document.createElement("option");
                opt.value = String(sp);
                opt.textContent = `${sp}×`;
                opt.selected = telemetryState.playSpeed === sp;
                speedSel.append(opt);
            }
            speedSel.addEventListener("change", () => { telemetryState.playSpeed = Number(speedSel.value); });

            const slider = document.createElement("input");
            slider.type = "range";
            slider.className = "grow telemetry-slider";
            slider.min = "0";
            slider.max = String(top);
            slider.step = "10";
            slider.value = String(telemetryState.currentFrame);
            slider.addEventListener("input", () => {
                telemetryState.currentFrame = Number(slider.value);
                telemetryState.liveFollow = false;
                if (canvasEl) drawMapCanvas(canvasEl, canvasStatusEl);
                readout.textContent = `${formatClock(telemetryState.currentFrame)} · frame ${telemetryState.currentFrame} / ${top}`;
            });
            slider.addEventListener("change", () => refreshAll());

            const readout = element("span", "telemetry-clock", `${formatClock(telemetryState.currentFrame)} · frame ${telemetryState.currentFrame} / ${top}`);
            controls.append(
                playBtn,
                speedSel,
                button("-1s", () => { telemetryState.currentFrame = Math.max(0, telemetryState.currentFrame - 30); refreshAll(); }, "button subtle"),
                button("+1s", () => { telemetryState.currentFrame = Math.min(top, telemetryState.currentFrame + 30); refreshAll(); }, "button subtle"),
                button("Prev Dec", () => {
                    const prev = [...(telemetryState.trace?.decisions || [])].reverse().find(d => Number(d.frame) < telemetryState.currentFrame);
                    if (prev) { selectDecision(prev.decision_id, true); refreshAll(); }
                }, "button subtle"),
                button("Next Dec", () => {
                    const next = (telemetryState.trace?.decisions || []).find(d => Number(d.frame) > telemetryState.currentFrame);
                    if (next) { selectDecision(next.decision_id, true); refreshAll(); }
                }, "button subtle"),
                slider,
                readout,
            );
            scrubberPanel.replaceChildren(controls);
        }

        function renderMapPanel() {
            const toolbar = element("div", "telemetry-layer-bar");
            terrainSelEl = document.createElement("select");
            terrainOptionsSig = "";
            syncTerrainSelector();
            terrainSelEl.addEventListener("change", () => {
                telemetryState.terrainLayer = terrainSelEl.value;
                drawMapCanvas(canvasEl, canvasStatusEl);
            });
            toolbar.append(terrainSelEl);

            for (const [key, label] of [
                ["metal", "Metal"],
                ["chokepoints", "Chokepoints"],
                ["exits", "Exits"],
                ["units", "Units & Work"],
                ["defense", "Defense"],
                ["cooldowns", "Cooldowns"],
                ["threats", "Threats"],
                ["squads", "Squads"],
            ]) {
                const lbl = element("label", "telemetry-layer-pill");
                const cb = document.createElement("input");
                cb.type = "checkbox";
                cb.checked = telemetryState.layers[key];
                cb.addEventListener("change", () => {
                    telemetryState.layers[key] = cb.checked;
                    drawMapCanvas(canvasEl, canvasStatusEl);
                });
                lbl.append(cb, label);
                toolbar.append(lbl);
            }
            toolbar.append(button("Reset view", () => { resetCamera(); drawMapCanvas(canvasEl, canvasStatusEl); }, "button subtle"));

            canvasEl = document.createElement("canvas");
            canvasEl.className = "telemetry-canvas";
            canvasStatusEl = element("div", "muted telemetry-canvas-status", "");

            let dragging = false;
            let moved = false;
            let lastX = 0;
            let lastY = 0;
            canvasEl.addEventListener("pointerdown", e => {
                dragging = true;
                moved = false;
                lastX = e.clientX;
                lastY = e.clientY;
                canvasEl.setPointerCapture(e.pointerId);
            });
            canvasEl.addEventListener("pointermove", e => {
                if (dragging) {
                    const dx = e.clientX - lastX;
                    const dy = e.clientY - lastY;
                    if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
                    telemetryState.camera.panX += dx;
                    telemetryState.camera.panY += dy;
                    lastX = e.clientX;
                    lastY = e.clientY;
                    drawMapCanvas(canvasEl, canvasStatusEl);
                    return;
                }
                const hit = hitTestCanvas(canvasEl, e.clientX, e.clientY);
                telemetryState.hoverInfo = hit.unit
                    ? `Unit ${hit.unit.key} (${hit.unit.def} · ${hit.unit.role}) at (${Math.round(hit.wx)}, ${Math.round(hit.wz)})`
                    : `World (${Math.round(hit.wx)}, ${Math.round(hit.wz)})`;
                canvasStatusEl.textContent = telemetryState.hoverInfo;
            });
            canvasEl.addEventListener("pointerup", e => {
                dragging = false;
                if (!moved) {
                    const hit = hitTestCanvas(canvasEl, e.clientX, e.clientY);
                    if (hit.unit) {
                        telemetryState.selectedUnitId = hit.unit.id;
                        const matching = [...(telemetryState.trace?.decisions || [])]
                            .reverse()
                            .find(d => d.actor_id === hit.unit.id && Number(d.frame) <= telemetryState.currentFrame);
                        if (matching) selectDecision(matching.decision_id, false);
                        refreshAll();
                    }
                }
            });
            canvasEl.addEventListener("wheel", e => {
                e.preventDefault();
                const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
                telemetryState.camera.zoom = Math.max(0.5, Math.min(8, telemetryState.camera.zoom * factor));
                drawMapCanvas(canvasEl, canvasStatusEl);
            }, {passive: false});

            mapPanel.replaceChildren(toolbar, canvasEl, canvasStatusEl);
        }

        activeRefreshTraces = async () => {
            if (!shell.isConnected) return;
            const prevId = telemetryState.selectedTraceId;
            await loadTraceList();
            if (!telemetryState.selectedTraceId) {
                telemetryState.trace = null;
            } else if (telemetryState.selectedTraceId !== prevId) {
                await loadSelectedTrace();
            }
            renderSourceBar();
            refreshAll();
        };

        renderMapPanel();
        renderSourceBar();
        refreshAll();

        try {
            await loadTraceList();
            if (telemetryState.traces.length && !telemetryState.trace) {
                await loadSelectedTrace();
            }
            if (telemetryState.mode === "live" && !telemetryState.liveSessionId) {
                await discoverLiveInstances();
                scheduleLiveDiscover();
            }
            renderSourceBar();
            refreshAll();
        } catch (err) {
            sourcePanel.append(notice(errorText(err), true));
        }
    };
})();
