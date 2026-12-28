"""Standalone offline read-only MCP server for BAR replay and match analysis."""

import argparse
import asyncio
from functools import wraps
from pathlib import Path
from typing import Any, Literal

from . import headless, replay_analysis


class ReplayAnalysisError(Exception):
    """A rejected or invalid replay/match analysis request."""


def create_server(repo_root: str | Path, bar_root: str | Path | None = None):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    from pydantic import BaseModel, ConfigDict, Field

    repo = Path(repo_root).expanduser().resolve()
    bar = Path(bar_root).expanduser().resolve() if bar_root is not None else None

    class CohortSpec(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        label: str
        source: Literal["replays", "matches", "both"] = "both"
        experiment_id: str | None = None
        run_ids: list[str] | None = None
        replay_files: list[str] | None = None
        project: str | None = None
        profile: str | None = None
        map_name: str | None = None
        query: str = ""
        mode: Literal["", "pvp", "vs-ai", "ai-vs-ai"] = ""
        faction: str | None = None
        focus: str | None = None
        min_seconds: float | None = None
        max_seconds: float | None = None
        limit: int = Field(default=100, ge=1, le=200)

    mcp = FastMCP(
        "BAR Replay Analysis",
        log_level="WARNING",
        instructions=(
            "Offline read-only analysis over local BAR .sdfz demos and Studio match runs. "
            "Start with summarize_replays or compare_replay_cohorts to spot win-rate, economy, "
            "and combat trends, use search_match_logs for AI errors/events across runs, and "
            "call analyze_match_timeline on outlier matches."
        ),
    )
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    def register_tool():
        def decorate(function):
            @wraps(function)
            async def run(**arguments):
                try:
                    return await asyncio.to_thread(function, **arguments)
                except (ValueError, headless.MatchError) as error:
                    raise ReplayAnalysisError(str(error)) from error

            return mcp.tool(annotations=read_only)(run)

        return decorate

    @register_tool()
    def list_replays(
        source: Literal["replays", "matches", "both"] = "both",
        query: str = "",
        mode: Literal["", "pvp", "vs-ai", "ai-vs-ai"] = "",
        map_name: str = "",
        project: str | None = None,
        profile: str | None = None,
        has_demo_only: bool = False,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List local BAR .sdfz replays and/or Studio headless matches with unified filtering."""
        return replay_analysis.list_replays(
            repo, bar, source=source, offset=offset, limit=limit, query=query,
            mode=mode, map_name=map_name, project=project, profile=profile,
            has_demo_only=has_demo_only,
        )

    @register_tool()
    def analyze_match_timeline(
        run_id: str | None = None,
        replay_file: str | None = None,
        interval_seconds: int = 60,
        include_diagnostics: bool = True,
    ) -> dict[str, Any]:
        """Extract downsampled eco/combat timeline, ratios, and turning points for one match or .sdfz replay."""
        return replay_analysis.analyze_timeline(
            repo, bar, run_id=run_id, replay_file=replay_file,
            interval_seconds=interval_seconds, include_diagnostics=include_diagnostics,
        )

    @register_tool()
    def summarize_replays(
        source: Literal["replays", "matches", "both"] = "both",
        experiment_id: str | None = None,
        run_ids: list[str] | None = None,
        replay_files: list[str] | None = None,
        project: str | None = None,
        profile: str | None = None,
        map_name: str | None = None,
        query: str = "",
        mode: Literal["", "pvp", "vs-ai", "ai-vs-ai"] = "",
        faction: str | None = None,
        focus: str | None = None,
        min_seconds: float | None = None,
        max_seconds: float | None = None,
        checkpoints: list[int] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Summarize up to 200 replays/matches into win rates, checkpoint eco/damage curves, win/loss splits, and outliers."""
        kwargs: dict[str, Any] = {
            "source": source, "experiment_id": experiment_id, "run_ids": run_ids,
            "replay_files": replay_files, "project": project, "profile": profile,
            "map_name": map_name, "query": query, "mode": mode, "faction": faction,
            "focus": focus, "min_seconds": min_seconds, "max_seconds": max_seconds,
            "limit": limit,
        }
        if checkpoints is not None:
            kwargs["checkpoints"] = checkpoints
        return replay_analysis.summarize_replays(repo, bar, **kwargs)

    @register_tool()
    def compare_replay_cohorts(
        cohort_a: CohortSpec,
        cohort_b: CohortSpec,
        checkpoints: list[int] | None = None,
    ) -> dict[str, Any]:
        """Compare two replay/match cohorts side-by-side (win rates, checkpoint curves, and B-minus-A deltas)."""
        kwargs: dict[str, Any] = {}
        if checkpoints is not None:
            kwargs["checkpoints"] = checkpoints
        return replay_analysis.compare_cohorts(
            repo, bar,
            cohort_a=cohort_a.model_dump(exclude_none=True),
            cohort_b=cohort_b.model_dump(exclude_none=True),
            **kwargs,
        )

    @register_tool()
    def search_match_logs(
        run_ids: list[str] | None = None,
        experiment_id: str | None = None,
        project: str | None = None,
        profile: str | None = None,
        map_name: str | None = None,
        pattern: str | None = None,
        preset: Literal["ai_errors", "ai_events", "tactical", "engine_errors", "gameover"] | None = None,
        ignore_case: bool = True,
        context_lines: int = 0,
        max_runs: int = 50,
        max_matches_per_run: int = 20,
        dedupe: bool = True,
    ) -> dict[str, Any]:
        """Search and deduplicate lines across up to 50 Studio infolog.txt files using presets or regex."""
        return replay_analysis.search_match_logs(
            repo, run_ids=run_ids, experiment_id=experiment_id, project=project,
            profile=profile, map_name=map_name, pattern=pattern, preset=preset,
            ignore_case=ignore_case, context_lines=context_lines, max_runs=max_runs,
            max_matches_per_run=max_matches_per_run, dedupe=dedupe,
        )

    @register_tool()
    def audit_match(run_id: str) -> dict[str, Any]:
        """Run the structured match health audit on a Studio headless match run ID."""
        return replay_analysis.audit_match_health(repo, run_id=run_id)

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parent.parent),
        help="path to the BAR AI Studio repository root",
    )
    parser.add_argument(
        "--bar-root",
        default=None,
        help="optional BAR installation root (defaults to data/settings.json or auto-discovery)",
    )
    args = parser.parse_args()
    try:
        import mcp.server.fastmcp
    except ModuleNotFoundError as error:
        if error.name != "mcp":
            raise
        parser.exit(1, "Install the MCP dependency with python -m pip install -r requirements-mcp.txt.\n")
    create_server(args.repo, args.bar_root).run(transport="stdio")


if __name__ == "__main__":
    main()
