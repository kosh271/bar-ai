import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.headless import MatchError
from app.studio_matches import MatchService


class StudioStorageTests(unittest.TestCase):
    def test_history_reports_artifact_sizes_replays_and_duration_across_pages(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = MatchService(Path(temporary))
            folder = service.local_data / "matches"
            for name, dur in (("match-a", "05:00"), ("match-b", "10:00"), ("smoke-c", None)):
                run = folder / name
                run.mkdir(parents=True)
                (run / "infolog.txt").write_bytes(b"12345")
                payload = {"result": "Draw."}
                if dur is not None:
                    payload["telemetry"] = {"duration": dur}
                if name == "match-b":
                    demos = run / "demos"
                    demos.mkdir()
                    (demos / "winner.sdfz").write_bytes(b"abc")
                    payload["replays"] = [{"path": "demos/winner.sdfz", "size_bytes": 3}]
                (run / "result.json").write_text(json.dumps(payload), encoding="utf-8")

            page = service.history(offset=0, limit=2)
            self.assertEqual(page["total_entries"], 3)
            self.assertEqual(page["total_runs"], 3)
            self.assertGreater(page["total_bytes"], 18)
            self.assertEqual(page["next_offset"], 2)
            second = service.history(offset=2, limit=2)
            self.assertEqual(len(second["history"]), 1)
            self.assertIsNone(second["next_offset"])
            all_entries = {entry["id"]: entry for entry in page["history"] + second["history"]}
            self.assertEqual(all_entries["match-a"]["simulated_seconds"], 300.0)
            self.assertEqual(all_entries["match-b"]["simulated_seconds"], 600.0)
            self.assertEqual(all_entries["match-b"]["replays"], [{"path": "demos/winner.sdfz", "size_bytes": 3}])
            self.assertEqual(all_entries["smoke-c"]["replays"], [])
            self.assertGreater(all_entries["match-b"]["artifact_bytes"], all_entries["match-a"]["artifact_bytes"])

            removed = service.delete_history("smoke-c")
            self.assertEqual(removed, {"removed": 1, "removed_artifacts": ["smoke-c"]})
            self.assertFalse((folder / "smoke-c").exists())
            self.assertTrue((folder / "match-b" / "demos" / "winner.sdfz").is_file())

    def test_legacy_match_summaries_are_reused_between_pages(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = MatchService(Path(temporary))
            for name in ("match-a", "match-b"):
                run = service.local_data / "matches" / name
                run.mkdir(parents=True)
                (run / "result.json").write_text('{"result":"Draw."}', encoding="utf-8")
            first = service.history(offset=0, limit=1)
            with patch.object(service, "_legacy_entry_from_dir", side_effect=AssertionError("hydrated again")):
                second = service.history(offset=first["next_offset"], limit=1)
            self.assertEqual(len(first["history"]), 1)
            self.assertEqual(len(second["history"]), 1)
            self.assertNotEqual(first["history"][0]["id"], second["history"][0]["id"])
            self.assertIsNone(second["next_offset"])

    def test_experiment_list_pages_use_index_and_details_still_have_games(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = MatchService(Path(temporary))
            for month in (1, 2):
                identifier = str(month) * 32
                workspace = service._experiment_workspace(identifier)
                workspace.mkdir(parents=True)
                service._save_experiment(workspace, {"id": identifier, "mode": "sweep", "state": "completed",
                    "started_at": f"2026-0{month}-01", "games": [{"map": "Example"}]}, None)
            with patch.object(service, "_read_experiment", side_effect=AssertionError("loaded full experiment")):
                first = service.experiment_history_page(offset=0, limit=1)
                second = service.experiment_history_page(offset=1, limit=1)
            self.assertEqual(first["experiments"][0]["id"], "2" * 32)
            self.assertNotIn("games", first["experiments"][0])
            self.assertEqual(first["next_offset"], 1)
            self.assertEqual(second["experiments"][0]["id"], "1" * 32)
            self.assertEqual(service.experiment_details("2" * 32)["games"], [{"map": "Example"}])

    def test_delete_history_deletes_replays_and_pinned_runs_while_keeping_non_run_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = MatchService(Path(temporary))
            folder = service.local_data / "matches"
            for name in ("match-a", "match-b", "smoke-c"):
                run = folder / name
                run.mkdir(parents=True)
                (run / "infolog.txt").write_bytes(b"12345")
                (run / "result.json").write_text('{"result":"Draw."}', encoding="utf-8")
            demos = folder / "match-b" / "demos"
            demos.mkdir()
            (demos / "winner.sdfz").write_bytes(b"abc")
            (folder / "match-a" / ".studio-pinned").write_bytes(b"")
            (folder / "history.json").write_text('{"version":1,"entries":[]}', encoding="utf-8")
            unrelated = folder / "notes"
            unrelated.mkdir()

            service._state.update(operation="match", state="running")
            with self.assertRaisesRegex(MatchError, "Wait for the current match or experiment"):
                service.delete_history()
            service._state.update(operation=None, state="idle")

            result = service.delete_history()
            self.assertEqual(result, {"removed": 3, "removed_artifacts": ["match-a", "match-b", "smoke-c"]})
            paged = service.history(offset=0, limit=10)
            self.assertEqual((paged["total_runs"], paged["total_bytes"], paged["total_entries"]), (0, 0, 0))
            self.assertFalse((folder / "match-a").exists())
            self.assertFalse((folder / "match-b").exists())
            self.assertFalse((folder / "smoke-c").exists())
            self.assertTrue((folder / "history.json").is_file())
            self.assertTrue(unrelated.is_dir())
