import ctypes
import json
import os
import tempfile
import threading
import time
import unittest
from collections import Counter
from itertools import combinations, product
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.discovery import Installation
from app.headless import MatchError, MatchProgress, Player
from app.settings import SettingsError
from app.studio_experiments import Candidate, rankings
from app.studio_matches import MatchService, _operation_lock
from app.unit_catalog import _RANDOM_SCRIPT, scan, valid_catalog


CONTENT = {
    "maps": [{"name": "Map", "width": 512, "height": 512}],
    "games": ["Game"],
    "ais": [{"short_name": "AI", "version": "1", "name": "Display",
             "profiles": [{"key": "hard", "name": "Hard"}]}],
    "warnings": [],
}
PLAYERS = [
    {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
    {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Cortex", "ally": 1},
]


@unittest.skipUnless(os.name == "nt" and os.environ.get("BAR_AI_TEST_UNITSYNC"),
                     "Set BAR_AI_TEST_UNITSYNC to an engine folder to test its Lua parser.")
class CatalogLuaTests(unittest.TestCase):
    def test_randomized_definitions_use_repeatable_valid_samples(self):
        engine = Path(os.environ["BAR_AI_TEST_UNITSYNC"])
        with os.add_dll_directory(str(engine)):
            lib = ctypes.CDLL(str(engine / "unitsync.dll"))
            lib.lpOpenSource.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
            lib.lpOpenSource.restype = lib.lpExecute.restype = ctypes.c_int
            lib.lpErrorLog.restype = ctypes.c_char_p
            source = _RANDOM_SCRIPT + b"""
local function generate()
    math.randomseed(42)
    local models = {'arm', 'cor'}
    local options = {'a', 'b', 'c'}
    local result = {}
    for i = 1, 100 do
        local model = models[math.random(1, 2)]
        local unit = options[math.random(#options)]
        assert(model and unit)
        local real = math.random()
        local negative = math.random(-3, -1)
        assert(real >= 0 and real < 1 and negative >= -3 and negative <= -1)
        result[i] = model .. unit .. negative
    end
    return table.concat(result, ',')
end
assert(generate() == generate())
assert(not pcall(math.random, 0))
assert(not pcall(math.random, 2, 1))
assert(not pcall(math.random, 1, 2, 3))
return {}
"""
            try:
                self.assertTrue(lib.lpOpenSource(source, b"Mmeb"))
                self.assertTrue(lib.lpExecute(), (lib.lpErrorLog() or b"").decode("utf-8", "replace"))
            finally:
                lib.lpClose()


class MatchServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "scan").mkdir()
        self.installation = Installation(self.root / "bar", self.root / "bar" / "data",
                                         ("engine",), "engine", "", None)
        self.service = MatchService(self.root)
        self.service.set_parallel_games(1)
        selected = patch.object(self.service, "_selected", return_value=(self.installation, self.root / "engine"))
        storage = patch.object(self.service, "_prepare_storage", return_value=self.root / "cache")
        temp = patch("app.studio_matches.tempfile.mkdtemp", return_value=str(self.root / "scan"))
        ready = patch("app.studio_matches.discovery.engine_readiness", return_value=())
        for mock in (selected, storage, temp, ready):
            mock.start()
            self.addCleanup(mock.stop)

    def wait(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = self.service.status()
            if status["state"] not in ("running", "cancelling"):
                return status
            time.sleep(0.01)
        self.fail("worker did not finish")

    def scan(self):
        with patch("app.studio_matches.headless.scan_content", return_value=CONTENT):
            self.service.scan("bar", "engine")
            return self.wait()

    def test_record_demo_is_strict_and_result_artifacts_are_exposed(self):
        with self.assertRaisesRegex(MatchError, "record_demo must be a boolean"):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 1, record_demo=1)
        with self.assertRaisesRegex(MatchError, "record_telemetry must be a boolean"):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 1, record_telemetry=1)
        self.assertEqual(self.scan()["state"], "completed")
        run = self.service.local_data / "matches" / "match-test"
        (run / "demos").mkdir(parents=True)
        (run / "demos" / "recorded.sdfz").write_bytes(b"demo")
        telemetry = {"end_frame": 1800, "duration": "01:00", "teams": []}
        replays = [{"path": "demos/recorded.sdfz", "size_bytes": 4}]
        (run / "result.json").write_text(json.dumps({"telemetry": telemetry, "replays": replays}), encoding="utf-8")
        with patch("app.studio_matches.headless.run_match", return_value=("Done", run)) as launch:
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 1, record_demo=True, record_telemetry=True)
            status = self.wait()
            self.assertIs(launch.call_args.kwargs["record_demo"], True)
            self.assertIs(launch.call_args.kwargs["record_telemetry"], True)
        self.assertEqual(status["result"]["telemetry"], telemetry)
        self.assertEqual(status["logs"]["run_id"], "match-test")
        self.assertEqual(status["logs"]["replays"], replays)

    def test_copy_replay_refuses_to_overwrite_a_bar_demo(self):
        run = self.service.local_data / "matches" / "match-test"
        (run / "demos").mkdir(parents=True)
        source = run / "demos" / "recorded.sdfz"
        source.write_bytes(b"demo")
        (run / "result.json").write_text('{"replays":[{"path":"demos/recorded.sdfz","size_bytes":4}]}',
                                         encoding="utf-8")
        self.installation.data.mkdir(parents=True)
        copied = self.service.copy_replay("match-test", "demos/recorded.sdfz", "bar", "engine")
        self.assertEqual(Path(copied["path"]).read_bytes(), b"demo")
        source.write_bytes(b"new")
        with self.assertRaisesRegex(MatchError, "already exists"):
            self.service.copy_replay("match-test", "demos/recorded.sdfz", "bar", "engine")
        self.assertEqual(Path(copied["path"]).read_bytes(), b"demo")

    def test_scan_and_match_report_serializable_progress_and_logs(self):
        self.assertEqual(self.scan()["result"]["content"], CONTENT)

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, *,
                skip_smoke, process_started, record_demo, extra_units, capture_stats, start_options, record_telemetry=False):
            self.assertTrue(skip_smoke)
            self.assertTrue(extra_units)
            self.assertEqual(players[0].name, "Display")
            progress(MatchProgress("smoke", "Skipped"))
            progress(MatchProgress("match", "Winner: side 1.", 4, "Done"))
            return "Smoke skipped\nWinner: side 1.", self.root / "match"

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30, True, extra_units=True)
            status = self.wait()
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["phase"], "match")
        self.assertEqual(status["progress"][-1]["seconds"], 4)
        self.assertEqual(status["logs"]["directory"], str(self.root / "match"))
        json.dumps(status)
        status["progress"].clear()
        self.assertEqual(len(self.service.status()["progress"]), 2)

    def test_completed_scan_is_restored_by_a_new_service(self):
        self.assertEqual(self.scan()["state"], "completed")
        restored = MatchService(self.root)
        self.assertEqual(restored.cached_content(self.installation.root, "engine"), CONTENT)
        with patch.object(restored, "_selected", return_value=(self.installation, self.root / "engine")), \
                patch("app.studio_matches.headless.run_match", return_value=("Draw.", self.root / "match")) as run:
            self.service = restored
            restored.start(str(self.installation.root), "engine", "Game", "Map", PLAYERS, 30)
            status = self.wait()
        self.assertEqual(status["state"], "completed", status["error"])
        self.assertEqual(run.call_args.args[5][0].name, "Display")

    def test_completed_operation_has_released_the_worker_slot(self):
        published, resume, finished = threading.Event(), threading.Event(), threading.Event()
        service = self.service

        class PublicationLock:
            def __init__(self):
                self.lock = threading.Lock()

            def __enter__(self):
                self.lock.acquire()

            def __exit__(self, *_):
                terminal = (threading.current_thread().name == "studio-scan"
                            and service._state["state"] == "completed")
                self.lock.release()
                if terminal and not published.is_set():
                    published.set()
                    resume.wait(3)

        def run_worker(target):
            try:
                target()
            finally:
                finished.set()

        thread_factory = threading.Thread
        service._lock = PublicationLock()
        with patch("app.studio_matches.threading.Thread", side_effect=lambda target, **kwargs:
                   thread_factory(target=run_worker, args=(target,), **kwargs)):
            service._launch("scan", lambda: ({}, {}, "completed"))
        try:
            self.assertTrue(published.wait(3))
            self.assertEqual(service.status()["state"], "completed")
            self.assertFalse(_operation_lock.locked())
        finally:
            resume.set()
            self.assertTrue(finished.wait(3))

    def test_scan_cache_write_failure_keeps_successful_result_and_reports_warning(self):
        with patch("app.studio_matches.settings.save_content_cache",
                   side_effect=SettingsError("disk unavailable")):
            status = self.scan()
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["result"]["content"], CONTENT)
        self.assertIn("could not be saved for next run: disk unavailable", status["message"])

    def test_cancelled_scan_does_not_write_content_cache(self):
        entered, release = threading.Event(), threading.Event()

        def scan_content(*args, **kwargs):
            entered.set()
            release.wait(2)
            return CONTENT

        with patch("app.studio_matches.headless.scan_content", side_effect=scan_content):
            self.service.scan("bar", "engine")
            self.assertTrue(entered.wait(2))
            self.service.cancel()
            release.set()
            self.assertEqual(self.wait()["state"], "cancelled")
        self.assertIsNone(MatchService(self.root).cached_content(self.installation.root, "engine"))

    def test_scan_reports_map_progress_and_cancellation_as_a_terminal_status(self):
        entered = threading.Event()

        def scan_content(engine, data, write, stop, *, archive_cache, progress):
            progress(4, 12)
            entered.set()
            stop.wait(2)
            raise MatchError("Content scan cancelled.")

        with patch("app.studio_matches.headless.scan_content", side_effect=scan_content):
            job = self.service.scan("bar", "engine")
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.service.status()["scan_progress"], {"checked": 4, "total": 12})
            self.service.cancel(job["id"])
            status = self.wait()
            self.assertEqual(status["state"], "cancelled")
            self.assertIsNone(status["error"])
            self.assertEqual(self.service.cancel(job["id"])["state"], "cancelled")

    def test_match_status_checks_each_stage_process_and_reports_exit(self):
        self.scan()
        smoke_ready, match_ready, advance, finish = (threading.Event() for _ in range(4))
        smoke, match = MagicMock(), MagicMock()
        smoke.pid, match.pid = 123, 456
        smoke.poll.return_value = None
        match.poll.return_value = None

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, *,
                skip_smoke, process_started, record_demo, extra_units, capture_stats, start_options, record_telemetry=False):
            process_started(smoke)
            smoke_ready.set()
            advance.wait(2)
            progress(MatchProgress("smoke", "Passed", 1))
            progress(MatchProgress("match", "Running"))
            process_started(match)
            match_ready.set()
            finish.wait(2)
            progress(MatchProgress("match", "Failed", 1, "Engine failed"))
            return "Engine failed", self.root / "match"

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
            try:
                self.assertTrue(smoke_ready.wait(2))
                time.sleep(0.05)
                status = self.service.status()
                self.assertEqual((status["phase"], status["engine"]["state"]), ("smoke", "running"))
                self.assertGreater(status["phase_elapsed_seconds"], 0)
                self.assertEqual(status["games"][0]["state"], "smoke")
                self.assertEqual(status["games"][0]["pid"], 123)
                smoke_elapsed = status["phase_elapsed_seconds"]
                smoke.poll.return_value = 7
                self.assertEqual(self.service.status()["engine"], {"state": "exited", "exit_code": 7})
                advance.set()
                self.assertTrue(match_ready.wait(2))
                status = self.service.status()
                self.assertEqual((status["phase"], status["engine"]["state"]), ("match", "running"))
                self.assertEqual(status["games"][0]["pid"], 456)
                self.assertGreater(status["games"][0]["elapsed_seconds"], 0)
                self.assertLess(status["phase_elapsed_seconds"], smoke_elapsed)
                match.poll.return_value = 9
                self.assertEqual(self.service.status()["engine"], {"state": "exited", "exit_code": 9})
            finally:
                advance.set()
                finish.set()
            status = self.wait()
        self.assertEqual(status["state"], "failed")
        self.assertIsNone(status["engine"])
        self.assertEqual((status["games"][0]["state"], status["games"][0]["pid"]), ("failed", 456))

    def test_unexpected_worker_exit_is_not_left_running(self):
        self.scan()
        with patch("app.studio_matches.headless.run_match", side_effect=SystemExit):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
            status = self.wait()
        self.assertEqual(status["state"], "failed")
        self.assertIn("worker stopped unexpectedly", status["error"])

    def test_cancel_and_no_overlapping_operations(self):
        entered = threading.Event()

        def scan(engine, data, write, stop, **kwargs):
            entered.set()
            stop.wait(2)
            raise MatchError("Content scan cancelled.")

        with patch("app.studio_matches.headless.scan_content", side_effect=scan):
            self.service.scan("bar", "engine")
            self.assertTrue(entered.wait(2))
            with self.assertRaises(MatchError):
                self.service.scan("bar", "engine")
            other = MatchService(self.root)
            with self.assertRaises(MatchError):
                other.scan("bar", "engine")
            self.service.cancel()
            status = self.wait()
        self.assertEqual(status["state"], "cancelled")
        self.assertTrue(status["cancel_requested"])
        self.assertIn("cancelled", status["message"])
        self.assertIn("output", status["logs"])

    def test_invalid_selection_and_smoke_failure_are_visible(self):
        self.scan()
        invalid = [dict(player) for player in PLAYERS]
        invalid[0]["profile"] = "unknown"
        self.service.start("bar", "engine", "Game", "Map", invalid, 30)
        status = self.wait()
        self.assertEqual(status["state"], "failed")
        self.assertIn("Profile", status["error"])

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, *,
                skip_smoke, process_started, record_demo, extra_units, capture_stats, start_options, record_telemetry=False):
            progress(MatchProgress("smoke", "Failed", 1, "Smoke logs: smoke"))
            return "Smoke test failed", self.root / "smoke"

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
            status = self.wait()
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"], "Smoke test failed")
        self.assertEqual(status["logs"]["smoke_directory"], "smoke")

    def test_failed_rescan_invalidates_old_choices(self):
        self.scan()
        with patch("app.studio_matches.headless.scan_content", side_effect=MatchError("scan failure")):
            self.service.scan("bar", "engine")
            self.assertIn("scan failure", self.wait()["error"])
        self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
        self.assertIn("Scan installed", self.wait()["error"])

    def test_catalog_reports_game_data_without_discarding_match_scan(self):
        self.scan()
        catalog = {"game": "Game", "units": [{"id": "factory", "name": "", "builds": ["unit"]}], "warnings": []}
        with patch("app.studio_matches.headless.scan_units", return_value=catalog):
            self.service.catalog("bar", "engine", "Game")
            status = self.wait()
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["result"]["catalog"], catalog)
        self.assertEqual(self.service.latest_catalog(), catalog)
        def fail_smoke(engine, data, local, map_name, game, players, minutes, stop, progress, *,
                       skip_smoke, process_started, record_demo, extra_units, capture_stats, start_options, record_telemetry=False):
            progress(MatchProgress("smoke", "Failed"))
            return "Smoke test failed", self.root
        with patch("app.studio_matches.headless.run_match", side_effect=fail_smoke):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
            self.assertEqual(self.wait()["error"], "Smoke test failed")

    def test_catalog_validation_rejects_duplicate_and_invalid_units(self):
        catalog = {"game": "Game", "units": [{"id": "unit", "name": "", "builds": ["unit2"]}], "warnings": []}
        self.assertTrue(valid_catalog(catalog))
        catalog["units"].append({"id": "UNIT", "name": "", "builds": []})
        self.assertFalse(valid_catalog(catalog))
        catalog["units"].pop()
        catalog["units"][0]["builds"] = [""]
        self.assertFalse(valid_catalog(catalog))

    def test_catalog_cancel_requires_the_current_operation_id(self):
        entered = threading.Event()

        def scan_units(engine, data, write, game, stop, **kwargs):
            entered.set()
            stop.wait(2)
            raise MatchError("Catalog cancelled.")

        with patch("app.studio_matches.headless.scan_units", side_effect=scan_units):
            job = self.service.catalog("bar", "engine", "Game")
            self.assertTrue(entered.wait(2))
            with self.assertRaises(MatchError):
                self.service.cancel("old-job")
            self.assertFalse(self.service.status()["cancel_requested"])
            self.service.cancel(job["id"])
            self.assertEqual(self.wait()["state"], "cancelled")
            self.assertIsNone(self.service.latest_catalog())

    def test_latest_catalog_loads_legacy_scan_and_replaces_it_only_on_success(self):
        scans = self.root / "data" / "studio-matches" / "scans"
        old = scans / "catalog-old"
        old.mkdir(parents=True)
        first = {"game": "Old", "units": [{"id": "armck", "name": "Old name", "builds": []}], "warnings": []}
        (old / "units.json").write_text(json.dumps(first), encoding="utf-8")
        self.assertEqual(self.service.latest_catalog(), first)
        newer = {"game": "New", "units": [{"id": "armck", "name": "New name", "builds": []}], "warnings": []}
        with patch("app.studio_matches.headless.scan_units", return_value=newer):
            self.service.catalog("bar", "engine", "New")
            self.assertEqual(self.wait()["state"], "completed")
        self.assertEqual(MatchService(self.root).latest_catalog(), newer)
        with patch("app.studio_matches.headless.scan_units", side_effect=MatchError("bad scan")):
            self.service.catalog("bar", "engine", "Game")
            self.assertEqual(self.wait()["state"], "failed")
        self.assertEqual(MatchService(self.root).latest_catalog(), newer)
        (self.root / "data" / "studio-matches" / "latest-catalog.json").write_text("bad", encoding="utf-8")
        with self.assertRaisesRegex(MatchError, "Cannot read saved unit catalog"):
            self.service.latest_catalog()

    def test_catalog_closes_dll_directory_after_load_or_init_failure(self):
        directory = MagicMock()
        lib = MagicMock()
        lib.Init.return_value = 0
        lib.GetNextError.return_value = b"init failed"
        with patch("app.unit_catalog.os.add_dll_directory", return_value=directory, create=True), \
                patch("app.unit_catalog.ctypes.CDLL", side_effect=OSError("load failed")):
            with self.assertRaises(OSError):
                scan(self.root, "Game")
        directory.__exit__.assert_called_once()
        directory.reset_mock()
        with patch("app.unit_catalog.os.add_dll_directory", return_value=directory, create=True), \
                patch("app.unit_catalog.ctypes.CDLL", return_value=lib):
            with self.assertRaisesRegex(RuntimeError, "init failed"):
                scan(self.root, "Game")
        directory.__exit__.assert_called_once()

    def test_catalog_does_not_pop_parent_for_non_table_build_options(self):
        lib = MagicMock()
        lib.Init.return_value = 1
        lib.GetPrimaryModCount.return_value = 1
        lib.GetPrimaryModInfoCount.return_value = 1
        lib.GetInfoKey.return_value = b"name"
        lib.GetInfoType.return_value = b"string"
        lib.GetInfoValueString.return_value = b"Game"
        lib.GetPrimaryModArchive.return_value = b"game.sdz"
        lib.GetNextError.return_value = b""
        lib.OpenFileVFS.return_value = 0
        lib.lpOpenSource.return_value = lib.lpExecute.return_value = lib.lpRootTable.return_value = 1
        lib.lpSubTableStr.side_effect = lambda key: 0 if key == b"buildoptions" else 1
        lib.lpGetIntKeyListCount.return_value = 0
        lib.lpGetStrKeyListCount.return_value = 2
        lib.lpGetStrKeyListEntry.side_effect = [b"bad", b"good"]
        lib.lpGetKeyExistsStr.side_effect = [1, 0]
        lib.lpGetStrKeyStrVal.return_value = b""
        with patch("app.unit_catalog.os.add_dll_directory", create=True), \
                patch("app.unit_catalog.ctypes.CDLL", return_value=lib):
            catalog = scan(self.root, "Game")
        self.assertIsNone(catalog["units"][0]["builds"])
        self.assertEqual(catalog["units"][1]["builds"], [])
        self.assertEqual(lib.lpPopTable.call_count, 3)

    def test_deadline_is_reported_as_failure(self):
        self.scan()

        class ImmediateTimer:
            daemon = False

            def __init__(self, _seconds, callback):
                self.callback = callback

            def start(self):
                self.callback()

            def cancel(self):
                pass

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, *,
                skip_smoke, process_started, record_demo, extra_units, capture_stats, start_options, record_telemetry=False):
            self.assertTrue(stop.is_set())
            raise MatchError("Stopped")

        with patch("app.studio_matches.threading.Timer", ImmediateTimer), \
                patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
            status = self.wait()
        self.assertEqual(status["state"], "failed")
        self.assertIn("real-time deadline", status["error"])

    def test_late_timeout_does_not_stop_the_next_match(self):
        self.scan()
        callbacks = []

        def timer(_seconds, callback):
            callbacks.append(callback)
            return MagicMock()

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            if len(callbacks) == 2:
                callbacks[0]()
                if stop.is_set():
                    raise MatchError("The previous match stopped this match.")
            return "Draw.", self.root / "match"

        with patch("app.studio_matches.threading.Timer", side_effect=timer), \
                patch("app.studio_matches.headless.run_match", side_effect=run):
            for _ in range(2):
                self.service.start("bar", "engine", "Game", "Map", PLAYERS, 30)
                status = self.wait()
                self.assertEqual(status["state"], "completed", status["error"])

    def test_engine_path_traversal_is_rejected(self):
        with patch.object(self.service, "_selected", wraps=MatchService._selected.__get__(self.service)):
            self.service.scan("bar", "..")
            status = self.wait()
        self.assertEqual(status["state"], "failed")
        self.assertIn("Invalid engine folder", status["error"])


