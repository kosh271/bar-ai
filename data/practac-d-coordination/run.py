"""Run one isolated PracTac-D coordination witness with the current packaged DLL."""

import argparse
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ["PDC_WORKSPACE"]) if "PDC_WORKSPACE" in os.environ else HERE.parents[1]
PROJECT = ROOT / "data/practac-d-coordination"
GAME = "PracTac-D Coordination Fixture"
AI = "PracTacDCoordination"
ENGINE = "recoil_2026.09.03"
FREE_MAPS = {
    "flats": ("Flats and Forests v2.2", ((2000, 7400), (2200, 4400), (10120, 7600), (10160, 4400))),
    "dworld": ("DWorld_V4", ((3300, 6200), (5900, 7600), (9200, 8000), (8500, 6100))),
}
OPENINGS = {
    "armada-bots": ("armlab", "corvp"),
    "cortex-bots": ("armvp", "corlab"),
}


def load_fixture(bundle=None):
    original = ROOT / "data/practac-d-push-through/witness/run.py"
    source = bundle / "fixture.py" if bundle else original
    spec = importlib.util.spec_from_file_location("ground_fixture", original)
    fixture = importlib.util.module_from_spec(spec)
    exec(compile(source.read_bytes(), str(source), "exec"), fixture.__dict__)
    fixture.AI_NAME = AI
    return fixture


def insert(text, anchor, extra):
    if text.count(anchor) != 1:
        raise ValueError(f"Expected one profile anchor {anchor!r}")
    return text.replace(anchor, anchor + extra)


def stage_profile(run, fixture, dll, staged_battle, overlay):
    staged = fixture.stage_ai(run, dll, False, staged_battle)
    profile = staged.parent / "script/practac"
    shutil.copy2(overlay / "coordination.as", profile / "manager")
    if staged_battle:
        military = profile / "manager/military.as"
        text = military.read_text(encoding="utf-8")
        condition = 'if (ai.frame < 300 && unit.circuitDef.GetName() == "armstump"'
        if text.count(condition) != 1:
            raise ValueError("Expected one starting squad task probe")
        text = text.replace(condition,
                            'if (ai.frame < 300 && (unit.circuitDef.GetName() == "armstump"'
                            ' || unit.circuitDef.GetName() == "armrock") && unit.GetPos(ai.frame).x > 7000')
        military.write_text(text, encoding="utf-8")
    main = profile / "main.as"
    text = main.read_text(encoding="utf-8")
    for anchor, extra in (
        ('#include "manager/military.as"', '\n#include "manager/coordination.as"'),
        ("TitanFlank::Update();", "\n\tCoordination::Update();"),
        ("TitanFlank::Finished(unit);", "\n\tCoordination::Finished(unit);"),
        ("void AiUnitDestroyed(CCircuitUnit@ unit)\n{", "\n\tCoordination::Destroyed(unit);"),
    ):
        text = insert(text, anchor, extra)
    main.write_text(text, encoding="utf-8")
    return staged


def prefer_openings(profile, opening):
    path = profile / "config/practac/factory.json"
    text = path.read_text(encoding="utf-8")
    for factory in OPENINGS[opening]:
        pattern = rf'("{factory}"\s*:\s*\{{.*?"importance"\s*:\s*\[)\s*[\d.]+'
        text, count = re.subn(pattern, r'\g<1>3.0', text, count=1, flags=re.DOTALL)
        if count != 1:
            raise ValueError(f"Could not select {factory} in the staged factory config")
    path.write_text(text, encoding="utf-8")


def stage_game(run, fixture, overlay):
    upload = run / "games"
    upload.mkdir()
    archive = upload / "practac-d-coordination.sdz"
    with ZipFile(archive, "w") as out:
        out.writestr(ZipInfo("modinfo.lua"), (
            f'return {{name="{GAME}", shortName="PDCoordination", version="1", '
            f'modtype=1, depend={{"{fixture.BASE_GAME}"}}}}'
        ), compress_type=ZIP_DEFLATED)
        content = [
            ("common.lua", "luarules/utilities/pdc_common.lua"),
            ("orders.lua", "luarules/gadgets/pdc_orders.lua"),
        ]
        content.append(("witness.lua", "luarules/gadgets/pdc_witness.lua"))
        for path, target in content:
            out.writestr(ZipInfo(target), (overlay / path).read_bytes(), compress_type=ZIP_DEFLATED)
    widgets = run / "LuaUI/Widgets"
    widgets.mkdir(parents=True)
    (widgets.parent / "Config").mkdir()
    shutil.copy2(overlay / "relay.lua", widgets / "pdc_relay.lua")
    return archive, widgets / "pdc_relay.lua"


