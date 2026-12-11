"use strict";

const gridCollator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
const gridRowData = new WeakMap();

function gridData(row, values, search = "") {
    gridRowData.set(row, {values, search});
}

function gridCombined(sides, key) {
    const values = [sides?.[0]?.[key], sides?.[1]?.[key]];
    return values.every(Number.isFinite) ? values[0] + values[1] : null;
}

function gridMatches(value, query) {
    const text = value.toLocaleLowerCase();
    return query.trim().toLocaleLowerCase().split(/\s+/).every(term => text.includes(term));
}

function gridCompare(a, b, descending = false) {
    if (a == null || b == null) return Number(a == null) - Number(b == null);
    const order = typeof a === "number" && typeof b === "number"
        ? a - b : gridCollator.compare(String(a), String(b));
    return descending ? -order : order;
}

function gridFilter(name, state, update) {
    const toolbar = element("div", "data-grid-toolbar");
    const label = element("label", "data-grid-filter", "Filter rows");
    const input = element("input");
    input.type = "search";
    input.setAttribute("aria-label", `Filter ${name}`);
    input.value = state.query || "";
    input.addEventListener("input", () => {
        state.query = input.value;
        update();
    });
    label.append(input);
    const count = element("span", "muted data-grid-count");
    count.setAttribute("role", "status");
    toolbar.append(label, count);
    return {toolbar, showCount(visible, total) {
        const text = visible === total ? "" : visible ? `${visible} of ${total} rows` : "No matching rows";
        if (count.textContent !== text) count.textContent = text;
    }};
}

function gridCellText(cell) {
    const values = [...cell.querySelectorAll("input:not([type=checkbox]), select, textarea")]
        .filter(input => !input.closest("[popover]"))
        .map(input => input.selectedOptions?.[0]?.textContent ?? input.value);
    const parts = [...cell.childNodes].map(node => String(node.textContent || "").trim());
    return [...parts, ...values].filter(Boolean).join(" ");
}

function gridCellValue(cell) {
    const input = cell.querySelector("input[type=number]");
    if (input) return Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
    const text = gridCellText(cell).trim();
    if (!text || text === "—") return null;
    const number = text.replace(/,(?=\d{3}(?:\D|$))/g, "").match(/^([+-]?\d+(?:\.\d+)?)([%ks]?)$/i);
    if (number) return Number(number[1]) * (number[2].toLowerCase() === "k" ? 1000 : 1);
    if (/^\d+(?::\d{2}){1,2}$/.test(text)) {
        return text.split(":").reduce((seconds, part) => seconds * 60 + Number(part), 0);
    }
    return text;
}

function gridTable(table, wrap, name, options = {}) {
    const body = table.tBodies[0];
    const original = [...body.rows];
    const source = options.rows || (() => original);
    const isData = options.isData || (() => true);
    const state = options.state || {};
    const shell = element("div", "data-grid");
    const filter = gridFilter(name, state, update);
    shell.append(filter.toolbar, wrap);
    const columns = Array.from(table.tHead.rows[0].cells, (header, index) => {
        const label = header.textContent;
        if (!label || options.actions?.includes(index)) return null;
        header.scope = "col";
        const sort = element("button", "data-grid-sort", label);
        sort.type = "button";
        sort.setAttribute("aria-label", `Sort by ${label}`);
        const mark = element("span", "data-grid-sort-mark");
        mark.setAttribute("aria-hidden", "true");
        sort.append(mark);
        sort.addEventListener("click", () => {
            if (state.column !== index) {
                state.column = index;
                state.descending = false;
            } else if (!state.descending) {
                state.descending = true;
            } else {
                state.column = undefined;
            }
            update();
        });
        return {header, label, sort, mark};
    });
    function update() {
        const all = source();
        const data = all.filter(isData);
        const enabled = data.length > 3;
        const sorted = enabled && columns[state.column];
        const canFilter = enabled && options.filter !== false;
        const query = canFilter ? state.query || "" : "";
        filter.toolbar.hidden = !canFilter;
        columns.forEach((column, index) => {
            if (!column) return;
            const {header, label, sort, mark} = column;
            if (enabled && sort.parentNode !== header) header.replaceChildren(sort);
            if (!enabled && sort.parentNode === header) header.textContent = label;
            const direction = sorted && index === state.column
                ? state.descending ? "descending" : "ascending" : "";
            if (direction) header.setAttribute("aria-sort", direction);
            else header.removeAttribute("aria-sort");
            mark.textContent = direction ? direction === "ascending" ? "↑" : "↓" : "↕";
        });
        const order = sorted ? [...all.filter(row => !isData(row)), ...data.map(row => {
            const values = gridRowData.get(row)?.values;
            const index = state.column;
            return {row, value: values && index in values ? values[index] : gridCellValue(row.cells[index])};
        }).sort((a, b) => gridCompare(a.value, b.value, state.descending)).map(({row}) => row)] : all;
        let total = 0, visible = 0;
        for (const row of all) {
            if (!isData(row)) {
                if (options.hideSeparators) row.hidden = Boolean(query || sorted);
                continue;
            }
            const eligible = options.eligible?.(row) ?? true;
            const matches = !query.trim() || gridMatches(options.searchText?.(row) ??
                ([...row.cells].map(gridCellText).join(" ") + " " + (gridRowData.get(row)?.search || "")), query);
            row.hidden = !eligible || !matches;
            if (eligible) total++;
            if (!row.hidden) visible++;
            options.follows?.(row)?.classList.toggle("data-grid-filtered", row.hidden);
            if (row.hidden) options.onHide?.(row);
        }
        const layout = options.follows ? order.flatMap(row => [row, options.follows(row)]) : order;
        let next = null;
        for (let i = layout.length - 1; i >= 0; i--) {
            const row = layout[i];
            if (row.nextSibling !== next || row.parentNode !== body) {
                if (body.moveBefore && body.isConnected && row.parentNode === body) body.moveBefore(row, next);
                else body.insertBefore(row, next);
            }
            next = row;
        }
        filter.showCount(visible, total);
    }
    update();
    return {shell, update};
}