SERIES_CONTENT = {
    "maps": [
        {"name": "Map", "width": 512, "height": 512},
        {"name": "Map2", "width": 1024, "height": 1024},
    ],
    "games": ["Game"],
    "ais": [
        {
            "short_name": "AI",
            "version": "1",
            "name": "My AI",
            "profiles": [
                {"key": "hard", "name": "Hard"},
                {"key": "fast", "name": "Fast"},
            ],
        },
        {
            "short_name": "BARb",
            "version": "stable",
            "name": "BARbarIAn",
            "profiles": [{"key": "hard", "name": "Hard"}],
        },
    ],
    "warnings": [],
}


class BenchmarkSeriesAndHistoryTests(unittest.TestCase):
    def setUp(self):
        import shutil as _shutil

        self._shutil = _shutil
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.projects = self.root / "projects"
        self.projects.mkdir()
        (self.root / "scan").mkdir()
        self.bar_root = self.root / "bar"
        self.data = self.bar_root / "data"
        self.engine = "engine"
        stock = self.data / "engine" / self.engine / "AI" / "Skirmish" / "BARb" / "stable"
        stock.mkdir(parents=True)
        (stock / "AIInfo.lua").write_text(
            "local infos = {\n"
            "{ key = 'shortName', value = 'BARb' },\n"
            "{ key = 'version', value = 'stable' },\n"
            "{ key = 'name', value = 'BARbarIAn' },\n"
            "}\nreturn infos\n",
            encoding="utf-8",
        )
        (stock / "AIOptions.lua").write_text(
            "local options = {\n{key='profile', def='hard'},\n{key='game_config', def=true},\n}\nreturn options\n",
            encoding="utf-8",
        )
        (stock / "SkirmishAI.dll").write_bytes(b"dll")
        self.installation = Installation(self.bar_root, self.data, (self.engine,), self.engine, "", None)
        self.service = MatchService(self.root, projects_root=self.projects)
        self.service.set_parallel_games(1)
        for mock in (
            patch.object(self.service, "_selected", return_value=(self.installation, self.data / "engine" / self.engine)),
            patch("app.studio_matches.discovery.engine_readiness", return_value=()),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def wait(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = self.service.status()
            if status["state"] not in ("running", "cancelling"):
                return status
            time.sleep(0.01)
        self.fail("worker did not finish")

    def scan(self):
        with patch("app.studio_matches.tempfile.mkdtemp", return_value=str(self.root / "scan")), \
                patch("app.studio_matches.headless.scan_content", return_value=SERIES_CONTENT):
            self.service.scan(self.bar_root, self.engine)
            return self.wait()

    def test_multi_ai_team_rosters_2v2_and_asymmetric(self):
        self.scan()
        recorded = []

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            recorded.append([(p.short_name, p.profile, p.faction, p.ally, p.name) for p in players])
            progress(MatchProgress("match", "Winner: side 1.", 1, "Done"))
            return "Winner: side 1.", self.root / "match"

        roster_2v2 = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "AI", "version": "1", "profile": "fast", "faction": "Cortex", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Armada", "ally": 1},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Legion", "ally": 1},
        ]
        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start(self.bar_root, self.engine, "Game", "Map", roster_2v2, 20, True)
            self.assertEqual(self.wait()["state"], "completed")
            self.service.start(self.bar_root, self.engine, "Game", "Map", roster_2v2[:3], 20, True)
            self.assertEqual(self.wait()["state"], "completed")

        self.assertEqual(len(recorded[0]), 4)
        self.assertEqual(recorded[0][1], ("AI", "fast", "Cortex", 0, "My AI"))
        self.assertEqual(len(recorded[1]), 3)

    def test_sequential_benchmark_series_maps_factions_swapping_and_tallies(self):
        self.scan()
        calls = []
        options = {"starting_metal": 0, "starting_energy": 3500,
                   "starter_base": False, "build_turret": True}
        seen_options = []
        outcomes = [
            "Smoke test passed.\nWinner: side 1.",
            "Smoke test passed.\nWinner: side 2.",
            "Smoke test passed.\nDraw.",
            MatchError("Engine crashed"),
        ]

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            idx = len(calls)
            calls.append((map_name, [(p.short_name, p.faction, p.ally) for p in players]))
            seen_options.append(kwargs["start_options"])
            item = outcomes[idx]
            if isinstance(item, Exception):
                raise item
            run_dir = local / "matches" / f"match-{idx}"
            run_dir.mkdir(parents=True)
            (run_dir / "result.json").write_text(json.dumps({"telemetry": {
                "teams": [{"team": 0, "side": players[0].ally + 1, "stats": {"damage_dealt": idx + 1}}],
            }}), encoding="utf-8")
            progress(MatchProgress("match", "Done", 2))
            return item, run_dir

        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        series = {
            "games": 4,
            "swap_sides": True,
            "maps": ["Map", "Map2"],
            "faction_pairs": [["Armada", "Cortex"], ["Legion", "Armada"]],
        }
        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start(self.bar_root, self.engine, "Game", "Map", players, 30, True,
                               series=series, start_options=options)
            status = self.wait()

        self.assertEqual(status["state"], "completed")
        tally = status["result"]["series"]
        self.assertEqual((tally["side1_wins"], tally["side2_wins"], tally["draws"], tally["failures"]), (2, 0, 1, 1))
        self.assertEqual(tally["completed_games"], 4)
        self.assertEqual(calls[0], ("Map", [("AI", "Armada", 0), ("BARb", "Cortex", 1)]))
        self.assertEqual(calls[1], ("Map2", [("AI", "Legion", 1), ("BARb", "Armada", 0)]))
        self.assertEqual(calls[2][0], "Map")
        self.assertEqual(calls[3][0], "Map2")
        self.assertEqual(seen_options, [options] * 4)
        self.assertIsNot(seen_options[0], options)
        self.assertEqual(self.service.history()[0]["start_options"], options)
        rows = status["games"]
        self.assertEqual([row["state"] for row in rows], ["completed", "completed", "draw", "failed"])
        self.assertEqual([row["winner_side"] for row in rows], [1, 2, None, None])
        self.assertEqual(rows[1]["telemetry"]["teams"][0]["stats"]["damage_dealt"], 2)
        self.assertEqual(rows[0]["logs"]["run_id"], "match-0")

    def test_mid_series_cancellation_stops_active_game_and_prevents_next(self):
        self.scan()
        entered = threading.Event()
        calls = []

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            calls.append(map_name)
            if len(calls) == 2:
                entered.set()
                stop.wait(2)
                raise MatchError("Stopped by user.")
            return "Winner: side 1.", self.root / "match-1"

        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start(
                self.bar_root, self.engine, "Game", "Map", players, 30, True,
                series={"games": 5, "swap_sides": False, "maps": ["Map", "Map2"]},
            )
            self.assertTrue(entered.wait(2))
            active = self.service.status()["games"]
            self.assertEqual(active[0]["state"], "completed")
            self.assertEqual([row["state"] for row in active[2:]], ["queued"] * 3)
            self.assertEqual(active[2]["players"][0]["profile"], "hard")
            self.service.cancel()
            status = self.wait()

        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(len(calls), 2)
        self.assertEqual(status["series"]["side1_wins"], 1)
        self.assertEqual(status["series"]["cancelled"], 1)
        self.assertEqual([row["state"] for row in status["games"]],
                         ["completed", "cancelled", "not_run", "not_run", "not_run"])
        history = self.service.history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["state"], "cancelled")

    def test_parallel_queue_refills_a_slot_and_cancels_one_game_independently(self):
        self.scan()
        first, second, third = (threading.Event() for _ in range(3))
        release_second, release_third = threading.Event(), threading.Event()
        started = {}

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            process = MagicMock(pid=minutes + 100)
            process.poll.return_value = None
            kwargs["process_started"](process)
            started[minutes] = stop
            {10: first, 20: second, 30: third}[minutes].set()
            if minutes == 10:
                stop.wait(3)
            else:
                {20: release_second, 30: release_third}[minutes].wait(3)
            return "Winner: side 1.", self.root / f"match-{minutes}"

        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        with patch("app.studio_matches.headless.run_match", side_effect=run):
            try:
                receipts = []
                for minutes in (10, 20, 30):
                    accepted = self.service.start(self.bar_root, self.engine, "Game", "Map", players, minutes, True,
                                                  parallel_games=2)
                    receipts.append(accepted["submission"])
                self.assertTrue(first.wait(2))
                self.assertTrue(second.wait(2))
                self.assertFalse(third.is_set())
                status = self.service.status()
                self.assertEqual([receipt["queue_id"] for receipt in receipts], [status["id"]] * 3)
                self.assertEqual([receipt["batch_id"] for receipt in receipts], [row["batch_id"] for row in status["games"]])
                self.assertEqual([receipt["first_game_index"] for receipt in receipts], [1, 2, 3])
                self.assertEqual([receipt["game_count"] for receipt in receipts], [1, 1, 1])
                self.assertEqual([(row["state"], row["pid"]) for row in status["games"]],
                                 [("running", 110), ("running", 120), ("queued", None)])
                self.service.cancel_game(status["id"], status["games"][0]["game_index"])
                self.assertTrue(third.wait(2))
                self.assertFalse(started[20].is_set())
                self.assertFalse(started[30].is_set())
            finally:
                release_second.set()
                release_third.set()
            status = self.wait()
        self.assertEqual([row["state"] for row in status["games"]], ["cancelled", "completed", "completed"])
        self.assertEqual(len(self.service.history()), 3)

    def test_test_queue_waits_at_zero_and_resumes_at_the_detected_limit(self):
        self.scan()
        with patch.object(self.service, "_processor_cores", 2), \
                patch("app.studio_matches.headless.run_match", return_value=("Draw.", self.root / "match")) as launch:
            self.service.start(self.bar_root, self.engine, "Game", "Map", PLAYERS, 20, True, parallel_games=0)
            try:
                self.assertEqual(self.service.status()["games"][0]["state"], "queued")
                launch.assert_not_called()
                for invalid in (-1, 3, True, 1.5):
                    with self.assertRaisesRegex(MatchError, "between 0 and 2"):
                        self.service.set_parallel_games(invalid)
                self.service.set_parallel_games(2)
                status = self.wait()
            finally:
                if self.service.is_busy():
                    self.service.cancel()
                    self.wait()
        self.assertEqual(status["games"][0]["state"], "draw")
        launch.assert_called_once()

    def test_cancelling_queue_rejects_an_in_flight_submission(self):
        self.scan()
        entered, preparing, continue_preparation = (threading.Event() for _ in range(3))
        errors = []
        prepare = self.service._prepare_batch

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            entered.set()
            stop.wait(3)
            raise MatchError("Stopped by user.")

        def delayed_prepare(*args, **kwargs):
            preparing.set()
            continue_preparation.wait(3)
            return prepare(*args, **kwargs)

        # The generic test roster contains two profiles of the same installed AI.
        def start():
            try:
                self.service.start(self.bar_root, self.engine, "Game", "Map", PLAYERS, 20, True)
            except MatchError as error:
                errors.append(str(error))

        with patch("app.studio_matches.headless.run_match", side_effect=run) as launch:
            start()
            self.assertTrue(entered.wait(2), errors)
            with patch.object(self.service, "_prepare_batch", side_effect=delayed_prepare):
                submitter = threading.Thread(target=start, daemon=True)
                submitter.start()
                try:
                    self.assertTrue(preparing.wait(2))
                    self.service.cancel()
                    self.assertEqual(self.wait()["state"], "cancelled")
                finally:
                    continue_preparation.set()
                    submitter.join(3)
        self.assertEqual(errors, ["The test queue was cancelled before the games could be added."])
        launch.assert_called_once()

    @unittest.skipUnless(os.name != "invalid" and __import__("shutil").which("git"), "Git required")
    def test_persistent_history_checkpoint_drift_legacy_and_filtering(self):
        from app import installation, project_history
        from app.projects import create_project

        source = self.root / "stock-src"
        (source / "config" / "hard").mkdir(parents=True)
        (source / "script" / "hard").mkdir(parents=True)
        (source / "config" / "hard" / "settings.json").write_text("{}", encoding="utf-8")
        (source / "script" / "hard" / "init.as").write_text("init", encoding="utf-8")
        (source / "script" / "hard" / "main.as").write_text("main", encoding="utf-8")
        project = create_project(self.projects, "AI", source)
        project_history.ensure(project)
        head = project_history.list_checkpoints(project)[0]["id"]
        installation.install(project, self.data, self.engine, lambda _m: True)

        self.scan()
        matches_dir = self.service.local_data / "matches"
        matches_dir.mkdir(parents=True, exist_ok=True)
        run1 = matches_dir / "match-run1"
        run1.mkdir()
        (run1 / "result.json").write_text(json.dumps({"result": "Winner: side 1."}), encoding="utf-8")

        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        with patch("app.studio_matches.headless.run_match", return_value=("Winner: side 1.", run1)):
            self.service.start(self.bar_root, self.engine, "Game", "Map", players, 30, True)
            self.assertEqual(self.wait()["state"], "completed")

        enriched = json.loads((run1 / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(enriched["projects"][0]["checkpoint"], head)
        self.assertTrue(enriched["projects"][0]["clean"])

        # Dirty project and install drift for run 2 (with external path never leaked)
        (project / "profiles" / "hard" / "script" / "main.as").write_text("edited", encoding="utf-8")
        external_dir = self.root / "outside"
        external_dir.mkdir()
        with patch("app.studio_matches.headless.run_match", return_value=("Engine failed (exit 1)", external_dir)):
            self.service.start(self.bar_root, self.engine, "Game", "Map2", players, 30, True)
            self.assertEqual(self.wait()["state"], "failed")

        # Legacy unindexed result.json with script.txt
        legacy_dir = matches_dir / "match-legacy"
        legacy_dir.mkdir()
        (legacy_dir / "result.json").write_text(json.dumps({"result": "Draw."}), encoding="utf-8")
        (legacy_dir / "script.txt").write_text(
            "[GAME]\n{\nMapName=LegacyMap;\nGameType=Game;\n"
            "[AI0]\n{\nShortName=BARb;\nVersion=stable;\nTeam=0;\n[OPTIONS]\n{\nprofile=hard;\n}\n}\n"
            "[TEAM0]\n{\nAllyTeam=0;\nSide=Armada;\n}\n}\n",
            encoding="utf-8",
        )

        restarted = MatchService(self.root, projects_root=self.projects)
        all_entries = restarted.history()
        self.assertEqual(len(all_entries), 3)
        self.assertEqual(len(restarted.history(project="AI")), 2)
        self.assertEqual(len(restarted.history(map_name="LegacyMap")), 1)
        self.assertEqual(len(restarted.history(checkpoint=head[:10])), 2)
        dirty_entry = next(e for e in all_entries if e["state"] == "failed")
        self.assertIsNone(dirty_entry["run_dir"])
        self.assertTrue(dirty_entry["projects"][0]["uncheckpointed_changes"])
        self.assertTrue(dirty_entry["projects"][0]["install_drift"])
        self.assertFalse(dirty_entry["projects"][0]["clean"])

    def test_project_snapshot_checks_each_selected_runtime_and_profile(self):
        project = self.projects / "AI"
        project.mkdir()
        (project / "project.json").write_text("{}", encoding="utf-8")
        native_version = "1-" + "a" * 16
        status = {
            "status": "up_to_date",
            "deployments": [
                {"version": "1", "profiles": [{"key": "hard"}]},
                {"version": native_version, "profiles": [{"key": "dev"}]},
            ],
            "pending_profiles": [{"key": "needs-build", "status": "build_required"}],
        }
        stock = Player("AI", "1", "hard", "Armada", 0, "Stock")
        custom = Player("AI", native_version, "dev", "Cortex", 1, "Custom")
        unmanaged = Player("AI", "stable", "dev", "Cortex", 1, "Unmanaged")
        wrong_profile = Player("AI", native_version, "needs-build", "Cortex", 1, "Old native")
        with patch("app.studio_matches.installation.inspect_status", return_value=status), patch(
            "app.studio_matches.project_history.status_summary",
            return_value={"checkpoint": "a" * 40, "dirty": False},
        ):
            clean, = self.service._capture_project_snapshots([stock, custom], self.data, self.engine)
            self.assertTrue(clean["clean"])
            for other in (unmanaged, wrong_profile):
                with self.subTest(other=other):
                    drift, = self.service._capture_project_snapshots([stock, other], self.data, self.engine)
                    self.assertEqual(drift["install_status"], "version_drift")
                    self.assertTrue(drift["install_drift"])
                    self.assertFalse(drift["clean"])

    def test_default_parallel_games_observes_cpu_and_memory_budgets(self):
        for cores, memory, expected in ((32, 64_000_000_000, 8), (32, 128_000_000_000, 15),
                                        (4, 128_000_000_000, 4), (8, 7_000_000_000, 0), (8, None, 1)):
            with self.subTest(cores=cores, memory=memory):
                with patch("app.studio_matches.game_capacity", return_value=(cores, memory)):
                    self.assertEqual(MatchService(self.root).capacity()["parallel_games"], expected)

    def test_tournament_budget_modes_cover_every_pairing_without_a_wall_clock_limit(self):
        self.scan()
        players = [*PLAYERS, {**PLAYERS[1], "faction": "Legion"}]
        for mode, target, expected in (("coverage", None, 12), ("resolution", 20, 18),
                                       ("resolution", 5, 60)):
            with self.subTest(mode=mode, target=target):
                with patch("app.studio_matches.headless.run_match", side_effect=MatchError("fixture")):
                    self.service.start_experiment(
                        self.bar_root, self.engine, "Game", ["Map", "Map2"], 1, None, None,
                        "tournament", players, limit_mode=mode, win_rate_step=target,
                    )
                    experiment = self.wait()["experiment"]
                self.assertIsNone(experiment["seconds_limit"])
                self.assertEqual(experiment["completed_games"], expected)
                if mode == "resolution":
                    self.assertEqual(experiment["coverage"]["min_decided_per_matchup"], 0)
                schedule = experiment["schedule"]
                self.assertEqual(len(schedule), expected)
                for first, reverse in zip(schedule[::2], schedule[1::2]):
                    self.assertEqual((first["map"], first["side1"], first["side2"]),
                                     (reverse["map"], reverse["side2"], reverse["side1"]))
                for first in ("v1", "v2", "v3"):
                    for second in ("v1", "v2", "v3"):
                        if first < second:
                            matches = [game for game in schedule if {game["side1"], game["side2"]} == {first, second}]
                            self.assertEqual(len(matches), expected // 3)
                            self.assertEqual({game["map"] for game in matches}, {"Map", "Map2"})

    def test_tournament_all_faction_pairings_schedules_exact_counts(self):
        from app.settings import FACTIONS

        self.scan()
        players = [PLAYERS[0], {**PLAYERS[1], "profile": "fast", "faction": "Rotate"},
                   {**PLAYERS[1], "short_name": "BARb", "version": "stable", "faction": "Random"}]
        args = (self.bar_root, self.engine, "Game", ["Map", "Map2"], 1, None, None,
                "tournament", players)
        for count in (1, 2, 3):
            with self.subTest(count=count), \
                    patch("app.studio_matches.headless.run_match", side_effect=MatchError("fixture")) as launch:
                self.service.start_experiment(*args, limit_mode="faction_pairings", games_per_faction_pair=count, seed=42)
                experiment = self.wait()["experiment"]
                schedule = experiment["schedule"]
                self.assertEqual(experiment["games_per_faction_pair"], count)
                self.assertEqual(experiment["completed_games"], 27 * count)
                self.assertEqual(launch.call_count, 27 * count)
                assignments = Counter()
                mirrored = {}
                for game in schedule:
                    first, second = game["players"]
                    sides = tuple(sorted(((game["side1"], first["faction"]), (game["side2"], second["faction"]))))
                    assignments[sides] += 1
                    if game["pair_index"] is not None:
                        mirrored.setdefault(game["pair_index"], []).append(game)
                self.assertEqual(assignments, {
                    ((first, faction1), (second, faction2)): count
                    for first, second in combinations(("v1", "v2", "v3"), 2)
                    for faction1, faction2 in product(FACTIONS, repeat=2)
                })
                for first, reverse in mirrored.values():
                    self.assertEqual(first["map"], reverse["map"])
                    self.assertEqual(first["side1"], reverse["side2"])
                    self.assertEqual(first["players"][0]["faction"], reverse["players"][1]["faction"])
                    self.assertEqual(first["players"][1]["faction"], reverse["players"][0]["faction"])
                self.assertEqual(experiment["coverage"]["completed_pairs"], 27 * (count // 2))
                self.assertEqual(experiment["coverage"]["scheduled_pairs"], len(mirrored))
                self.assertEqual(sum(game["pair_index"] is None for game in schedule), 27 * (count % 2))
                self.assertEqual({game["map"] for game in schedule}, {"Map", "Map2"})
                self.assertEqual([game["pair_index"] for game in experiment["games"]],
                                 [game["pair_index"] for game in schedule])
                self.assertEqual(self.service.experiment_details(experiment["id"])["schedule"], schedule)

        for bad in (None, True, 0, 101, 3.5):
            with self.subTest(invalid=bad), self.assertRaisesRegex(MatchError, "1 to 100"):
                self.service.start_experiment(*args, limit_mode="faction_pairings", games_per_faction_pair=bad)
        with self.assertRaisesRegex(MatchError, "12,000 games"):
            self.service.start_experiment(*args[:-1], players * 5, limit_mode="faction_pairings", games_per_faction_pair=100)

    def test_tournament_full_coverage_scales_with_maps_for_all_faction_pairings(self):
        from app.settings import FACTIONS

        self.scan()
        players = [PLAYERS[0], {**PLAYERS[1], "profile": "fast", "faction": "Rotate"}]
        args = (self.bar_root, self.engine, "Game", ["Map", "Map2"], 1, None, None, "tournament", players)
        with patch("app.studio_matches.headless.run_match", side_effect=MatchError("fixture")) as launch:
            self.service.start_experiment(*args, limit_mode="full_coverage", seed=42)
            experiment = self.wait()["experiment"]
            schedule = experiment["schedule"]
            self.assertEqual(experiment["limit_mode"], "full_coverage")
            self.assertNotIn("games_per_faction_pair", experiment)
            # 1 matchup * 9 faction pairings * 2 maps * 2 starting sides = 36 games (18 mirrored pairs)
            self.assertEqual(experiment["scheduled_games"], 36)
            self.assertEqual(experiment["completed_games"], 36)
            self.assertEqual(launch.call_count, 36)
            self.assertEqual(experiment["coverage"]["scheduled_pairs"], 18)
            self.assertEqual(experiment["coverage"]["completed_pairs"], 18)
            self.assertTrue(all(game["pair_index"] is not None for game in schedule))
            seen = Counter(
                (game["map"], game["players"][0]["faction"], game["players"][1]["faction"])
                for game in schedule if game["side1"] == "v1"
            )
            self.assertEqual(seen, {
                (map_name, f1, f2): 1
                for map_name in ("Map", "Map2")
                for f1, f2 in product(FACTIONS, repeat=2)
            })

        # 16 players -> 120 matchups * 9 faction pairings * 6 maps * 2 sides = 12,960 > 12,000
        too_many_players = [{**PLAYERS[0], "profile": f"p{i}"} for i in range(16)]
        with self.assertRaisesRegex(MatchError, "12,000 games"):
            self.service.start_experiment(
                self.bar_root, self.engine, "Game", [f"Map{i}" for i in range(6)], 1, None, None,
                "tournament", too_many_players, limit_mode="full_coverage",
            )

    def test_experiment_round_robin_budget_and_persisted_rankings(self):
        self.scan()
        opponents = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Legion", "ally": 1},
        ]
        calls = []

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            calls.append((map_name, players[0].faction, players[1].faction))
            if len(calls) == 2:
                raise MatchError("Engine crashed")
            path = local / "matches" / f"match-experiment-{len(calls)}"
            path.mkdir(parents=True)
            (path / "result.json").write_text(json.dumps({
                "winning_sides": [0], "engine_exit": 0,
                "telemetry": {"end_frame": 3600, "ai_script_errors": 1,
                              "teams": [
                                  {"side": 1, "ai_script_errors": 0, "stats": {
                                      "metal_produced": 800, "energy_produced": 6000, "damage_dealt": 321,
                                  }},
                                  {"side": 2, "ai_script_errors": 1},
                              ]},
            }), encoding="utf-8")
            return "Winner: side 1.", path

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map", "Map2"], 30, 4, 60, "tournament", opponents,
            )
            status = self.wait()
        self.assertEqual(status["state"], "completed")
        entry = status["result"]["experiment"]
        self.assertEqual(entry["stop_reason"], "game_limit")
        self.assertEqual(entry["completed_games"], 4)
        self.assertEqual(len(calls), 4)
        self.assertEqual(len({frozenset(call[1:]) for call in calls}), 2)
        self.assertEqual(calls[1], (calls[0][0], calls[0][2], calls[0][1]))
        self.assertEqual(calls[3], (calls[2][0], calls[2][2], calls[2][1]))
        self.assertEqual(entry["coverage"], {"full_pairs": 6, "scheduled_pairs": 2, "completed_pairs": 2,
                                             "scheduled_games": 4, "completed_games": 4})
        self.assertEqual({call[0] for call in calls}, {"Map", "Map2"})
        self.assertEqual(entry["games"][1]["outcome"], "failed")
        totals = [{"resources": 900, "damage": 321}, {"resources": None, "damage": None}]
        self.assertEqual(entry["games"][0]["side_totals"], totals)
        first = entry["rankings"][0]
        self.assertGreater(first["wins"], 0)
        self.assertEqual(first["average_duration_seconds"], 120.0)
        self.assertEqual(first["error_free_games"], first["wins"])
        restarted = MatchService(self.root, projects_root=self.projects)
        self.assertEqual(restarted.experiment_history()[0], entry)
        workspace = restarted._experiment_workspace(entry["id"])
        saved = json.loads((workspace / "experiment.json").read_text(encoding="utf-8"))
        saved["experiment"]["games"][0].pop("side_totals")
        restarted._save_experiment(workspace, saved["experiment"], saved["promotion"])
        self.assertEqual(restarted.experiment_details(entry["id"])["games"][0]["side_totals"], totals)

    def test_experiment_tournament_freezes_factions_for_each_mirrored_pair(self):
        self.scan()
        start_options = {"starting_metal": 0, "starting_energy": 5000, "starter_base": False, "build_turret": True}
        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Rotate", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Random", "ally": 1},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        calls = []
        game_options = []

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            calls.append(tuple(player.faction for player in players))
            game_options.append(kwargs["start_options"])
            raise MatchError("Engine test stub")

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map", "Map2"], 30, 12, 60, "tournament", players,
                start_options=start_options, seed=42,
            )
            entry = self.wait()["experiment"]
        self.assertEqual(entry["seed"], 42)
        self.assertEqual(entry["completed_games"], 12)
        self.assertEqual(game_options, [start_options] * 12)
        self.assertIsNot(game_options[0], start_options)
        self.assertEqual(self.service.experiment_details(entry["id"])["start_options"], start_options)
        self.assertCountEqual(calls, [tuple(game["factions"]) for game in entry["games"]])
        for first, second in zip(entry["schedule"][::2], entry["schedule"][1::2]):
            self.assertEqual((first["map"], first["side1"], first["side2"]),
                             (second["map"], second["side2"], second["side1"]))
            self.assertEqual([p["faction"] for p in first["players"]],
                             list(reversed([p["faction"] for p in second["players"]])))
        for candidate, expected in (("v1", ["Armada", "Armada", "Cortex", "Cortex", "Legion", "Legion", "Armada", "Armada"]),
                                    ("v3", ["Cortex"] * 8)):
            actual = [game["factions"][side] for game in entry["games"]
                      for side, key in enumerate(("side1", "side2")) if game[key] == candidate]
            self.assertEqual(actual, expected)

    def test_experiment_pauses_after_active_game_and_cancels_while_paused(self):
        self.scan()
        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        entered, finish = threading.Event(), threading.Event()

        def run(*args, **kwargs):
            entered.set()
            self.assertTrue(finish.wait(2))
            return "Draw.", self.root / "match"

        with patch("app.studio_matches.headless.run_match", side_effect=run) as launch:
            job = self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map"], 30, 2, 60, "tournament", players,
                record_demo=True,
            )
            self.assertTrue(entered.wait(2))
            self.service.pause_experiment(True)
            finish.set()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not self.service.status()["experiment"]["paused"]:
                time.sleep(0.01)
            self.assertTrue(self.service.status()["experiment"]["paused"])
            self.service.cancel(job["id"])
            status = self.wait()
        self.assertEqual(launch.call_count, 1)
        self.assertTrue(launch.call_args.kwargs["record_demo"])
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["result"]["experiment"]["stop_reason"], "cancelled")

    def test_experiment_records_and_hydrates_game_replays_for_copy_to_bar(self):
        self.scan()
        run_dir = self.root / "data" / "studio-matches" / "matches" / "match-exp-replay"
        (run_dir / "demos").mkdir(parents=True)
        (run_dir / "demos" / "exp-game.sdfz").write_bytes(b"replay-bytes")
        (run_dir / "result.json").write_text(json.dumps({
            "replays": [{"path": "demos/exp-game.sdfz", "size_bytes": 12}],
        }), encoding="utf-8")

        def run(*args, **kwargs):
            return "Winner: side 1.", run_dir

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map"], 30, 1, 60, "tournament", PLAYERS,
                record_demo=True,
            )
            experiment = self.wait()["experiment"]

        expected_replays = [{"path": "demos/exp-game.sdfz", "size_bytes": 12}]
        self.assertEqual(experiment["games"][0]["run_id"], "match-exp-replay")
        self.assertEqual(experiment["games"][0]["replays"], expected_replays)

        # Simulate a legacy saved experiment that did not store replays on game rows.
        saved_path = self.root / "data" / "studio-matches" / "experiments" / experiment["id"] / "experiment.json"
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        saved["experiment"]["games"][0].pop("replays")
        saved_path.write_text(json.dumps(saved), encoding="utf-8")

        hydrated = self.service.experiment_details(experiment["id"])
        self.assertEqual(hydrated["games"][0]["replays"], expected_replays)

        copied = self.service.copy_replay("match-exp-replay", "demos/exp-game.sdfz", self.bar_root, self.engine)
        self.assertEqual(Path(copied["path"]).read_bytes(), b"replay-bytes")

    def test_tournament_resumes_from_zero_refills_a_slot_and_cancels_active_games(self):
        self.scan()
        entered, release_first, refilled = (threading.Event() for _ in range(3))
        signals = []
        lock = threading.Lock()

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            with lock:
                signals.append(stop)
                number = len(signals)
                if number == 2:
                    entered.set()
                elif number == 3:
                    refilled.set()
            if number == 1:
                self.assertTrue(release_first.wait(3))
                return "Draw.", self.root / "match"
            self.assertTrue(stop.wait(3))
            return "Stopped by user.", self.root / "match"

        with patch("app.studio_matches.headless.run_match", side_effect=run) as launch:
            job = self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map", "Map2"], 30, 4, 60, "tournament",
                PLAYERS, parallel_games=0,
            )
            self.assertEqual(launch.call_count, 0)
            try:
                self.service.set_parallel_games(2)
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.service.status()["active_games"], 2)
                self.assertFalse(refilled.is_set())
                release_first.set()
                self.assertTrue(refilled.wait(2))
                self.service.set_parallel_games(0)
                self.assertTrue(all(not stop.is_set() for stop in signals))
            finally:
                release_first.set()
                self.service.cancel(job["id"])
            status = self.wait()
        self.assertEqual(launch.call_count, 3)
        self.assertEqual(status["state"], "cancelled")
        games = status["experiment"]["games"]
        self.assertEqual([game["index"] for game in games], [1, 2, 3])
        self.assertCountEqual([game["outcome"] for game in games], ["draw", "cancelled", "cancelled"])

    def test_experiment_deadline_stops_active_game_without_launching_another(self):
        self.scan()
        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            if stop.wait(2):
                raise MatchError("Stopped by experiment")
            self.fail("The cumulative real-time deadline did not stop the active game")

        with patch("app.studio_matches.headless.run_match", side_effect=run) as launch:
            self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map"], 30, 2, 1, "tournament", players,
            )
            status = self.wait()
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(status["result"]["experiment"]["stop_reason"], "time_limit")
        self.assertEqual(status["result"]["experiment"]["games"][0]["outcome"], "timeout")
        self.assertFalse(status["result"]["experiment"]["games"][0]["simulated_limit"])
        self.assertEqual(status["result"]["experiment"]["rankings"][0]["error_free_games"], 0)

    def test_experiment_simulated_time_limit_counts_as_error_free_without_a_winner(self):
        self.scan()
        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        run = self.service.local_data / "matches" / "match-capped"
        run.mkdir(parents=True)
        (run / "result.json").write_text('{"engine_exit":0,"telemetry":{"end_frame":1800,"ai_script_errors":0}}',
                                         encoding="utf-8")
        with patch("app.studio_matches.headless.run_match", return_value=("Time limit reached (1 game minutes).", run)):
            self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map"], 1, 1, 60, "tournament", players,
            )
            experiment = self.wait()["experiment"]
        self.assertTrue(experiment["games"][0]["simulated_limit"])
        for rank in experiment["rankings"]:
            self.assertEqual(rank["error_free_games"], 1)
            self.assertEqual(rank["average_duration_seconds"], 60)
            self.assertIsNone(rank["win_rate"])

    def test_experiment_cancel_sets_active_game_stop_signal(self):
        self.scan()
        players = [
            {"short_name": "AI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        entered, stopped = threading.Event(), threading.Event()

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            entered.set()
            self.assertTrue(stop.wait(2))
            stopped.set()
            return "Stopped by user.", self.root / "match"

        with patch("app.studio_matches.headless.run_match", side_effect=run) as launch:
            job = self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map"], 30, 2, 60, "tournament", players,
            )
            self.assertTrue(entered.wait(2))
            self.service.cancel(job["id"])
            self.assertEqual(self.wait()["state"], "cancelled")
        self.assertTrue(stopped.is_set())
        self.assertEqual(launch.call_count, 1)

    def test_experiment_sweep_uses_an_isolated_runtime_and_promotes_saved_candidate(self):
        self.scan()
        profile = self.projects / "UninstalledAI" / "profiles" / "custom"
        (profile / "config").mkdir(parents=True)
        (profile / "script").mkdir()
        (profile / "profile.json").write_text('{"name":"Hard"}', encoding="utf-8")
        for name in ("init.as", "main.as"):
            (profile / "script" / name).write_text("void Entry() {}", encoding="utf-8")
        config = profile / "config" / "settings.json"
        config.write_text('{"weight": 1}', encoding="utf-8")
        live_engine = self.data / "engine" / self.engine
        (live_engine / "spring-headless.exe").write_bytes(b"engine")
        players = [
            {"short_name": "UninstalledAI", "version": "1", "profile": "custom", "faction": "Armada", "ally": 0},
            {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
        ]
        sweep = {"project": "UninstalledAI", "profile": "custom", "path": "config/settings.json",
                 "line": 1, "column": 12, "values": [2, 3]}
        choices = []

        def run(engine, data, local, map_name, game, players, minutes, stop, progress, **kwargs):
            self.assertNotEqual(engine, live_engine)
            self.assertEqual(data, self.data)
            self.assertIn(map_name, ("Map", "Map2"))
            candidate = next(player for player in players if player.short_name.startswith("StudioSweep"))
            path = (engine / "AI" / "Skirmish" / candidate.short_name / candidate.version
                    / "config" / candidate.profile / "settings.json")
            value = json.loads(path.read_text(encoding="utf-8"))["weight"]
            choices.append(value)
            self.assertFalse((live_engine / "AI" / "Skirmish" / candidate.short_name).exists())
            self.assertEqual(config.read_text(encoding="utf-8"), '{"weight": 1}')
            winner = candidate.ally if value == 3 else 1 - candidate.ally
            summary = f"Winner: side {winner + 1}."
            run_dir = local / "matches" / f"match-sweep-{len(choices)}"
            run_dir.mkdir(parents=True)
            (run_dir / "result.json").write_text(json.dumps({
                "winning_sides": [winner], "result": summary, "engine_exit": 0, "telemetry": {"ai_script_errors": 0},
            }), encoding="utf-8")
            return summary, run_dir

        with patch("app.studio_matches.headless.run_match", side_effect=run):
            job = self.service.start_experiment(
                self.bar_root, self.engine, "Game", ["Map", "Map2"], 30, 8, 60, "sweep", players, sweep,
            )
            status = self.wait()
        self.assertEqual(status["state"], "completed", status)
        self.assertEqual(choices, [2, 2, 3, 3] * 2)
        self.assertEqual(status["experiment"]["best_candidate_id"], "v2")
        config.write_text('{"weight": 99}', encoding="utf-8")
        restarted = MatchService(self.root, projects_root=self.projects)
        self.assertEqual(len(restarted.history(project="UninstalledAI", profile="custom")), 8)
        won = restarted.promote_experiment(job["id"], "v2", "Winner")
        self.assertEqual(won, {"project": "UninstalledAI", "profile": "winner"})
        promoted = profile.parent / won["profile"] / "config" / "settings.json"
        self.assertEqual(json.loads(promoted.read_text(encoding="utf-8")), {"weight": 3})
        self.assertEqual(json.loads(config.read_text(encoding="utf-8")), {"weight": 99})
        with self.assertRaises(MatchError):
            restarted.promote_experiment(job["id"], "baseline", "Ignore")
        with self.assertRaises(MatchError):
            restarted.promote_experiment(job["id"], "v1", "Losing variant")

    def test_even_sweep_record_stays_below_promotion_threshold(self):
        player = Player("AI", "1", "hard", "Armada", 0, "AI")
        candidates = [Candidate("variant", "Variant", player, True), Candidate("base", "Base", player)]

        def game(map_name, first, second, outcome):
            return {"map": map_name, "side1": first, "side2": second, "outcome": outcome,
                    "simulated_seconds": 60, "script_errors_by_side": {"side1": 0, "side2": 0},
                    "unassigned_script_errors": 0, "engine_error": False, "simulated_limit": False,
                    "telemetry_verified": True}

        played = [
            game("Map", "variant", "base", "side2"),
            game("Map", "base", "variant", "side1"),
            game("Map2", "variant", "base", "side1"),
        ]
        before = next(row for row in rankings(candidates, played) if row["id"] == "variant")
        self.assertEqual(before["wins"], 1)
        self.assertFalse(before["promotable"])
        played.append(game("Map2", "base", "variant", "side2"))
        after = next(row for row in rankings(candidates, played) if row["id"] == "variant")
        self.assertFalse(after["promotable"])
        self.assertEqual(after["paired_win_rate"], 0.5)

    def test_sync_installed_ai_updates_cached_profiles_without_rescan(self):
        self.scan()
        updated = self.service.sync_installed_ai(
            self.bar_root, self.engine, "AI", "1", "My AI",
            [{"key": "hard", "name": "Hard"}, {"key": "rush", "name": "Rush"}],
        )
        self.assertTrue(updated)
        cached = MatchService(self.root).cached_content(self.bar_root, self.engine)
        ai_entry = next(item for item in cached["ais"] if item["short_name"] == "AI")
        self.assertEqual([p["key"] for p in ai_entry["profiles"]], ["hard", "rush"])
        self.assertTrue(self.service.sync_installed_ai(
            self.bar_root, self.engine, "MissingAI", "1", "Missing", [{"key": "hard", "name": "Hard"}],
        ))
        self.assertIn("MissingAI", [entry["short_name"]
                                   for entry in MatchService(self.root).cached_content(self.bar_root, self.engine)["ais"]])
        with patch("app.studio_matches.headless.run_match", return_value=("Winner: side 1.", self.root / "match")):
            self.service.start(
                self.bar_root, self.engine, "Game", "Map",
                [
                    {"short_name": "AI", "version": "1", "profile": "rush", "faction": "Armada", "ally": 0},
                    {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
                ],
                10, True,
            )
            self.assertEqual(self.wait()["state"], "completed")

    def test_cached_content_and_sync_project_ais_prune_stale_native_versions(self):
        from app.settings import save_content_cache
        data = self.installation.data
        engine_dir = self.root / "engine"
        skirmish_dir = data / "engine" / self.engine / "AI" / "Skirmish"
        live_ver = "1-d5aa2c5d5a9e6d0b"
        stale_ver = "1-02ed7e17a3178610"
        (skirmish_dir / "Zathras" / live_ver).mkdir(parents=True, exist_ok=True)
        (skirmish_dir / "BARb" / "stable").mkdir(parents=True, exist_ok=True)
        (engine_dir / "AI" / "Skirmish" / "BARb" / "stable").mkdir(parents=True, exist_ok=True)
        (engine_dir / "AI" / "Skirmish" / "Zathras" / live_ver).mkdir(parents=True, exist_ok=True)

        cache_path = self.service._content_cache_path(data, self.engine)
        save_content_cache(cache_path, data, self.engine, {
            "maps": [{"name": "Map", "width": 512, "height": 512}],
            "games": ["Game"],
            "ais": [
                {"short_name": "Zathras", "version": stale_ver, "name": "Zathras",
                 "profiles": [{"key": "zathras", "name": "Zathras"}]},
                {"short_name": "Zathras", "version": live_ver, "name": "Zathras",
                 "profiles": [{"key": "zathras", "name": "Zathras"}]},
                {"short_name": "BARb", "version": "stable", "name": "BARbarIAn",
                 "profiles": [{"key": "hard", "name": "Hard"}]},
            ],
            "warnings": [],
        })
        cached = self.service.cached_content(self.installation.root, self.engine)
        self.assertEqual(
            [(ai["short_name"], ai["version"]) for ai in cached["ais"]],
            [("Zathras", live_ver), ("BARb", "stable")],
        )

        # Validation with engine_dir rejects a stale version even if a caller passes stale cached content
        stale_content = {
            "maps": [{"name": "Map", "width": 512, "height": 512}],
            "games": ["Game"],
            "ais": [
                {"short_name": "Zathras", "version": stale_ver, "name": "Zathras",
                 "profiles": [{"key": "zathras", "name": "Zathras"}]},
                {"short_name": "BARb", "version": "stable", "name": "BARbarIAn",
                 "profiles": [{"key": "hard", "name": "Hard"}]},
            ],
            "warnings": [],
        }
        with self.assertRaisesRegex(MatchError, "no longer installed"):
            self.service._validate_players(
                [
                    {"short_name": "Zathras", "version": stale_ver, "profile": "zathras", "faction": "Armada", "ally": 0},
                    {"short_name": "BARb", "version": "stable", "profile": "hard", "faction": "Cortex", "ally": 1},
                ],
                stale_content,
                engine_dir=engine_dir,
            )

        # sync_project_ais removes obsolete native versions even when not passed in removed_versions
        next_ver = "1-aaaaaaaaaaaaaaaa"
        (skirmish_dir / "Zathras" / live_ver).rmdir()
        (skirmish_dir / "Zathras" / next_ver).mkdir(parents=True)
        updated = self.service.sync_project_ais(
            self.installation.root, self.engine, "Zathras",
            [{"short_name": "Zathras", "version": next_ver, "name": "Zathras",
              "profiles": [{"key": "zathras", "name": "Zathras"}]}],
        )
        self.assertTrue(updated)
        refreshed = MatchService(self.root).cached_content(self.installation.root, self.engine)
        self.assertEqual(
            [(ai["short_name"], ai["version"]) for ai in refreshed["ais"]],
            [("Zathras", next_ver), ("BARb", "stable")],
        )

    def test_delete_history_individual_legacy_and_all_removes_artifacts(self):
        matches_dir = self.service.local_data / "matches"
        matches_dir.mkdir(parents=True)
        for run_name in ("match-one", "match-two", "match-legacy"):
            run_dir = matches_dir / run_name
            run_dir.mkdir()
            replays = []
            if run_name == "match-one":
                demos = run_dir / "demos"
                demos.mkdir()
                (demos / "test.sdfz").write_bytes(b"replay-bytes")
                replays = [{"path": "demos/test.sdfz", "size_bytes": 12},
                           {"path": "demos/missing.sdfz", "size_bytes": 99}]
            (run_dir / "result.json").write_text(json.dumps({
                "result": "Winner: side 1.",
                "timestamp": "2026-12-17T10:00:00+00:00",
                "game": "Game",
                "map": "Map",
                "players": [],
                "telemetry": {"end_frame": 1800, "duration": "01:00"},
                "replays": replays,
            }), encoding="utf-8")
        # Companion smoke dir, orphaned smoke dir without result.json, pin marker, and unrelated folder
        smoke_one = matches_dir / "smoke-one"
        smoke_one.mkdir()
        (smoke_one / "infolog.txt").write_bytes(b"smoke")
        smoke_orphan = matches_dir / "smoke-orphan"
        smoke_orphan.mkdir()
        (smoke_orphan / "infolog.txt").write_bytes(b"orphan")
        (matches_dir / "match-two" / ".studio-pinned").write_bytes(b"")
        unrelated = matches_dir / "notes"
        unrelated.mkdir()

        self.service._append_history({
            "id": "entry-one", "kind": "match", "timestamp": "2026-12-17T11:00:00+00:00",
            "state": "completed", "engine": "engine", "game": "Game", "map": "Map", "maps": ["Map"],
            "minutes": 10, "skip_smoke": False, "outcome": "Winner: side 1.", "elapsed_seconds": 5.0,
            "summary": "Winner: side 1.", "run_dir": "match-one", "smoke_run_dir": "smoke-one",
            "players": [], "projects": [], "series": None,
        })
        self.service._append_history({
            "id": "entry-two", "kind": "match", "timestamp": "2026-12-17T12:00:00+00:00",
            "state": "completed", "engine": "engine", "game": "Game", "map": "Map", "maps": ["Map"],
            "minutes": 10, "skip_smoke": True, "outcome": "Winner: side 2.", "elapsed_seconds": 6.0,
            "summary": "Winner: side 2.", "run_dir": "match-two", "players": [], "projects": [], "series": None,
        })

        paged = self.service.history(offset=0, limit=10)
        self.assertEqual([e["id"] for e in paged["history"]], ["entry-two", "entry-one", "match-legacy"])
        self.assertEqual(paged["total_entries"], 3)
        self.assertEqual(paged["total_runs"], 5)
        self.assertGreater(paged["total_bytes"], 0)
        entry_one = next(e for e in paged["history"] if e["id"] == "entry-one")
        self.assertEqual(entry_one["simulated_seconds"], 60.0)
        self.assertEqual(entry_one["replays"], [{"path": "demos/test.sdfz", "size_bytes": 12}])
        self.assertGreater(entry_one["artifact_bytes"], 0)

        # Delete one indexed entry -> removes entry and both match-one and smoke-one artifacts
        deleted_one = self.service.delete_history("entry-one")
        self.assertEqual(deleted_one["removed"], 1)
        self.assertEqual(set(deleted_one["removed_artifacts"]), {"match-one", "smoke-one"})
        self.assertEqual([e["id"] for e in self.service.history()], ["entry-two", "match-legacy"])
        self.assertFalse((matches_dir / "match-one").exists())
        self.assertFalse((matches_dir / "smoke-one").exists())

        # Deleting the same ID again fails
        with self.assertRaisesRegex(MatchError, "unavailable"):
            self.service.delete_history("entry-one")

        # Delete a legacy directory entry -> removes directory from disk
        self.assertEqual(
            self.service.delete_history("match-legacy"),
            {"removed": 1, "removed_artifacts": ["match-legacy"]},
        )
        self.assertEqual([e["id"] for e in self.service.history()], ["entry-two"])
        self.assertFalse((matches_dir / "match-legacy").exists())

        # Reject deleting all while a match or experiment is running
        self.service._state.update(operation="match", state="running")
        with self.assertRaisesRegex(MatchError, "Wait for the current match or experiment"):
            self.service.delete_history()
        self.service._state.update(operation=None, state="idle")

        # Delete all remaining history -> removes pinned match-two and orphaned smoke-orphan, keeps history.json & notes
        cleared = self.service.delete_history()
        self.assertEqual(cleared["removed"], 1)
        self.assertEqual(set(cleared["removed_artifacts"]), {"match-two", "smoke-orphan"})
        self.assertEqual(self.service.history(), [])
        self.assertFalse((matches_dir / "match-two").exists())
        self.assertFalse((matches_dir / "smoke-orphan").exists())
        self.assertTrue((matches_dir / "history.json").is_file())
        self.assertTrue(unrelated.is_dir())

        # New match history entry appended afterwards appears normally
        self.service._append_history({
            "id": "entry-three", "kind": "match", "timestamp": "2026-12-17T13:00:00+00:00",
            "state": "completed", "engine": "engine", "game": "Game", "map": "Map", "maps": ["Map"],
            "minutes": 10, "skip_smoke": True, "outcome": "Draw.", "elapsed_seconds": 7.0,
            "summary": "Draw.", "run_dir": "match-three", "players": [], "projects": [], "series": None,
        })
        self.assertEqual([e["id"] for e in self.service.history()], ["entry-three"])


if __name__ == "__main__":
    unittest.main()
