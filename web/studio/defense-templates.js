"use strict";

const templateFilePath = "config/defense_templates.json";
const templateBounds = 320;
const templateGrid = 16;
const templateViewWidth = 704;
const templateSlotLimit = 16;
const templateFactions = {
    armada: {label: "Armada", wall: "armfort", units: {gun: ["armbeamer", "armllt", "armhlt", "armpb", "armanni"],
        barrier: ["armdrag", "armfort"], support: ["armrad", "armferret", "armveil", "armgate", "armnanotc"]}},
    cortex: {label: "Cortex", wall: "corfort", units: {gun: ["corhllt", "corllt", "corhlt", "corvipe", "cordoom"],
        barrier: ["cordrag", "corfort"], support: ["corrad", "cormadsam", "corshroud", "corgate", "cornanotc"]}},
    legion: {label: "Legion", wall: "legforti", units: {gun: ["legdtr", "leglht", "legmg", "legbastion"],
        barrier: ["legdrag", "legforti"], support: ["legrad", "legrhapsis", "legajam", "legdeflector", "legnanotc"]}}
};
const templateCategories = [["gun", "Gun"], ["barrier", "Barrier"], ["support", "Support"]];
const templateKinds = {gun: "Gun", teeth: "Dragon’s Teeth", wall: "Fortification Wall", support: "Support"};
const templateHeight = {gun: 38, teeth: 22, wall: 52, support: 28};
const templateSelections = new WeakMap();
let templateClipboard;

function templateNodeValue(node) {
    if (node.kind === "array") return node.children.map(({node}) => templateNodeValue(node));
    if (node.kind === "object") return Object.fromEntries(node.children.map(({key, node}) => [key, templateNodeValue(node)]));
    return node.value;
}

function templateProblems(template, otherIds = []) {
    const problems = [];
    const within = (number, min, max) => Number.isFinite(number) && number >= min && number <= max;
    const valueOrDefault = (value, fallback) => value === undefined ? fallback : value;
    if (typeof template.id !== "string" || !template.id.trim() || template.id.length > 64 || /[\r\n]/.test(template.id)) {
        problems.push("Enter a template ID of 1–64 characters.");
    } else if (otherIds.includes(template.id)) problems.push("Use a unique template ID for this faction.");
    if (!within(valueOrDefault(template.min_metal_income, 12), 0, 250) || !within(valueOrDefault(template.passage_width, 64), 32, 256)) {
        problems.push("Use an income of 0–250 and a passage width of 32–256 elmos.");
    }
    const slots = template.slots;
    if (!Array.isArray(slots) || slots.length > templateSlotLimit || slots.some(slot => !slot || typeof slot !== "object")) {
        return [...problems, `Use up to ${templateSlotLimit} building slots.`];
    }
    if (!slots.some(slot => slot.kind === "gun" && (slot.stage ?? 0) === 0 && !slot.optional)) {
        problems.push("Stage 0 needs a required gun.");
    }
    if (slots.some(slot => slot.kind === "wall") && !slots.some(slot => slot.kind === "wall" && !slot.optional)) {
        problems.push("A fortified layout needs a required wall.");
    }
    if (slots.some((slot, index) => {
        const stage = valueOrDefault(slot.stage, 0);
        return typeof slot.unit !== "string" || !/^[a-z0-9_]{1,128}$/.test(slot.unit) || !Object.hasOwn(templateKinds, slot.kind) ||
            !within(slot.right, -templateBounds, templateBounds) || !within(slot.forward, -templateBounds, templateBounds) ||
            !within(valueOrDefault(slot.height, 28), 0, 256) || !Number.isInteger(stage) || !within(stage, 0, 3) ||
            (index > 0 && (slots[index - 1].stage ?? 0) > stage) || (stage === 0 && slot.kind === "wall") ||
            (slot.optional !== undefined && typeof slot.optional !== "boolean");
    })) problems.push("Check the building IDs, offsets, heights and stage order. Walls start in stage 1 or later.");
    return problems;
}

