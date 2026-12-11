"use strict";

const playedGameDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
const playedGameValue = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1});
const playedGameRatio = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
const playedGameFilters = {query: "", mode: "", offset: 0};

function playedGameQuotient(numerator, denominator) {
    return Number.isFinite(numerator) && Number.isFinite(denominator) && denominator > 0
        ? numerator / denominator : null;
}

function playedGameMode(game) {
    return game.mode === "pvp" ? "Human vs human" : "Human vs AI";
}

function playedGameGrid(name, headers, rows, options) {
    const wrap = element("div", "table-wrap"), table = element("table");
    const head = table.createTHead().insertRow(), body = table.createTBody();
    table.setAttribute("aria-label", name);
    for (const label of headers) {
        const th = element("th", "", label);
        th.scope = "col";
        head.append(th);
    }
    body.append(...rows);
    wrap.append(table);
    return gridTable(table, wrap, name, options).shell;
}

function playedGameStatTable(game, title, columns, showResult = false) {
    const rows = game.teams.map(team => {
        const row = element("tr"), slot = element("td", "", [...team.players, ...team.bots].join(" + "));
        if (team.faction) slot.append(element("div", "muted", team.faction));
        const side = element("td", "", String(team.ally_team + 1));
        if (showResult && game.winners?.includes(team.ally_team)) side.append(element("div", "muted", "Winner"));
        row.append(side, slot);
        const stats = team.stats || {};
        const values = {0: team.ally_team + 1};
        columns.forEach(([label, field], index) => {
            const ratio = typeof field === "function";
            const value = ratio ? field(stats) : stats[field];
            const cell = element("td", "played-game-number", Number.isFinite(value)
                ? ratio ? playedGameRatio.format(value) : playedGameValue.format(value) : "—");
            if (label === "Damage exchange" && Number.isFinite(value)) cell.textContent += "×";
            values[index + 2] = value ?? null;
            row.append(cell);
        });
        gridData(row, values);
        return row;
    });
    return playedGameGrid(title, ["Side", "Team slot", ...columns.map(([caption]) => caption)], rows);
}

async function showPlayedGame(replay) {
    const content = element("div", "played-game-details");
    content.append(element("p", "muted", "Reading replay…"));
    showDialog(replay.map, content);
    try {
        const {game} = await api("/api/replays/details?" + new URLSearchParams({file: replay.filename}));
        if (!content.isConnected || !$("dialog").open) return;
        const timing = game.game_seconds == null ? "" : ` · ${trackerClock(game.game_seconds)} game time`;
        const winners = game.winners?.length
            ? `Side ${game.winners.map(side => side + 1).join(" & ")} won`
            : "No winner recorded";
        content.replaceChildren(element("p", "muted",
            `${playedGameDate.format(game.timestamp * 1000)} · ${playedGameMode(game)}${timing}`));
        if (game.game) content.append(element("p", "muted", game.game));
        if (game.winners !== null) content.append(element("p", "", winners));
        if (!game.has_stats) {
            content.append(notice("Team statistics are unavailable in this replay."),
                playedGameStatTable(game, "Roster", []));
        } else {
            const sampleTimes = game.teams.map(team => team.sample_seconds).filter(Number.isFinite);
            const start = trackerClock(Math.min(...sampleTimes)), end = trackerClock(Math.max(...sampleTimes));
            const recordedAt = start === end ? end : `${start}–${end}`;
            content.append(element("p", "muted", `Last recorded team totals at ${recordedAt}. Shared team slots have one row.`),
                element("h3", "", "Damage and units"),
                element("p", "muted", "Damage exchange divides damage dealt by damage received. Damage per metal divides damage dealt by all metal spent."),
                playedGameStatTable(game, "Damage and units", [
                    ["Damage dealt", "damage_dealt"], ["Damage received", "damage_received"],
                    ["Damage exchange", stats => playedGameQuotient(stats.damage_dealt, stats.damage_received)],
                    ["Damage per metal", stats => playedGameQuotient(stats.damage_dealt, stats.metal_used)],
                    ["Units killed", "units_killed"], ["Units lost", "units_died"]
                ], true));
            for (const [label, field] of [["Metal", "metal"], ["Energy", "energy"]]) {
                content.append(element("h3", "", label), playedGameStatTable(game, label, [
                    ["Produced", `${field}_produced`], ["Spent", `${field}_used`], ["Overflow", `${field}_excess`],
                    ["Sent to allies", `${field}_sent`], ["Received from allies", `${field}_received`]
                ]));
            }
        }
        content.append(element("p", "path", game.filename));
    } catch (error) {
        content.replaceChildren(notice(errorText(error), true));
    }
}

