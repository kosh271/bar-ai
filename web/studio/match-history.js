"use strict";

(() => {
    const WINNER_RE = /(?:Winner:\s*side|\bTeam)\s*([12])\b/i;
    const NOISY_OUTCOME_PREFIXES = ["Smoke test passed", "Smoke test skipped"];

    function formatPlayerLabel(player) {
        const shortName = String(player?.short_name || player?.name || "").trim();
        const profile = String(player?.profile || "").trim();
        if (shortName && profile) return `${shortName}/${profile}`;
        return shortName || profile || "Unknown";
    }

    function formatPlayerFull(player) {
        const label = formatPlayerLabel(player);
        const faction = String(player?.faction || "").trim();
        return faction ? `${label} (${faction})` : label;
    }

    function summarizeTeam(players) {
        const list = Array.isArray(players) ? players : [];
        if (!list.length) {
            return {count: 0, groups: [], compact: "—", full: "—"};
        }
        const groups = [];
        const byLabel = new Map();
        for (const player of list) {
            const label = formatPlayerLabel(player);
            const faction = String(player?.faction || "").trim();
            let group = byLabel.get(label);
            if (!group) {
                group = {label, count: 0, factions: []};
                byLabel.set(label, group);
                groups.push(group);
            }
            group.count += 1;
            if (faction) group.factions.push(faction);
        }
        const formatGroup = group => group.count > 1 ? `${group.count}× ${group.label}` : group.label;
        let compact;
        if (groups.length <= 2) {
            compact = groups.map(formatGroup).join(", ");
        } else {
            const remaining = list.length - groups[0].count;
            compact = `${formatGroup(groups[0])} +${remaining} more`;
        }
        const full = list.map(formatPlayerFull).join(", ");
        return {count: list.length, groups, compact, full};
    }

    function summarizeMatchup(entry) {
        const players = Array.isArray(entry?.players) ? entry.players : [];
        const team1Players = players.filter(p => p?.ally === 0);
        const team2Players = players.filter(p => p?.ally === 1);
        const otherPlayers = players.filter(p => p?.ally !== 0 && p?.ally !== 1);
        const team1 = summarizeTeam(team1Players);
        const team2 = summarizeTeam(team2Players);
        const format = team1.count && team2.count ? `${team1.count}v${team2.count}` : "";
        const hasDetails = Boolean(
            players.length ||
            entry?.start_options ||
            entry?.sweep_source?.project ||
            entry?.summary ||
            (Array.isArray(entry?.projects) && entry.projects.length) ||
            (Array.isArray(entry?.series?.games) && entry.series.games.length)
        );
        const sortText = (team1.count || team2.count) ? `${team1.compact} vs ${team2.compact}` : "—";
        const searchParts = [];
        if (format) searchParts.push(format);
        for (const p of players) {
            if (p?.short_name) searchParts.push(String(p.short_name));
            if (p?.name && p.name !== p.short_name) searchParts.push(String(p.name));
            if (p?.profile) searchParts.push(String(p.profile));
            if (p?.faction) searchParts.push(String(p.faction));
            if (p?.version) searchParts.push(String(p.version));
        }
        if (entry?.sweep_source?.project) searchParts.push(String(entry.sweep_source.project));
        if (entry?.sweep_source?.profile) searchParts.push(String(entry.sweep_source.profile));
        return {
            team1,
            team2,
            team1Players,
            team2Players,
            otherPlayers,
            format,
            hasDetails,
            sortText,
            searchText: searchParts.join(" "),
        };
    }

    function isNoisyOutcome(text) {
        return NOISY_OUTCOME_PREFIXES.some(prefix => text.startsWith(prefix));
    }

    function detectWinnerTeam(entry) {
        if (entry?.winner_side === 1 || entry?.winner_side === 2) {
            return entry.winner_side;
        }
        const raw = String(entry?.outcome || "").trim();
        if (raw === "side1") return 1;
        if (raw === "side2") return 2;
        const outcomeMatch = raw.match(WINNER_RE);
        if (outcomeMatch) return Number(outcomeMatch[1]);
        const summary = String(entry?.summary || "");
        const summaryMatch = summary.match(/Winner:\s*side\s*([12])\b/i);
        if (summaryMatch) return Number(summaryMatch[1]);
        return null;
    }

    function summarizeSeriesOutcome(entry) {
        const series = entry.series || {};
        const s1 = Number(series.side1_wins) || 0;
        const s2 = Number(series.side2_wins) || 0;
        const draws = Number(series.draws) || 0;
        const timeouts = Number(series.timeouts) || 0;
        const failures = Number(series.failures) || 0;
        const completed = Number(series.completed_games) || 0;
        const total = Number(series.total_games) || 0;

        const tallyParts = [`Series ${s1}–${s2}`];
        if (total) tallyParts[0] += ` (${completed}/${total})`;
        if (draws > 0) tallyParts.push(`${draws}D`);
        if (timeouts > 0) tallyParts.push(`${timeouts}T`);
        if (failures > 0) tallyParts.push(`${failures}F`);
        const sublabel = tallyParts.join(" · ");

        const titleParts = [
            `Team 1: ${s1}W`,
            `Team 2: ${s2}W`,
            `Draws: ${draws}`,
            `Timeouts: ${timeouts}`,
            `Failures: ${failures}`,
        ];
        if (series.swap_sides) titleParts.push("Sides swapped");
        const title = titleParts.join(" · ");

        if (entry.state === "cancelled") {
            return {label: "Cancelled", sublabel, tone: "neutral", winnerTeam: null, sortValue: "Cancelled", title};
        }
        if (s1 > s2) {
            return {label: "Team 1 won", sublabel, tone: "team1", winnerTeam: 1, sortValue: "Team 1 won", title};
        }
        if (s2 > s1) {
            return {label: "Team 2 won", sublabel, tone: "team2", winnerTeam: 2, sortValue: "Team 2 won", title};
        }
        if (s1 > 0 && s1 === s2) {
            return {label: "Tied", sublabel, tone: "draw", winnerTeam: null, sortValue: "Tied", title};
        }
        if (entry.state === "failed" || failures > 0) {
            return {label: "Failed", sublabel, tone: "error", winnerTeam: null, sortValue: "Failed", title};
        }
        if (draws > 0) {
            return {label: "Draw", sublabel, tone: "draw", winnerTeam: null, sortValue: "Draw", title};
        }
        if (timeouts > 0) {
            return {label: "Timeout", sublabel, tone: "warn", winnerTeam: null, sortValue: "Timeout", title};
        }
        return {label: "No winner", sublabel, tone: "neutral", winnerTeam: null, sortValue: "No winner", title};
    }

    function summarizeOutcome(entry) {
        if (entry?.kind === "series" && entry?.series) {
            return summarizeSeriesOutcome(entry);
        }
        const raw = String(entry?.outcome || "").trim();
        const summary = String(entry?.summary || "");
        const summaryLines = summary.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
        const winnerTeam = detectWinnerTeam(entry);

        if (winnerTeam === 1) {
            return {label: "Team 1 won", sublabel: "", tone: "team1", winnerTeam: 1, sortValue: "Team 1 won", title: ""};
        }
        if (winnerTeam === 2) {
            return {label: "Team 2 won", sublabel: "", tone: "team2", winnerTeam: 2, sortValue: "Team 2 won", title: ""};
        }
        if (raw.toLowerCase() === "draw" || raw.toLowerCase() === "draw." || summaryLines.includes("Draw.")) {
            return {label: "Draw", sublabel: "", tone: "draw", winnerTeam: null, sortValue: "Draw", title: ""};
        }
        if (raw.toLowerCase() === "cancelled" || entry?.state === "cancelled" || summary.includes("Stopped by user")) {
            return {label: "Cancelled", sublabel: "", tone: "neutral", winnerTeam: null, sortValue: "Cancelled", title: ""};
        }
        if (/smoke test failed/i.test(raw) || summary.includes("Smoke test failed")) {
            return {
                label: "Smoke test failed", sublabel: "", tone: "error", winnerTeam: null,
                sortValue: "Smoke test failed", title: raw && !isNoisyOutcome(raw) ? raw : "",
            };
        }
        if (/^timeout$/i.test(raw) || /time limit reached/i.test(raw) || /time limit reached/i.test(summary) || summary.includes("real-time deadline")) {
            const isWall = /^timeout$/i.test(raw) || summary.includes("real-time deadline") || (entry?.state === "failed" && /timeout/i.test(raw));
            const title = /time limit reached/i.test(raw) ? raw : "";
            return {
                label: "Timeout",
                sublabel: isWall ? "Wall deadline" : "",
                tone: "warn",
                winnerTeam: null,
                sortValue: "Timeout",
                title,
            };
        }
        if (entry?.state === "failed" || /^failed\.?$/i.test(raw)) {
            const firstMeaningful = summaryLines.find(line => !isNoisyOutcome(line) && !line.startsWith("Smoke logs:")) || "";
            const title = (raw && !isNoisyOutcome(raw) && !/^failed\.?$/i.test(raw)) ? raw : firstMeaningful;
            return {label: "Failed", sublabel: "", tone: "error", winnerTeam: null, sortValue: "Failed", title};
        }
        if (raw && !isNoisyOutcome(raw)) {
            return {label: raw, sublabel: "", tone: "neutral", winnerTeam: null, sortValue: raw, title: ""};
        }
        return {label: "Completed", sublabel: "", tone: "neutral", winnerTeam: null, sortValue: "Completed", title: ""};
    }

    function formatSeriesGameOutcome(outcome) {
        if (outcome === "side1") return "Team 1 won";
        if (outcome === "side2") return "Team 2 won";
        if (outcome === "draw") return "Draw";
        if (outcome === "timeout") return "Timeout";
        if (outcome === "cancelled") return "Cancelled";
        if (outcome === "failed") return "Failed";
        return String(outcome || "—");
    }

    window.StudioMatchHistory = {
        formatPlayerLabel,
        formatPlayerFull,
        summarizeTeam,
        summarizeMatchup,
        summarizeOutcome,
        formatSeriesGameOutcome,
    };
})();