def start_script(fixture, players, args):
    starting_resources = None if args.free_play else {
        "starting_metal": 0, "starting_energy": 1000, "starter_base": False, "build_turret": False,
    }
    map_name, starts = (FREE_MAPS[args.map] if args.free_play else
                        (fixture.MAP, ((2012, 7634), (2520, 7800), (11000, 4000))))
    text = fixture.headless.build_script(
        map_name, GAME + " 1", players, args.minutes, True, extra_units=True,
        start_options=starting_resources,
    )
    text = text.replace("profile=practac;", f"profile=practac;\nrandom_seed={args.seed};")
    text = text.replace("StartPosType=0;", f"StartPosType=3;\nFixedRNGSeed={args.seed};")
    for team, (x, z) in enumerate(starts):
        header = f"[TEAM{team}]\n{{"
        text = insert(text, header, f"\nStartPosX={x};\nStartPosZ={z};")
    if args.free_play:
        text = text.replace("profile=hard;", f"profile=hard;\nrandom_seed={args.seed};")
        return insert(text, "[MODOPTIONS]\n{", f"\npdc_free=1;\npdc_announce={int(args.mode == 'announce')};")
    text = re.sub(r"\[AI2\]\n\{[^{}]*\}\n", "", text)
    options = f"maxunits=400;\ndeathmode=neverend;\npdc_announce={int(args.mode == 'announce')};"
    options += f"\npdc_swap={int(args.swap)};\npdc_remove_peer={int(args.mode == 'peer-loss')};"
    options += f"\npdc_mixed={int(args.mixed_squads)};"
    options += f"\npdc_relief={int(args.relief)};"
    return insert(text, "[MODOPTIONS]\n{", "\n" + options)


