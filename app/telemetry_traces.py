"""Structured trace loader, match/series diagnostics, and live TCP bridge for AI telemetry."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

SKIP_DIR_PARTS = {"x86_64-pc-windows-msvc", "debug", "release", "doc", ".git", "__pycache__"}
MAX_RING_LINES = 25000
STALE_SESSION_TTL_SECONDS = 300.0


class TracePathError(ValueError):
    """Raised when a trace identifier or path fails safety validation."""


class LiveSessionError(ValueError):
    """Raised when a live trace session or port request is invalid."""


def default_live_dir() -> Path:
    override = os.environ.get("TELEMETRY_TRACE_LIVE_DIR", "").strip()
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "Telemetry" / "live"
    return Path(tempfile.gettempdir()) / "telemetry-live"


def default_local_traces_dir() -> Path:
    override = os.environ.get("TELEMETRY_TRACE_LOCAL_DIR", "").strip()
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "Telemetry" / "traces"
    return Path(tempfile.gettempdir()) / "telemetry-traces"


_GENERIC_TRACE_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]*-ai.*\.jsonl$", re.IGNORECASE)
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9._-]+")


def normalize_ai_slug(value: str) -> str:
    """Normalize an AI project key, short name, or display name into a trace filename prefix."""
    cleaned = _SLUG_INVALID_RE.sub("-", (value or "").strip().lower()).strip("-")
    return cleaned


def _normalize_prefixes(values: set[str] | None) -> set[str] | None:
    if values is None:
        return None
    normalized = {slug for item in values if (slug := normalize_ai_slug(item))}
    return normalized or None


def _is_trace_file(path: Path, prefixes: set[str] | None = None) -> bool:
    name = path.name
    if not _GENERIC_TRACE_NAME.fullmatch(name):
        return False
    if prefixes is None:
        return True
    lower = name.lower()
    return any(lower.startswith(f"{prefix}-ai") for prefix in prefixes)


def parse_ndjson_lines(lines: list[str] | Any) -> dict[str, Any]:
    """Parse AI telemetry NDJSON lines into structured buckets, tolerating a truncated tail."""
    init: dict[str, Any] = {}
    map_survey: dict[str, Any] = {}
    snapshots: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    work_events: list[dict[str, Any]] = []
    logs: list[dict[str, Any]] = []

    for raw in lines:
        text = raw.strip()
        if not text:
            continue
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            # Tolerate an in-flight partial final line when tailing a live file.
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("kind")
        if kind == "init" and not init:
            init = event
        elif kind == "map_survey" and not map_survey:
            map_survey = event
        elif kind == "snapshot":
            snapshots.append(event)
        elif kind == "decision":
            decisions.append(event)
        elif kind == "order":
            orders.append(event)
        elif kind == "work_event":
            work_events.append(event)
        elif kind == "log":
            logs.append(event)

    snapshots.sort(key=lambda item: (int(item.get("frame", 0)), int(item.get("seq", 0))))
    parsed = {
        "init": init,
        "map_survey": map_survey,
        "snapshots": snapshots,
        "decisions": decisions,
        "orders": orders,
        "work_events": work_events,
        "logs": logs,
    }
    parsed["diagnostics"] = analyze_trace(parsed)
    return parsed


def load_trace(path: Path) -> dict[str, Any]:
    """Load and analyze an AI telemetry NDJSON trace file from disk."""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return parse_ndjson_lines(handle)


def _builder_metrics(snapshots: list[dict[str, Any]], work_events: list[dict[str, Any]]) -> dict[str, Any]:
    builder_seconds = 0
    busy_seconds = 0
    idle_seconds = 0
    resting_seconds = 0
    for snap in snapshots:
        active_builders = {
            item.get("builder_id")
            for item in snap.get("work", [])
            if not item.get("queued", False)
        }
        resting_ids = {
            item.get("unit_id")
            for item in snap.get("cooldowns", {}).get("resting", [])
        }
        for unit in snap.get("units", []):
            if unit.get("ready") and unit.get("role") in {"constructor", "advanced_constructor"}:
                uid = unit.get("id")
                builder_seconds += 1
                if uid in active_builders:
                    busy_seconds += 1
                else:
                    idle_seconds += 1
                if uid in resting_ids:
                    resting_seconds += 1

    started = sum(1 for ev in work_events if ev.get("event") == "started")
    completed = sum(1 for ev in work_events if ev.get("event") == "completed")
    interrupted = [ev for ev in work_events if ev.get("event") == "interrupted"]
    by_reason = Counter(str(ev.get("reason") or "unknown") for ev in interrupted)
    by_task = Counter(str(ev.get("task") or "unknown") for ev in interrupted)
    uptime_pct = round(100.0 * busy_seconds / builder_seconds, 1) if builder_seconds else 0.0
    return {
        "builder_seconds": builder_seconds,
        "busy_seconds": busy_seconds,
        "idle_seconds": idle_seconds,
        "resting_seconds": resting_seconds,
        "uptime_pct": uptime_pct,
        "started": started,
        "completed": completed,
        "interrupted": len(interrupted),
        "interruptions_by_reason": dict(by_reason),
        "interruptions_by_task": dict(by_task),
    }


def _defense_metrics(decisions: list[dict[str, Any]], work_events: list[dict[str, Any]]) -> dict[str, Any]:
    evaluations = 0
    sites_evaluated = 0
    sites_eligible = 0
    worth_rejected = 0
    budget_vetoes = 0
    placement_vetoes = 0
    plans_ordered = 0
    for dec in decisions:
        perceptrons = dec.get("perceptrons") or []
        worth_eval = next((p for p in perceptrons if p.get("model") == "defense.worth"), None)
        tmpl_eval = next((p for p in perceptrons if p.get("model") == "defense.template"), None)
        if dec.get("category") != "defense" and worth_eval is None:
            continue
        evaluations += 1
        if worth_eval:
            cands = worth_eval.get("candidates") or []
            sites_evaluated += len(cands)
            eligible = sum(1 for c in cands if c.get("accepted"))
            sites_eligible += eligible
            if cands and eligible == 0:
                worth_rejected += 1
        if tmpl_eval:
            for cand in tmpl_eval.get("candidates") or []:
                note = str(cand.get("note") or "")
                if "over resource budget" in note or "over spend cap" in note:
                    budget_vetoes += 1
                elif "placement failed" in note:
                    placement_vetoes += 1
        if dec.get("category") == "defense" and dec.get("outcome") == "accepted":
            plans_ordered += 1

    defense_work = [ev for ev in work_events if ev.get("task") == "Defense"]
    return {
        "evaluations": evaluations,
        "sites_evaluated": sites_evaluated,
        "sites_eligible": sites_eligible,
        "worth_rejected": worth_rejected,
        "budget_vetoes": budget_vetoes,
        "placement_vetoes": placement_vetoes,
        "plans_ordered": plans_ordered,
        "slots_started": sum(1 for ev in defense_work if ev.get("event") == "started"),
        "slots_completed": sum(1 for ev in defense_work if ev.get("event") == "completed"),
        "slots_interrupted": sum(1 for ev in defense_work if ev.get("event") == "interrupted"),
    }


def _economy_metrics(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    low_power_seconds = 0
    metal_low_seconds = 0
    energy_spill_seconds = 0
    metal_incomes: list[float] = []
    energy_incomes: list[float] = []
    first_t2_frame: int | None = None
    air_started_frame: int | None = None

    for snap in snapshots:
        frame = int(snap.get("frame", 0))
        econ = snap.get("economy") or {}
        strat = snap.get("strategy") or {}
        if econ.get("low_power"):
            low_power_seconds += 1
        if float(econ.get("metal", 0.0)) < 55.0:
            metal_low_seconds += 1
        e_cap = float(econ.get("energy_capacity", 0.0))
        if e_cap > 0.0 and float(econ.get("energy", 0.0)) > 0.85 * e_cap:
            energy_spill_seconds += 1
        metal_incomes.append(float(econ.get("metal_income", 0.0)))
        energy_incomes.append(float(econ.get("energy_income", 0.0)))

        if first_t2_frame is None:
            has_t2_unit = any(u.get("role") == "tech_factory" for u in snap.get("units", []))
            has_t2_work = any(w.get("task") == "Tech" for w in snap.get("work", []))
            if has_t2_unit or has_t2_work:
                first_t2_frame = frame
        if air_started_frame is None and strat.get("air_started"):
            air_started_frame = frame

    return {
        "snapshot_count": len(snapshots),
        "low_power_seconds": low_power_seconds,
        "metal_low_seconds": metal_low_seconds,
        "energy_spill_seconds": energy_spill_seconds,
        "peak_metal_income": round(max(metal_incomes, default=0.0), 2),
        "mean_metal_income": round(sum(metal_incomes) / len(metal_incomes), 2) if metal_incomes else 0.0,
        "peak_energy_income": round(max(energy_incomes, default=0.0), 1),
        "first_t2_frame": first_t2_frame,
        "air_started_frame": air_started_frame,
    }


def _squad_metrics(snapshots: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> dict[str, Any]:
    squad_seconds = 0
    mode_counts: Counter[str] = Counter()
    peak_enemy_eco = 0
    for snap in snapshots:
        squads = snap.get("squads") or []
        squad_seconds += len(squads)
        for squad in squads:
            mode_counts[str(squad.get("mode") or "idle")] += 1
        peak_enemy_eco = max(peak_enemy_eco, len(snap.get("enemy_economy") or []))
    missions = sum(1 for dec in decisions if dec.get("category") == "squad_target")
    return {
        "squad_seconds": squad_seconds,
        "mode_counts": dict(mode_counts),
        "missions_assigned": missions,
        "peak_enemy_economy": peak_enemy_eco,
    }


def _facing_vec(facing: int) -> tuple[float, float]:
    if facing == 0:
        return (0.0, 1.0)
    if facing == 1:
        return (1.0, 0.0)
    if facing == 2:
        return (0.0, -1.0)
    return (-1.0, 0.0)


def _dist2d(a: list[float] | tuple[float, float], b: list[float] | tuple[float, float]) -> float:
    return ((float(a[0]) - float(b[0])) ** 2 + (float(a[1]) - float(b[1])) ** 2) ** 0.5


def _combat_and_process_metrics(
    snapshots: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    init: dict[str, Any] | None = None,
) -> dict[str, Any]:
    reclaim_orders = sum(1 for o in orders if o.get("order_type") == "reclaim" or o.get("task") == "reclaim")
    repair_orders = sum(1 for o in orders if o.get("order_type") == "repair" or o.get("task") == "repair")

    base = init.get("base") if isinstance(init, dict) else None
    hostiles = (init.get("expected_hostiles") or []) if isinstance(init, dict) else []
    defense_positions: list[list[float]] = []
    for o in orders:
        if o.get("order_type") == "build" and o.get("task") == "Defense" and isinstance(o.get("pos"), list):
            defense_positions.append(o["pos"])

    warzone_eco_builds = 0
    if isinstance(base, list) and len(base) >= 2:
        for o in orders:
            if o.get("order_type") != "build":
                continue
            task = str(o.get("task") or "")
            tdef = str(o.get("target_def") or "").lower()
            is_eco = task in {"Energy", "Converter"} or any(k in tdef for k in ("solar", "win", "fus", "conv"))
            pos = o.get("pos")
            if not is_eco or not isinstance(pos, list) or len(pos) < 2:
                continue
            d_base = _dist2d(pos, base)
            closer_to_enemy = any(_dist2d(pos, h) < d_base for h in hostiles if isinstance(h, list) and len(h) >= 2)
            has_def = any(_dist2d(pos, dp) <= 450.0 for dp in defense_positions)
            if (d_base > 750.0 or closer_to_enemy) and not has_def:
                warzone_eco_builds += 1

    # Detect turret-range dancing (rapid attack <-> move alternation near static enemy threat)
    static_threats_by_frame: list[tuple[int, list[dict[str, Any]]]] = []
    for snap in snapshots:
        st = [th for th in (snap.get("threats") or []) if th.get("stationary") and float(th.get("range", 0.0)) > 0.0]
        if st:
            static_threats_by_frame.append((int(snap.get("frame", 0)), st))

    def _near_static_threat(frame: int, pos: tuple[float, float]) -> bool:
        if not static_threats_by_frame:
            return False
        best_st = None
        best_dt = 600
        for sf, st_list in static_threats_by_frame:
            dt = abs(sf - frame)
            if dt < best_dt:
                best_dt = dt
                best_st = st_list
        if not best_st:
            return False
        return any(_dist2d(pos, [th.get("x", 0.0), th.get("z", 0.0)]) <= float(th.get("range", 0.0)) + 120.0 for th in best_st)

    unit_pos_by_frame: dict[tuple[int, int], tuple[float, float]] = {}
    for snap in snapshots:
        sf = int(snap.get("frame", 0))
        for u in snap.get("units", []):
            unit_pos_by_frame[(u.get("id"), sf)] = (float(u.get("x", 0.0)), float(u.get("z", 0.0)))

    def _unit_pos_near(uid: int, frame: int) -> tuple[float, float] | None:
        best_p = None
        best_dt = 300
        for snap in snapshots:
            sf = int(snap.get("frame", 0))
            dt = abs(sf - frame)
            if dt < best_dt and (uid, sf) in unit_pos_by_frame:
                best_dt = dt
                best_p = unit_pos_by_frame[(uid, sf)]
        return best_p

    orders_by_unit: dict[int, list[dict[str, Any]]] = {}
    for o in orders:
        uid = o.get("unit_id")
        ot = o.get("order_type")
        if isinstance(uid, int) and ot in {"attack", "move"}:
            orders_by_unit.setdefault(uid, []).append(o)

    turret_dance_units = 0
    for uid, u_ords in orders_by_unit.items():
        u_ords.sort(key=lambda r: int(r.get("frame", 0)))
        for i in range(len(u_ords)):
            f0 = int(u_ords[i].get("frame", 0))
            switches = 0
            prev_t = u_ords[i].get("order_type")
            for j in range(i + 1, len(u_ords)):
                fj = int(u_ords[j].get("frame", 0))
                if fj - f0 > 180:
                    break
                cur_t = u_ords[j].get("order_type")
                if cur_t != prev_t:
                    switches += 1
                    prev_t = cur_t
            if switches >= 4:
                pos = _unit_pos_near(uid, f0)
                if pos is not None and _near_static_threat(f0, pos):
                    turret_dance_units += 1
                    break

    # Command freeze seconds (commander alive while 0 orders issued to any unit for >= 60s)
    order_frames = sorted(int(o.get("frame", 0)) for o in orders)
    freeze_seconds = 0
    if snapshots:
        snap_frames = [int(s.get("frame", 0)) for s in snapshots]
        com_alive_frames = {
            int(s.get("frame", 0))
            for s in snapshots
            if any(u.get("ready") and u.get("role") == "commander" for u in s.get("units", []))
        }
        last_order_f = -1
        oi = 0
        span_start = None
        for sf in snap_frames:
            while oi < len(order_frames) and order_frames[oi] <= sf:
                last_order_f = order_frames[oi]
                oi += 1
            if sf in com_alive_frames and last_order_f >= 0 and (sf - last_order_f) >= 1800:
                if span_start is None:
                    span_start = last_order_f
                freeze_seconds = max(freeze_seconds, int((sf - span_start) / 30))
            else:
                span_start = None

    return {
        "reclaim_orders": reclaim_orders,
        "repair_orders": repair_orders,
        "command_freeze_seconds": freeze_seconds,
        "turret_dance_units": turret_dance_units,
        "warzone_eco_builds": warzone_eco_builds,
    }


def _detect_anomalies(
    snapshots: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    work_events: list[dict[str, Any]],
    *,
    init: dict[str, Any] | None = None,
    map_survey: dict[str, Any] | None = None,
    orders: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    orders = orders or []
    init = init or {}
    map_size = init.get("map_size") if isinstance(init.get("map_size"), list) else None
    base = init.get("base") if isinstance(init.get("base"), list) else None
    hostiles = init.get("expected_hostiles") if isinstance(init.get("expected_hostiles"), list) else []

    for ev in work_events:
        if ev.get("event") == "interrupted":
            reason = str(ev.get("reason") or "interrupted")
            severity = "error" if reason in {"construction lost", "builder lost"} else "warn"
            anomalies.append({
                "frame": int(ev.get("frame", 0)),
                "severity": severity,
                "kind": "work_interrupted",
                "title": f"{ev.get('task')} interrupted ({reason})",
                "detail": f"builder {ev.get('builder_id')} ({ev.get('def_name')}) after {ev.get('elapsed_frames', 0)}f",
                "decision_id": ev.get("decision_id"),
                "pos": ev.get("pos"),
            })

    for dec in decisions:
        cat = dec.get("category")
        if cat in {"tech", "air"} and dec.get("outcome") == "accepted":
            anomalies.append({
                "frame": int(dec.get("frame", 0)),
                "severity": "info",
                "kind": "milestone",
                "title": str(dec.get("summary") or cat),
                "detail": f"decision #{dec.get('decision_id')}",
                "decision_id": dec.get("decision_id"),
                "pos": dec.get("pos"),
            })
        elif dec.get("outcome") == "rejected":
            perceptrons = dec.get("perceptrons") or []
            worth = next((p for p in perceptrons if p.get("model") == "defense.worth"), None)
            if worth and any(c.get("accepted") for c in (worth.get("candidates") or [])):
                vetoes = dec.get("vetoes") or []
                anomalies.append({
                    "frame": int(dec.get("frame", 0)),
                    "severity": "warn",
                    "kind": "defense_blocked",
                    "title": "Defense worth passed but placement/budget failed",
                    "detail": "; ".join(str(v) for v in vetoes[:3]) or str(dec.get("summary") or ""),
                    "decision_id": dec.get("decision_id"),
                    "pos": dec.get("pos"),
                })

    # Factory facing check
    for o in orders:
        if o.get("order_type") == "build" and o.get("task") == "Factory":
            facing = o.get("facing")
            pos = o.get("pos")
            if facing in (0, 1, 2, 3) and isinstance(pos, list) and len(pos) >= 2:
                fx, fz = _facing_vec(int(facing))
                px, pz = float(pos[0]), float(pos[1])
                bad_reason = None
                if map_size and len(map_size) >= 2:
                    mw, mh = float(map_size[0]), float(map_size[1])
                    if (fx > 0 and mw - px < 260.0) or (fx < 0 and px < 260.0) or (fz > 0 and mh - pz < 260.0) or (fz < 0 and pz < 260.0):
                        bad_reason = "faces map edge"
                if bad_reason is None and hostiles:
                    h0 = hostiles[0]
                    if isinstance(h0, list) and len(h0) >= 2:
                        hx, hz = float(h0[0]) - px, float(h0[1]) - pz
                        hlen = (hx * hx + hz * hz) ** 0.5
                        if hlen > 1.0:
                            dot_enemy = (fx * hx + fz * hz) / hlen
                            if dot_enemy < -0.20 and base and len(base) >= 2:
                                bx, bz = float(base[0]) - px, float(base[1]) - pz
                                blen = (bx * bx + bz * bz) ** 0.5
                                if blen > 1.0 and (fx * bx + fz * bz) / blen > 0.65:
                                    bad_reason = "faces back toward base corner away from enemy"
                if bad_reason:
                    anomalies.append({
                        "frame": int(o.get("frame", 0)),
                        "severity": "warn",
                        "kind": "factory_bad_facing",
                        "title": f"Factory {o.get('target_def') or 'lab'} facing={facing} ({bad_reason})",
                        "detail": f"built at ({px:.0f}, {pz:.0f})",
                        "decision_id": o.get("decision_id"),
                        "pos": pos,
                    })

    # Warzone / undefended far economy placement check
    def_positions = [
        o["pos"]
        for o in orders
        if o.get("order_type") == "build" and o.get("task") == "Defense" and isinstance(o.get("pos"), list)
    ]
    if base and len(base) >= 2:
        for o in orders:
            if o.get("order_type") != "build":
                continue
            task = str(o.get("task") or "")
            tdef = str(o.get("target_def") or "").lower()
            is_eco = task in {"Energy", "Converter"} or any(k in tdef for k in ("solar", "win", "fus", "conv"))
            pos = o.get("pos")
            if not is_eco or not isinstance(pos, list) or len(pos) < 2:
                continue
            d_base = _dist2d(pos, base)
            closer_to_enemy = any(_dist2d(pos, h) < d_base for h in hostiles if isinstance(h, list) and len(h) >= 2)
            has_def = any(_dist2d(pos, dp) <= 450.0 for dp in def_positions)
            if (d_base > 750.0 or closer_to_enemy) and not has_def:
                anomalies.append({
                    "frame": int(o.get("frame", 0)),
                    "severity": "warn",
                    "kind": "warzone_eco_placement",
                    "title": f"Undefended far eco build: {tdef or task} ({d_base:.0f}e from base)",
                    "detail": f"pos=({float(pos[0]):.0f}, {float(pos[1]):.0f}) closer_to_enemy={closer_to_enemy}",
                    "decision_id": o.get("decision_id"),
                    "pos": pos,
                })

    # Turret-range dancing check
    static_threats_by_frame = [
        (int(s.get("frame", 0)), [th for th in (s.get("threats") or []) if th.get("stationary") and float(th.get("range", 0.0)) > 0.0])
        for s in snapshots
        if any(th.get("stationary") and float(th.get("range", 0.0)) > 0.0 for th in (s.get("threats") or []))
    ]
    if static_threats_by_frame:
        pos_lookup: dict[int, list[tuple[int, tuple[float, float]]]] = {}
        for s in snapshots:
            sf = int(s.get("frame", 0))
            for u in s.get("units", []):
                uid = u.get("id")
                if isinstance(uid, int):
                    pos_lookup.setdefault(uid, []).append((sf, (float(u.get("x", 0.0)), float(u.get("z", 0.0)))))
        orders_by_u: dict[int, list[dict[str, Any]]] = {}
        for o in orders:
            uid = o.get("unit_id")
            if isinstance(uid, int) and o.get("order_type") in {"attack", "move"}:
                orders_by_u.setdefault(uid, []).append(o)
        for uid, u_ords in orders_by_u.items():
            u_ords.sort(key=lambda r: int(r.get("frame", 0)))
            pts = pos_lookup.get(uid, [])
            for i in range(len(u_ords)):
                f0 = int(u_ords[i].get("frame", 0))
                switches = 0
                prev_t = u_ords[i].get("order_type")
                for j in range(i + 1, len(u_ords)):
                    fj = int(u_ords[j].get("frame", 0))
                    if fj - f0 > 180:
                        break
                    if u_ords[j].get("order_type") != prev_t:
                        switches += 1
                        prev_t = u_ords[j].get("order_type")
                if switches >= 4 and pts:
                    _, upos = min(pts, key=lambda pair: abs(pair[0] - f0))
                    _, st_list = min(static_threats_by_frame, key=lambda pair: abs(pair[0] - f0))
                    if any(_dist2d(upos, [th.get("x", 0.0), th.get("z", 0.0)]) <= float(th.get("range", 0.0)) + 120.0 for th in st_list):
                        anomalies.append({
                            "frame": f0,
                            "severity": "warn",
                            "kind": "turret_range_dance",
                            "title": f"Unit {uid} ({u_ords[i].get('def_name')}) dancing in enemy turret range ({switches} switches/6s)",
                            "detail": f"pos=({upos[0]:.0f}, {upos[1]:.0f})",
                            "decision_id": None,
                            "pos": [upos[0], upos[1]],
                        })
                        break

    # Commander / AI command freeze check (>= 60s with ready commander and 0 orders)
    if snapshots:
        order_frames = sorted(int(o.get("frame", 0)) for o in orders)
        last_order_f = -1
        oi = 0
        freeze_start: int | None = None
        last_freeze_f = 0
        for snap in snapshots:
            sf = int(snap.get("frame", 0))
            while oi < len(order_frames) and order_frames[oi] <= sf:
                last_order_f = order_frames[oi]
                oi += 1
            has_com = any(u.get("ready") and u.get("role") == "commander" for u in snap.get("units", []))
            if has_com and last_order_f >= 0 and (sf - last_order_f) >= 1800:
                if freeze_start is None:
                    freeze_start = last_order_f
                last_freeze_f = sf
            elif freeze_start is not None:
                dur_s = int((last_freeze_f - freeze_start) / 30)
                anomalies.append({
                    "frame": freeze_start,
                    "severity": "error",
                    "kind": "commander_frozen",
                    "title": f"Command freeze with Commander alive ({dur_s}s)",
                    "detail": f"zero orders between frames {freeze_start}–{last_freeze_f}",
                    "decision_id": None,
                    "pos": None,
                })
                freeze_start = None
        if freeze_start is not None:
            dur_s = int((last_freeze_f - freeze_start) / 30)
            anomalies.append({
                "frame": freeze_start,
                "severity": "error",
                "kind": "commander_frozen",
                "title": f"Command freeze with Commander alive ({dur_s}s)",
                "detail": f"zero orders between frames {freeze_start}–{last_freeze_f}",
                "decision_id": None,
                "pos": None,
            })

    # Low reclaim check
    if snapshots:
        last_f = int(snapshots[-1].get("frame", 0))
        seen_combat: set[int] = set()
        alive_last: set[int] = {u.get("id") for u in snapshots[-1].get("units", []) if isinstance(u.get("id"), int)}
        for s in snapshots:
            for u in s.get("units", []):
                if u.get("role") == "combat" and isinstance(u.get("id"), int):
                    seen_combat.add(u["id"])
        combat_lost = len(seen_combat - alive_last)
        reclaim_ords = sum(1 for o in orders if o.get("order_type") == "reclaim" or o.get("task") == "reclaim")
        if last_f >= 10800 and combat_lost >= 15 and reclaim_ords <= 5:
            anomalies.append({
                "frame": last_f,
                "severity": "warn",
                "kind": "low_reclaim",
                "title": f"Low reclaim ({reclaim_ords} reclaim orders across {combat_lost} combat losses)",
                "detail": "wrecks left unreclaimed on map",
                "decision_id": None,
                "pos": None,
            })

    # Undefended outer mex check (> 700e from base for >= 90s with 0 defenses within 420e)
    if base and len(base) >= 2 and snapshots:
        mex_undef_start: dict[int, tuple[int, list[float]]] = {}
        mex_flagged: set[int] = set()
        for snap in snapshots:
            sf = int(snap.get("frame", 0))
            defs = [
                (float(u.get("x", 0.0)), float(u.get("z", 0.0)))
                for u in snap.get("units", [])
                if u.get("role") == "defense" or any(k in str(u.get("def", "")).lower() for k in ("llt", "lht", "hlt", "rl", "tur"))
            ]
            seen_now: set[int] = set()
            for u in snap.get("units", []):
                uid = u.get("id")
                if not isinstance(uid, int) or not u.get("ready"):
                    continue
                if "mex" not in str(u.get("def", "")).lower():
                    continue
                pos = [float(u.get("x", 0.0)), float(u.get("z", 0.0))]
                if _dist2d(pos, base) <= 700.0:
                    continue
                seen_now.add(uid)
                has_def = any(_dist2d(pos, dpos) <= 420.0 for dpos in defs)
                if has_def:
                    mex_undef_start.pop(uid, None)
                else:
                    if uid not in mex_undef_start:
                        mex_undef_start[uid] = (sf, pos)
                    elif uid not in mex_flagged and (sf - mex_undef_start[uid][0]) >= 2700:
                        mex_flagged.add(uid)
                        anomalies.append({
                            "frame": mex_undef_start[uid][0],
                            "severity": "warn",
                            "kind": "undefended_outer_mex",
                            "title": f"Outer mex {uid} undefended for >= 90s",
                            "detail": f"pos=({pos[0]:.0f}, {pos[1]:.0f}), {_dist2d(pos, base):.0f}e from base",
                            "decision_id": None,
                            "pos": pos,
                        })
            for uid in list(mex_undef_start):
                if uid not in seen_now:
                    mex_undef_start.pop(uid, None)

    # Unrepaired high-value asset check (requires hp/max_hp/cost_metal in snapshots)
    if snapshots:
        repaired_ids = {
            o.get("target_unit")
            for o in orders
            if o.get("order_type") == "repair" and isinstance(o.get("target_unit"), int)
        }
        dmg_start: dict[int, tuple[int, str, float, list[float]]] = {}
        flagged_hv: set[int] = set()
        for snap in snapshots:
            sf = int(snap.get("frame", 0))
            for u in snap.get("units", []):
                uid = u.get("id")
                if not isinstance(uid, int) or u.get("role") != "combat" or not u.get("ready", True):
                    continue
                hp = u.get("hp")
                max_hp = u.get("max_hp")
                cost_m = float(u.get("cost_metal") or 0.0)
                if hp is None or max_hp is None or float(max_hp) <= 0.0 or cost_m < 100.0:
                    continue
                ratio = float(hp) / float(max_hp)
                if ratio < 0.55 and uid not in repaired_ids:
                    pos = [float(u.get("x", 0.0)), float(u.get("z", 0.0))]
                    if uid not in dmg_start:
                        dmg_start[uid] = (sf, str(u.get("def") or "unit"), ratio, pos)
                    elif uid not in flagged_hv and (sf - dmg_start[uid][0]) >= 900:
                        flagged_hv.add(uid)
                        anomalies.append({
                            "frame": dmg_start[uid][0],
                            "severity": "warn",
                            "kind": "unrepaired_high_value",
                            "title": f"Damaged high-value {dmg_start[uid][1]} ({uid}) unrepaired for >= 30s",
                            "detail": f"hp={ratio*100:.0f}%, cost={cost_m:.0f}M",
                            "decision_id": None,
                            "pos": pos,
                        })
                else:
                    dmg_start.pop(uid, None)

    # Detect sustained low-power spans (>= 15s) and metal-float spans with no expansion/production.
    low_start: int | None = None
    low_len = 0
    float_start: int | None = None
    float_len = 0
    for snap in snapshots:
        frame = int(snap.get("frame", 0))
        econ = snap.get("economy") or {}
        if econ.get("low_power"):
            if low_start is None:
                low_start = frame
            low_len += 1
        else:
            if low_start is not None and low_len >= 15:
                anomalies.append({
                    "frame": low_start,
                    "severity": "warn",
                    "kind": "low_power_stall",
                    "title": f"Sustained low power ({low_len}s)",
                    "detail": f"frames {low_start}–{frame}",
                    "decision_id": None,
                    "pos": None,
                })
            low_start = None
            low_len = 0

        if float(econ.get("metal", 0.0)) > 500.0 and not econ.get("low_power") and len(snap.get("work", [])) == 0:
            if float_start is None:
                float_start = frame
            float_len += 1
        else:
            if float_start is not None and float_len >= 15:
                anomalies.append({
                    "frame": float_start,
                    "severity": "info",
                    "kind": "metal_float_idle",
                    "title": f"Metal > 500 with no active construction ({float_len}s)",
                    "detail": f"frames {float_start}–{frame}",
                    "decision_id": None,
                    "pos": None,
                })
            float_start = None
            float_len = 0

    if low_start is not None and low_len >= 15:
        anomalies.append({
            "frame": low_start,
            "severity": "warn",
            "kind": "low_power_stall",
            "title": f"Sustained low power ({low_len}s)",
            "detail": f"from frame {low_start}",
            "decision_id": None,
            "pos": None,
        })
    if float_start is not None and float_len >= 15:
        anomalies.append({
            "frame": float_start,
            "severity": "info",
            "kind": "metal_float_idle",
            "title": f"Metal > 500 with no active construction ({float_len}s)",
            "detail": f"from frame {float_start}",
            "decision_id": None,
            "pos": None,
        })

    anomalies.sort(key=lambda item: item["frame"])
    return anomalies


def analyze_trace(parsed: dict[str, Any]) -> dict[str, Any]:
    """Compute aggregate match diagnostics and anomaly jump points from a parsed trace."""
    snapshots = parsed.get("snapshots") or []
    decisions = parsed.get("decisions") or []
    orders = parsed.get("orders") or []
    work_events = parsed.get("work_events") or []
    logs = parsed.get("logs") or []

    last_frame = 0
    for bucket in (snapshots, decisions, orders, work_events, logs):
        if bucket:
            last_frame = max(last_frame, int(bucket[-1].get("frame", 0)))

    return {
        "last_frame": last_frame,
        "counts": {
            "snapshots": len(snapshots),
            "decisions": len(decisions),
            "orders": len(orders),
            "work_events": len(work_events),
            "logs": len(logs),
        },
        "builder": _builder_metrics(snapshots, work_events),
        "defense": _defense_metrics(decisions, work_events),
        "economy": _economy_metrics(snapshots),
        "squads": _squad_metrics(snapshots, decisions),
        "combat_and_process": _combat_and_process_metrics(snapshots, orders, parsed.get("init")),
        "anomalies": _detect_anomalies(
            snapshots,
            decisions,
            work_events,
            init=parsed.get("init"),
            map_survey=parsed.get("map_survey"),
            orders=orders,
        ),
    }


def _short_result(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    first = next((line.strip() for line in value.splitlines() if line.strip()), "")
    if not first:
        return None
    return f"{first[:47]}…" if len(first) > 48 else first


def _quick_metadata(path: Path) -> dict[str, Any]:
    """Extract lightweight metadata for trace listing without full parsing."""
    init: dict[str, Any] = {}
    selected_factory = None
    last_frame = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for idx, line in enumerate(handle):
                if idx >= 12:
                    break
                text = line.strip()
                if not text:
                    continue
                try:
                    ev = json.loads(text)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("kind")
                if kind == "init" and not init:
                    init = ev
                elif kind == "map_survey" and selected_factory is None:
                    selected_factory = (ev.get("access") or {}).get("selected")
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > 16384:
                handle.seek(size - 16384)
            tail = handle.read().decode("utf-8", errors="replace").splitlines()
        for line in reversed(tail):
            text = line.strip()
            if not text:
                continue
            try:
                ev = json.loads(text)
                if "frame" in ev:
                    last_frame = int(ev["frame"])
                    break
            except json.JSONDecodeError:
                continue
    except OSError:
        size = 0

    result_meta: dict[str, Any] = {}
    result_file = path.parent / "result.json"
    if result_file.is_file():
        try:
            loaded = json.loads(result_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                result_meta = {
                    "scenario": loaded.get("scenario"),
                    "result": _short_result(loaded.get("result")),
                    "side": loaded.get("side"),
                    "map": loaded.get("map"),
                }
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "size_bytes": size,
        "mtime": path.stat().st_mtime if path.exists() else 0.0,
        "ai": init.get("ai"),
        "ai_name": init.get("ai_name"),
        "faction": init.get("faction"),
        "profile": init.get("profile"),
        "map_size": init.get("map_size"),
        "selected_factory": selected_factory,
        "last_frame": last_frame,
        "match": result_meta,
    }


class TraceCatalog:
    """Discover and safely resolve recorded AI telemetry NDJSON traces under allowed roots."""

    def __init__(self, app_root: Path, roots: dict[str, Path] | None = None) -> None:
        self.app_root = app_root.resolve()
        default_roots = {
            "studio-matches": self.app_root / "data" / "studio-matches" / "matches",
            "matches": self.app_root / "data" / "matches",
            "telemetry-traces": self.app_root / "data" / "telemetry-traces",
            "local-traces": default_local_traces_dir(),
        }
        self.roots: dict[str, Path] = {
            key: path.resolve() for key, path in (roots or default_roots).items()
        }

    def list_traces(self, *, prefixes: set[str] | None = None) -> list[dict[str, Any]]:
        allowed_prefixes = _normalize_prefixes(prefixes)
        entries: list[dict[str, Any]] = []
        for root_key, root_path in self.roots.items():
            if not root_path.is_dir():
                continue
            for path in root_path.rglob("*.jsonl"):
                if not _is_trace_file(path, prefixes=allowed_prefixes):
                    continue
                if any(part in SKIP_DIR_PARTS for part in path.parts):
                    continue
                if not path.is_file():
                    continue
                try:
                    resolved = path.resolve()
                    rel = resolved.relative_to(root_path)
                except (OSError, ValueError):
                    continue
                trace_id = f"{root_key}/{rel.as_posix()}"
                meta = _quick_metadata(resolved)
                entries.append({
                    "id": trace_id,
                    "root": root_key,
                    "relpath": rel.as_posix(),
                    "filename": resolved.name,
                    "group": rel.parent.as_posix() if rel.parent.as_posix() != "." else root_key,
                    **meta,
                })
        entries.sort(key=lambda item: (-float(item.get("mtime", 0.0)), item["id"]))
        return entries

    def resolve(self, trace_id: str) -> Path:
        cleaned = (trace_id or "").strip().replace("\\", "/")
        if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
            raise TracePathError("Invalid trace identifier.")
        parts = cleaned.split("/", 1)
        if len(parts) != 2 or not parts[1]:
            raise TracePathError("Trace identifier must include root and relative path.")
        root_key, rel = parts
        root = self.roots.get(root_key)
        if root is None:
            raise TracePathError(f"Unknown trace root: {root_key}")
        if not rel.endswith(".jsonl"):
            raise TracePathError("Trace file must end with .jsonl.")
        candidate = (root / rel).resolve()
        if not candidate.is_relative_to(root):
            raise TracePathError("Trace path escapes allowed directory.")
        if not candidate.is_file():
            raise FileNotFoundError(f"Trace not found: {trace_id}")
        return candidate

    def delete_trace(
        self,
        trace_id: str,
        *,
        protected_dirs: set[Path] | None = None,
    ) -> dict[str, Any]:
        """Safely delete a single recorded telemetry trace under an allowed root."""
        cleaned = (trace_id or "").strip().replace("\\", "/")
        if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
            raise TracePathError("Invalid trace identifier.")
        parts = cleaned.split("/", 1)
        if len(parts) != 2 or not parts[1]:
            raise TracePathError("Trace identifier must include root and relative path.")
        root_key, rel = parts
        root = self.roots.get(root_key)
        if root is None:
            raise TracePathError(f"Unknown trace root: {root_key}")
        if not rel.endswith(".jsonl"):
            raise TracePathError("Trace file must end with .jsonl.")
        raw_candidate = root / rel
        if raw_candidate.is_symlink():
            raise TracePathError("Refusing to delete symlink trace.")
        path = self.resolve(trace_id)
        if path.is_symlink():
            raise TracePathError("Refusing to delete symlink trace.")
        if not _is_trace_file(path):
            raise TracePathError("Refusing to delete non-trace file.")
        if protected_dirs:
            for pdir in protected_dirs:
                try:
                    if path.is_relative_to(pdir.resolve()):
                        raise TracePathError("Cannot delete a trace belonging to an active match.")
                except OSError:
                    continue
        try:
            path.unlink()
        except OSError as exc:
            return {
                "removed": [],
                "removed_count": 0,
                "failed": [{"id": trace_id, "error": str(exc)}],
            }
        return {"removed": [trace_id], "removed_count": 1, "failed": []}

    def delete_traces(
        self,
        *,
        roots: set[str] | None = None,
        prefixes: set[str] | None = None,
        protected_dirs: set[Path] | None = None,
    ) -> dict[str, Any]:
        """Safely delete recorded telemetry traces across matching roots and optional AI prefixes."""
        allowed_prefixes = _normalize_prefixes(prefixes)
        protected_resolved: set[Path] = set()
        for pdir in (protected_dirs or set()):
            try:
                protected_resolved.add(pdir.resolve())
            except OSError:
                continue
        removed: list[str] = []
        failed: list[dict[str, str]] = []
        for root_key, root_path in self.roots.items():
            if roots is not None and root_key not in roots:
                continue
            if not root_path.is_dir() or root_path.is_symlink():
                continue
            for path in sorted(root_path.rglob("*.jsonl")):
                if not _is_trace_file(path, prefixes=allowed_prefixes):
                    continue
                if any(part in SKIP_DIR_PARTS for part in path.parts):
                    continue
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    resolved = path.resolve()
                    rel = resolved.relative_to(root_path)
                except (OSError, ValueError):
                    continue
                if not resolved.is_relative_to(root_path):
                    continue
                trace_id = f"{root_key}/{rel.as_posix()}"
                if any(resolved.is_relative_to(p) for p in protected_resolved):
                    failed.append({"id": trace_id, "error": "Active match trace cannot be deleted while running."})
                    continue
                try:
                    resolved.unlink()
                    removed.append(trace_id)
                except OSError as exc:
                    failed.append({"id": trace_id, "error": str(exc)})
        return {"removed": removed, "removed_count": len(removed), "failed": failed}


class _LiveSession:
    def __init__(self, session_id: str, port: int, sock: socket.socket) -> None:
        self.session_id = session_id
        self.port = port
        self.sock = sock
        self.lock = threading.Lock()
        self.lines: deque[str] = deque(maxlen=MAX_RING_LINES)
        self.base_seq = 0
        self.connected = True
        self.error: str | None = None
        now = time.monotonic()
        self.last_activity = now
        self.disconnected_at: float | None = None
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._reader_loop,
            name=f"telemetry-live-client-{port}",
            daemon=True,
        )

    def start(self) -> None:
        self.thread.start()

    def _reader_loop(self) -> None:
        buf = b""
        try:
            self.sock.settimeout(0.25)
            while not self.stop_event.is_set():
                try:
                    chunk = self.sock.recv(65536)
                except socket.timeout:
                    continue
                except OSError as exc:
                    with self.lock:
                        self.error = str(exc)
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line:
                        with self.lock:
                            if len(self.lines) == self.lines.maxlen:
                                self.base_seq += 1
                            self.lines.append(line)
        except OSError as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            with self.lock:
                self.connected = False
                self.disconnected_at = time.monotonic()
            try:
                self.sock.close()
            except OSError:
                pass

    def poll(self, since: int) -> dict[str, Any]:
        with self.lock:
            self.last_activity = time.monotonic()
            total = self.base_seq + len(self.lines)
            start_idx = max(0, since - self.base_seq)
            raw_slice = list(self.lines)[start_idx:]
            all_lines = list(self.lines)
            connected = self.connected
            error = self.error

        events: list[dict[str, Any]] = []
        for raw in raw_slice:
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    events.append(obj)
            except json.JSONDecodeError:
                continue

        diagnostics = parse_ndjson_lines(all_lines)["diagnostics"] if all_lines else analyze_trace({})
        return {
            "session_id": self.session_id,
            "port": self.port,
            "connected": connected,
            "error": error,
            "next_seq": total,
            "dropped_prefix": self.base_seq,
            "events": events,
            "diagnostics": diagnostics,
        }

    def raw_lines(self) -> list[str]:
        with self.lock:
            self.last_activity = time.monotonic()
            return list(self.lines)

    def is_stale(self, now: float, ttl_seconds: float) -> bool:
        with self.lock:
            if self.connected or self.disconnected_at is None:
                return False
            return (now - max(self.disconnected_at, self.last_activity)) >= ttl_seconds

    def close(self) -> None:
        self.stop_event.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _remove_stale_descriptor(path: Path, live_dir: Path) -> None:
    if path.is_symlink() or live_dir.is_symlink():
        return
    if path.parent != live_dir or not path.is_file():
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


class LiveTraceManager:
    """Manage loopback-only TCP connections to running AI telemetry instances."""

    def __init__(
        self,
        live_dir: Path | None = None,
        *,
        stale_session_ttl: float = STALE_SESSION_TTL_SECONDS,
    ) -> None:
        self._live_dir = live_dir
        self._stale_session_ttl = max(0.0, float(stale_session_ttl))
        self._lock = threading.Lock()
        self._sessions: dict[str, _LiveSession] = {}

    def _prune_stale_sessions(self, now: float | None = None) -> int:
        check_time = time.monotonic() if now is None else now
        stale: list[_LiveSession] = []
        with self._lock:
            expired_ids = [
                sid for sid, session in self._sessions.items()
                if session.is_stale(check_time, self._stale_session_ttl)
            ]
            for sid in expired_ids:
                stale.append(self._sessions.pop(sid))
        for session in stale:
            session.close()
        return len(stale)

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.close()

    def live_dir(self) -> Path:
        return self._live_dir or default_live_dir()

    def list_instances(self, *, ai_names: set[str] | None = None) -> list[dict[str, Any]]:
        self._prune_stale_sessions()
        allowed_ais = _normalize_prefixes(ai_names)
        directory = self.live_dir()
        if directory.is_symlink() or not directory.is_dir():
            return []
        candidates: list[tuple[Path, dict[str, Any], int, str]] = []
        for path in sorted(directory.glob("ai-*.json")):
            if path.is_symlink():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                port = int(data.get("port", 0))
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
            if not 1 <= port <= 65535:
                continue
            raw_ai = str(data.get("ai") or "").strip()
            profile = str(data.get("profile") or "survey")
            if raw_ai:
                descriptor_ai = normalize_ai_slug(raw_ai)
            elif "/" in profile:
                descriptor_ai = normalize_ai_slug(profile.split("/", 1)[0])
            else:
                descriptor_ai = "telemetry"
            if allowed_ais is not None and descriptor_ai not in allowed_ais:
                continue
            candidates.append((path, data, port, profile))

        unique_ports = list(dict.fromkeys(port for _, _, port, _ in candidates))
        probe_cache: dict[int, bool] = {}
        if len(unique_ports) == 1:
            port = unique_ports[0]
            probe_cache[port] = _probe_loopback(port)
        elif len(unique_ports) > 1:
            with ThreadPoolExecutor(max_workers=min(16, len(unique_ports))) as pool:
                for port, reachable in zip(unique_ports, pool.map(_probe_loopback, unique_ports)):
                    probe_cache[port] = reachable

        instances: list[dict[str, Any]] = []
        for path, data, port, profile in candidates:
            if not probe_cache.get(port, False):
                _remove_stale_descriptor(path, directory)
                continue
            instances.append({
                "file": path.name,
                "pid": data.get("pid"),
                "ai_id": data.get("ai_id"),
                "ai": data.get("ai"),
                "port": port,
                "profile": profile,
                "started_unix_ms": data.get("started_unix_ms", 0),
                "reachable": True,
            })
        instances.sort(key=lambda item: -int(item.get("started_unix_ms", 0)))
        return instances

    def connect(self, port: int) -> dict[str, Any]:
        self._prune_stale_sessions()
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise LiveSessionError("Port must be an integer between 1 and 65535.")
        try:
            sock = socket.create_connection(("127.0.0.1", port), timeout=1.5)
        except OSError as exc:
            raise LiveSessionError(f"Could not connect to 127.0.0.1:{port}: {exc}") from exc
        session_id = secrets.token_urlsafe(12)
        session = _LiveSession(session_id, port, sock)
        with self._lock:
            self._sessions[session_id] = session
        session.start()
        return {"session_id": session_id, "port": port}

    def poll(self, session_id: str, since: int = 0) -> dict[str, Any]:
        self._prune_stale_sessions()
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise LiveSessionError("Unknown live trace session.")
        return session.poll(max(0, since))

    def save_session(self, session_id: str, target_dir: Path) -> dict[str, Any]:
        self._prune_stale_sessions()
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise LiveSessionError("Unknown live trace session.")
        lines = session.raw_lines()
        if not lines:
            raise LiveSessionError("No trace events buffered yet to save.")
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        ai_prefix = "telemetry"
        for raw in lines:
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("kind") == "init":
                slug = normalize_ai_slug(str(obj.get("ai_name") or ""))
                if slug:
                    ai_prefix = slug
                break
        filename = f"{ai_prefix}-ai-live-{stamp}-p{session.port}.jsonl"
        dest = (target_dir / filename).resolve()
        if not dest.is_relative_to(target_dir.resolve()):
            raise TracePathError("Invalid save destination.")
        dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"filename": filename, "id": f"telemetry-traces/{filename}", "lines": len(lines)}

    def disconnect(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            session.close()


def _probe_loopback(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            return True
    except OSError:
        return False


def analyze_series(directory: Path) -> dict[str, Any]:
    """Aggregate AI telemetry trace diagnostics across all trace files in a duel/series directory."""
    traces = sorted(
        p for p in directory.rglob("*.jsonl")
        if _is_trace_file(p) and p.is_file() and not any(part in SKIP_DIR_PARTS for part in p.parts)
    )
    games: list[dict[str, Any]] = []
    outcomes: Counter[str] = Counter()
    total_builder_s = 0
    total_busy_s = 0
    total_low_power_s = 0
    total_def_evals = 0
    total_def_worth_rej = 0
    total_def_place_veto = 0
    total_interruptions = 0
    interruption_reasons: Counter[str] = Counter()

    for trace_path in traces:
        parsed = load_trace(trace_path)
        diag = parsed["diagnostics"]
        builder = diag["builder"]
        defense = diag["defense"]
        econ = diag["economy"]

        result_info: dict[str, Any] = {}
        result_file = trace_path.parent / "result.json"
        if result_file.is_file():
            try:
                result_info = json.loads(result_file.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                pass
        outcome = _short_result(result_info.get("result")) or "unknown"
        outcomes[outcome] += 1

        total_builder_s += builder["builder_seconds"]
        total_busy_s += builder["busy_seconds"]
        total_low_power_s += econ["low_power_seconds"]
        total_def_evals += defense["evaluations"]
        total_def_worth_rej += defense["worth_rejected"]
        total_def_place_veto += defense["placement_vetoes"]
        total_interruptions += builder["interrupted"]
        interruption_reasons.update(builder["interruptions_by_reason"])

        games.append({
            "path": str(trace_path.relative_to(directory)),
            "scenario": result_info.get("scenario"),
            "side": result_info.get("side"),
            "result": outcome,
            "frame": diag["last_frame"],
            "selected_factory": (parsed["map_survey"].get("access") or {}).get("selected"),
            "diagnostics": diag,
        })

    return {
        "directory": str(directory),
        "games_count": len(games),
        "outcomes": dict(outcomes),
        "aggregate": {
            "builder_uptime_pct": round(100.0 * total_busy_s / total_builder_s, 1) if total_builder_s else 0.0,
            "low_power_seconds": total_low_power_s,
            "defense_evaluations": total_def_evals,
            "defense_worth_rejected": total_def_worth_rej,
            "defense_placement_vetoes": total_def_place_veto,
            "work_interruptions": total_interruptions,
            "interruptions_by_reason": dict(interruption_reasons),
        },
        "games": games,
    }


def _format_single_report(path: Path, parsed: dict[str, Any]) -> str:
    diag = parsed["diagnostics"]
    b = diag["builder"]
    d = diag["defense"]
    e = diag["economy"]
    s = diag["squads"]
    lines = [
        f"Trace: {path}",
        f"Frames: 0..{diag['last_frame']}  Snapshots: {diag['counts']['snapshots']}  Decisions: {diag['counts']['decisions']}  Orders: {diag['counts']['orders']}",
        f"Builder: uptime={b['uptime_pct']}% ({b['busy_seconds']}s/{b['builder_seconds']}s) completed={b['completed']} interrupted={b['interrupted']} reasons={b['interruptions_by_reason']}",
        f"Defense: evals={d['evaluations']} sites={d['sites_evaluated']} eligible={d['sites_eligible']} worth_rej={d['worth_rejected']} budget_vetoes={d['budget_vetoes']} place_vetoes={d['placement_vetoes']} ordered={d['plans_ordered']}",
        f"Economy: low_power={e['low_power_seconds']}s metal_low={e['metal_low_seconds']}s peak_m={e['peak_metal_income']} mean_m={e['mean_metal_income']} t2_frame={e['first_t2_frame']} air_frame={e['air_started_frame']}",
        f"Squads: squad_s={s['squad_seconds']} missions={s['missions_assigned']} modes={s['mode_counts']}",
        f"Top anomalies ({len(diag['anomalies'])}):",
    ]
    for item in diag["anomalies"][:12]:
        lines.append(f"  [f={item['frame']}] ({item['severity']}) {item['title']} -- {item['detail']}")
    return "\n".join(lines)


def _format_series_report(report: dict[str, Any]) -> str:
    agg = report["aggregate"]
    lines = [
        f"Series: {report['directory']} ({report['games_count']} traces)",
        f"Outcomes: {report['outcomes']}",
        f"Aggregate: builder_uptime={agg['builder_uptime_pct']}% low_power={agg['low_power_seconds']}s def_evals={agg['defense_evaluations']} worth_rej={agg['defense_worth_rejected']} place_vetoes={agg['defense_placement_vetoes']} interruptions={agg['work_interruptions']} {agg['interruptions_by_reason']}",
        "Games:",
    ]
    for game in report["games"]:
        diag = game["diagnostics"]
        lines.append(
            f"  {game['path']}: {game['result']} f={game['frame']} factory={game['selected_factory']} "
            f"uptime={diag['builder']['uptime_pct']}% intr={diag['builder']['interrupted']} "
            f"low_pow={diag['economy']['low_power_seconds']}s anomalies={len(diag['anomalies'])}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="Path to a *-ai*.jsonl telemetry trace or series directory.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)
    target = args.target.resolve()
    if target.is_file():
        parsed = load_trace(target)
        if args.json:
            print(json.dumps(parsed["diagnostics"], indent=2))
        else:
            print(_format_single_report(target, parsed))
        return 0
    if target.is_dir():
        report = analyze_series(target)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(_format_series_report(report))
        return 0
    print(f"Trace target not found: {target}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
