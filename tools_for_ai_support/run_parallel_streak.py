"""Run a cyclic 8-config mirror streak concurrently via one Studio MatchService."""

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


def _write_json_atomic(path: Path | None, payload: dict) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def _side_summary(res: dict, project_ally: int) -> dict:
    teams = (res.get("telemetry") or {}).get("teams") or []
    # In BAR telemetry, side is 1-based (ally 0 -> side 1, ally 1 -> side 2).
    out = {}
    for ally in (0, 1):
        side = ally + 1
        ts = [t for t in teams if t.get("side") == side]
        if not ts:
            continue
        mp = sum((t.get("stats") or {}).get("metal_produced", 0) or 0 for t in ts)
        mw = sum((t.get("stats") or {}).get("metal_excess", 0) or 0 for t in ts)
        ep = sum((t.get("stats") or {}).get("energy_produced", 0) or 0 for t in ts)
        ew = sum((t.get("stats") or {}).get("energy_excess", 0) or 0 for t in ts)
        dd = sum((t.get("stats") or {}).get("damage_dealt", 0) or 0 for t in ts)
        dr = sum((t.get("stats") or {}).get("damage_received", 0) or 0 for t in ts)
        errs = sum(t.get("ai_script_errors", 0) or 0 for t in ts)
        tag = "zathras" if ally == project_ally else "opponent"
        out[tag] = {
            "metal": round(mp),
            "metal_waste_pct": round(100.0 * mw / mp, 1) if mp else 0.0,
            "energy": round(ep),
            "energy_waste_pct": round(100.0 * ew / ep, 1) if ep else 0.0,
            "dmg_eff": round(dd / dr, 2) if dr else 0.0,
            "errors": errs,
        }
    return out


