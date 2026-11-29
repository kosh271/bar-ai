"use strict";

window.StudioEditors = (() => {
    function weightShares(weights) {
        const positive = weights.map(weight => Number.isFinite(weight) && weight > 0 ? weight : 0);
        const total = positive.reduce((sum, weight) => sum + weight, 0);
        if (!total) return positive;
        if (Number.isFinite(total)) return positive.map(weight => weight / total * 100);
        const largest = positive.reduce((max, weight) => Math.max(max, weight), 0);
        return weightShares(positive.map(weight => weight / largest));
    }

    const percent = new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1});
    function weightPercent(share) {
        return percent.format(share / 100);
    }

    function placementGeometry(shape, size, yard, [x, z], radius) {
        function bounds(width, depth, centerX = 0, centerZ = 0) {
            return {left: centerX - Math.trunc(width / 2), top: centerZ - Math.trunc(depth / 2), width, depth};
        }
        const building = bounds(...size);
        let spacing = null;
        if (shape === "rectangle") spacing = bounds(size[0] + yard[0], size[1] + yard[1], x, z);
        if (shape === "circle" && radius !== null) spacing = bounds(radius * 2, radius * 2, x, z);
        if (spacing && (spacing.width <= 0 || spacing.depth <= 0)) spacing = null;
        const halfSpan = Math.max(24, Math.abs(x) + 3, Math.abs(z) + 3, ...[building, spacing].filter(Boolean)
            .flatMap(({left, top, width, depth}) => [-left + 3, -top + 3, left + width + 3, top + depth + 3]));
        return {building, spacing, halfSpan};
    }

    function filterUnits(entries, query, faction, role) {
        const search = query.trim().toLowerCase();
        return entries.filter(entry => (!faction || entry.faction === faction) && (!role || entry.role === role) &&
            (entry.id.toLowerCase().includes(search) || entry.name.toLowerCase().includes(search)));
    }

    function unitSearchInput(label) {
        const search = document.createElement("input");
        search.type = "search";
        search.placeholder = "Search by unit name or ID";
        search.setAttribute("aria-label", `Search ${label.toLowerCase()}`);
        return search;
    }

    function moveItem(items, source, destination) {
        const result = items.slice();
        const [item] = result.splice(source, 1);
        result.splice(destination, 0, item);
        return result;
    }

    function orderedRowControls(body, {count, move, remove, disabled = false, canRemove = true, tips = {}}) {
        let draggedRow, markedRow;
        const positions = new WeakMap();
        function clearDropMarker() {
            markedRow?.removeAttribute("data-drop-edge");
            markedRow = null;
        }
        function finishDrag() {
            clearDropMarker();
            draggedRow?.classList.remove("dragging");
            draggedRow = null;
        }
        function dropLocation(event) {
            let row = event.target;
            while (row && row.parentElement !== body) row = row.parentElement;
            if (!row?.classList.contains("build-order-row")) return null;
            const bounds = row.getBoundingClientRect();
            const after = event.clientY >= bounds.top + bounds.height / 2;
            const source = positions.get(draggedRow);
            const boundary = positions.get(row) + Number(after);
            const destination = boundary > source ? boundary - 1 : boundary;
            return {row, after, source, destination};
        }
        body.addEventListener("dragover", event => {
            if (!draggedRow) return;
            clearDropMarker();
            const location = dropLocation(event);
            if (!location || location.source === location.destination) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "move";
            markedRow = location.row;
            markedRow.dataset.dropEdge = location.after ? "after" : "before";
        });
        body.addEventListener("dragleave", event => {
            if (!body.contains(event.relatedTarget)) clearDropMarker();
        });
        body.addEventListener("drop", event => {
            if (!draggedRow) return;
            event.preventDefault();
            const location = dropLocation(event);
            finishDrag();
            if (location && location.source !== location.destination) {
                const {source, destination} = location;
                move(source, destination);
            }
        });

        return (row, index, label) => {
            positions.set(row, index);
            row.classList.add("build-order-row");
            const controls = document.createElement("div");
            controls.className = "build-order-controls";
            const handle = document.createElement("span");
            handle.className = "build-order-drag-handle";
            handle.draggable = !disabled && count > 1;
            if (handle.draggable) {
                window.StudioTips?.set(handle, "Drag to reorder. Use the arrow buttons to do the same with a keyboard.");
            }
            handle.setAttribute("aria-hidden", "true");
            handle.addEventListener("dragstart", event => {
                draggedRow = row;
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("application/x-studio-build-order-row", "");
                const bounds = row.getBoundingClientRect();
                event.dataTransfer.setDragImage(row, event.clientX - bounds.left, event.clientY - bounds.top);
                row.classList.add("dragging");
            });
            handle.addEventListener("dragend", finishDrag);
            controls.append(handle);

            for (const [action, icon, name, handler, unavailable] of [
                ["up", "↑", `Move ${label} up`, () => move(index, index - 1), index === 0],
                ["down", "↓", `Move ${label} down`, () => move(index, index + 1), index === count - 1],
                ["remove", "×", `Remove ${label}`, () => remove(index), !canRemove]
            ]) {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "build-order-button";
                button.textContent = icon;
                button.setAttribute("aria-label", name);
                button.disabled = disabled || unavailable;
                button.addEventListener("click", handler);
                window.StudioTips?.set(button, tips[action] || name);
                controls.append(button);
            }
            return controls;
        };
    }

    function compareFiles(before, after) {
        const left = new Map(before.map(file => [file.path, file.text]));
        const right = new Map(after.map(file => [file.path, file.text]));
        const files = [];
        for (const path of [...new Set([...left.keys(), ...right.keys()])].sort()) {
            const a = left.get(path) ?? null, b = right.get(path) ?? null;
            if (a === b) continue;
            const file = {path, left: a, right: b, kind: a === null ? "added" : b === null ? "removed" : "modified"};
            if (/\.jsonc?$/i.test(path)) {
                try {
                    const config = window.StudioConfig;
                    const oldRoot = a === null ? null : config.parse(a);
                    const newRoot = b === null ? null : config.parse(b);
                    file.changes = jsonChanges(oldRoot, newRoot, a, b);
                    if (!file.changes.length) file.kind = "formatting";
                } catch (error) {
                    file.parseError = error.message;
                }
            }
            files.push(file);
        }
        return files;
    }

    function jsonChanges(oldRoot, newRoot, before, after) {
        const changes = [], config = window.StudioConfig;
        function factoryUnits(root, path) {
            if (path[0] !== "factory" || typeof path[1] !== "string") return [];
            const ids = [path[1]];
            if (/^tier\d+$/.test(path[3]) && Number.isInteger(path[4])) {
                const unit = config.at(root, ["factory", path[1], "unit", path[4]]);
                if (unit?.kind === "string") ids.push(unit.value);
            }
            return ids;
        }
        function visit(left, right, path) {
            if (left?.children && right?.children && left.kind === right.kind) {
                const a = new Map(left.children.map(entry => [entry.key, entry.node]));
                const b = new Map(right.children.map(entry => [entry.key, entry.node]));
                for (const key of new Set([...a.keys(), ...b.keys()])) visit(a.get(key), b.get(key), [...path, key]);
                return;
            }
            if (left && right && left.kind === right.kind && left.value === right.value) return;
            const unitValues = path.includes("unit") ? [left, right].filter(node => node?.kind === "string").map(node => node.value) : [];
            const units = [...new Set([
                ...factoryUnits(oldRoot, path), ...factoryUnits(newRoot, path), ...unitValues,
                ...(path[0] === "behaviour" && typeof path[1] === "string" ? [path[1]] : []),
                ...(path[0] === "build_chain" && typeof path[2] === "string" ? [path[2]] : [])
            ])];
            changes.push({path, units,
                left: left ? before.slice(left.start, left.end) : null,
                right: right ? after.slice(right.start, right.end) : null});
        }
        visit(oldRoot, newRoot, []);
        return changes;
    }

    function lineDiff(before, after) {
        const lines = text => text === null ? [] : text.split(/\r\n|\r|\n/);
        const left = lines(before), right = lines(after), rows = [];
        let i = 0, j = 0;
        function push(kind) {
            const text = kind === "added" ? right[j] : left[i];
            rows.push({left: kind === "added" ? null : ++i, right: kind === "removed" ? null : ++j, text, kind});
        }
        while (i < left.length && j < right.length && left[i] === right[j]) push("context");
        let endLeft = left.length, endRight = right.length;
        while (i < endLeft && j < endRight && left[endLeft - 1] === right[endRight - 1]) {
            endLeft--;
            endRight--;
        }
        const startLeft = i, startRight = j, height = endLeft - i, width = endRight - j;
        // Bound the LCS matrix so very large rewrites still render as a replacement.
        if (height && width && height * width <= 1_000_000) {
            const stride = width + 1, lengths = new Uint32Array((height + 1) * stride);
            for (let a = height - 1; a >= 0; a--) {
                for (let b = width - 1; b >= 0; b--) {
                    const index = a * stride + b;
                    lengths[index] = left[startLeft + a] === right[startRight + b]
                        ? 1 + lengths[index + stride + 1]
                        : Math.max(lengths[index + stride], lengths[index + 1]);
                }
            }
            while (i < endLeft && j < endRight) {
                const index = (i - startLeft) * stride + j - startRight;
                if (left[i] === right[j]) push("context");
                else push(lengths[index + stride] >= lengths[index + 1] ? "removed" : "added");
            }
        }
        while (i < endLeft) push("removed");
        while (j < endRight) push("added");
        while (i < left.length) push("context");
        const included = new Uint8Array(rows.length);
        rows.forEach((row, index) => {
            if (row.kind !== "context") included.fill(1, Math.max(0, index - 3), index + 4);
        });
        const visible = [];
        rows.forEach((row, index) => {
            if (!included[index]) return;
            if (visible.length && !included[index - 1]) visible.push({kind: "hunk"});
            visible.push(row);
        });
        return visible;
    }

    return {weightShares, weightPercent, placementGeometry, filterUnits, unitSearchInput, moveItem, orderedRowControls, compareFiles, lineDiff};
})();
