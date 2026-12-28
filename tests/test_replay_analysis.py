import asyncio
import gzip
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.client import HTTPConnection
from unittest.mock import patch

from app import replay_analysis
from app.settings import Settings, save_settings
from app.studio_mcp import StudioClient, StudioError
from app.studio_matches import MatchService
from app.studio_replays import ReplayHistory, read_replay_artifact
from app.studio_server import StudioRequestHandler, StudioServer


def _make_sample(frame: int, *, metal_used=100.0, energy_used=200.0, metal_produced=120.0, energy_produced=300.0,
                 metal_excess=5.0, energy_excess=10.0, damage_dealt=50.0, damage_received=40.0,
                 units_produced=5, units_died=1, units_killed=2) -> bytes:
    return struct.pack(
        "<i12f7i",
        frame,
        float(metal_used), float(energy_used), float(metal_produced), float(energy_produced),
        float(metal_excess), float(energy_excess), 0.0, 0.0, 0.0, 0.0,
        float(damage_dealt), float(damage_received),
        int(units_produced), int(units_died), 0, 0, 0, 0, int(units_killed),
    )


def _make_demo(
    map_name: str,
    game_id: bytes,
    timestamp: int,
    *,
    teams_spec: list[dict],
    winners: list[int],
    series_by_team: list[list[bytes]] | None = None,
    game_seconds: int = 600,
) -> bytes:
    lines = [f'[GAME] {{', f'  mapname="{map_name}";', '  gametype="Beyond All Reason test";']
    for idx in sorted({t["ally"] for t in teams_spec}):
        lines.append(f"  [ALLYTEAM{idx}] {{}}")
    for idx, t in enumerate(teams_spec):
        lines.append(f'  [TEAM{idx}] {{ allyteam={t["ally"]}; side={t["faction"]}; }}')
        if t.get("player"):
            lines.append(f'  [PLAYER{idx}] {{ name="{t["player"]}"; team={idx}; }}')
        else:
            lines.append(f'  [AI{idx}] {{ name="{t["bot_name"]}"; shortname="{t["short_name"]}"; version="{t.get("version", "1")}"; team={idx}; [OPTIONS] {{ profile={t.get("profile", "hard")}; }} }}')
    lines.append("}")
    setup = "\n".join(lines).encode("utf-8")
    packets = b"packet-stream"
    winners_bytes = bytes(winners)
    num_teams = len(teams_spec)
    player_stats = bytes(20)
    if series_by_team is None:
        series_by_team = [[_make_sample(game_seconds * 30)] for _ in range(num_teams)]
    counts = [len(s) for s in series_by_team]
    stats = struct.pack(f"<{num_teams}I", *counts) + b"".join(b"".join(s) for s in series_by_team)
    header = struct.pack(
        "<16sii256s16sQ12i",
        b"spring demofile\0", 5, 352, b"recoil_2026.09.03", game_id, timestamp,
        len(setup), len(packets), game_seconds, 100,
        1, len(player_stats), 20, num_teams, len(stats), 80, 15, len(winners_bytes),
    )
    return gzip.compress(header + setup + packets + winners_bytes + player_stats + stats)


class ReplayAnalysisTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.bar = self.root / "bar"
        (self.repo / "data" / "studio-matches" / "matches").mkdir(parents=True)
        (self.repo / "data" / "studio-matches" / "experiments").mkdir(parents=True)
        (self.bar / "data" / "demos").mkdir(parents=True)
        save_settings(self.repo / "data" / "settings.json", Settings(str(self.bar), "recoil_2026.09.03"))

    def _write_studio_match(
        self,
        run_id: str,
        *,
        map_name: str = "Hooked 1.1.1",
        outcome: str = "side1",
        winning_sides: list[int] | None = None,
        end_frame: int = 18000,
        timestamp: str = "2026-12-10T12:00:00+00:00",
        p1: tuple[str, str, str] = ("Aardvark", "mk2_config", "Armada"),
        p2: tuple[str, str, str] = ("BARb", "hard", "Cortex"),
        series: tuple[list[tuple[int, dict]], list[tuple[int, dict]]] | None = None,
        demo_bytes: bytes | None = None,
        errors: list[str] | None = None,
        ai_script_errors: int = 0,
        experiment_id: str | None = None,
    ) -> None:
        run_dir = self.repo / "data" / "studio-matches" / "matches" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        replays = []
        if demo_bytes is not None:
            (run_dir / "demos").mkdir(exist_ok=True)
            (run_dir / "demos" / f"{run_id}.sdfz").write_bytes(demo_bytes)
            replays.append({"path": f"demos/{run_id}.sdfz", "size_bytes": len(demo_bytes)})

        if winning_sides is None:
            winning_sides = [0] if outcome == "side1" else [1] if outcome == "side2" else [] if outcome == "draw" else None

        final_s1 = series[0][-1][1] if series and series[0] else {"metal_produced": 5000.0, "energy_produced": 60000.0, "metal_used": 4500.0, "energy_used": 55000.0, "metal_excess": 100.0, "energy_excess": 1000.0, "damage_dealt": 12000.0, "damage_received": 8000.0, "units_produced": 50.0, "units_killed": 25.0, "units_died": 15.0}
        final_s2 = series[1][-1][1] if series and series[1] else {"metal_produced": 4200.0, "energy_produced": 50000.0, "metal_used": 4000.0, "energy_used": 48000.0, "metal_excess": 50.0, "energy_excess": 500.0, "damage_dealt": 8000.0, "damage_received": 12000.0, "units_produced": 40.0, "units_killed": 15.0, "units_died": 25.0}

        result = {
            "timestamp": timestamp,
            "map": map_name,
            "game": "Beyond All Reason test",
            "engine": "recoil_2026.09.03",
            "outcome": outcome,
            "winning_sides": winning_sides,
            "finish_cause": "game_over" if outcome in {"side1", "side2", "draw"} else "simulated_limit",
            "elapsed_seconds": 45.0,
            "replays": replays,
            "errors": errors or [],
            "experiment_id": experiment_id,
            "players": [
                {"short_name": p1[0], "version": "1", "profile": p1[1], "faction": p1[2], "ally": 0, "name": p1[0]},
                {"short_name": p2[0], "version": "1", "profile": p2[1], "faction": p2[2], "ally": 1, "name": p2[0]},
            ],
            "projects": [{"project": p1[0]}],
            "telemetry": {
                "end_frame": end_frame,
                "end_frame_source": "game_over",
                "ai_script_errors": ai_script_errors,
                "ai_script_warnings": 0,
                "teams": [
                    {"team": 0, "side": 1, "ai": p1[0], "profile_requested": p1[1], "profile_loaded": p1[1],
                     "factory": "armlab", "opener": "2mex_solar", "factory_switches": [],
                     "ai_script_errors": ai_script_errors, "ai_script_warnings": 0, "stats": final_s1},
                    {"team": 1, "side": 2, "ai": p2[0], "profile_requested": p2[1], "profile_loaded": p2[1],
                     "factory": "corlab", "opener": "standard", "factory_switches": [],
                     "ai_script_errors": 0, "ai_script_warnings": 0, "stats": final_s2},
                ],
            },
        }
        (run_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")

        infolog_lines = ["[t=00:00:01][f=-000001] Warning: WeaponDefs: Unknown tag \"x\" in \"y\""]
        if series:
            for team_idx, seq in enumerate(series):
                for frame, st in seq:
                    infolog_lines.append(
                        f"[t=00:01:00][f={frame:07d}] Team {team_idx} stats: "
                        f"damageDealt={st.get('damage_dealt', 0)}, damageReceived={st.get('damage_received', 0)}, "
                        f"metalProduced={st.get('metal_produced', 0)}, energyProduced={st.get('energy_produced', 0)}, "
                        f"metalUsed={st.get('metal_used', 0)}, energyUsed={st.get('energy_used', 0)}, "
                        f"metalExcess={st.get('metal_excess', 0)}, energyExcess={st.get('energy_excess', 0)}, "
                        f"unitsProduced={st.get('units_produced', 0)}, unitsKilled={st.get('units_killed', 0)}, "
                        f"unitsDied={st.get('units_died', 0)}"
                    )
        if ai_script_errors:
            infolog_lines.append(f"[t=00:01:05][f=0000900] (12, 4) : ERR  : Null pointer access in commander.as")
        if errors:
            infolog_lines.extend(errors)
        (run_dir / "infolog.txt").write_text("\n".join(infolog_lines) + "\n", encoding="utf-8")

    def test_sdfz_series_ai_vs_ai_and_human_replay_compatibility(self):
        ai_demo = _make_demo(
            "All That Glitters",
            b"1" * 16,
            1700000000,
            teams_spec=[
                {"ally": 0, "faction": "Armada", "bot_name": "AI0", "short_name": "AIintest", "profile": "mk2_config"},
                {"ally": 1, "faction": "Cortex", "bot_name": "AI1", "short_name": "BARb", "profile": "hard"},
            ],
            winners=[0],
            series_by_team=[
                [_make_sample(1800, metal_produced=500, metal_excess=20), _make_sample(3600, metal_produced=1500, metal_excess=60)],
                [_make_sample(1800, metal_produced=400, metal_excess=10), _make_sample(3600, metal_produced=1100, metal_excess=30)],
            ],
            game_seconds=120,
        )
        (self.bar / "data" / "demos" / "ai_match.sdfz").write_bytes(ai_demo)

        # Existing human-only ReplayHistory.page() must still exclude AI-vs-AI demos.
        rh = ReplayHistory()
        self.assertEqual(rh.page(self.bar, offset=0, limit=10, query="", mode="")["total"], 0)
        with self.assertRaises(ValueError):
            rh.details(self.bar, "ai_match.sdfz")

        # Extended reader parses AI-vs-AI, nested [AI*][OPTIONS] profile, and full series.
        parsed = read_replay_artifact(
            self.bar, "data", "demos", "ai_match.sdfz",
            details=True, include_series=True, include_ai_only=True, include_bot_details=True,
        )
        self.assertEqual(parsed["mode"], "ai-vs-ai")
        self.assertEqual(parsed["teams"][0]["bot_details"][0]["profile"], "mk2_config")
        self.assertEqual(len(parsed["teams"][0]["series"]), 2)
        self.assertEqual(parsed["teams"][0]["series"][1]["stats"]["metal_excess"], 60.0)
        self.assertEqual(rh.list_all(self.bar, mode="ai-vs-ai")["total"], 1)

    def test_timeline_turning_points_and_noise_filtering(self):
        # Construct timeline with: metal lead flip, combat spike, eco stall, and excess spike.
        s1 = [
            (1800, {"metal_produced": 600, "energy_produced": 12000, "metal_used": 580, "energy_used": 11000, "metal_excess": 10, "energy_excess": 100, "damage_dealt": 200, "damage_received": 100, "units_produced": 10, "units_killed": 1, "units_died": 0}),
            (3600, {"metal_produced": 1800, "energy_produced": 36000, "metal_used": 1700, "energy_used": 34000, "metal_excess": 20, "energy_excess": 200, "damage_dealt": 500, "damage_received": 900, "units_produced": 20, "units_killed": 2, "units_died": 2}),
            (5400, {"metal_produced": 3600, "energy_produced": 72000, "metal_used": 2800, "energy_used": 60000, "metal_excess": 600, "energy_excess": 500, "damage_dealt": 9500, "damage_received": 2500, "units_produced": 35, "units_killed": 18, "units_died": 5}),
            (7200, {"metal_produced": 3800, "energy_produced": 76000, "metal_used": 3000, "energy_used": 63000, "metal_excess": 610, "energy_excess": 550, "damage_dealt": 10200, "damage_received": 3000, "units_produced": 38, "units_killed": 20, "units_died": 6}),
        ]
        s2 = [
            (1800, {"metal_produced": 900, "energy_produced": 15000, "metal_used": 850, "energy_used": 14000, "metal_excess": 15, "energy_excess": 100, "damage_dealt": 100, "damage_received": 200, "units_produced": 12, "units_killed": 0, "units_died": 1}),
            (3600, {"metal_produced": 1500, "energy_produced": 30000, "metal_used": 1450, "energy_used": 29000, "metal_excess": 25, "energy_excess": 200, "damage_dealt": 900, "damage_received": 500, "units_produced": 22, "units_killed": 2, "units_died": 2}),
            (5400, {"metal_produced": 2400, "energy_produced": 48000, "metal_used": 2300, "energy_used": 45000, "metal_excess": 40, "energy_excess": 300, "damage_dealt": 2500, "damage_received": 9500, "units_produced": 30, "units_killed": 5, "units_died": 18}),
            (7200, {"metal_produced": 3200, "energy_produced": 64000, "metal_used": 3000, "energy_used": 60000, "metal_excess": 50, "energy_excess": 400, "damage_dealt": 3000, "damage_received": 10200, "units_produced": 36, "units_killed": 6, "units_died": 20}),
        ]
        self._write_studio_match(
            "match-turning",
            end_frame=7200,
            series=(s1, s2),
            errors=[
                '[t=00:00:05][f=-000001] Warning: WeaponDefs: Unknown tag "foo" in "bar"',
                '[t=00:01:05][f=0001950] Skirmish AI <Aardvark-1>: (42, 7) : ERR  : Missing symbol',
            ],
            ai_script_errors=1,
        )

        tl = replay_analysis.analyze_timeline(self.repo, self.bar, run_id="match-turning", interval_seconds=60)
        self.assertEqual(tl["timeline_source"], "infolog_stats")
        tp_types = {tp["type"] for tp in tl["turning_points"]}
        self.assertIn("metal_lead_change", tp_types)
        self.assertIn("excess_spike", tp_types)
        self.assertIn("eco_stall", tp_types)
        self.assertIn("combat_spike", tp_types)
        self.assertEqual(tl["diagnostics"]["filtered_error_count"], 1)
        self.assertIn("Missing symbol", tl["diagnostics"]["filtered_errors"][0])

    def test_summarize_cohorts_and_compare_across_replays_and_matches(self):
        # Played human-vs-AI demo (mk2_config wins)
        pvp_ai = _make_demo(
            "Red Comet",
            b"2" * 16,
            1700000100,
            teams_spec=[
                {"ally": 0, "faction": "Armada", "bot_name": "AI0", "short_name": "AIintest", "profile": "mk2_config"},
                {"ally": 1, "faction": "Cortex", "player": "Alice"},
            ],
            winners=[0],
            series_by_team=[
                [_make_sample(3600, metal_produced=2200, damage_dealt=1500), _make_sample(9000, metal_produced=6200, damage_dealt=9500)],
                [_make_sample(3600, metal_produced=1800, damage_dealt=1000), _make_sample(9000, metal_produced=4900, damage_dealt=5000)],
            ],
            game_seconds=300,
        )
        (self.bar / "data" / "demos" / "alice_vs_mk2.sdfz").write_bytes(pvp_ai)

        # Studio match 1: mk2_config wins at 300s with solid eco lead
        self._write_studio_match(
            "match-mk2win",
            map_name="Red Comet",
            outcome="side1",
            end_frame=9000,
            p1=("AIintest", "mk2_config", "Armada"),
            p2=("BARb", "hard", "Cortex"),
            series=(
                [(3600, {"metal_produced": 2400, "energy_produced": 30000, "metal_used": 2300, "energy_used": 28000, "metal_excess": 20, "energy_excess": 100, "damage_dealt": 2200, "damage_received": 900, "units_produced": 25, "units_killed": 12, "units_died": 5}),
                 (9000, {"metal_produced": 6500, "energy_produced": 90000, "metal_used": 6200, "energy_used": 85000, "metal_excess": 50, "energy_excess": 200, "damage_dealt": 11000, "damage_received": 4500, "units_produced": 60, "units_killed": 40, "units_died": 12})],
                [(3600, {"metal_produced": 1900, "energy_produced": 25000, "metal_used": 1800, "energy_used": 24000, "metal_excess": 20, "energy_excess": 100, "damage_dealt": 900, "damage_received": 2200, "units_produced": 18, "units_killed": 5, "units_died": 12}),
                 (9000, {"metal_produced": 5100, "energy_produced": 70000, "metal_used": 5000, "energy_used": 68000, "metal_excess": 40, "energy_excess": 200, "damage_dealt": 4500, "damage_received": 11000, "units_produced": 45, "units_killed": 12, "units_died": 40})],
            ),
        )
        # Studio match 2: mk2_config loses despite higher metal (eco upset for winner side2!)
        self._write_studio_match(
            "match-mk2loss",
            map_name="Hooked 1.1.1",
            outcome="side2",
            end_frame=9000,
            p1=("AIintest", "mk2_config", "Armada"),
            p2=("BARb", "hard", "Cortex"),
            series=(
                [(3600, {"metal_produced": 1400, "energy_produced": 20000, "metal_used": 1200, "energy_used": 19000, "metal_excess": 400, "energy_excess": 300, "damage_dealt": 600, "damage_received": 1800, "units_produced": 15, "units_killed": 3, "units_died": 10}),
                 (9000, {"metal_produced": 7000, "energy_produced": 80000, "metal_used": 5000, "energy_used": 70000, "metal_excess": 1500, "energy_excess": 500, "damage_dealt": 4000, "damage_received": 9500, "units_produced": 40, "units_killed": 10, "units_died": 30})],
                [(3600, {"metal_produced": 2000, "energy_produced": 28000, "metal_used": 1950, "energy_used": 27000, "metal_excess": 10, "energy_excess": 100, "damage_dealt": 1800, "damage_received": 600, "units_produced": 22, "units_killed": 10, "units_died": 3}),
                 (9000, {"metal_produced": 5200, "energy_produced": 72000, "metal_used": 5100, "energy_used": 70000, "metal_excess": 20, "energy_excess": 100, "damage_dealt": 9500, "damage_received": 4000, "units_produced": 55, "units_killed": 30, "units_died": 10})],
            ),
            ai_script_errors=1,
        )
        # Baseline cohort match (baseline loses)
        self._write_studio_match(
            "match-base1",
            map_name="Red Comet",
            outcome="side2",
            end_frame=9000,
            p1=("AIintest", "mk1_config", "Armada"),
            p2=("BARb", "hard", "Cortex"),
            series=(
                [(3600, {"metal_produced": 1500, "energy_produced": 22000, "metal_used": 1400, "energy_used": 20000, "metal_excess": 30, "energy_excess": 100, "damage_dealt": 700, "damage_received": 1500, "units_produced": 16, "units_killed": 4, "units_died": 9}),
                 (9000, {"metal_produced": 4000, "energy_produced": 60000, "metal_used": 3900, "energy_used": 58000, "metal_excess": 60, "energy_excess": 200, "damage_dealt": 3500, "damage_received": 9000, "units_produced": 35, "units_killed": 10, "units_died": 28})],
                [(3600, {"metal_produced": 2100, "energy_produced": 28000, "metal_used": 2000, "energy_used": 27000, "metal_excess": 10, "energy_excess": 100, "damage_dealt": 1500, "damage_received": 700, "units_produced": 22, "units_killed": 9, "units_died": 4}),
                 (9000, {"metal_produced": 5600, "energy_produced": 78000, "metal_used": 5500, "energy_used": 75000, "metal_excess": 20, "energy_excess": 100, "damage_dealt": 9000, "damage_received": 3500, "units_produced": 55, "units_killed": 28, "units_died": 10})],
            ),
        )

        # Listing covers both sources
        listed = replay_analysis.list_replays(self.repo, self.bar, source="both", profile="mk2_config")
        self.assertEqual(listed["total"], 3)
        self.assertEqual({item["ref_type"] for item in listed["items"]}, {"replay", "match"})

        summary = replay_analysis.summarize_replays(
            self.repo, self.bar, source="both", profile="mk2_config", focus="mk2_config",
            checkpoints=(120, 300),
        )
        self.assertEqual(summary["counts"]["analyzed"], 3)
        self.assertEqual(summary["focus_summary"]["wins"], 2)
        self.assertEqual(summary["focus_summary"]["losses"], 1)
        self.assertIsNotNone(summary["wins_vs_losses"])
        self.assertEqual(len(summary["outliers"]["eco_upsets"]), 1)
        self.assertEqual(summary["outliers"]["eco_upsets"][0]["id"], "match-mk2loss")
        self.assertEqual(summary["outliers"]["script_error_runs"][0]["id"], "match-mk2loss")
        self.assertEqual(summary["outliers"]["high_excess"][0]["id"], "match-mk2loss")

        cmp_res = replay_analysis.compare_cohorts(
            self.repo, self.bar,
            cohort_a={"label": "mk1", "profile": "mk1_config", "focus": "mk1_config"},
            cohort_b={"label": "mk2", "profile": "mk2_config", "focus": "mk2_config"},
            checkpoints=(120, 300),
        )
        self.assertGreater(cmp_res["deltas_b_minus_a"]["win_rate_delta"], 0.6)
        self.assertIn("Red Comet", cmp_res["deltas_b_minus_a"]["shared_maps"])

        # Experiment summary resolution
        exp_dir = self.repo / "data" / "studio-matches" / "experiments" / "exp123"
        exp_dir.mkdir(parents=True)
        (exp_dir / "experiment.json").write_text(
            json.dumps({"experiment": {"id": "exp123", "games": [{"run_id": "match-mk2win"}, {"run_id": "match-mk2loss"}]}}),
            encoding="utf-8",
        )
        exp_sum = replay_analysis.summarize_replays(self.repo, self.bar, experiment_id="exp123", focus="mk2_config")
        self.assertEqual(exp_sum["counts"]["analyzed"], 2)
        self.assertEqual(exp_sum["focus_summary"]["win_rate"], 0.5)

    def test_search_match_logs_presets_dedupe_and_cli(self):
        self._write_studio_match("match-err1", ai_script_errors=1)
        self._write_studio_match("match-err2", ai_script_errors=1)
        self._write_studio_match("match-err3", ai_script_errors=0)
        infolog3 = self.repo / "data" / "studio-matches" / "matches" / "match-err3" / "infolog.txt"
        infolog3.write_text(
            "[f=-000001] Error: [FetchSkirmishAILibrary] unknown skirmish AI   specified\n",
            encoding="utf-8",
        )

        logs = replay_analysis.search_match_logs(self.repo, preset="ai_errors", max_runs=10)
        self.assertEqual(logs["runs_scanned"], 3)
        self.assertEqual(logs["runs_with_hits"], 3)
        self.assertTrue(any(
            "FetchSkirmishAILibrary" in item["message"] for item in logs["grouped_matches"]
        ))
        self.assertEqual(logs["grouped_matches"][0]["runs_affected"], 2)
        self.assertIn("Null pointer access", logs["grouped_matches"][0]["message"])

        with self.assertRaises(ValueError):
            replay_analysis.search_match_logs(self.repo, pattern="[unclosed")

        # CLI markdown & json smoke test
        out = io.StringIO()
        with redirect_stdout(out):
            code = replay_analysis.main([
                "--repo", str(self.repo), "--bar-root", str(self.bar),
                "search-logs", "--preset", "ai_errors", "--format", "markdown",
            ])
        self.assertEqual(code, 0)
        self.assertIn("Null pointer access", out.getvalue())

    def test_http_analysis_endpoints_and_readonly_client(self):
        self._write_studio_match("match-http1")
        server = StudioServer(("127.0.0.1", 0), projects_root=self.repo / "projects",
                              settings_path=self.repo / "data" / "settings.json")
        server.match_service = MatchService(self.repo, projects_root=self.repo / "projects")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=3)))

        def call(method: str, path: str, body: dict | None = None, *, with_token: bool = True):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            headers = {"X-Workshop-Token": server.session_token} if with_token else {}
            raw_body = None
            if body is not None:
                raw_body = json.dumps(body)
                headers["Content-Type"] = "application/json"
            try:
                conn.request(method, path, body=raw_body, headers=headers)
                with conn.getresponse() as resp:
                    return resp.status, json.loads(resp.read())
            finally:
                conn.close()

        self.assertEqual(call("GET", "/api/analysis/replays", with_token=False)[0], 401)
        status, listed = call("GET", "/api/analysis/replays?source=matches")
        self.assertEqual(status, 200)
        self.assertEqual(listed["total"], 1)

        status, tl = call("GET", "/api/analysis/timeline?run_id=match-http1&interval_seconds=60")
        self.assertEqual(status, 200)
        self.assertEqual(tl["match"]["id"], "match-http1")

        self.assertEqual(call("GET", "/api/analysis/timeline?file=../bad.sdfz")[0], 400)

        status, summed = call("POST", "/api/analysis/summarize", {"source": "matches"})
        self.assertEqual(status, 200)
        self.assertEqual(summed["counts"]["analyzed"], 1)

        status, compared = call("POST", "/api/analysis/compare", {
            "cohort_a": {"label": "a", "source": "matches"},
            "cohort_b": {"label": "b", "source": "matches"},
        })
        self.assertEqual(status, 200)
        self.assertEqual(compared["deltas_b_minus_a"]["win_rate_delta"], 0.0)

        status, searched = call("POST", "/api/analysis/search-logs", {"preset": "engine_errors"})
        self.assertEqual(status, 200)
        self.assertEqual(searched["runs_scanned"], 1)

        # StudioClient must treat /api/analysis/* as read-only on invalid responses (not _UNKNOWN_OUTCOME).
        client = StudioClient(server.server_port)
        orig_post = StudioRequestHandler.do_POST

        def corrupt_analysis(handler):
            if handler.path == "/api/analysis/summarize":
                return handler._send(200, b"not-json", "application/json")
            return orig_post(handler)

        with patch.object(StudioRequestHandler, "do_POST", corrupt_analysis):
            with self.assertRaisesRegex(StudioError, "invalid response"):
                client.request("/api/analysis/summarize", {})

    def test_symlink_rejection(self):
        outside = self.root / "outside.json"
        outside.write_text('{"map": "Hack"}', encoding="utf-8")
        bad_dir = self.repo / "data" / "studio-matches" / "matches" / "match-link"
        bad_dir.mkdir(parents=True)
        try:
            (bad_dir / "result.json").symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks require elevated privileges on this Windows host.")
        self.assertEqual(replay_analysis.list_replays(self.repo, self.bar, source="matches")["total"], 0)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install requirements-mcp.txt to test MCP")
class ReplayMcpStdioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.bar = self.root / "bar"
        (self.repo / "data" / "studio-matches" / "matches" / "match-mcp1").mkdir(parents=True)
        (self.bar / "data" / "demos").mkdir(parents=True)
        save_settings(self.repo / "data" / "settings.json", Settings(str(self.bar), "recoil_2026.09.03"))
        (self.repo / "data" / "studio-matches" / "matches" / "match-mcp1" / "result.json").write_text(
            json.dumps({
                "map": "Hooked 1.1.1", "outcome": "side1", "winning_sides": [0],
                "players": [{"short_name": "AIintest", "version": "1", "profile": "mk2", "faction": "Armada", "ally": 0}],
                "telemetry": {"end_frame": 3600, "teams": [{"team": 0, "side": 1, "ai": "AIintest", "stats": {"metal_produced": 1200}}]},
            }),
            encoding="utf-8",
        )
        (self.repo / "data" / "studio-matches" / "matches" / "match-mcp1" / "infolog.txt").write_text(
            "[f=0001800] Team 0 stats: metalProduced=600, energyProduced=10000\n", encoding="utf-8",
        )

    async def test_standalone_replay_mcp_stdio(self):
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "app.replay_mcp", "--repo", str(self.repo), "--bar-root", str(self.bar),
            cwd=Path(__file__).resolve().parent.parent,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        try:
            req_id = 0

            async def rpc(method, params):
                nonlocal req_id
                req_id += 1
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode() + b"\n")
                await proc.stdin.drain()
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=15)
                return json.loads(line)["result"]

            await rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode() + b"\n")
            await proc.stdin.drain()
            tools = {t["name"] for t in (await rpc("tools/list", {}))["tools"]}
            self.assertEqual(tools, {"list_replays", "analyze_match_timeline", "summarize_replays", "compare_replay_cohorts", "search_match_logs", "audit_match"})
            listed = (await rpc("tools/call", {"name": "list_replays", "arguments": {"source": "matches"}}))["structuredContent"]
            self.assertEqual(listed["total"], 1)
        finally:
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), timeout=10)

    def test_audit_match_health_flags_per_team_anomalies(self):
        from app.replay_analysis import _STAT_KEYS, audit_match_health
        for key in ("energy_stall_sec", "metal_stall_sec", "any_stall_sec", "mex_active", "mex_lost"):
            self.assertIn(key, _STAT_KEYS)

        run_dir = self.repo / "data" / "studio-matches" / "matches" / "match-audit1"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "result.json").write_text(json.dumps({
            "map": "TestMap",
            "outcome": "Winner: side 1.",
            "telemetry": {"teams": [
                {"team": 0, "side": 1, "ai": "Zathras", "stats": {"metal_produced": 500000.0, "energy_produced": 5000000.0, "metal_stall_sec": 100.0, "energy_stall_sec": 0.0}},
                {"team": 1, "side": 1, "ai": "Zathras", "stats": {"metal_produced": 100000.0, "energy_produced": 4000000.0, "metal_stall_sec": 300.0, "energy_stall_sec": 5.0}},
            ]},
        }), encoding="utf-8")
        (run_dir / "barai-gadgets.log").write_text("\n".join([
            "[t=00:10:00][f=0018000] [BARAI_WASTE] frame=18000 team=0 mWaste=0 mMade=500000 eWaste=100 eMade=5000000 eConv=3000000",
            "[t=00:10:00][f=0018000] [BARAI_WASTE] frame=18000 team=1 mWaste=0 mMade=100000 eWaste=10000 eMade=4000000 eConv=800000",
            "[t=00:10:00][f=0018000] [BARAI_NANO] frame=18000 team=0 n=5 bp=1000 units=700 eco=100 struct=100 repair=0 idle=100 ally=0",
            "[t=00:10:00][f=0018000] [BARAI_NANO] frame=18000 team=1 n=5 bp=1000 units=400 eco=50 struct=50 repair=0 idle=500 ally=0",
        ]) + "\n", encoding="utf-8")
        (run_dir / "infolog.txt").write_text("\n".join([
            "[t=00:00:01][f=0000150] [ZATHRAS_CHOKES] team=1 backline=0 chokes=[] patrol_segs=[]",
            "[t=00:05:00][f=0009000] [ZATHRAS_METRICS] team=1 frame=9000 posture=Expand units=20 cap=0.01 m_inc=30.0 e_inc=500.0 reclaim=0 stall_f=0 float_f=0 cmds=10/0 ema_us=10.0 mex=4 t1_con=2 t2_con=0 t2_lab=0 hub=0",
        ]) + "\n", encoding="utf-8")

        report = audit_match_health(self.repo, run_id="match-audit1")
        codes = {(f["code"], f["team"]) for f in report["flags"]}
        self.assertIn(("high_idle_nano", 1), codes)
        self.assertIn(("low_e_conv", 1), codes)
        self.assertIn(("lopsided_teammate_metal", 1), codes)
        self.assertIn(("zero_reclaim_metric", 1), codes)
        self.assertIn(("empty_chokes", 1), codes)