function playedGameHistoryTable(games, grid) {
    const rows = games.map(game => {
        const row = element("tr"), totalHumans = game.sides.reduce((total, side) => total + side.players.length, 0);
        const matchup = element("td", "", playedGameMode(game));
        const playerCount = `${totalHumans} ${totalHumans === 1 ? "player" : "players"}`;
        matchup.append(element("div", "muted", `${playerCount} · ${game.sides.length} sides`));
        const stats = element("td");
        const label = game.has_stats ? "View stats" : "View roster";
        const open = button(label, () => showPlayedGame(game), "action", "");
        open.dataset.replayFile = game.filename;
        open.setAttribute("aria-label", `${label} for ${game.map}`);
        stats.append(open);
        row.append(element("td", "", playedGameDate.format(game.timestamp * 1000)), element("td", "", game.map),
            matchup, element("td", "", trackerClock(game.game_seconds)), stats);
        gridData(row, {0: game.timestamp, 3: game.game_seconds},
            game.sides.flatMap(side => [...side.players, ...side.bots]).join(" "));
        return row;
    });
    return playedGameGrid("replays on this page", ["Played", "Map", "Matchup", "Game time", "Replay"], rows,
        {actions: [4], filter: false, state: grid});
}

function playedGamesView(target) {
    const panel = element("section", "panel"), body = element("div");
    const status = element("p", "muted");
    const filterRow = element("div", "row played-game-filters"), searchLabel = element("label", "field grow", "Map, player, or AI");
    const search = element("input");
    search.type = "search";
    search.maxLength = 256;
    search.value = playedGameFilters.query;
    searchLabel.append(search);
    let debounce, request = 0, snapshot = "", nextOffset = null, loading = false;
    const grid = {};
    const mode = dropdown("Match type", [["", "All games"], ["pvp", "Human vs human"], ["vs-ai", "Human vs AI"]],
        playedGameFilters.mode, value => {
            playedGameFilters.mode = value;
            clearTimeout(debounce);
            load(0);
        });
    search.addEventListener("input", () => {
        playedGameFilters.query = search.value;
        clearTimeout(debounce);
        debounce = setTimeout(() => load(0), 250);
    });
    const refresh = button("Refresh replays", () => {
        clearTimeout(debounce);
        load(0);
    });
    filterRow.append(searchLabel, mode, refresh);
    const pagination = historyPagination("played-games-pagination", () => playedGameFilters.offset, () => nextOffset, load);
    panel.append(filterRow, status, body, pagination);
    target.append(panel);
    status.textContent = "Reading BAR replays…";
    load(playedGameFilters.offset);
    setTimeout(poll, 10_000);

    async function poll() {
        if (!panel.isConnected) return;
        if (!document.hidden && !loading && !$("dialog").open) {
            await load(playedGameFilters.offset);
        }
        setTimeout(poll, 10_000);
    }

    async function load(offset) {
        if (!panel.isConnected) return;
        const sequence = ++request;
        loading = true;
        const {query, mode} = playedGameFilters;
        try {
            const result = await api("/api/replays?" + new URLSearchParams({offset, limit: 25, query, mode}));
            if (!panel.isConnected || sequence !== request || playedGameFilters.query !== query) return;
            if (!result.games.length && offset > 0) return load(0);
            const signature = JSON.stringify([offset, result]);
            if (signature === snapshot) return;
            snapshot = signature;
            const {games, total, skipped, source} = result;
            const active = body.contains(document.activeElement) ? document.activeElement : null;
            playedGameFilters.offset = offset;
            nextOffset = result.next_offset ?? null;
            status.textContent = source === "ready"
                ? `${total} ${total === 1 ? "replay" : "replays"}${skipped ? ` · ${skipped} unreadable` : ""}` : "";
            if (source === "unconfigured") {
                body.replaceChildren(notice("Choose a BAR installation to find your replays."),
                    button("Choose BAR installation", () => navigate("manage")));
            } else if (source === "missing") {
                body.replaceChildren(notice("This installation has no demos folder yet. BAR saves replays there after you play."));
            } else if (games.length) {
                body.replaceChildren(playedGameHistoryTable(games, grid));
            } else {
                body.replaceChildren(notice(query.trim() || mode ? "No replays match these filters."
                    : "No played games with human participants were found."));
            }
            pagination.update();
            if (active) {
                const key = active.dataset.replayFile;
                const label = active.getAttribute("aria-label");
                const replacement = [...body.querySelectorAll("button")].find(item => key
                    ? item.dataset.replayFile === key : label && item.getAttribute("aria-label") === label);
                (replacement || refresh).focus({preventScroll: true});
            }
        } catch (error) {
            if (!panel.isConnected || sequence !== request) return;
            snapshot = "";
            status.textContent = "";
            body.replaceChildren(notice(`Cannot read BAR replays. ${errorText(error)}`, true));
            nextOffset = null;
            pagination.update();
        } finally {
            if (sequence === request) loading = false;
        }
    }
}