def _read_match_result(run_id: str | None, project_ally: int) -> dict:
    if not run_id:
        return {"run_id": None, "project_won": False, "engine_exit": None, "start_pos_type": None}
    mdir = REPO_ROOT / "data" / "studio-matches" / "matches" / run_id
    start_pos_type = None
    sp = mdir / "script.txt"
    if sp.is_file():
        m = re.search(r"StartPosType=(\d+)", sp.read_text(encoding="utf-8", errors="replace"), re.I)
        if m:
            start_pos_type = int(m.group(1))
    rp = mdir / "result.json"
    if not rp.is_file():
        return {
            "run_id": run_id,
            "project_won": False,
            "engine_exit": None,
            "start_pos_type": start_pos_type,
        }
    res = json.loads(rp.read_text(encoding="utf-8", errors="replace"))
    winning_sides = res.get("winning_sides")
    engine_exit = res.get("engine_exit")
    project_won = engine_exit == 0 and winning_sides == [project_ally]
    return {
        "run_id": run_id,
        "winning_sides": winning_sides,
        "engine_exit": engine_exit,
        "finish_cause": res.get("finish_cause"),
        "duration": (res.get("telemetry") or {}).get("duration"),
        "elapsed_seconds": res.get("elapsed_seconds"),
        "start_pos_type": start_pos_type,
        "project_won": project_won,
        "sides": _side_summary(res, project_ally),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a cyclic 8-config streak with MatchService parallelism.")
    parser.add_argument("--project", default="Zathras")
    parser.add_argument("--profile", default="zathras")
    parser.add_argument("--opponent", default="PracTacD")
    parser.add_argument("--opponent-version", default="1-83a65499eb6524dd")
    parser.add_argument("--opponent-profile", default="PracTac-D")
    parser.add_argument("--map", dest="map_name", default="Special Creek 1.0")
    parser.add_argument("--game", default=None)
    parser.add_argument("--minutes", type=int, default=180)
    parser.add_argument("--start-index", type=int, required=True, choices=range(8))
    parser.add_argument("--target-wins", type=int, default=8)
    parser.add_argument("--parallel", type=int, default=2)
    parser.add_argument("--status-file", type=Path, default=None)
    parser.add_argument("--stop-file", type=Path, default=None)
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--no-demo", action="store_true")
    args = parser.parse_args(argv)

    if args.target_wins <= 0:
        parser.error("--target-wins must be >= 1")
    if args.parallel <= 0:
        parser.error("--parallel must be >= 1")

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

    wins = 0
    loss_detected = False
    stop_requested = False
    next_idx = args.start_index
    game_meta: dict[int, dict] = {}
    reported: set[int] = set()
    completed: list[dict] = []

    def emit_status(st: dict | None = None) -> None:
        active = []
        if st:
            for g in st.get("games") or []:
                idx = g.get("game_index")
                if idx is not None and idx not in reported:
                    meta = game_meta.get(idx, {})
                    active.append({
                        "game_index": idx,
                        "state": g.get("state"),
                        "run_id": (g.get("logs") or {}).get("run_id"),
                        **meta,
                    })
        _write_json_atomic(args.status_file, {
            "version": ai_version,
            "map": args.map_name,
            "wins": wins,
            "target_wins": args.target_wins,
            "loss_detected": loss_detected,
            "stop_requested": stop_requested,
            "next_idx": next_idx,
            "active": active,
            "completed": completed,
            "updated_at": time.time(),
        })

    def queue_one() -> None:
        nonlocal next_idx
        cfg_idx = next_idx
        label, start_box, swap_sides, preset, start_m, start_e = CONFIGS[cfg_idx]
        next_idx = (next_idx + 1) % len(CONFIGS)
        size = random.choice([3, 6, 8])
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
            extra_units=bool(start_options.get("extra_units")),
            parallel_games=args.parallel,
            start_options=start_options,
        )
        game_index = resp["submission"]["first_game_index"]
        meta = {
            "config_idx": cfg_idx,
            "label": label,
            "size": f"{size}v{size}",
            "start_box": start_box,
            "swap_sides": swap_sides,
            "preset": preset,
            "project_ally": project_ally,
        }
        game_meta[game_index] = meta
        print("QUEUED:", json.dumps({"game_index": game_index, "version": ai_version, **meta}), flush=True)
        emit_status(resp)

    if args.stop_file and args.stop_file.exists():
        args.stop_file.unlink()

    initial = min(args.parallel, args.target_wins)
    for _ in range(initial):
        queue_one()

    while True:
        time.sleep(10)
        if args.stop_file and args.stop_file.exists() and not stop_requested:
            stop_requested = True
            print("STOP_FILE_DETECTED: cancelling active matches...", flush=True)
            svc.cancel()

        st = svc.status(experiment_details=False)
        for g in st.get("games") or []:
            idx = g.get("game_index")
            if idx is None or idx in reported:
                continue
            gstate = g.get("state")
            if gstate not in ("completed", "failed", "cancelled", "canceled", "timeout", "error", "draw"):
                continue
            reported.add(idx)
            meta = game_meta.get(idx, {})
            run_id = (g.get("logs") or {}).get("run_id")
            res = _read_match_result(run_id, meta.get("project_ally", 0))
            rec = {"game_index": idx, "queue_state": gstate, **meta, **res}
            completed.append(rec)
            print("GAME_DONE:", json.dumps(rec), flush=True)
            if rec.get("project_won"):
                wins += 1
                in_flight = len(game_meta) - len(reported)
                if not loss_detected and not stop_requested and (wins + in_flight) < args.target_wins:
                    queue_one()
            else:
                if not stop_requested:
                    loss_detected = True
                    print("LOSS_DETECTED:", json.dumps(rec), flush=True)
            emit_status(st)

        emit_status(st)
        if st.get("state") not in ("running", "cancelling"):
            print("FINAL_STATE:", st.get("state"), f"wins={wins}/{args.target_wins}", f"loss_detected={loss_detected}", f"next_idx={next_idx}", flush=True)
            if stop_requested:
                return 2
            return 0 if (not loss_detected and wins >= args.target_wins) else 1


if __name__ == "__main__":
    raise SystemExit(main())
