"""Side-swapped native tests. Run from the repository root with python -m ai.Vein.duel."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from app.headless import Player, archive_checksums, build_script
from .install import ADDED_FILES, ENGINE, LEGACY_FILES, VERSION

HERE = Path(__file__).resolve().parent
PACKAGE = HERE / "target/package/AI/Skirmish/Vein" / VERSION
TITAN = "TitanDuel_V3"
ISLANDS = "Crater Islands Remake v1.0.1"


@dataclass(frozen=True)
class Scenario:
    """Factions and starts stay fixed while the two AI identities swap."""

    name: str
    factions: tuple[str, str] = ("Armada", "Cortex")
    starts: tuple[tuple[int, int], ...] = ()


SCENARIOS = {
    "titan": Scenario(TITAN),
    "legion": Scenario(TITAN, ("Legion", "Cortex")),
    "close": Scenario(TITAN, ("Armada", "Legion"), ((536, 438), (1250, 590))),
    "tripolis": Scenario("Houses of Tripolis 1.3"),
    "islands": Scenario(ISLANDS),
    "water": Scenario(ISLANDS, starts=((2832, 2400), (3296, 2600))),
    "glitters": Scenario("All That Glitters v3.0"),
    "comet": Scenario("Comet Catcher Remake 1.8"),
}


def start_script(case: Scenario, side: int, args: argparse.Namespace) -> str:
    """Use MikeBench's normal players and options, plus the test seed and explicit starts."""
    players = []
    for team, faction in enumerate(case.factions):
        if team == side:
            ai = ("VeinNew", VERSION, "survey")
        elif args.baseline:
            ai = ("VeinOld", VERSION, "survey")
        else:
            ai = ("BARb", "stable", "hard")
        players.append(Player(*ai, faction, team))
    script = build_script(case.name, args.game, players, args.minutes)
    script = script.replace("StartPosType=0;", f"FixedRNGSeed={args.seed};\nStartPosType={3 if case.starts else 0};")
    for team, (x, z) in enumerate(case.starts):
        key = f"AllyTeam={team};"
        script = script.replace(key, f"{key}\nStartPosX={x};\nStartPosZ={z};")
    return script.replace("Speed=20;", "Speed=80;").replace("profile=hard;", "profile=hard;\ncheating=0;")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(source: Path, destination: Path, name: str) -> dict[str, str]:
    """Freeze the package for the entire series. Only the registration name changes."""
    target = destination / "AI/Skirmish" / name / VERSION
    target.mkdir(parents=True)
    # An older checkpoint lacks the weight files added since.
    files = (*LEGACY_FILES, *(name for name in ADDED_FILES if (source / name).is_file()))
    for filename in files:
        shutil.copy2(source / filename, target)
    info = target / "AIInfo.lua"
    info.write_text(info.read_text(encoding="utf-8").replace('"Vein"', f'"{name}"'), encoding="utf-8")
    return {filename: digest(target / filename) for filename in files}


def outcome(log: str, side: int, frames: int, baseline: bool) -> dict:
    """Require actual initialization, both teams, archive provenance and a terminal event."""
    checksums = archive_checksums(log)
    required = [
        f"VeinNew-{VERSION}>: Vein | Native profile loaded: survey [ai={side}]",
        f"VeinOld-{VERSION}>: Vein | Native profile loaded: survey [ai={1 - side}]"
        if baseline else "hard AngelScript Rules!",
        "VEIN_TEAM frame=0 team=0 ", "VEIN_TEAM frame=0 team=1 ",
    ]
    for name in (["VeinNew", "VeinOld"] if baseline else ["VeinNew"]):
        for weights in ("factory weights from profile JSON", "defense-weights.json", "air-weights.json"):
            required.append(f"{name}-{VERSION}>: Vein | loaded {weights}")
    if len(checksums) != 2 or any(marker not in log for marker in required):
        raise ValueError("Missing archive, player or observer evidence")
    terminal = re.search(r"VEIN_RESULT frame=(\d+) winners=([\d,]*)", log)
    limit = re.search(r"VEIN_LIMIT frame=(\d+)", log)
    if terminal and int(terminal[1]) <= frames:
        frame = int(terminal[1])
        winner = terminal[2]
        if winner not in {"", "0", "1"}:
            raise ValueError(f"Unexpected winners for a duel: {winner}")
        result = {"": "draw", str(side): "win", str(1 - side): "loss"}[winner]
    elif limit and int(limit[1]) >= frames:
        frame, result = frames, "limit"
    else:
        raise ValueError("No game result or confirmed time limit")
    # Recoil can keep updating after GameOver. Exclude that activity.
    events = [line for line in log.splitlines() if "VeinNew-" in line and "Vein |" in line
              and (match := re.search(r"\[f=(-?\d+)\]", line)) and int(match[1]) <= frame]
    counts = {tag: sum(tag in line for line in events) for tag in (
        "completed Expansion", "completed Defense", "completed Tech", "completed UpgradeMex",
        "air transition", "reclaiming feature", "simple_assault", "squad mission", "scout checked",
    )}
    return dict(result=result, frame=frame, side=side, archives=checksums, events=counts)


