"""Sync a profile config/script file across all sibling profiles in a Studio project."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import profile_sync, projects  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync a profile file (default config/ai.json) to all sibling profiles, preserving profile_name."
    )
    parser.add_argument("project", help="Studio project folder / short name (e.g. Zathras).")
    parser.add_argument("--source", default="zathras", help="Source profile key (default: zathras).")
    parser.add_argument("--path", default="config/ai.json", help="Relative file path inside the profile.")
    parser.add_argument(
        "--preserve-key",
        action="append",
        dest="preserve_keys",
        default=None,
        help="JSON string key to preserve in each sibling profile (repeatable; default: profile_name).",
    )
    args = parser.parse_args(argv)
    preserve_keys = tuple(args.preserve_keys) if args.preserve_keys else ("profile_name",)
    project = projects.project_path(REPO_ROOT / "projects", args.project)
    result = profile_sync.sync_profile_file(project, args.source, args.path, preserve_keys=preserve_keys)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
