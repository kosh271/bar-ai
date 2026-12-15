"""Run ten isolated coordination games with five paired starts and frozen AI inputs."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from run import ENGINE, PROJECT, ROOT

CASES = {
    "mixed": ("--mixed-squads", "--seed", "153"),
    "relief": ("--relief", "--seed", "157"),
    "flats-mixed": ("--free-play", "--minutes", "22", "--factions", "Armada", "Cortex",
                    "--opening", "armada-bots", "--seed", "201"),
    "world-mixed": ("--free-play", "--minutes", "22", "--map", "dworld", "--factions", "Cortex", "Armada",
                    "--opening", "cortex-bots", "--seed", "202"),
    "world-native": ("--free-play", "--minutes", "22", "--map", "dworld", "--seed", "203"),
}
MODES = ("announce", "coordinate")


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def sha256(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def freeze(bundle, data, previous):
    base = previous if previous else ROOT
    folders = ("projects/PracTacD/runtime", "projects/PracTacD/profiles/practac",
               "data/practac-d/install-preview")
    for folder in folders:
        source, destination = base / folder, bundle / folder
        if folder == "data/practac-d/install-preview":
            destination.mkdir(parents=True)
            for name in ("AIInfo.lua", "AIOptions.lua"):
                shutil.copy2(source / name, destination)
        else:
            shutil.copytree(source, destination)
    stock = previous / "stock" if previous else data / "engine" / ENGINE / "AI/Skirmish/BARb/stable"
    shutil.copytree(stock, bundle / "stock")
    overlay = bundle / "overlay"
    overlay.mkdir()
    for name in ("coordination.as", "common.lua", "orders.lua", "relay.lua", "run.py", "witness.lua"):
        shutil.copy2(PROJECT / name, overlay)
    fixture = previous / "fixture.py" if previous else ROOT / "data/practac-d-push-through/witness/run.py"
    shutil.copy2(fixture, bundle / "fixture.py")
    return {str(path.relative_to(bundle)): sha256(path) for path in bundle.rglob("*") if path.is_file()}


def run_game(label, case, mode, args, bundle):
    environment = {**os.environ, "PDC_WORKSPACE": str(ROOT)}
    for attempt in range(2):
        name = f"{label}-{case}-{mode}" + ("-retry" if attempt else "")
        folder = PROJECT / "runs" / name
        with (bundle.parent / f"{name}.stdout.txt").open("wb") as stream:
            game = subprocess.run(
                [sys.executable, str(bundle / "overlay/run.py"), name, "--bundle", str(bundle),
                 "--data", str(args.data), "--mode", mode, *CASES[case]],
                cwd=ROOT, env=environment, stdout=stream, stderr=subprocess.STDOUT,
            )
        path = folder / "result.json"
        result = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        # A failed behavioral witness is evidence. Retry only an incomplete engine run.
        if result.get("completed") or attempt:
            return {"run": name, "exit": game.returncode, "result": result}


def same_pair(case, pair):
    folders = [PROJECT / "runs" / pair[mode]["run"] for mode in MODES]
    inputs = [json.loads((folder / "inputs.json").read_text()) for folder in folders]
    for receipt in inputs:
        receipt.pop("script.txt")
    scripts = [re.sub(r"(?m)^pdc_announce=[01];$", "pdc_announce=MODE;",
                      (folder / "script.txt").read_text()) for folder in folders]
    control, execution = (pair[mode]["result"] for mode in MODES)
    return (inputs[0] == inputs[1] and scripts[0] == scripts[1]
            and control.get("archive_checksums") == execution.get("archive_checksums")
            and control.get("start_positions") == execution.get("start_positions")
            and (CASES[case][0] != "--free-play" or len(control.get("start_positions", {})) == 4))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--data", type=Path, default=Path(r"C:\Program Files\Beyond-All-Reason\data"))
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=4)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.label):
        parser.error("invalid campaign label")
    directory = PROJECT / "campaigns" / args.label
    directory.mkdir(parents=True)
    bundle = directory / "inputs"
    before = freeze(bundle, args.data, args.previous)
    dump(directory / "manifest.json", {"cases": CASES, "modes": MODES, "sha256": before,
                                       "headless_sha256": sha256(ROOT / "app/headless.py")})
    pairs = {case: {} for case in CASES}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {
            pool.submit(run_game, args.label, case, mode, args, bundle): (case, mode)
            for index, case in enumerate(sorted(CASES, key=lambda name: CASES[name][0] != "--free-play"))
            for mode in (MODES if index % 2 == 0 else MODES[::-1])
        }
        for job in as_completed(jobs):
            case, mode = jobs[job]
            game = pairs[case][mode] = job.result()
            print(case, mode, game["run"], game["result"].get("completed"),
                  game["result"].get("offers"), game["result"].get("scheduled_pushes"), flush=True)
            dump(directory / "progress.json", pairs)
    qualified = sum(
        bool(game["result"].get("completed") and game["result"].get("exit_code") == 0
             and not game["result"].get("ai_script_errors") and not game["result"].get("fixture_errors"))
        for pair in pairs.values() for game in pair.values()
    )
    checked = {case: same_pair(case, pair) if all(game["result"] for game in pair.values()) else False
               for case, pair in pairs.items()}
    unchanged = all(sha256(bundle / path) == digest for path, digest in before.items())
    failed_witnesses = [game["run"] for pair in pairs.values() for game in pair.values()
                        if (game["result"].get("witness") or {}).get("passed") is False]
    harness_passes = sum(game["exit"] == 0 for pair in pairs.values() for game in pair.values())
    dump(directory / "summary.json", {"completed_clean": qualified, "harness_passes": harness_passes,
                                     "failed_witnesses": failed_witnesses, "matched": checked,
                                     "frozen_inputs_unchanged": unchanged, "pairs": pairs})
    return int(qualified != 10 or harness_passes != 10 or not all(checked.values()) or not unchanged)


if __name__ == "__main__":
    raise SystemExit(main())
