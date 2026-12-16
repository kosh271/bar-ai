"""Run an isolated allied chat strike using the installed PracTac and packaged PracTac-D."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from app import headless

ENGINE = "recoil_2026.09.03"
GAME = "Beyond All Reason test-32235-f9206a9"
MAP = "Flats and Forests v2.2"
CASES = ("mixed", "reverse", "retarget", "abort", "lost_target", "unfilled", "ordinary")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def insert(source, needle, extra):
    if source.count(needle) != 1:
        raise ValueError(f"Expected one {needle!r}")
    return source.replace(needle, needle + extra)


def stage_ai(run, data, stock):
    name = "PracTacStrike" if stock else "PracTacDStrike"
    stage = run / "AI/Skirmish" / name / "1"
    stage.mkdir(parents=True)
    if stock:
        runtime = data / "engine" / ENGINE / "AI/Skirmish/Willtest/1"
        profile_root = runtime
    else:
        runtime = ROOT / "projects/PracTacD/runtime"
        profile_root = ROOT / "projects/PracTacD/profiles/practac"
        manifest = json.loads((runtime / "runtime.json").read_text(encoding="utf8"))
        if digest(runtime / "SkirmishAI.dll") != manifest["dll_sha256"] or manifest["engine"] != ENGINE:
            raise ValueError("PracTac-D runtime does not match the pinned manifest")
    info = data / "engine" / ENGINE / "AI/Skirmish/Willtest/1"
    shutil.copy2(info / "AIOptions.lua", stage)
    shutil.copy2(runtime / "SkirmishAI.dll", stage)
    ai_info = (info / "AIInfo.lua").read_text(encoding="utf8")
    ai_info = ai_info.replace("'Willtest'", repr(name)).replace("'WTEST'", repr("PracTac" if stock else "PracTac-D"))
    (stage / "AIInfo.lua").write_text(ai_info, encoding="utf8")
    for folder in ("config", "script"):
        source = profile_root / folder / "practac" if stock else profile_root / folder
        shutil.copytree(source, stage / folder / "practac")
    script = stage / "script/practac"
    shutil.copy2(HERE / "strike.as", script / "manager")
    main = script / "main.as"
    source = main.read_text(encoding="utf8")
    for needle, extra in (
        ('#include "manager/air_force.as"', '\n#include "manager/strike.as"'),
        ("void AiUpdate()  // SlowUpdate, every 30 frames with initial offset of skirmishAIId\n{",
         "\n\tAlliedStrike::Update();"),
        ("void AiUnitFinished(CCircuitUnit@ unit)\n{", "\n\tAlliedStrike::Finished(unit);"),
        ("void AiUnitDestroyed(CCircuitUnit@ unit)\n{", "\n\tAlliedStrike::Destroyed(unit);"),
    ):
        source = insert(source, needle, extra)
    main.write_text(source, encoding="utf8")
    return name


def stage_game(run, case, title):
    games = run / "games"
    games.mkdir()
    with ZipFile(games / "practac-strike.sdz", "w", ZIP_DEFLATED) as pack:
        files = {
            "modinfo.lua": f'return {{name="{title}", shortName="PracTacStrike", version="1", '
                           f'modtype=1, depend={{"{GAME}"}}}}',
            "luarules/gadgets/ptstrike_planner.lua": (HERE / "planner.lua").read_text(),
            "luarules/utilities/ptstrike_protocol.lua": (HERE / "protocol.lua").read_text(),
            "luaui/Widgets/gui_ptstrike.lua": (HERE / "chat.lua").read_text(),
        }
        if case != "ordinary":
            files["luarules/gadgets/ptstrike_witness.lua"] = (
                f'local witnessCase = "{case}"\n' + (HERE / "witness.lua").read_text()
            )
        for name, content in files.items():
            pack.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED)


def verify(case, lines, ok):
    records = []
    for line in lines:
        match = re.search(r"PTSTRIKE, (PTS1\|[^\r\n]+)", line)
        if match:
            records.append(match[1].split("|"))
    if case == "ordinary":
        return {"passed": ok, "plan_count": sum(row[3] == "propose" for row in records)}
    plan = records[0][1] if records else "-"
    records = [row for row in records if row[1] == plan]
    statuses = [row[3] for row in records]
    final = records[-1] if records else [""] * 26
    hits = re.findall(r"PTSTRIKE_HIT, " + plan + r", (\d+), (\d+), (\d+), (\d+), (\d+)", "\n".join(lines))
    rockets = re.findall(r"PTSTRIKE_ROCKET, " + plan + r", (\d+), (\d+), (\d+), (\d+), (\d+)", "\n".join(lines))
    returned = re.findall(r"PTSTRIKE_RETURN (\d+) " + plan + r" (\d+) (\d+)", "\n".join(lines))
    chat = sum("PTSTRIKE_CHAT," in line and f"PTS1|{plan}|" in line for line in lines)
    shot_frames = [int(event[1]) for event in rockets]
    screen_contact = re.findall(r"PTSTRIKE_WITNESS, (\d+), sam_(?:hit|target), (fighter\d+|liche\d+)", "\n".join(lines))
    attack_orders = re.findall(r"PTSTRIKE_WITNESS, (\d+), attack, (liche\d+), (\w+), (\d), (\d+)", "\n".join(lines))
    if case in ("mixed", "reverse", "retarget"):
        target = "alternate" if case == "retarget" else "core"
        correct_attacks = [
            attack for attack in attack_orders if attack[2] == target and attack[3] == "0"
        ]
        revision = "2" if case == "retarget" else "1"
        acks = re.findall(r"PTSTRIKE_ACK, " + plan + r", 2, (\d+), (\d+)", "\n".join(lines))
        passed = (ok and "offer" in statuses and "commit" in statuses and "ready" in statuses
                  and len(rockets) == len(hits) == 4 and len(correct_attacks) == 4
                  and all(attack[2] in ("core", target) and attack[3] == "0" for attack in attack_orders)
                  and {row[2] for row in hits} == {"0", "2"} and all(row[0] == revision for row in hits)
                  and final[3] == "result" and final[18] == "cleared" and len(returned) == 3
                  and chat == len(records)
                  and (case != "retarget" or ("retarget" in statuses and {a[0] for a in acks} == {"0", "1", "2"}))
                  and (case == "retarget" or any(int(f) < min(shot_frames) and unit.startswith("fighter")
                                                for f, unit in screen_contact)))
    elif case in ("abort", "lost_target"):
        reason = "lost_screen" if case == "abort" else "lost_target"
        passed = (ok and "commit" in statuses and final[3] == "abort" and final[18] == reason
                  and not rockets and not attack_orders and len(returned) == 3 and chat == len(records))
    else:
        passed = (ok and "propose" in statuses and "commit" not in statuses and final[3] == "abort"
                  and not rockets and not attack_orders and not returned and chat == len(records))
    return {
        "passed": passed, "plan_events": statuses, "terminal_reason": final[18],
        "liches_surviving": final[24], "liches_committed": final[25],
        "return_receipts": returned, "chat_records": chat, "shots": rockets, "hits": hits,
        "attack_orders": attack_orders, "sam_contacts": screen_contact,
        "impact_span_seconds": (max(int(h[1]) for h in hits) - min(int(h[1]) for h in hits)) / 30 if hits else None,
    }


def run(data, label, case, watch):
    run = ROOT / "data/practac-air-strike" / label / case
    run.mkdir(parents=True)
    native = stage_ai(run, data, False)
    stock = stage_ai(run, data, True)
    title = f"PracTac Allied Air Strike {case}"
    stage_game(run, case, title)
    types = (stock, native, stock) if case == "reverse" else (native, stock, native)
    players = [
        headless.Player(ai, "1", "practac", "Armada", 0, "PracTac" if ai == stock else "PracTac-D")
        for ai in types
    ]
    if case == "ordinary":
        players.extend(headless.Player("BARb", "stable", "hard", faction, 1, "BARb Hard")
                       for faction in ("Cortex", "Armada", "Legion"))
        script = headless.build_script(MAP, title + " 1", players, 12, True)
    else:
        players.append(headless.Player("Passive", "1", "", "Cortex", 1, "Passive defenders"))
        script = headless.build_script(MAP, title + " 1", players, 4, True, extra_units=True,
                                       start_options={"starting_metal": 0, "starting_energy": 1000,
                                                      "starter_base": False, "build_turret": False})
        script = re.sub(r"\[AI3\]\n\{[^{}]*\}\n", "", script)
    script = script.replace("StartPosType=0;", "StartPosType=3;\nFixedRNGSeed=153;")
    script = script.replace("profile=practac;", "profile=practac;\nrandom_seed=153;")
    for team, (x, z) in enumerate(((1800, 7210), (2200, 7400), (2440, 7900), (10300, 4000))):
        script = insert(script, f"[TEAM{team}]\n{{", f"\nStartPosX={x};\nStartPosZ={z};")
    if case != "ordinary":
        script = insert(script, "[MODOPTIONS]\n{", "\nmaxunits=400;\ndeathmode=neverend;")
    if watch:
        script = script.replace("MinSpeed=20;", "MinSpeed=1;").replace("MaxSpeed=20;", "MaxSpeed=3;")
    (run / "script.txt").write_text(script, encoding="utf8")
    (run / "headless.cfg").write_text(
        f"ThreadPinPolicy = 0\nLogFlushLevel = 0\nSound = {int(watch)}\nPracTacCoordinationSpectator = 1\n",
        encoding="utf8",
    )
    engine = data / "engine" / ENGINE
    executable = engine / ("spring.exe" if watch else "spring-headless.exe")
    receipt = {str(p.relative_to(run)): digest(p) for p in run.rglob("*") if p.is_file()}
    receipt[str(executable)] = digest(executable)
    (run / "inputs.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
    env = {**os.environ, "SPRING_DATADIR": str(data), "SPRING_WRITEDIR": str(run)}
    with (run / "stdout.txt").open("wb") as out:
        process = subprocess.run([executable, "--only-local", "--write-dir", run, "--config", run / "headless.cfg",
                                  run / "script.txt"], cwd=engine, env=env, stdout=out, stderr=subprocess.STDOUT,
                                 timeout=380, creationflags=0 if watch else subprocess.CREATE_NO_WINDOW)
    log = (run / "infolog.txt").read_text(encoding="utf8", errors="replace")
    telemetry = headless.match_telemetry(run, players, log, "")
    errors = [line for line in log.splitlines() if "error" in line.lower()
              and any(part in line for part in ("ptstrike", "strike.as", "AlliedStrike"))]
    event_lines = [line for line in log.splitlines() if "PTSTRIKE" in line]
    (run / "events.txt").write_text("\n".join(event_lines) + "\n", encoding="utf8")
    minimum_frame = 12 * 60 * 30 if case == "ordinary" else 5700
    ok = (process.returncode == 0 and telemetry["ai_script_errors"] == 0 and not errors
          and telemetry["end_frame"] >= minimum_frame)
    result = {"case": case, "exit_code": process.returncode, "ai_script_errors": telemetry["ai_script_errors"],
              "strike_errors": errors, "end_frame": telemetry["end_frame"], "package_types": types,
              **verify(case, event_lines, ok)}
    (run / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(json.dumps(result), flush=True)
    return result["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--data", type=Path, default=Path(r"C:/Program Files/Beyond-All-Reason/data"))
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    cases = args.cases or (("mixed",) if args.watch else CASES[:-1])
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.label) or set(cases) - set(CASES):
        parser.error(f"Choose a new run label and cases from {', '.join(CASES)}")
    if args.watch and len(cases) > 1:
        parser.error("Choose one case to watch")
    with ThreadPoolExecutor(max_workers=min(3, len(cases))) as pool:
        results = list(pool.map(lambda case: run(args.data.resolve(), args.label, case, args.watch), cases))
    sys.exit(0 if all(results) else 1)