window.StudioDefenseTemplates = {
    refreshSaveStatus() {
        const row = document.querySelector(".template-save");
        if (row) templateSaveStatus(row, find(templateFilePath));
    },
    validate(root) {
        const config = C.at(root, ["defense_templates"]);
        if (config?.kind !== "object") return [{node: config || root, message: "Expected a defense_templates object."}];
        const findings = [];
        const enabled = C.at(config, ["enabled"]);
        if (enabled && enabled.kind !== "boolean") findings.push({node: enabled, message: "Template enablement must be true or false."});
        for (const faction of Object.keys(templateFactions)) {
            const list = C.at(config, [faction]);
            if (!list) continue;
            if (list.kind !== "array") {
                findings.push({node: list, message: "Expected an array of templates."});
                continue;
            }
            const ids = list.children.map(({node}) => C.at(node, ["id"])?.value);
            list.children.forEach(({node}, index) => {
                const problems = node.kind === "object"
                    ? templateProblems(templateNodeValue(node), ids.filter((_, i) => i !== index))
                    : ["Expected a template object."];
                for (const message of problems) findings.push({node, message});
            });
        }
        return findings;
    }
};

function templateSaveStatus(row, file) {
    if (!file) return;
    const unsaved = file.text !== file.original;
    const label = row.querySelector("[role=status]");
    const text = state.saving && unsaved ? "Saving template changes…" : unsaved ? "Unsaved template changes" : "Template changes saved";
    if (label.textContent !== text) label.textContent = text;
    row.dataset.unsaved = String(unsaved);
    row.querySelector("button").disabled = !unsaved || state.saving;
}