def summarize(lines, mode):
    events = []
    stages = {}
    releases = {}
    contacts = {}
    observed_contacts = {}
    net_metal = 0
    offer = accept = False
    removed = None
    window = None
    hit_orders = set()
    rejections = Counter()
    factories = {}
    starts = {}
    max_squads = {}
    free_metal_lost = Counter()
    home_metal_lost = Counter()
    probes = Counter()
    assessments = Counter()
    operations = {}
    asset_retained = None
    for line in lines:
        match = re.search(r"\b(?:PDC(?:_WITNESS)?, |PDC_(?:RELEASE|POOL|TASKS) )", line)
        if not match:
            continue
        event = line[match.start():]
        events.append(event)
        if event.startswith("PDC_TASKS "):
            continue
        if event.startswith("PDC_POOL "):
            _, team, _, registered, eligible = event.split()
            entry = max_squads.setdefault(int(team), {"registered": 0, "eligible": 0})
            entry["registered"] = max(entry["registered"], int(registered))
            entry["eligible"] = max(entry["eligible"], int(eligible))
            continue
        if event.startswith("PDC_RELEASE "):
            _, team, operation, frame, returned = event.split()
            releases[int(team)] = (int(frame), int(returned))
            operations.setdefault(int(operation), {}).setdefault("returns", {})[team] = {
                "frame": int(frame), "units": int(returned)}
            continue

        source, name, frame, *data = event.split(", ")
        frame = int(frame)
        if source == "PDC":
            if name == "offer":
                offer = True
            elif name == "accept":
                accept = True
            elif name == "stage":
                plan, team, _, _, _, roster = data
                stages[int(team)] = set(map(int, roster.split("/")))
                operations.setdefault(int(plan), {}).setdefault("stages", {})[team] = frame
            elif name == "schedule":
                window = tuple(map(int, data[1:3]))
                operations.setdefault(int(data[0]), {})["window"] = window
            elif name == "release":
                operations.setdefault(int(data[0]), {}).setdefault("outcomes", {})[data[1]] = data[2]
            elif name == "roster_contact":
                plan, team, _, _, kind = data
                operation = operations.setdefault(int(plan), {})
                operation["kind"] = kind
                operation.setdefault("contacts", {})[team] = frame
            elif name == "probe":
                probes[data[-1]] += 1
            elif name == "assessment":
                assessments["/".join(data[2:])] += 1
            elif name == "engage_order":
                hit_orders.add(int(data[1]))
            elif name == "reject":
                rejections[data[1]] += 1
        elif name == "factory":
            factories.setdefault(int(data[0]), data[1])
        elif name == "start":
            team, x, z = map(int, data)
            starts[team] = (x, z)
        elif name == "free_loss":
            team, metal, home = map(int, data)
            free_metal_lost[team] += metal
            if home:
                home_metal_lost[team] += metal
        elif name == "asset_retained":
            asset_retained = data[0] == "1"
        elif name == "contact":
            observed_contacts.setdefault(int(data[0]), frame)
        elif name == "damage":
            team, _, _, attacker = data
            team = int(team)
            if team in hit_orders and int(attacker) in stages[team]:
                contacts.setdefault(team, frame)
        elif name == "loss" and frame <= 1800:
            team, label, metal, _ = data
            if label in ("tank", "squad", "reserve"):
                net_metal -= int(metal)
            elif team == "2" and label.startswith(("turret", "mex", "raider")):
                net_metal += int(metal)
        elif name == "peer_removed":
            removed = frame

    if mode == "coordinate":
        passed = (
            offer and accept and window is not None and set(contacts) == {0, 1}
            and all(window[0] <= frame <= window[1] for frame in contacts.values())
            and all(team in releases for team in stages)
            and asset_retained is not False
        )
    elif mode == "peer-loss":
        stage_after_loss = removed is not None and any(
            frame > removed for operation in operations.values() for frame in operation.get("stages", {}).values()
        )
        passed = (
            offer and accept and removed is not None and not stage_after_loss and not hit_orders and window is None
            and 0 in releases and releases[0][1] == 5 and 0 <= releases[0][0] - removed <= 150
        )
    else:
        passed = offer and accept and not stages and not hit_orders
    return events, {
        "passed": bool(passed), "agreed_contact_frames": window, "squad_contact_frames": contacts,
        "ordinary_first_damage_frames": observed_contacts, "native_control_returns": releases,
        "net_objective_and_combat_metal_by_frame_1800": net_metal,
        "rejection_samples": dict(rejections), "maximum_squad_sizes": max_squads,
        "opening_factories": factories, "free_metal_lost": dict(free_metal_lost),
        "free_home_metal_lost": dict(home_metal_lost), "start_positions": starts,
        "probes": dict(probes), "assessments": dict(assessments), "operations": operations,
        "asset_retained": asset_retained,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    parser.add_argument("--mode", choices=("coordinate", "announce", "peer-loss"),
                        help="Defaults to coordinate for staged matches and announce for free play")
    parser.add_argument("--swap", action="store_true", help="Swap the two allied squad starts")
    parser.add_argument("--mixed-squads", action="store_true", help="Stage four Rocketeers with five Stouts")
    parser.add_argument("--relief", action="store_true", help="Stage a threatened allied factory")
    parser.add_argument("--free-play", action="store_true", help="Use ordinary starts against two stock BARb AIs")
    parser.add_argument("--watch", action="store_true", help="Open the graphical client at normal speed")
    parser.add_argument("--minutes", type=int, help="Game-time limit, 2 staged or 20 in free play by default")
    parser.add_argument("--seed", type=int, default=153)
    parser.add_argument("--factions", nargs=2, default=("Armada", "Armada"),
                        choices=("Armada", "Cortex", "Legion"), help="Allied factions in free play")
    parser.add_argument("--map", default="flats", choices=tuple(FREE_MAPS), help="Free-play map")
    parser.add_argument("--opening", default="native", choices=("native", *OPENINGS),
                        help="Test a bot-lab and vehicle opening with an Armada-Cortex pair")
    parser.add_argument("--data", type=Path, default=Path(r"C:\Program Files\Beyond-All-Reason\data"))
    parser.add_argument("--bundle", type=Path, help="Frozen workspace-shaped campaign inputs")
    args = parser.parse_args()
    args.mode = args.mode or ("announce" if args.free_play else "coordinate")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.label):
        parser.error("label must use only letters, numbers, hyphens and underscores")
    if args.free_play and (args.swap or args.mixed_squads or args.relief or args.mode == "peer-loss"):
        parser.error("swap, mixed squads and peer removal apply to the staged battle")
    if args.mixed_squads and args.mode == "peer-loss":
        parser.error("the peer-loss witness uses the standard staged squads")
    if not args.free_play and tuple(args.factions) != ("Armada", "Armada"):
        parser.error("the staged battle uses two Armada teams")
    if args.opening != "native" and (not args.free_play or set(args.factions) != {"Armada", "Cortex"}):
        parser.error("mixed opening preferences require free play with Armada and Cortex allies")
    args.minutes = args.minutes if args.minutes is not None else (20 if args.free_play else 2)
    if args.minutes <= 0:
        parser.error("minutes must be positive")
    inputs = args.bundle.resolve() if args.bundle else ROOT
    fixture = load_fixture(args.bundle)
    overlay = inputs / "overlay" if args.bundle else HERE
    fixture.ROOT = inputs
    run = PROJECT / "runs" / args.label
    run.mkdir(parents=True)
    runtime = inputs / "projects/PracTacD/runtime"
    manifest = json.loads((runtime / "runtime.json").read_text(encoding="utf-8"))
    dll = runtime / "SkirmishAI.dll"
    if fixture.sha256(dll) != manifest["dll_sha256"] or manifest["engine"] != ENGINE:
        raise ValueError("The current PracTac-D DLL does not match its pinned manifest")
    staged = stage_profile(run, fixture, dll, not args.free_play, overlay)
    if args.opening != "native":
        prefer_openings(staged.parent, args.opening)
    archive, relay = stage_game(run, fixture, overlay)
    players = [fixture.headless.Player(AI, "1", "practac", faction, 0, f"PracTac-D {team}")
               for team, faction in enumerate(args.factions)]
    if args.free_play:
        players.extend(fixture.headless.Player("BARb", "stable", "hard", faction, 1, "BARb Hard")
                       for faction in ("Armada", "Cortex"))
    else:
        players.append(fixture.headless.Player("Passive", "1", "", "Cortex", 1, "Passive defenders"))
    script = run / "script.txt"
    script_text = start_script(fixture, players, args)
    if args.watch:
        script_text = script_text.replace("MinSpeed=20;", "MinSpeed=1;").replace("MaxSpeed=20;", "MaxSpeed=3;")
    script.write_text(script_text, encoding="utf-8")
    config = run / "headless.cfg"
    config.write_text(f"ThreadPinPolicy = 0\nLogFlushLevel = 0\nSound = {int(args.watch)}\n"
                      "PracTacCoordinationSpectator = 1\n", encoding="utf-8")
    engine = args.data / "engine" / ENGINE
    executable = engine / ("spring.exe" if args.watch else "spring-headless.exe")
    stock_files = []
    if args.bundle and args.free_play:
        stock = run / "AI/Skirmish/BARb/stable"
        shutil.copytree(inputs / "stock", stock)
        stock_files = list(stock.rglob("*"))
    env = {**os.environ, "SPRING_DATADIR": str(args.data), "SPRING_WRITEDIR": str(run)}
    # Hash the staged runtime, scripts, configuration, game override and executable before launch.
    files = [relay, archive, script, config, executable, *staged.parent.rglob("*"), *stock_files]
    receipt = {str(path.relative_to(run) if path.is_relative_to(run) else path): fixture.sha256(path)
               for path in files if path.is_file()}
    (run / "inputs.json").write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    print(run, flush=True)
    with (run / "stdout.txt").open("wb") as stream:
        process = subprocess.run(
            [str(executable), "--only-local", "--write-dir", str(run),
             "--config", str(config), str(script)],
            cwd=engine, env=env, stdout=stream, stderr=subprocess.STDOUT,
            timeout=max(240, args.minutes * (60 if args.watch else 12) + 180),
        )
    log = (run / "infolog.txt").read_text(encoding="utf-8", errors="replace")
    telemetry = fixture.headless.match_telemetry(run, players, log, "")
    lines = log.splitlines()
    events, findings = summarize(lines, args.mode)
    (run / "events.txt").write_text("\n".join(events) + "\n", encoding="utf-8")
    complete = bool(re.search(r"Executing debugcommand\s*,?\s+quitforce", log))
    errors = [line for line in lines if "error" in line.lower()
              and any(name in line for name in ("pdc_orders", "pdc_relay", "pdc_witness", "coordination.as"))]
    result = {"mode": args.mode, "swap": args.swap, "free_play": args.free_play,
              "seed": args.seed, "allied_factions": args.factions, "opening_preference": args.opening,
              "exit_code": process.returncode, "completed": complete,
              "archive_checksums": fixture.headless.archive_checksums(log),
              "ai_script_errors": telemetry["ai_script_errors"], "fixture_errors": errors,
              "loaded_profiles": [team["script_path"] for team in telemetry["teams"][:2]],
              "replays": fixture.headless.replay_files(run), "witness": None if args.free_play else findings,
              "offers": sum(event.startswith("PDC, offer, ") for event in events),
              "scheduled_pushes": sum(event.startswith("PDC, launch, ") for event in events),
              "counteroffers": sum(event.startswith("PDC, counter, ") for event in events),
              "rejection_samples": findings["rejection_samples"],
              "maximum_squad_sizes": findings["maximum_squad_sizes"],
              "operations": findings["operations"], "probes": findings["probes"],
              "assessments": findings["assessments"],
              "opening_factories": findings["opening_factories"],
              "start_positions": findings["start_positions"],
              "free_metal_lost": findings["free_metal_lost"],
              "free_home_metal_lost": findings["free_home_metal_lost"]}
    (run / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return int(process.returncode != 0 or not complete or errors or telemetry["ai_script_errors"] != 0
               or not all(result["loaded_profiles"]) or not result["replays"]
               or (args.mode == "announce" and any(event.startswith(("PDC, launch, ", "PDC, stage, "))
                                                   for event in events))
               or (not args.free_play and not findings["passed"]))


if __name__ == "__main__":
    raise SystemExit(main())
