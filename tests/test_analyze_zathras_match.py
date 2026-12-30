"""Unit tests for .agents/skills/improveZathras/scripts/analyze_zathras_match.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / ".agents"
    / "skills"
    / "improveZathras"
    / "scripts"
    / "analyze_zathras_match.py"
)


def _load_analyzer():
    spec = importlib.util.spec_from_file_location("analyze_zathras_match", SCRIPT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


AZM = _load_analyzer()


def _mk_cliff_grid(w: int = 40, h: int = 40, cell_size: float = 32.0) -> dict:
    # Vertical cliff wall at x=15..16 from z=0..33; only z=34..39 is open south detour.
    rows = []
    for z in range(h):
        row = []
        for x in range(w):
            if x in (15, 16) and z <= 33:
                row.append("0")
            else:
                row.append("1")
        rows.append("".join(row))
    return {"w": w, "h": h, "cell_size": cell_size, "bot_rows": rows}


class AnalyzeZathrasMatchTests(unittest.TestCase):
    def test_cross_cliff_eco_and_blocked_factory_facing(self):
        tg = _mk_cliff_grid()
        # base east of cliff at x=20*32=640, z=4*32=128
        # eco build west of cliff at x=10*32=320, z=4*32=128 (only 320e Euclidean, >2000e path!)
        # factory at x=17*32+16=560, z=4*32=128 facing West (3) directly into cliff wall x=15..16
        events = [
            {
                "kind": "init", "frame": 1,
                "map_size": [40 * 32, 40 * 32],
                "base": [640.0, 128.0],
                "expected_hostiles": [[160.0, 160.0]],
            },
            {
                "kind": "map_survey", "frame": 1,
                "deposits": [
                    {"id": 0, "x": 640.0, "z": 64.0, "income": 5.0},
                    {"id": 1, "x": 320.0, "z": 128.0, "income": 2.0},
                ],
                "terrain_grid": tg,
            },
            {
                "kind": "order", "frame": 600, "unit_id": 1, "order_type": "build",
                "task": "Factory", "target_def": "leglab", "pos": [560.0, 128.0], "facing": 3,
            },
            {
                "kind": "order", "frame": 900, "unit_id": 2, "order_type": "build",
                "task": "Energy", "target_def": "legsolar", "pos": [320.0, 128.0], "facing": 0,
            },
            {
                "kind": "order", "frame": 100, "unit_id": 1, "order_type": "build",
                "task": "Mex", "target_def": "legmex", "pos": [640.0, 64.0], "facing": 0,
            },
        ]
        # Add snapshots spanning 120s..240s with damaged high-value combat unit unrepaired for >30s
        for f in (3600, 4200, 4800, 7200):
            events.append({
                "kind": "snapshot", "frame": f,
                "economy": {"metal_income": 8.0, "energy_income": 120.0, "metal": 150.0},
                "strategy": {"opening": "Expand"},
                "units": [
                    {"id": 10, "def": "legmex", "x": 640.0, "z": 64.0, "ready": True, "role": "extractor", "cost_metal": 50.0},
                    {"id": 20, "def": "legck", "x": 660.0, "z": 160.0, "ready": True, "role": "constructor", "cost_metal": 110.0},
                    {
                        "id": 30, "def": "legcen", "x": 500.0, "z": 300.0, "ready": True, "role": "combat",
                        "hp": 300.0, "max_hp": 840.0, "cost_metal": 140.0,
                    },
                ],
                "threats": [],
            })

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            (mdir / "zathras-ai0.jsonl").write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
            diag = AZM._analyze_zathras_trace(mdir, {"builds_by_team": {}}, {"zathras_telemetry": []})

        self.assertTrue(diag["has_terrain_grid"])
        self.assertEqual(len(diag["bad_factory_facings"]), 1)
        self.assertEqual(diag["bad_factory_facings"][0]["reason"], "faces_blocked_terrain")

        self.assertEqual(len(diag["warzone_eco_builds"]), 1)
        we = diag["warzone_eco_builds"][0]
        self.assertTrue(we["cross_cliff"])
        self.assertLess(we["dist_base"], 400)
        self.assertGreater(we["path_dist_base"], 1800)

        self.assertEqual(len(diag["unrepaired_high_value"]), 1)
        self.assertEqual(diag["unrepaired_high_value"][0]["unit_id"], 30)

        # Phase timeline has 120s and 240s samples with combat metal value
        ts = [r["t_s"] for r in diag["phase_timeline"]]
        self.assertIn(120, ts)
        self.assertIn(240, ts)
        self.assertEqual(diag["phase_timeline"][0]["combat_metal_value"], 140)

        # Mex expansion detail ranks home mex (nearest path) before cross-cliff mex
        self.assertEqual(diag["mex_expansion_detail"][0]["id"], 0)
        self.assertIsNotNone(diag["mex_expansion_detail"][0]["first_order_s"])
        self.assertEqual(diag["mex_expansion_detail"][1]["id"], 1)
        self.assertGreater(diag["mex_expansion_detail"][1]["path_dist_base"], 1800)

    def test_analyze_batch_aggregates_flags_and_ranks_losses_first(self):
        fake_reports = {
            "m-win": {
                "run_id": "m-win", "map_name": "MapA", "zathras_won": True, "duration_min": 20.0,
                "watchpoint_flags": ["order_rev_info:2u/5rev", "low_reclaim:0M/1ord"],
                "builds_by_team": {}, "trace_diagnostics": {}, "audit_markdown": "",
            },
            "m-loss-big": {
                "run_id": "m-loss-big", "map_name": "Hooked 1.1.1", "zathras_won": False, "duration_min": 18.0,
                "watchpoint_flags": ["warzone_eco_build:5", "turret_dance:2u/20sw", "low_reclaim:200M/4ord"],
                "builds_by_team": {}, "trace_diagnostics": {}, "audit_markdown": "",
            },
            "m-loss-small": {
                "run_id": "m-loss-small", "map_name": "MapB", "zathras_won": False, "duration_min": 15.0,
                "watchpoint_flags": ["turret_dance:1u/6sw"],
                "builds_by_team": {}, "trace_diagnostics": {}, "audit_markdown": "",
            },
        }
        with patch.object(AZM, "analyze", side_effect=lambda rid: fake_reports[rid]):
            batch = AZM.analyze_batch(["m-win", "m-loss-small", "m-loss-big"])

        self.assertEqual(batch["batch_count"], 3)
        self.assertEqual(batch["wins"], 1)
        self.assertEqual(batch["losses"], 2)
        self.assertEqual(batch["cross_match_flag_counts"]["low_reclaim"], 2)
        self.assertEqual(batch["cross_match_flag_counts"]["turret_dance"], 2)
        self.assertEqual(batch["cross_match_flag_counts"]["warzone_eco_build"], 1)
        self.assertNotIn("order_rev_info", batch["cross_match_flag_counts"])
        order = [r["run_id"] for r in batch["priority_focus_matches"]]
        self.assertEqual(order, ["m-loss-big", "m-loss-small", "m-win"])


if __name__ == "__main__":
    unittest.main()
