"""Run the cyclic 8-config early-game metrics suite (10 minutes default) via one MatchService."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import re
import sys
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import game_sources, match_presets, studio_matches  # noqa: E402

CONFIGS: list[tuple[str, str, bool, str | None, int | None, int | None]] = [
    ("E/W unmodded", "east_west", False, None, 1000, 1000),
    ("W/E unmodded", "east_west", True, None, 1000, 1000),
    ("E/W modded", "east_west", False, "vibes", None, None),
    ("W/E modded", "east_west", True, "vibes", None, None),
    ("N/S unmodded", "north_south", False, None, 1000, 1000),
    ("S/N unmodded", "north_south", True, None, 1000, 1000),
    ("N/S modded", "north_south", False, "vibes", None, None),
    ("S/N modded", "north_south", True, "vibes", None, None),
]

SIZE_FACTIONS: dict[int, list[str]] = {
    3: ["Armada", "Cortex", "Legion"],
    6: ["Armada", "Cortex", "Legion", "Armada", "Cortex", "Legion"],
    8: ["Armada", "Cortex", "Legion", "Armada", "Cortex", "Legion", "Armada", "Cortex"],
}

# (key, label, higher_is_better)
METRICS_8: list[tuple[str, str, bool]] = [
    ("damage_dealt", "Damage dealt", True),
    ("damage_efficiency", "Damage efficiency", True),
    ("metal_produced", "Metal produced", True),
    ("energy_produced", "Energy produced", True),
    ("energy_stall_sec", "Energy stall (s)", False),
    ("metal_stall_sec", "Metal stall (s)", False),
    ("mex_active", "Mexes active", True),
    ("mex_lost", "Mexes lost", False),
]

METRICS_7: list[tuple[str, str, bool]] = [
    ("damage_dealt", "Damage dealt", True),
    ("damage_efficiency", "Damage efficiency", True),
    ("metal_produced", "Metal produced", True),
    ("energy_produced", "Energy produced", True),
    ("any_stall_sec", "Any stall (s)", False),
    ("mex_active", "Mexes active", True),
    ("mex_lost", "Mexes lost", False),
]


def _write_json_atomic(path: Path | None, payload: dict) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def _extract_side_metrics(res: dict, project_ally: int) -> tuple[dict, bool]:
    teams = (res.get("telemetry") or {}).get("teams") or []
    out: dict[str, dict] = {}
    complete = True
    required = ("energy_stall_sec", "metal_stall_sec", "any_stall_sec", "mex_active", "mex_lost")

    for ally in (0, 1):
        side = ally + 1
        ts = [t for t in teams if t.get("side") == side]
        if not ts:
            complete = False
            continue
        n = len(ts)
        dd = sum(float((t.get("stats") or {}).get("damage_dealt", 0.0) or 0.0) for t in ts)
        dr = sum(float((t.get("stats") or {}).get("damage_received", 0.0) or 0.0) for t in ts)
        mp = sum(float((t.get("stats") or {}).get("metal_produced", 0.0) or 0.0) for t in ts)
        mw = sum(float((t.get("stats") or {}).get("metal_excess", 0.0) or 0.0) for t in ts)
        ep = sum(float((t.get("stats") or {}).get("energy_produced", 0.0) or 0.0) for t in ts)
        ew = sum(float((t.get("stats") or {}).get("energy_excess", 0.0) or 0.0) for t in ts)
        units_prod = sum(float((t.get("stats") or {}).get("units_produced", 0.0) or 0.0) for t in ts)
        units_killed = sum(float((t.get("stats") or {}).get("units_killed", 0.0) or 0.0) for t in ts)
        units_died = sum(float((t.get("stats") or {}).get("units_died", 0.0) or 0.0) for t in ts)
        errs = sum(int(t.get("ai_script_errors", 0) or 0) for t in ts)

        has_early = all(all(k in (t.get("stats") or {}) for k in required) for t in ts)
        if not has_early:
            complete = False

        e_stall = (
            sum(float((t.get("stats") or {}).get("energy_stall_sec", 0.0)) for t in ts) / n
            if has_early
            else None
        )
        m_stall = (
            sum(float((t.get("stats") or {}).get("metal_stall_sec", 0.0)) for t in ts) / n
            if has_early
            else None
        )
        a_stall = (
            sum(float((t.get("stats") or {}).get("any_stall_sec", 0.0)) for t in ts) / n
            if has_early
            else None
        )
        mex_active = (
            sum(int((t.get("stats") or {}).get("mex_active", 0)) for t in ts)
            if has_early
            else None
        )
        mex_lost = (
            sum(int((t.get("stats") or {}).get("mex_lost", 0)) for t in ts)
            if has_early
            else None
        )

        tag = "zathras" if ally == project_ally else "opponent"
        out[tag] = {
            "players": n,
            "damage_dealt": round(dd, 1),
            "damage_received": round(dr, 1),
            "damage_efficiency": round(dd / max(1.0, dr), 3),
            "metal_produced": round(mp, 1),
            "metal_excess": round(mw, 1),
            "energy_produced": round(ep, 1),
            "energy_excess": round(ew, 1),
            "energy_stall_sec": round(e_stall, 2) if e_stall is not None else None,
            "metal_stall_sec": round(m_stall, 2) if m_stall is not None else None,
            "any_stall_sec": round(a_stall, 2) if a_stall is not None else None,
            "mex_active": mex_active,
            "mex_lost": mex_lost,
            "units_produced": round(units_prod, 1),
            "units_killed": round(units_killed, 1),
            "units_died": round(units_died, 1),
            "errors": errs,
            "per_player": {
                "damage_dealt": dd / n,
                "damage_efficiency": dd / max(1.0, dr),
                "metal_produced": mp / n,
                "energy_produced": ep / n,
                "energy_stall_sec": e_stall,
                "metal_stall_sec": m_stall,
                "any_stall_sec": a_stall,
                "mex_active": (mex_active / n) if mex_active is not None else None,
                "mex_lost": (mex_lost / n) if mex_lost is not None else None,
            },
        }
    return out, complete and "zathras" in out and "opponent" in out


def _compare(z_val: float | None, o_val: float | None, higher_is_better: bool) -> str:
    if z_val is None or o_val is None:
        return "MISSING"
    if abs(z_val - o_val) <= 1e-6:
        return "TIE"
    if higher_is_better:
        return "ZATHRAS" if z_val > o_val else "OPPONENT"
    return "ZATHRAS" if z_val < o_val else "OPPONENT"


def _score_pair(z_metrics: dict, o_metrics: dict, spec: list[tuple[str, str, bool]]) -> tuple[int, int, dict[str, str]]:
    wins = 0
    valid = 0
    verdicts: dict[str, str] = {}
    for key, _, hib in spec:
        v = _compare(z_metrics.get(key), o_metrics.get(key), hib)
        verdicts[key] = v
        if v != "MISSING":
            valid += 1
            if v == "ZATHRAS":
                wins += 1
    return wins, valid, verdicts


def _read_match_result(run_id: str | None, project_ally: int) -> dict:
    if not run_id:
        return {"run_id": None, "engine_exit": None, "start_pos_type": None, "metrics_complete": False, "sides": {}}
    mdir = REPO_ROOT / "data" / "studio-matches" / "matches" / run_id
    start_pos_type = None
    sp = mdir / "script.txt"
    if sp.is_file():
        m = re.search(r"StartPosType=(\d+)", sp.read_text(encoding="utf-8", errors="replace"), re.I)
        if m:
            start_pos_type = int(m.group(1))
    rp = mdir / "result.json"
    if not rp.is_file():
        return {"run_id": run_id, "engine_exit": None, "start_pos_type": start_pos_type, "metrics_complete": False, "sides": {}}
    res = json.loads(rp.read_text(encoding="utf-8", errors="replace"))
    sides, complete = _extract_side_metrics(res, project_ally)
    score8 = (0, 0, {})
    score7 = (0, 0, {})
    if "zathras" in sides and "opponent" in sides:
        score8 = _score_pair(sides["zathras"]["per_player"], sides["opponent"]["per_player"], METRICS_8)
        score7 = _score_pair(sides["zathras"]["per_player"], sides["opponent"]["per_player"], METRICS_7)
    return {
        "run_id": run_id,
        "engine_exit": res.get("engine_exit"),
        "finish_cause": res.get("finish_cause"),
        "duration": (res.get("telemetry") or {}).get("duration"),
        "elapsed_seconds": res.get("elapsed_seconds"),
        "start_pos_type": start_pos_type,
        "metrics_complete": complete,
        "sides": sides,
        "score_8": f"{score8[0]}/{score8[1]}",
        "score_7": f"{score7[0]}/{score7[1]}",
        "verdicts_8": score8[2],
    }


def _aggregate(records: list[dict]) -> dict:
    def avg_side(recs: list[dict], tag: str) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        keys = [k for k, _, _ in METRICS_8] + ["any_stall_sec"]
        for k in keys:
            vals = [
                r["sides"][tag]["per_player"][k]
                for r in recs
                if r.get("sides", {}).get(tag, {}).get("per_player", {}).get(k) is not None
            ]
            out[k] = (sum(vals) / len(vals)) if vals else None
        return out

    def summarize_group(recs: list[dict]) -> dict:
        z = avg_side(recs, "zathras")
        o = avg_side(recs, "opponent")
        w8, v8, vd8 = _score_pair(z, o, METRICS_8)
        w7, v7, vd7 = _score_pair(z, o, METRICS_7)
        return {
            "count": len(recs),
            "zathras_per_player": {k: round(v, 3) if v is not None else None for k, v in z.items()},
            "opponent_per_player": {k: round(v, 3) if v is not None else None for k, v in o.items()},
            "score_8": f"{w8}/{v8}",
            "wins_8": w8,
            "valid_8": v8,
            "verdicts_8": vd8,
            "score_7": f"{w7}/{v7}",
            "wins_7": w7,
            "valid_7": v7,
            "verdicts_7": vd7,
        }

    return {
        "all": summarize_group(records),
        "unmodded": summarize_group([r for r in records if not r.get("preset")]),
        "vibes": summarize_group([r for r in records if r.get("preset") == "vibes"]),
    }


def _print_summary(records: list[dict], agg: dict) -> None:
    print("\n=== PER-MATCH RESULTS (10 min, per-player normalized for scoring) ===", flush=True)
    header = (
        f"{'Cfg':<14} {'Sz':<4} {'RunID':<15} {'Exit':<4} {'SPT':<3} "
        f"{'DmgD Z/O':<15} {'Eff Z/O':<12} {'Metal Z/O':<15} {'Energy Z/O':<17} "
        f"{'ESt Z/O':<11} {'MSt Z/O':<11} {'MexA Z/O':<9} {'MexL Z/O':<9} {'8M':<4} {'7M':<4}"
    )
    print(header, flush=True)
    print("-" * len(header), flush=True)
    for r in records:
        z = r.get("sides", {}).get("zathras", {}).get("per_player", {})
        o = r.get("sides", {}).get("opponent", {}).get("per_player", {})

        def fmt(k: str, dec: int = 0) -> str:
            zv = z.get(k)
            ov = o.get(k)
            zs = "-" if zv is None else (f"{zv:.{dec}f}")
            os_ = "-" if ov is None else (f"{ov:.{dec}f}")
            return f"{zs}/{os_}"

        print(
            f"{r.get('label',''):<14} {r.get('size',''):<4} {str(r.get('run_id')):<15} "
            f"{str(r.get('engine_exit')):<4} {str(r.get('start_pos_type')):<3} "
            f"{fmt('damage_dealt',0):<15} {fmt('damage_efficiency',2):<12} "
            f"{fmt('metal_produced',0):<15} {fmt('energy_produced',0):<17} "
            f"{fmt('energy_stall_sec',0):<11} {fmt('metal_stall_sec',0):<11} "
            f"{fmt('mex_active',1):<9} {fmt('mex_lost',1):<9} "
            f"{r.get('score_8',''):<4} {r.get('score_7',''):<4}",
            flush=True,
        )

    for gname, gtitle in (("all", "ALL 8 CONFIGS"), ("unmodded", "UNMODDED"), ("vibes", "VIBES")):
        g = agg[gname]
        if g["count"] == 0:
            continue
        print(f"\n=== AGGREGATE: {gtitle} (n={g['count']}, mean per player) ===", flush=True)
        zp = g["zathras_per_player"]
        op = g["opponent_per_player"]
        for key, label, hib in METRICS_8:
            arrow = "higher" if hib else "lower"
            print(
                f"  {label:<20} ({arrow:<6}): Z={str(zp.get(key)):<10} O={str(op.get(key)):<10} -> {g['verdicts_8'].get(key)}",
                flush=True,
            )
        print(
            f"  {'Any stall (s)':<20} ({'lower':<6}): Z={str(zp.get('any_stall_sec')):<10} O={str(op.get('any_stall_sec')):<10} -> {g['verdicts_7'].get('any_stall_sec')}",
            flush=True,
        )
        print(f"  => 8-metric score: {g['score_8']} (need >=6/8) | 7-metric score: {g['score_7']} (need >=5/7)", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the 8-config early-game metrics suite.")
    parser.add_argument("--project", default="Zathras")
    parser.add_argument("--profile", default="zathras")
    parser.add_argument("--opponent", default="PracTacD")
    parser.add_argument("--opponent-version", default="1-83a65499eb6524dd")
    parser.add_argument("--opponent-profile", default="PracTac-D")
    parser.add_argument("--map", dest="map_name", default="Special Creek 1.0")
    parser.add_argument("--game", default=None)
    parser.add_argument("--minutes", type=int, default=10)
    parser.add_argument("--parallel", type=int, default=2)
    parser.add_argument("--sizes", default="3,6,8", help="Comma-separated mirror sizes to sample (e.g. 3,6,8).")
    parser.add_argument("--seed", type=int, default=None, help="Optional RNG seed for reproducible sizes.")
    parser.add_argument("--configs", default="0,1,2,3,4,5,6,7", help="Comma-separated config indices to run.")
    parser.add_argument("--status-file", type=Path, default=None)
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--no-demo", action="store_true")
    parser.add_argument("--no-telemetry", action="store_true")
    args = parser.parse_args(argv)

    rng = random.Random(args.seed)
    sizes = [int(s.strip()) for s in args.sizes.split(",") if s.strip()]
    for s in sizes:
        if s not in SIZE_FACTIONS:
            parser.error(f"Unsupported size {s}; choose from {sorted(SIZE_FACTIONS)}")
    cfg_indices = [int(c.strip()) for c in args.configs.split(",") if c.strip()]
    for c in cfg_indices:
        if not 0 <= c < len(CONFIGS):
            parser.error(f"Invalid config index {c}")

    settings_path = REPO_ROOT / "data" / "settings.json"
    if not settings_path.is_file():
        parser.error("data/settings.json is missing.")
    loaded = json.loads(settings_path.read_text(encoding="utf-8"))
    bar_root = loaded.get("bar_root")
    engine = loaded.get("engine")
    if not bar_root or not engine:
        parser.error("data/settings.json must contain non-empty 'bar_root' and 'engine' values.")

    svc = studio_matches.MatchService(REPO_ROOT)
    cached_games = (svc.cached_content(bar_root, engine) or {}).get("games")
    game_name = args.game
    if not game_name:
        preferred = game_sources.preferred_game_name(Path(bar_root) / "data", cached_games, fallback="")
        if preferred:
            game_name = preferred
        else:
            prefs_path = REPO_ROOT / "data" / "studio-preferences.json"
            if prefs_path.is_file():
                try:
                    prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
                    game_name = (prefs.get("match") or {}).get("game") or None
                except (OSError, json.JSONDecodeError):
                    game_name = None
    if not game_name:
        game_name = "Beyond All Reason $VERSION"

    rt_path = REPO_ROOT / "projects" / args.project / "runtime" / "runtime.json"
    if rt_path.is_file():
        rt = json.loads(rt_path.read_text(encoding="utf-8"))
        ai_version = "1-" + rt["dll_sha256"][:16]
    else:
        ai_version = "1"

    game_meta: dict[tuple[str, int], dict] = {}
    reported: set[tuple[str, int]] = set()
    completed: list[dict] = []
    pending_cfgs = list(cfg_indices)

    def emit_status(st: dict | None = None, agg: dict | None = None) -> None:
        active = []
        if st:
            qid = st.get("id")
            for g in st.get("games") or []:
                idx = g.get("game_index")
                key = (qid, idx)
                if qid is not None and idx is not None and key not in reported:
                    active.append({
                        "queue_id": qid,
                        "game_index": idx,
                        "state": g.get("state"),
                        "run_id": (g.get("logs") or {}).get("run_id"),
                        **game_meta.get(key, {}),
                    })
        payload = {
            "version": ai_version,
            "map": args.map_name,
            "minutes": args.minutes,
            "total_configs": len(cfg_indices),
            "completed_count": len(completed),
            "active": active,
            "completed": completed,
            "aggregate": agg,
            "updated_at": time.time(),
        }
        _write_json_atomic(args.status_file, payload)

    def queue_next() -> bool:
        if not pending_cfgs:
            return False
        cfg_idx = pending_cfgs.pop(0)
        label, start_box, swap_sides, preset, start_m, start_e = CONFIGS[cfg_idx]
        size = rng.choice(sizes)
        factions = SIZE_FACTIONS[size]
        project_ally = 1 if swap_sides else 0
        opponent_ally = 0 if swap_sides else 1
        project_players = [
            {"short_name": args.project, "version": ai_version, "profile": args.profile, "faction": f, "ally": project_ally}
            for f in factions
        ]
        opponent_players = [
            {
                "short_name": args.opponent,
                "version": args.opponent_version,
                "profile": args.opponent_profile,
                "faction": f,
                "ally": opponent_ally,
            }
            for f in factions
        ]
        players = (opponent_players + project_players) if swap_sides else (project_players + opponent_players)
        if preset:
            start_options = dict(match_presets.get_match_preset(preset)["start_options"])
        else:
            start_options = {
                "starting_metal": start_m if start_m is not None else 1000,
                "starting_energy": start_e if start_e is not None else 1000,
                "starter_base": False,
                "build_turret": False,
            }
        start_options["start_box"] = start_box
        resp = svc.start(
            bar_root,
            engine,
            game_name,
            args.map_name,
            players,
            args.minutes,
            skip_smoke=args.skip_smoke,
            record_demo=not args.no_demo,
            record_telemetry=not args.no_telemetry,
            extra_units=bool(start_options.get("extra_units")),
            parallel_games=args.parallel,
            start_options=start_options,
        )
        queue_id = resp["submission"]["queue_id"]
        game_index = resp["submission"]["first_game_index"]
        meta = {
            "queue_id": queue_id,
            "config_idx": cfg_idx,
            "label": label,
            "size": f"{size}v{size}",
            "start_box": start_box,
            "swap_sides": swap_sides,
            "preset": preset,
            "project_ally": project_ally,
        }
        game_meta[(queue_id, game_index)] = meta
        print("QUEUED:", json.dumps({"game_index": game_index, "version": ai_version, **meta}), flush=True)
        emit_status(resp)
        return True

    # Queue all configs upfront into one MatchService queue so parallel slots stay saturated
    # and queue_id/game_index remain unique across the full suite.
    while queue_next():
        pass

    while True:
        time.sleep(5)
        st = svc.status(experiment_details=False)
        qid = st.get("id")
        for g in st.get("games") or []:
            idx = g.get("game_index")
            key = (qid, idx)
            if qid is None or idx is None or key in reported:
                continue
            gstate = g.get("state")
            if gstate not in ("completed", "failed", "cancelled", "canceled", "timeout", "error", "draw"):
                continue
            reported.add(key)
            meta = game_meta.get(key, {})
            run_id = (g.get("logs") or {}).get("run_id")
            res = _read_match_result(run_id, meta.get("project_ally", 0))
            rec = {"game_index": idx, "queue_state": gstate, **meta, **res}
            completed.append(rec)
            print("GAME_DONE:", json.dumps({
                "label": rec.get("label"),
                "size": rec.get("size"),
                "run_id": rec.get("run_id"),
                "exit": rec.get("engine_exit"),
                "spt": rec.get("start_pos_type"),
                "complete": rec.get("metrics_complete"),
                "score_8": rec.get("score_8"),
                "score_7": rec.get("score_7"),
            }), flush=True)
            emit_status(st)

        if st.get("state") not in ("running", "cancelling"):
            break

    completed.sort(key=lambda r: r.get("config_idx", 0))
    agg = _aggregate(completed)
    emit_status(None, agg)
    _print_summary(completed, agg)

    all_ok = (
        len(completed) == len(cfg_indices)
        and all(r.get("engine_exit") == 0 and r.get("start_pos_type") == 2 and r.get("metrics_complete") for r in completed)
    )
    a = agg["all"]
    passed = all_ok and a["valid_8"] == 8 and a["wins_8"] >= 6 and a["valid_7"] == 7 and a["wins_7"] >= 5
    print(f"\nSUITE_RESULT: all_ok={all_ok} passed={passed} score_8={a['score_8']} score_7={a['score_7']}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
