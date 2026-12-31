"""Run a single headless BAR test match via Studio MatchService and wait for completion."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import game_sources, match_presets, studio_matches  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one headless BAR test match via MatchService.")
    parser.add_argument("--project", required=True, help="Target AI project name (ally 0).")
    parser.add_argument("--profile", required=True, help="Target AI profile key.")
    parser.add_argument("--opponent", required=True, help="Opponent AI short_name (ally 1).")
    parser.add_argument("--opponent-version", default="1", help="Opponent AI version.")
    parser.add_argument("--opponent-profile", required=True, help="Opponent AI profile key.")
    parser.add_argument("--map", dest="map_name", required=True, help="Installed map name.")
    parser.add_argument("--game", default=None, help="Installed game name (defaults to official rapid BAR build).")
    parser.add_argument("--minutes", type=int, default=120, help="Simulated game-time limit in minutes.")
    parser.add_argument("--factions", default="Armada", help="Comma-separated factions per side.")
    parser.add_argument(
        "--opponent-factions",
        default=None,
        help="Optional comma-separated factions for opponent side (defaults to --factions).",
    )
    parser.add_argument("--preset", default=None, help="Built-in custom match preset id (e.g., vibes).")
    parser.add_argument("--starting-metal", type=int, default=None)
    parser.add_argument("--starting-energy", type=int, default=None)
    parser.add_argument("--start-box", default=None)
    parser.add_argument("--starter-base", action="store_true", default=None)
    parser.add_argument("--build-turret", action="store_true", default=None)
    parser.add_argument("--extra-units", action="store_true", default=None)
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--no-demo", action="store_true")
    parser.add_argument("--record-telemetry", action="store_true")
    parser.add_argument(
        "--swap-sides",
        action="store_true",
        help="Put target AI project on ally 1 (West/South) and opponent on ally 0 (East/North).",
    )
    args = parser.parse_args(argv)

    settings_path = REPO_ROOT / "data" / "settings.json"
    if not settings_path.is_file():
        parser.error("data/settings.json is missing. Configure BAR root and engine in BAR AI Studio first.")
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

    factions = [f.strip() for f in args.factions.split(",") if f.strip()]
    opponent_factions = (
        [f.strip() for f in args.opponent_factions.split(",") if f.strip()]
        if args.opponent_factions
        else list(factions)
    )
    if len(opponent_factions) != len(factions):
        parser.error("--opponent-factions must have the same number of entries as --factions.")
    project_ally = 1 if args.swap_sides else 0
    opponent_ally = 0 if args.swap_sides else 1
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
        for f in opponent_factions
    ]
    players = (opponent_players + project_players) if args.swap_sides else (project_players + opponent_players)
    if args.preset:
        start_options = match_presets.get_match_preset(args.preset)["start_options"]
    else:
        start_options = {
            "starting_metal": 2000,
            "starting_energy": 5000,
            "starter_base": False,
            "build_turret": False,
            "start_box": "default",
        }
    if args.starting_metal is not None:
        start_options["starting_metal"] = args.starting_metal
    if args.starting_energy is not None:
        start_options["starting_energy"] = args.starting_energy
    if args.start_box is not None:
        start_options["start_box"] = args.start_box
    if args.starter_base is not None:
        start_options["starter_base"] = args.starter_base
    if args.build_turret is not None:
        start_options["build_turret"] = args.build_turret
    if args.extra_units is not None:
        start_options["extra_units"] = args.extra_units

    resp = svc.start(
        bar_root,
        engine,
        game_name,
        args.map_name,
        players,
        args.minutes,
        skip_smoke=args.skip_smoke,
        record_demo=not args.no_demo,
        record_telemetry=args.record_telemetry,
        extra_units=bool(start_options.get("extra_units")),
        start_options=start_options,
    )
    print(f"STARTED: {resp.get('id')} version={ai_version} map={args.map_name}", flush=True)

    while True:
        time.sleep(15)
        st = svc.status(experiment_details=False)
        state = st.get("state")
        if state not in ("running", "cancelling"):
            print(f"FINAL_STATE: {state}", flush=True)
            print(f"FINAL_MESSAGE: {st.get('message')}", flush=True)
            for game in st.get("games") or []:
                logs = game.get("logs") or {}
                run_id = logs.get("run_id")
                print("GAME:", json.dumps({
                    "state": game.get("state"),
                    "winner_side": game.get("winner_side"),
                    "run_id": run_id,
                    "smoke_run_id": logs.get("smoke_run_id"),
                    "elapsed_seconds": game.get("elapsed_seconds"),
                }), flush=True)
                if run_id:
                    rp = REPO_ROOT / "data" / "studio-matches" / "matches" / run_id / "result.json"
                    if rp.is_file():
                        res = json.loads(rp.read_text(encoding="utf-8"))
                        print("RESULT_JSON:", json.dumps({
                            "run_id": run_id,
                            "winning_sides": res.get("winning_sides"),
                            "project_ally": project_ally,
                            "project_won": (res.get("winning_sides") == [project_ally]),
                            "finish_cause": res.get("finish_cause"),
                            "elapsed_seconds": res.get("elapsed_seconds"),
                            "duration": (res.get("telemetry") or {}).get("duration"),
                            "replays": res.get("replays"),
                        }), flush=True)
            if st.get("error"):
                print(f"ERROR: {st.get('error')}", flush=True)
                return 1
            return 0 if state == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
