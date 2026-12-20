"""Install the standalone Vein package and register its name in the BAR lobby."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from app import installation
from app.native_runtime import validate_dll


ENGINE = "recoil_2026.09.03"
AI = "Vein"
VERSION = "0.1"
BASE_FILES = ("AIInfo.lua", "AIOptions.lua", "SkirmishAI.dll", "factory-weights.json")
LEGACY_FILES = (*BASE_FILES, "defense-weights.json", "air-weights.json")
MISSION_FILE = "mission-weights.json"
TECH_FILE = "tech-weights.json"
# Files added since LEGACY_FILES, oldest first. Each earlier set stays installable.
ADDED_FILES = (MISSION_FILE, TECH_FILE)
FILES = (*LEGACY_FILES, *ADDED_FILES)


def install(engine: Path, package: Path, previous_package: Path | None = None) -> Path:
    engine = engine.absolute()
    if engine.name != ENGINE or engine.parent.name != "engine":
        raise installation.InstallationError(f"Choose the {ENGINE} folder under BAR's data/engine directory.")
    data = engine.parent.parent
    parent = engine / "AI" / "Skirmish" / AI
    target = parent / VERSION
    lobby = data / installation.LOBBY_FILE
    for path in (target, lobby):
        installation._check_links(data, path)
    if not (engine / "AI" / "Interfaces" / "C" / "0.1" / "AIInterface.dll").is_file():
        raise installation.InstallationError(f"The native AI interface is missing from {engine}.")

    source = installation._snapshot(package)
    if source is None or set(source) not in (
        {f"file:{name}" for name in BASE_FILES},
        {f"file:{name}" for name in LEGACY_FILES},
        {f"file:{name}" for name in (*LEGACY_FILES, MISSION_FILE)},
        {f"file:{name}" for name in FILES},
    ):
        raise installation.InstallationError(f"Invalid Vein package at {package}.")
    files = tuple(name for name in FILES if f"file:{name}" in source)
    validate_dll(package / "SkirmishAI.dll")
    current = installation._snapshot(target)
    if current is not None and current != source:
        if previous_package is None or current != installation._snapshot(previous_package):
            raise installation.InstallationError(
                f"A different Vein package already exists at {target}. "
                "Provide a matching checkpoint with --previous-package to update it."
            )

    old_lobby = installation._read_lobby(lobby)
    new_lobby = installation._lobby_content(old_lobby, f"{AI} {VERSION}", AI)

    def stage(root: Path) -> dict[str, Path]:
        directory = root / VERSION
        directory.mkdir()
        for name in files:
            shutil.copy2(package / name, directory / name)
        if installation._snapshot(directory) != source:
            raise installation.InstallationError("The Vein package changed during installation.")
        return {VERSION: directory}

    parent.mkdir(parents=True, exist_ok=True)
    installation._apply_versions(
        parent, {VERSION: current}, lobby, old_lobby, new_lobby, removing=False, prepare=stage,
    )
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--previous-package", type=Path, help="Checkpoint matching a previous installed package.")
    args = parser.parse_args()
    try:
        print(install(args.engine, args.package, args.previous_package))
    except (OSError, installation.InstallationError, installation.ProjectError) as error:
        parser.exit(1, f"Vein installation failed: {error}\n")


if __name__ == "__main__":
    main()