function defenseTemplatesView(target) {
    const file = find(templateFilePath);
    if (!file) return;
    const panel = element("section", "panel template-editor");
    const current = templateSelections.get(file) ?? {faction: "armada", index: 0, selected: new Set([0]), tool: "select",
        category: "gun", snapStep: templateGrid};
    templateSelections.set(file, current);
    target.append(panel);
    let pasting = false;
    let clipboardMessage = "";
    let replacementCategory;
    const saveRow = element("div", "template-save");
    const savedLabel = element("span");
    savedLabel.setAttribute("role", "status");
    saveRow.append(savedLabel, button("Save profile changes", () => save(), "button primary"));

    function draw() {
        const path = ["defense_templates", current.faction];
        let root;
        try { root = C.parse(file.text); }
        catch (error) { panel.replaceChildren(element("h2", "", "Defense template editor"), notice(errorText(error), true)); return; }
        const config = C.at(root, ["defense_templates"]);
        const list = C.at(root, path);
        const enable = C.at(config, ["enabled"]);
        if (config?.kind !== "object" || (list && list.kind !== "array")) {
            panel.replaceChildren(element("h2", "", "Defense template editor"), notice("The template configuration has an invalid structure.", true));
            return;
        }
        const defs = list?.children ?? [];
        current.index = Math.max(0, Math.min(current.index, defs.length - 1));
        const node = defs[current.index]?.node;
        const model = node?.kind === "object" ? templateNodeValue(node) : null;
        const ids = defs.map(({node}) => C.at(node, ["id"])?.value);
        const faction = templateFactions[current.faction];
        const step = current.snapStep;
        const snap = value => Math.round(value / step) * step;
        const gridPoint = (right, forward) => ({right: templateClamp(snap(right)), forward: templateClamp(snap(forward))});
        const top = element("div", "panel-head");
        top.append(element("h2", "", "Defense template editor"), checkbox("Use defense templates", enable?.value === true, value => {
            update(() => enable?.kind === "boolean" ? C.scalar(file.text, enable, value)
                : enable ? C.patch(file.text, [{start: enable.start, end: enable.end, text: String(value)}])
                    : C.addProperty(file.text, ["defense_templates"], "enabled", value));
        }));
        const toolbar = element("div", "template-toolbar"), actions = element("div", "template-actions");
        toolbar.append(templateSelect("Faction", Object.entries(templateFactions).map(([key, entry]) => [key, entry.label]),
            current.faction, value => { current.faction = value; current.index = 0; current.unit = null; resetSelection(); draw(); }),
        templateSelect("Template", defs.length ? ids.map((id, index) => [String(index), id || `Template ${index + 1}`]) : [["0", "No templates"]],
            String(current.index), value => { current.index = Number(value); resetSelection(); draw(); }));
        actions.append(button("New template", () => create(false), "button primary"));
        if (model) actions.append(button("Duplicate", () => create(true)), button("Delete template", removeTemplate));
        toolbar.append(actions);
        panel.replaceChildren(top, toolbar, saveRow);
        templateSaveStatus(saveRow, file);

        function update(edit) {
            try { assign(file, edit()); draw(); message(""); }
            catch (error) { message(errorText(error), true); }
        }
        function create(duplicate) {
            const base = duplicate ? `${model.id || current.faction}-copy` : `${current.faction}-layout`;
            let id = base.slice(0, 56);
            for (let i = 2; ids.includes(id); i++) id = `${base.slice(0, 56)}-${i}`;
            const record = duplicate ? {...model, id} : {id, min_metal_income: 15, passage_width: 64,
                slots: [{unit: faction.units.gun[0], kind: "gun", right: 96, forward: 0, height: 38}]};
            update(() => {
                const text = list ? C.appendArray(file.text, path, record) : C.addProperty(file.text, ["defense_templates"], current.faction, [record]);
                current.index = defs.length;
                resetSelection();
                return text;
            });
        }
        function removeTemplate() {
            if (!window.confirm(`Delete template “${model.id}”?`)) return;
            update(() => {
                const prev = defs[current.index - 1]?.node, next = defs[current.index + 1]?.node;
                // Work from the adjacent elements so the comma is removed with the entry.
                resetSelection();
                return C.patch(file.text, [{start: next || !prev ? node.start : prev.end, end: next ? next.start : node.end, text: ""},
                    ...(!prev && !next ? [{start: node.end, end: list.end - 1, text: ""}] : [])]);
            });
        }
        if (!model || !Array.isArray(model.slots) || model.slots.some(slot => !slot || typeof slot !== "object")) {
            if (node) panel.append(notice("This template needs a list of building slots.", true));
            return;
        }
        for (const index of current.selected) if (index >= model.slots.length) current.selected.delete(index);
        const slotPath = [...path, current.index, "slots"];
        const slotIndex = current.selected.values().next().value;
        const selected = model.slots[slotIndex];
        const meta = element("div", "template-meta");
        const [idLabel, id] = textInput("Template ID", model.id ?? "");
        id.maxLength = 64;
        id.addEventListener("change", () => editModel({id: id.value.trim()}));
        meta.append(idLabel, numberField("Minimum metal income", model.min_metal_income ?? 12, 0, 250,
            value => editModel({min_metal_income: value})), numberField("Passage width", model.passage_width ?? 64, 32, 256,
            value => editModel({passage_width: value})));
        panel.append(meta);
        function editFields(fieldPath, changes) {
            update(() => {
                let text = file.text;
                for (const [key, value] of Object.entries(changes)) {
                    const field = C.at(C.parse(text), [...fieldPath, key]);
                    if (!field) { text = C.addProperty(text, fieldPath, key, value); continue; }
                    let encoded = JSON.stringify(value);
                    if (key === "slots" && value.length) {
                        const indent = text.slice(text.lastIndexOf("\n", field.start - 1) + 1, field.start).match(/^\s*/)[0];
                        const newline = text.includes("\r\n") ? "\r\n" : "\n";
                        encoded = `[${newline}${value.map(slot => indent + "  " + JSON.stringify(slot)).join("," + newline)}${newline}${indent}]`;
                    }
                    text = C.patch(text, [{start: field.start, end: field.end, text: encoded}]);
                }
                return text;
            });
        }
        function editModel(changes) { editFields([...path, current.index], changes); }
        function editSlots(slots, active = []) {
            slots.sort((a, b) => (a.stage ?? 0) - (b.stage ?? 0));
            current.selected = new Set(active.map(slot => slots.indexOf(slot)));
            editModel({slots});
        }
        function insertSlots(entries, active = entries) {
            update(() => {
                let text = file.text;
                const slots = [...model.slots];
                for (const slot of entries) {
                    const after = slots.findIndex(other => (other.stage ?? 0) > (slot.stage ?? 0));
                    const index = after < 0 ? slots.length : after;
                    text = C.insertArray(text, slotPath, index, slot);
                    slots.splice(index, 0, slot);
                }
                current.selected = new Set(active.map(slot => slots.indexOf(slot)));
                return text;
            });
        }
        function editSelected(fields) {
            if (fields.stage === undefined || fields.stage === (selected.stage ?? 0)) {
                editFields([...slotPath, slotIndex], fields);
                return;
            }
            const slot = {...selected, ...fields};
            editSlots(model.slots.map((old, index) => index === slotIndex ? slot : old), [slot]);
        }
        function moveSlots(indices, positions, focusIndex) {
            replacementCategory = undefined;
            current.tool = "select";
            current.selected = new Set(indices);
            const edits = indices.flatMap((index, i) => Object.entries(positions[i]).flatMap(([key, value]) => {
                const field = C.at(root, [...slotPath, index, key]);
                return field?.kind === "number" && field.value !== value
                    ? [{start: field.start, end: field.end, text: String(value)}] : [];
            }));
            update(() => C.patch(file.text, edits));
            focusBoard(focusIndex);
        }

        const modes = element("div", "template-actions");
        for (const [tool, caption] of [["select", "Select / move"], ["place", "Place building"], ["row", "Draw row"]]) {
            const control = button(caption, () => {
                pasting = false;
                clipboardMessage = "";
                replacementCategory = undefined;
                current.tool = tool;
                if (tool === "row" && current.category !== "barrier") { current.category = "barrier"; current.unit = null; }
                draw();
            });
            control.setAttribute("aria-pressed", String(!pasting && current.tool === tool));
            modes.append(control);
        }
        const copied = templateClipboard?.faction === current.faction ? templateClipboard.slots : [];
        const copy = button("Copy buildings", copyBuildings);
        copy.disabled = !current.selected.size || pasting;
        copy.title = "Copy selected buildings (Ctrl+C)";
        const paste = button("Paste buildings", startPaste);
        paste.disabled = !copied.length || pasting;
        paste.title = "Paste buildings copied from this faction (Ctrl+V)";
        const feedback = element("span", "muted template-clipboard-status",
            clipboardMessage || (pasting ? "Click the grid to place the preview." : ""));
        feedback.setAttribute("role", "status");
        modes.append(copy, paste, templateSelect("Grid snap", [["16", "16 elmos"], ["32", "32 elmos"]], String(step), value => {
            current.snapStep = Number(value);
            draw();
            if (pasting) focusBoard();
        }), feedback);
        panel.append(modes);
        const work = element("div", "template-workspace"), plan = element("div", "template-plan");
        const board = element("div", "template-board");
        board.dataset.tool = pasting ? "paste" : current.tool;
        board.style.setProperty("--template-grid-step", `${step / templateViewWidth * 100}%`);
        board.tabIndex = 0;
        board.setAttribute("role", "group"); board.setAttribute("aria-label", "Template grid");
        const passage = element("div", "template-passage");
        passage.style.width = `${(model.passage_width ?? 64) / templateViewWidth * 100}%`;
        board.append(passage, element("div", "template-origin"), element("span", "template-front", "↑ Enemy approach"),
            element("span", "template-front template-passage-label", "Friendly passage"));
        const ghost = element("div", "template-preview-slots");
        board.append(ghost);
        const selection = element("div", "template-inspector");
        work.append(plan, selection); plan.append(board);
        plan.append(element("p", "muted", pasting ? "Use arrow keys and Enter to place with the keyboard, or Esc to cancel."
            : current.tool === "select" ? "Ctrl-click to toggle buildings. Shift-click to add. Drag selected buildings to move them together."
            : current.tool === "row" ? "Drag from empty space to draw a row. Drag an existing building to move it."
                : "Click empty space to place a building. Drag an existing building to move it."));
        panel.append(work);
        const placeAt = (marker, slot) => {
            marker.style.left = `${50 + slot.right * 100 / templateViewWidth}%`;
            marker.style.top = `${50 - slot.forward * 100 / templateViewWidth}%`;
        };
        const glyph = {gun: "●", teeth: "·", wall: "▰", support: "+"};
        model.slots.forEach((slot, index) => {
            const marker = button("", event => { if (!pasting) selectSlot(index, event); }, "template-marker");
            const icon = unitIcon(slot.unit);
            icon.draggable = false;
            marker.append(icon, element("span", "template-glyph", glyph[slot.kind] || "?"));
            const name = friendlyUnitName(slot.unit);
            const label = `${name ? name + " · " : ""}${slot.unit}, stage ${slot.stage ?? 0}, right ${slot.right}, forward ${slot.forward}`;
            marker.setAttribute("aria-label", label);
            marker.title = `${name || slot.unit}, stage ${slot.stage ?? 0}, right ${slot.right}, forward ${slot.forward}`;
            marker.setAttribute("aria-pressed", String(current.selected.has(index)));
            marker.dataset.templateSlot = index; marker.dataset.kind = slot.kind;
            if (slot.optional) marker.classList.add("optional");
            if (current.selected.has(index)) marker.classList.add("selected");
            placeAt(marker, slot);
            marker.addEventListener("keydown", event => {
                const delta = {ArrowUp: [0, step], ArrowDown: [0, -step], ArrowLeft: [-step, 0], ArrowRight: [step, 0]}[event.key];
                if (!delta || pasting) return;
                event.preventDefault();
                const indices = movingIndices(index);
                const point = gridPoint(slot.right + delta[0], slot.forward + delta[1]);
                moveSlots(indices, translate(indices.map(i => model.slots[i]), point.right - slot.right, point.forward - slot.forward), index);
            });
            board.append(marker);
        });

        const brushUnit = current.unit || faction.units[current.category][0];
        const brushKind = buildingKind(current.category, brushUnit);
        if (!pasting && current.tool !== "select") {
            selection.append(element("h3", "", current.tool === "row" ? "Draw barriers" : "Place building"));
            if (current.tool !== "row") selection.append(templateSelect("Building type", templateCategories, current.category, value => {
                current.category = value; current.unit = null; draw();
            }));
            selection.append(buildingField("Building to place", brushUnit, current.category, value => { current.unit = value; draw(); }));
        }
        if (!pasting && current.tool === "select") {
            const heading = current.selected.size > 1 ? `${current.selected.size} buildings selected` : "Selected building";
            selection.append(element("h3", "", heading), templateSelect("Select building", model.slots.map((slot, index) =>
                [String(index), `${index + 1}. ${friendlyUnitName(slot.unit) || slot.unit}`]), String(slotIndex), value => {
                selectSlot(Number(value));
            }));
            if (!current.selected.size) selection.querySelector("select").selectedIndex = -1;
        }
        if (selected && current.selected.size === 1 && !pasting && current.tool === "select") {
            const savedCategory = ["teeth", "wall"].includes(selected.kind) ? "barrier" : selected.kind;
            const category = replacementCategory ?? savedCategory;
            selection.append(templateSelect("Building type", templateCategories, category, value => {
                replacementCategory = value;
                draw();
                panel.querySelector('select[aria-label="Building"]')?.focus({preventScroll: true});
            }), buildingField("Building", category === savedCategory ? selected.unit : "", category, value => {
                if (value) replaceBuilding(category, value);
            }),
            templateSelect("Build stage", [["0", "0 · First buildings"], ["1", "1 · Barriers"], ["2", "2 · Reinforcement"], ["3", "3 · Support"]],
                String(selected.stage ?? 0), value => editSelected({stage: Number(value)})),
            numberField("Right offset", selected.right, -320, 320, right => editSelected({right})),
            numberField("Forward offset", selected.forward, -320, 320, forward => editSelected({forward})),
            numberField("Height estimate", selected.height ?? 28, 0, 256, height => editSelected({height})),
            checkbox("Optional building", selected.optional === true, optional => editSelected({optional})),
            button("Remove building", () => editSlots(model.slots.filter((_, i) => i !== slotIndex))));
        }
        if (!pasting && current.tool === "select" && [...current.selected].some(index => {
            const {right, forward} = model.slots[index];
            return right % step !== 0 || forward % step !== 0;
        })) selection.append(button("Align to grid", () => {
            const indices = [...current.selected];
            moveSlots(indices, indices.map(index => gridPoint(model.slots[index].right, model.slots[index].forward)), slotIndex);
        }));
        selection.append(element("p", "muted", `${model.slots.length} / ${templateSlotLimit} buildings`));
        const problems = templateProblems(model, ids.filter((_, index) => index !== current.index));
        if (problems.length) panel.append(notice(problems.join(" "), true));
        if (model.slots.some(slot => Math.abs(slot.right) - 16 < (model.passage_width ?? 64) / 2)) {
            panel.append(notice("A building may overlap the passage. Move it away from the shaded strip for more clearance.", true));
        }
        if (model.slots.some((slot, index) => model.slots.slice(0, index).some(other =>
            Math.abs(slot.right - other.right) < 32 && Math.abs(slot.forward - other.forward) < 32))) {
            panel.append(notice("Some buildings may overlap. The grid marks an approximate 32-elmo footprint.", true));
        }

        function buildingKind(category, unit) {
            return category === "barrier" ? (unit === faction.wall ? "wall" : "teeth") : category;
        }
        function buildingField(label, value, category, change) {
            const candidates = new Set(faction.units[category] ?? []);
            if (value) candidates.add(value);
            const choices = [...candidates].map(unit => [unit, friendlyUnitName(unit) ||
                (category === "barrier" && faction.units.barrier.includes(unit) ? templateKinds[buildingKind(category, unit)] : unit)]);
            if (!value) choices.unshift(["", "Choose a building…"]);
            return templateSelect(label, choices, value, change);
        }
        function replaceBuilding(category, unit) {
            const kind = buildingKind(category, unit);
            const fields = {unit, kind, height: templateHeight[kind]};
            if (kind === "wall" && (selected.stage ?? 0) < 1) fields.stage = 1;
            replacementCategory = undefined;
            editSelected(fields);
        }
        function coordinates(event) {
            const box = board.getBoundingClientRect();
            return gridPoint(((event.clientX - box.x - board.clientLeft) / board.clientWidth - 0.5) * templateViewWidth,
                (0.5 - (event.clientY - box.y - board.clientTop) / board.clientHeight) * templateViewWidth);
        }
        function focusBoard(index) {
            (panel.querySelector(`[data-template-slot="${index}"]`) ?? panel.querySelector(".template-board"))?.focus({preventScroll: true});
        }
        function selectSlot(index, event) {
            current.tool = "select";
            clipboardMessage = "";
            replacementCategory = undefined;
            if (event?.ctrlKey || event?.metaKey) {
                if (current.selected.has(index)) current.selected.delete(index);
                else current.selected.add(index);
            } else if (event?.shiftKey) current.selected.add(index);
            else current.selected = new Set(index === undefined ? [] : [index]);
            draw();
            focusBoard(index);
        }
        function reportClipboard(text) {
            clipboardMessage = text;
            feedback.textContent = text;
        }
        function copyBuildings() {
            if (!current.selected.size || pasting) return;
            const slots = [...current.selected].map(index => model.slots[index]);
            templateClipboard = {faction: current.faction, slots};
            clipboardMessage = `Copied ${slots.length} ${slots.length === 1 ? "building" : "buildings"}`;
            draw();
            focusBoard(slotIndex);
        }
        function startPaste() {
            if (pasting || !copied.length) return;
            if (copied.length + model.slots.length > templateSlotLimit) {
                reportClipboard(`This template can hold ${templateSlotLimit} buildings. Remove some buildings or copy a smaller group.`);
                return;
            }
            pasting = true;
            current.tool = "select";
            clipboardMessage = "";
            draw();
            focusBoard();
        }
        function cancelPaste() {
            pasting = false;
            clipboardMessage = "";
            draw();
            focusBoard(slotIndex);
        }
        function translate(slots, right, forward) {
            function offset(axis, delta) {
                const values = slots.map(slot => slot[axis]);
                return Math.max(-templateBounds - Math.min(...values), Math.min(templateBounds - Math.max(...values), delta));
            }
            const dx = offset("right", right), dz = offset("forward", forward);
            return slots.map(slot => ({right: slot.right + dx, forward: slot.forward + dz}));
        }
        let pasteAt = pasting ? gridPoint(copied[0].right + 32, copied[0].forward + 32) : null;
        function pastePreview(point) {
            const positions = translate(copied, point.right - copied[0].right, point.forward - copied[0].forward);
            pasteAt = positions[0];
            const blocked = positions.some(position => model.slots.some(slot => slot.right === position.right && slot.forward === position.forward));
            const entries = copied.map((slot, index) => ({...slot, ...positions[index]}));
            showPreview(entries, blocked);
            return blocked ? null : entries;
        }
        function placePaste(point) {
            const entries = pastePreview(point);
            if (!entries) { reportClipboard("Move the preview to unoccupied grid positions before pasting."); return; }
            pasting = false;
            clipboardMessage = "";
            insertSlots(entries);
            focusBoard(current.selected.values().next().value);
        }
        function movingIndices(index) {
            return current.selected.has(index) ? [...current.selected] : [index];
        }
        function showPreview(entries, blocked = false) {
            ghost.classList.toggle("blocked", blocked);
            ghost.replaceChildren(...entries.map(slot => {
                const preview = element("span", "template-marker", glyph[slot.kind]);
                preview.dataset.kind = slot.kind; placeAt(preview, slot); return preview;
            }));
        }
        function stamp(points) {
            const positions = new Set(model.slots.map(slot => `${slot.right},${slot.forward}`));
            const entries = points.filter(point => !positions.has(`${point.right},${point.forward}`)).map(point => ({
                unit: brushUnit, kind: brushKind, ...point, stage: {gun: 0, teeth: 1, wall: 1, support: 3}[brushKind],
                height: templateHeight[brushKind], optional: ["teeth", "support"].includes(brushKind)
            }));
            if (!entries.length) return;
            if (model.slots.length + entries.length > templateSlotLimit) { message(`This template can hold ${templateSlotLimit} buildings. Draw a shorter row.`, true); return; }
            insertSlots(entries, [entries.at(-1)]);
        }
        let gesture = null;
        function brushPositions(start, end) {
            if (current.tool !== "row") return [end];
            const dx = end.right - start.right, dz = end.forward - start.forward;
            const span = Math.max(Math.abs(dx), Math.abs(dz));
            const points = [start];
            for (let distance = 32; distance <= span; distance += 32) {
                points.push({right: snap(start.right + dx * distance / span), forward: snap(start.forward + dz * distance / span)});
            }
            return points;
        }
        function draggedPositions(event) {
            const {x, y, index, indices, modifiers} = gesture;
            const dx = event.clientX - x, dy = event.clientY - y;
            if (modifiers.ctrlKey || modifiers.metaKey || modifiers.shiftKey || Math.hypot(dx, dy) < 5) return null;
            const slot = model.slots[index];
            const right = snap(slot.right) + snap(dx / board.clientWidth * templateViewWidth);
            const forward = snap(slot.forward) + snap(-dy / board.clientHeight * templateViewWidth);
            return translate(indices.map(i => model.slots[i]), right - slot.right, forward - slot.forward);
        }
        board.addEventListener("pointerdown", event => {
            if (event.button !== 0 || gesture) return;
            const marker = event.target.closest("[data-template-slot]");
            const index = marker ? Number(marker.dataset.templateSlot) : -1;
            const {ctrlKey, metaKey, shiftKey} = event;
            gesture = {pointer: event.pointerId, start: coordinates(event), index, indices: movingIndices(index),
                x: event.clientX, y: event.clientY, modifiers: {ctrlKey, metaKey, shiftKey}};
            board.setPointerCapture(event.pointerId);
        });
        board.addEventListener("pointermove", event => {
            if (pasting) { pastePreview(coordinates(event)); return; }
            if (!gesture && current.tool !== "select" && event.pointerType === "mouse") {
                showPreview(event.target.closest("[data-template-slot]") ? [] : [{...coordinates(event), kind: brushKind}]);
                return;
            }
            if (gesture?.pointer !== event.pointerId) return;
            if (gesture.index >= 0) {
                const positions = draggedPositions(event);
                showPreview(positions?.map((point, i) => ({...point, kind: model.slots[gesture.indices[i]].kind})) ?? []);
            } else if (current.tool !== "select") {
                showPreview(brushPositions(gesture.start, coordinates(event)).map(point => ({...point, kind: brushKind})));
            }
        });
        board.addEventListener("pointerup", event => {
            if (gesture?.pointer !== event.pointerId) return;
            const {start, index, indices, modifiers} = gesture;
            const positions = !pasting && index >= 0 ? draggedPositions(event) : null;
            gesture = null;
            if (pasting) { placePaste(coordinates(event)); return; }
            showPreview([]);
            if (positions) moveSlots(indices, positions, index);
            else if (index >= 0) selectSlot(index, modifiers);
            else if (current.tool !== "select") stamp(brushPositions(start, coordinates(event)));
            else if (!modifiers.shiftKey && !modifiers.ctrlKey && !modifiers.metaKey) selectSlot();
        });
        board.addEventListener("lostpointercapture", event => {
            if (gesture?.pointer !== event.pointerId) return;
            gesture = null;
            if (!pasting) showPreview([]);
        });
        board.addEventListener("pointerleave", () => { if (!gesture && !pasting) showPreview([]); });
        board.addEventListener("keydown", event => {
            const key = event.key.toLowerCase();
            if ((event.ctrlKey || event.metaKey) && key === "c" && current.selected.size && !pasting) {
                event.preventDefault(); copyBuildings();
            } else if ((event.ctrlKey || event.metaKey) && key === "v" && copied.length) {
                event.preventDefault(); startPaste();
            } else if (pasting) {
                const delta = {arrowup: [0, step], arrowdown: [0, -step], arrowleft: [-step, 0], arrowright: [step, 0]}[key];
                if (key === "escape") { event.preventDefault(); cancelPaste(); }
                if (key === "enter") { event.preventDefault(); placePaste(pasteAt); }
                if (delta) {
                    event.preventDefault();
                    pastePreview({right: pasteAt.right + delta[0], forward: pasteAt.forward + delta[1]});
                }
            }
        });
        if (pasting) pastePreview(pasteAt);
        if (!pasting && current.tool !== "select") {
            let right = 96, forward = 128;
            const precise = element("details", "template-precise");
            precise.append(element("summary", "", "Place at exact offsets"), numberField("Place at right offset", right, -320, 320, value => {right = value;}),
                numberField("Place at forward offset", forward, -320, 320, value => {forward = value;}),
                button("Place at offsets", () => stamp([{right, forward}])));
            selection.append(precise);
        }
    }

    function resetSelection() {
        current.selected = new Set([0]);
        pasting = false;
        clipboardMessage = "";
        replacementCategory = undefined;
    }

    function checkbox(label, checked, change) {
        const wrap = element("label", "template-checkbox"), input = element("input");
        input.type = "checkbox"; input.checked = checked;
        input.addEventListener("change", () => change(input.checked));
        wrap.append(input, element("span", "", label)); return wrap;
    }
    function templateSelect(label, options, value, change) {
        const wrap = dropdown(label, options, value, change);
        wrap.querySelector("select").setAttribute("aria-label", label);
        return wrap;
    }
    function numberField(label, value, min, max, change) {
        const [wrap, input] = textInput(label, value);
        input.type = "number"; input.min = min; input.max = max; input.step = "any";
        input.addEventListener("change", () => {
            if (input.value && input.checkValidity()) change(input.valueAsNumber);
            else {input.value = value; message(`Enter a value from ${min} to ${max}.`, true);}
        });
        return wrap;
    }
    draw();
}

function templateClamp(value) { return Math.max(-templateBounds, Math.min(templateBounds, value)); }