def run(args: argparse.Namespace, key: str, side: int) -> dict:
    """Give each process a private writable tree. Keep its script and engine log for audit."""
    case = SCENARIOS[key]
    output = args.output / f"{key}-{side}"
    output.mkdir()
    script = start_script(case, side, args)
    (output / "script.txt").write_text(script, encoding="utf-8")
    engine = args.data / "engine" / ENGINE
    with tempfile.TemporaryDirectory(prefix="vein-duel-") as temp:
        work = Path(temp)
        shutil.copytree(args.output / "AI", work / "AI")
        manifest = json.loads((args.output / "manifest.json").read_text())
        for name, package in manifest["packages"].items():
            staged = (engine / "AI/Skirmish/BARb/stable" if name == "BARb"
                      else work / "AI/Skirmish" / name / VERSION)
            if any(digest(staged / file) != expected for file, expected in package.items()):
                raise ValueError(f"Package changed during test series: {name}")
        (work / "LuaUI/Widgets").mkdir(parents=True)
        shutil.copy2(HERE / "duel_observer.lua", work / "LuaUI/Widgets")
        (work / "cache").mkdir()
        for cache in (args.data / "cache").glob("ArchiveCache*.lua"):
            shutil.copy2(cache, work / "cache")
        config = work / "headless.cfg"
        shutil.copy2(HERE.parents[1] / "app/headless.cfg", config)
        env = dict(os.environ, SPRING_ISOLATED=str(engine), SPRING_DATADIR=str(args.data),
                   SPRING_WRITEDIR=temp, VEIN_FACTORY_CACHE=str(work / "survey"))
        if getattr(args, "trace", False):
            env["VEIN_TRACE_DIR"] = str(output)
        with (output / "stdout.txt").open("wb") as log:
            subprocess.run([engine / "spring-headless.exe", "--write-dir", work,
                            "--config", config, output / "script.txt"],
                           cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                           timeout=args.timeout, check=True)
    log = (output / "stdout.txt").read_text(encoding="utf-8", errors="replace")
    for name, package in manifest["packages"].items():
        for weights in ADDED_FILES:
            if weights in package and f"{name}-{VERSION}>: Vein | loaded {weights}" not in log:
                raise ValueError(f"{name} did not load its staged {weights}")
    result = outcome(log, side, args.minutes * 1800, bool(args.baseline))
    result["scenario"] = key
    if getattr(args, "trace", False):
        result["traces"] = sorted(path.name for path in output.glob("vein-ai*.jsonl"))
    (output / "result.json").write_text(json.dumps(result, indent=2))
    print(key, side, result["result"], result["frame"], flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="BAR data directory containing engine/ and maps/")
    parser.add_argument("output", type=Path, help="A new directory for this run")
    parser.add_argument("scenarios", nargs="+", choices=SCENARIOS)
    parser.add_argument("--candidate", type=Path, default=PACKAGE)
    parser.add_argument("--baseline", type=Path, help="Compare against a Vein package instead of BARb Hard")
    parser.add_argument("--game", default="Beyond All Reason test-32096-66fbac2")
    parser.add_argument("--seed", type=int, default=120901)
    parser.add_argument("--minutes", type=int, default=25)
    parser.add_argument("--timeout", type=int, default=300, help="Wall seconds per game")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--trace", action="store_true", help="Record structured Vein NDJSON decision traces")
    args = parser.parse_args()
    if args.jobs < 1 or not 0 < args.seed < 2**32 or args.timeout <= 0 or args.minutes <= 0:
        parser.error("Use positive time limits and worker count and a nonzero 32-bit seed.")
    args.output = args.output.resolve()
    args.data = args.data.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    engine = args.data / "engine" / ENGINE
    packages = {"VeinNew": stage(args.candidate, args.output, "VeinNew")}
    if args.baseline:
        packages["VeinOld"] = stage(args.baseline, args.output, "VeinOld")
    else:
        packages["BARb"] = {"SkirmishAI.dll": digest(engine / "AI/Skirmish/BARb/stable/SkirmishAI.dll")}
    manifest = dict(packages=packages, engine=digest(engine / "spring-headless.exe"),
                    game=args.game, minutes=args.minutes, seed=args.seed)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    cases = [(key, side) for key in dict.fromkeys(args.scenarios) for side in (0, 1)]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(lambda case: run(args, *case), cases))
    for left, right in zip(results[::2], results[1::2]):
        if left["archives"] != right["archives"]:
            raise ValueError(f"Different archives loaded in {left['scenario']} pair")
    (args.output / "results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
