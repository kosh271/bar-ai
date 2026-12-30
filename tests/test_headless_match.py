import json
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import headless
from app.headless import MatchError, Player, archive_cache_path, run_match


class HeadlessMatchTests(unittest.TestCase):
    def setUp(self):
        self.engine = Path("engine")
        self.data = Path("game-data")
        self.local_data = Path("local-data")
        self.players = [
            Player("AI", "1", "hard", "Armada", 0, "AI"),
            Player("AI", "1", "hard", "Cortex", 1, "AI"),
        ]
        self.stop = threading.Event()
        self.events = []

    def run_match(self, **kwargs):
        return run_match(self.engine, self.data, self.local_data, "Map", "Game", self.players, 30,
                         self.stop, self.events.append, **kwargs)

    def test_smoke_accepts_the_selected_native_profile(self):
        players = [Player("NativeAI", "0.1", "survey", "Armada", 0, "NativeAI"), self.players[1]]
        log = (
            "[f=-000001] Skirmish AI <NativeAI-0.1>: NativeAI | Native profile loaded: survey [ai=0]\n"
            "[f=-000001] Skirmish AI <AI-1>: Load script: LuaRules/Configs/AI/1/script/hard/init.as\n"
        )
        self.assertEqual(headless._smoke_load_errors(log, players), [])
        self.assertEqual(headless._smoke_load_errors(log.replace("loaded: survey", "loaded: other"), players), [
            "nativeai-0.1, profile survey: no profile load was found.",
        ])

    def test_live_snapshot_requires_complete_sample_and_uses_engine_side_mapping(self):
        players = [self.players[1], self.players[0]]
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            config = run / "LuaUI" / "Config"
            config.mkdir(parents=True)
            snapshot = config / "studio_match_live.txt"
            data = ("451\nTeam 0 stats: metalProduced=15, energyProduced=120, damageDealt=8\n"
                    "Team 1 stats: metalProduced=20, energyProduced=60, damageDealt=0\n")
            snapshot.write_text(data, encoding="ascii")
            self.assertIsNone(headless.live_match_sample(run, players))
            snapshot.write_text(data + "end\n", encoding="ascii")
            sample = headless.live_match_sample(run, players)
            self.assertAlmostEqual(sample["simulated_seconds"], 451 / 30)
            self.assertEqual(sample["side_totals"], [
                {"resources": 21, "damage": 0}, {"resources": 17, "damage": 8},
            ])

    def test_live_clock_can_use_recent_complete_engine_log_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            (run / "infolog.txt").write_text(
                "[f=-000001] loading\n" + "x" * 20000 +
                "\n[t=00:00:01.000000][f=0000900] simulation started\n[f=0001200",
                encoding="utf-8",
            )
            self.assertIsNone(headless.live_match_sample(run, self.players))
            self.assertEqual(headless._logged_game_seconds(run), 30)

    @patch("app.headless.subprocess.Popen")
    def test_match_collects_team_totals_without_retaining_a_replay(self, popen):
        def launch(command, **kwargs):
            run = Path(command[-1]).parent
            self.assertIn("RecordDemo=0;", (run / "script.txt").read_text(encoding="utf-8"))
            self.assertTrue((run / "LuaUI" / "Widgets" / "studio_match_stats.lua").is_file())
            (run / "infolog.txt").write_text(
                "[f=0000901] Team 0 stats: damageDealt=7, metalProduced=11, energyProduced=20\n"
                "[f=0001800] Executing debugcommand, quitforce\n"
                "[f=0001800] Team 0 stats: damageDealt=15, metalProduced=25, energyProduced=35\n"
                "[f=0001800] Team 1 stats: damageDealt=2, metalProduced=20, energyProduced=40\n",
                encoding="utf-8",
            )
            return process

        process = unittest.mock.Mock()
        process.poll.return_value = process.wait.return_value = 0
        popen.side_effect = launch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "spring-headless.exe").touch()
            _, run = run_match(root, root, root, "Map", "Game", self.players, 1, self.stop, skip_smoke=True,
                               capture_stats=True)
            result = json.loads((run / "result.json").read_text(encoding="utf-8"))
            stats = [team["stats"] for team in result["telemetry"]["teams"]]
            self.assertEqual([row["damage_dealt"] for row in stats], [15, 2])
            self.assertEqual([row["metal_produced"] for row in stats], [25, 20])
            self.assertEqual([row["energy_produced"] for row in stats], [35, 40])
            self.assertEqual(result["replays"], [])
            self.assertIn("Time limit reached", result["result"])

    @patch("app.headless.subprocess.Popen")
    def test_opt_in_records_only_match_and_persists_replays_and_telemetry(self, popen):
        def launch(command, **kwargs):
            run = Path(command[-1]).parent
            match = run.name.startswith("match-")
            self.assertIn(f"RecordDemo={int(match)};", (run / "script.txt").read_text(encoding="utf-8"))
            script = r"LuaRules\Configs\BARb\stable\script\hard\main.as"
            (run / "infolog.txt").write_text(f"Skirmish AI <AI-1>: Load script: {script}\n"
                                            "[t=00:01:01.000000][f=0001800] Executing debugcommand, quitforce\n",
                                            encoding="utf-8")
            if match:
                (run / "demos").mkdir()
                (run / "demos" / "example.sdfz").write_bytes(b"demo")
                (run / "demos" / "notes.txt").write_text("text", encoding="utf-8")
            return process

        process = unittest.mock.Mock()
        process.poll.return_value = process.wait.return_value = 0
        popen.side_effect = launch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "spring-headless.exe").touch()
            self.assertIn("RecordDemo=0;", headless.build_script("Map", "Game", self.players, 1))
            _, run = run_match(root, root, root, "Map", "Game", self.players, 1, self.stop,
                               record_demo=True)
            details = json.loads((run / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(details["replays"], [{"path": "demos/example.sdfz", "size_bytes": 4}])
            self.assertEqual(details["telemetry"]["end_frame"], 1800)
        self.assertEqual(popen.call_count, 2)

    @patch("app.headless.subprocess.Popen")
    def test_custom_game_options_apply_to_smoke_and_match(self, popen):
        options = {"starting_metal": 2000, "starting_energy": 5000,
                   "starter_base": True, "build_turret": True}

        def launch(command, **kwargs):
            run = Path(command[-1]).parent
            script = (run / "script.txt").read_text(encoding="utf-8")
            for line in ("experimentalextraunits=1;", "startmetal=2000;", "startenergy=5000;",
                         "quick_start=enabled;", "commanderbuildersenabled=enabled;"):
                self.assertIn(line, script)
            (run / "infolog.txt").write_text(
                "Skirmish AI <AI-1>: Load script: script/hard/main.as\n"
                "[f=0001800] Executing debugcommand, quitforce\n", encoding="utf-8"
            )
            return process

        process = unittest.mock.Mock()
        process.poll.return_value = process.wait.return_value = 0
        popen.side_effect = launch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "spring-headless.exe").touch()
            self.assertNotIn("experimentalextraunits=", headless.build_script("Map", "Game", self.players, 1))
            _, run = run_match(root, root, root, "Map", "Game", self.players, 1, self.stop,
                               extra_units=True, start_options=options)
            result = json.loads((run / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["start_options"], options)
        self.assertEqual(popen.call_count, 2)

    def test_match_environment_controls_telemetry_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "run"
            with patch.dict("os.environ", {"TELEMETRY_TRACE_DIR": "old-dir"}, clear=False):
                disabled = headless._match_environment(root, run, root, record_telemetry=False)
                self.assertEqual(disabled["STUDIO_AI_TELEMETRY"], "0")
                self.assertEqual(disabled["TELEMETRY_TRACE_LIVE"], "off")
                self.assertNotIn("TELEMETRY_TRACE_DIR", disabled)

                enabled = headless._match_environment(root, run, root, record_telemetry=True)
                self.assertEqual(enabled["STUDIO_AI_TELEMETRY"], "1")
                self.assertEqual(enabled["TELEMETRY_TRACE_DIR"], str(run))
                self.assertEqual(enabled["TELEMETRY_TRACE_LIVE"], "auto")

        with self.assertRaisesRegex(MatchError, "record_telemetry must be a boolean"):
            run_match(Path("."), Path("."), Path("."), "Map", "Game", self.players, 1, self.stop,
                      record_telemetry="yes")

    def test_start_box_configurations_emit_expected_start_pos_type_and_rects(self):
        base = {"starting_metal": 2000, "starting_energy": 5000, "starter_base": True, "build_turret": True}

        default_script = headless.build_script("Map", "Game", self.players, 5, start_options={**base, "start_box": "default"})
        self.assertIn("StartPosType=0;", default_script)
        self.assertIn("GameStartDelay=0;", default_script)
        self.assertNotIn("StartRectLeft=", default_script)

        random_script = headless.build_script("Map", "Game", self.players, 5, start_options={**base, "start_box": "random"})
        self.assertIn("StartPosType=1;", random_script)
        self.assertIn("GameStartDelay=0;", random_script)
        self.assertNotIn("StartRectLeft=", random_script)

        expected_boxes = {
            "north_south": (
                ("StartRectLeft=0;", "StartRectTop=0;", "StartRectRight=1;", "StartRectBottom=0.25;"),
                ("StartRectLeft=0;", "StartRectTop=0.75;", "StartRectRight=1;", "StartRectBottom=1;"),
            ),
            "east_west": (
                ("StartRectLeft=0.75;", "StartRectTop=0;", "StartRectRight=1;", "StartRectBottom=1;"),
                ("StartRectLeft=0;", "StartRectTop=0;", "StartRectRight=0.25;", "StartRectBottom=1;"),
            ),
            "nw_se": (
                ("StartRectLeft=0;", "StartRectTop=0;", "StartRectRight=0.35;", "StartRectBottom=0.35;"),
                ("StartRectLeft=0.65;", "StartRectTop=0.65;", "StartRectRight=1;", "StartRectBottom=1;"),
            ),
            "ne_sw": (
                ("StartRectLeft=0.65;", "StartRectTop=0;", "StartRectRight=1;", "StartRectBottom=0.35;"),
                ("StartRectLeft=0;", "StartRectTop=0.65;", "StartRectRight=0.35;", "StartRectBottom=1;"),
            ),
            "full_map": (
                ("StartRectLeft=0;", "StartRectTop=0;", "StartRectRight=1;", "StartRectBottom=1;"),
                ("StartRectLeft=0;", "StartRectTop=0;", "StartRectRight=1;", "StartRectBottom=1;"),
            ),
        }
        for mode, (ally0, ally1) in expected_boxes.items():
            with self.subTest(start_box=mode):
                script = headless.build_script("Map", "Game", self.players, 5, start_options={**base, "start_box": mode})
                self.assertIn("StartPosType=2;", script)
                self.assertIn("GameStartDelay=5;", script)
                section0 = script.split("[ALLYTEAM0]", 1)[1].split("[ALLYTEAM1]", 1)[0]
                section1 = script.split("[ALLYTEAM1]", 1)[1].split("[MODOPTIONS]", 1)[0]
                for line in ally0:
                    self.assertIn(line, section0)
                for line in ally1:
                    self.assertIn(line, section1)

        custom_delay_script = headless.build_script(
            "Map", "Game", self.players, 5, start_options={**base, "start_box": "east_west", "game_start_delay": 10}
        )
        self.assertIn("GameStartDelay=10;", custom_delay_script)

        with self.assertRaises(MatchError):
            headless.build_script("Map", "Game", self.players, 5, start_options={**base, "start_box": "diagonal"})

    def test_custom_match_preset_and_tweak_modoptions(self):
        import base64
        from pathlib import Path
        from app import match_presets, settings

        preset = match_presets.get_match_preset("vibes")
        self.assertEqual(preset["label"], "Vibes")
        self.assertEqual(preset["default_button_label"], "Vibes default")
        self.assertIn("mod_option_fields", preset)
        options = preset["start_options"]
        settings.validate_start_options(options)
        script = headless.build_script("Special Creek 1.0", "Game", self.players, 5, start_options=options)
        self.assertIn("StartPosType=0;", script)
        self.assertIn("deathmode=com;", script)
        self.assertIn("experimentallegionfaction=1;", script)
        self.assertIn("experimentalextraunits=1;", script)
        self.assertIn(f"tweakdefs={options['tweakdefs']};", script)
        self.assertIn(f"tweakunits={options['tweakunits']};", script)
        self.assertIn("proposed_unit_reworks=1;", script)
        self.assertIn("naval_balance_tweaks=1;", script)
        self.assertNotIn("startmetalstorage", options["modoptions"])
        self.assertNotIn("startenergystorage", options["modoptions"])

        # Verify formatted ASCII preset files exist and match their base64 headers
        presets_dir = Path(__file__).resolve().parent.parent / "app" / "mod_presets"
        for filename in ("vibes_tweakunits.lua", "vibes_tweakdefs.lua"):
            path = presets_dir / filename
            raw = path.read_text(encoding="ascii")
            self.assertIn("-- BEGIN BASE64", raw)
            self.assertIn("-- END BASE64", raw)
            b64 = match_presets.load_mod_preset_base64(filename)
            decoded = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode("ascii")
            body = raw.split("-- Formatted Lua source below", 1)[1].split("\n", 1)[1]
            # Whitespace-insensitive check guarantees formatted body matches encoded Lua
            self.assertEqual("".join(decoded.split()), "".join(body.split()), f"Mismatch in {filename}")

        # Verify tweakunits bug fixes and cleanups
        tu_b64 = options["tweakunits"]
        tu_lua = base64.urlsafe_b64decode(tu_b64 + "=" * (-len(tu_b64) % 4)).decode("ascii")
        self.assertIn("droneairtime=60", tu_lua)
        self.assertIn("shield_power=750", tu_lua)
        self.assertIn("power=750", tu_lua)
        self.assertIn('soundstart="lghthvy1"', tu_lua)
        self.assertNotIn("energyupkeep", tu_lua)
        self.assertNotIn("tehlit3", tu_lua)
        self.assertNotIn("energypershot=200", tu_lua)

        # Ensure deep copy isolation
        preset2 = match_presets.get_match_preset("vibes")
        options["modoptions"]["proposed_unit_reworks"] = 0
        self.assertEqual(preset2["start_options"]["modoptions"]["proposed_unit_reworks"], 1)

        base = {"starting_metal": 2000, "starting_energy": 5000, "starter_base": False, "build_turret": True}
        for bad in (
            {**base, "deathmode": "invalid"},
            {**base, "tweakdefs": "not base64;bad"},
            {**base, "tweakunits": "abc\ndef"},
            {**base, "modoptions": {"debugcommands": "0:quitforce"}},
            {**base, "modoptions": {"bad-key": 1}},
            {**base, "modoptions": {"custom": "a;b"}},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(MatchError):
                    headless.build_script("Map", "Game", self.players, 5, start_options=bad)

    def test_match_telemetry_associates_startup_and_explicit_team_events(self):
        log = r"""
[t=00:00:08.800001][f=-000001] Skirmish AI <AI-1>: Load script: LuaRules\Configs\BARb\stable\script\hard\main.as
[t=00:00:08.800002][f=-000001] Skirmish AI <AI-1>: AI 1.6.29 (0) Initialized!
[t=00:00:08.800003][f=-000001] Skirmish AI <AI-1>: Load script: LuaRules\Configs\BARb\stable\script\normal\main.as
[t=00:00:08.800004][f=-000001] Skirmish AI <AI-1>: AI 1.6.29 (1) Initialized!
[t=00:00:09.000000][f=0000010] Skirmish AI <AI-1>: [Team 0] Selected factory: armlab
[t=00:00:09.100000][f=0000030] Skirmish AI <AI-1>: [Team 0] Opener queue: armck, armpw
[t=00:00:10.100000][f=0001000] Skirmish AI <AI-1>: [Team 1] Switching factory: corlab -> corvp
[t=00:00:12.000000][f=0001200] Skirmish AI <AI-1>: [Team 1] AngelScript runtime exception: null pointer
[t=00:00:12.000001][f=0001300] Skirmish AI <AI-1>: Selected factory: armvp
[t=00:00:12.000002][f=0001800] Team 0 stats: metalProduced=15, unitsKilled=3
[t=00:00:12.100000][f=0001860] Game over
[t=00:00:12.200000][f=0001863] [Game::KillRendering][1]
"""
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            config = run / "LuaUI" / "Config"
            config.mkdir(parents=True)
            (config / "teamstats.json").write_text(
                '{"teams":{"1":[{"metalProduced":12},{"metalProduced":28,"unitsProduced":7}],"bad":null}}',
                encoding="utf-8",
            )
            summary = headless.match_telemetry(run, self.players, log, log)
        self.assertEqual((summary["end_frame"], summary["duration"]), (1860, "01:02"))
        self.assertEqual(summary["ai_script_errors"], 1)
        first, second = summary["teams"]
        self.assertEqual(first["profile_loaded"], "hard")
        self.assertEqual(first["factory"], "armlab")
        self.assertEqual(first["opener"], "armck, armpw")
        self.assertEqual(first["stats"], {"metal_produced": 15, "units_killed": 3})
        self.assertEqual(second["profile_loaded"], "normal")
        self.assertEqual(second["factory_switches"], ["corlab -> corvp"])
        self.assertEqual(second["ai_script_errors"], 1)
        self.assertEqual(second["stats"], {"metal_produced": 28, "units_produced": 7})
        self.assertEqual(summary["unassigned_ai"]["factory"], "armvp")

    def test_tactical_launcher_telemetry_preserves_missing_shot_evidence(self):
        log = "\n".join((
            "[f=0000900] Studio tactical experience: team=0 unit=24 type=armemp gained=0.00000000 kills=0",
            "[f=0000900] Studio tactical shots: team=0 unit=24 type=armemp observed=3",
            "[f=0000900] Studio tactical experience: team=1 unit=39 type=cortron gained=0.25000000 kills=2",
            "[f=0000900] Studio tactical shots: team=99 unit=40 type=cortron observed=5",
        ))
        with tempfile.TemporaryDirectory() as directory:
            summary = headless.match_telemetry(Path(directory), self.players, log, log)
        self.assertEqual(summary["teams"][0]["tactical_launchers"], [
            {"unit": 24, "type": "armemp", "experience": 0.0, "kills": 0, "shots_observed": 3},
        ])
        self.assertEqual(summary["teams"][1]["tactical_launchers"], [
            {"unit": 39, "type": "cortron", "experience": 0.25, "kills": 2, "shots_observed": None},
        ])

    def test_script_load_paths_do_not_count_as_runtime_failures(self):
        log = "\n".join((
            r"[f=-000001] Skirmish AI <AI-1>: Load script: D:\work\failed-task\script\hard\main.as",
            "[f=-000001] Skirmish AI <AI-1>: AI 1.6.29 (0) Initialized!",
            r"[f=-000001] Skirmish AI <AI-1>: Load script: D:\work\missing-assets\script\normal\main.as",
            "[f=-000001] Skirmish AI <AI-1>: AI 1.6.29 (1) Initialized!",
            "[f=0000900] Skirmish AI <AI-1>: [Team 1] AngelScript runtime exception: null pointer",
        ))
        with tempfile.TemporaryDirectory() as directory:
            summary = headless.match_telemetry(Path(directory), self.players, log, log)
        self.assertEqual(summary["ai_script_errors"], 1)
        self.assertEqual(summary["teams"][0]["ai_script_errors"], 0)
        self.assertEqual(summary["teams"][1]["ai_script_errors"], 1)

    def test_partial_telemetry_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            config = run / "LuaUI" / "Config"
            config.mkdir(parents=True)
            (config / "teamstats.json").write_text('{"teams":[', encoding="utf-8")
            missing = headless.match_telemetry(run, self.players, "[f=-000001] pregame", "")
            self.assertIsNone(missing["duration"])
            self.assertEqual(missing["teams"][0]["stats"], {})
            early = headless.match_telemetry(run, self.players, "[f=0000196] Team 1 was defeated\n"
                                             "[f=0000199] [Game::KillRendering][1]", "")
            self.assertEqual((early["end_frame"], early["duration"]), (196, "00:06"))
        for line, category in (
            ("[f=0000001] script.as (12, 5) : ERR Unexpected token", "ai_script"),
            ("Skirmish AI <BARbarIAn-stable>: Load script: main.as", "ai_script"),
            ("Error: Skirmish AI BARb not found!", "ai_script"),
            ("Error: sync failure", "engine_error"),
            ("Warning: weaponDef missing model", "engine_warning"),
            ("LuaShader: shader error(s):", "engine_warning"),
            ("[unitdefs.lua] yardmap row has incorrect length", "engine_warning"),
            ("Loaded synced gadget", "other"),
        ):
            with self.subTest(line=line):
                self.assertEqual(headless.diagnostic_category(line), category)

    def test_replay_discovery_skips_linked_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outside = root / "outside"
            (outside / "test").mkdir(parents=True)
            (outside / "mock.sdfz").write_bytes(b"demo")
            run = root / "match-test"
            (run / "demos").mkdir(parents=True)
            (run / "demos" / "empty.sdfz").touch()
            try:
                (run / "demos" / "linked.sdfz").symlink_to(outside / "mock.sdfz")
                (outside / "test" / "demos").symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"Cannot create symlinks: {error}")
            self.assertEqual(headless.replay_files(run), [])
            self.assertEqual(headless.replay_files(outside / "test"), [])

    @patch("app.headless._run_match")
    @patch("app.headless._run_smoke")
    def test_smoke_pass_and_match_have_separate_durations(self, smoke, match):
        smoke.return_value = True, "Smoke test passed.", Path("smoke")
        match.return_value = "Winner: side 2.\nMatch reported 2 diagnostics.", Path("match")
        with patch("app.headless.time.monotonic", side_effect=[10, 15, 20, 33]):
            summary, path = self.run_match()
        self.assertEqual(path, Path("match"))
        self.assertIn("Smoke logs: smoke", summary)
        self.assertIn("Winner: side 2.", summary)
        self.assertEqual([(event.phase, event.summary, event.seconds) for event in self.events], [
            ("smoke", "Passed", 5), ("match", "Running", None), ("match", "Winner: side 2.", 13),
        ])
        self.assertEqual(match.call_args.kwargs["archive_cache"], Path("smoke") / "cache")

    @patch("app.headless._run_match")
    @patch("app.headless._run_smoke")
    def test_failed_smoke_does_not_start_match(self, smoke, match):
        smoke.return_value = False, "Smoke test failed.", Path("smoke")
        with patch("app.headless.time.monotonic", side_effect=[10, 17]):
            summary, path = self.run_match()
        self.assertEqual(path, Path("smoke"))
        self.assertIn("Smoke test failed.", summary)
        self.assertEqual((self.events[0].summary, self.events[0].seconds), ("Failed", 7))
        match.assert_not_called()

    @patch("app.headless._run_match")
    @patch("app.headless._run_smoke")
    def test_skip_smoke_uses_shared_archive_cache(self, smoke, match):
        match.return_value = "Winner: side 1.", Path("match")
        with patch("app.headless.time.monotonic", side_effect=[10, 19]):
            summary, _ = self.run_match(skip_smoke=True)
        smoke.assert_not_called()
        self.assertIn("Smoke test skipped", summary)
        self.assertEqual(match.call_args.kwargs["archive_cache"],
                         archive_cache_path(self.local_data, self.engine, self.data))
        self.assertEqual([(event.summary, event.seconds) for event in self.events], [
            ("Skipped", None), ("Running", None), ("Winner: side 1.", 9),
        ])

    @patch("app.headless.subprocess.Popen")
    @patch("app.headless._run_smoke")
    def test_skip_smoke_copies_shared_cache_into_real_match_directory(self, smoke, popen):
        popen.return_value.poll.return_value = 0
        popen.return_value.wait.return_value = 0
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            engine, data, local_data = root / "engine", root / "game", root / "local"
            engine.mkdir()
            (engine / "spring-headless.exe").touch()
            cache = archive_cache_path(local_data, engine, data)
            cache.mkdir(parents=True)
            (cache / "ArchiveCache17.lua").write_text("cached", encoding="utf-8")
            processes = []
            summary, match_path = run_match(engine, data, local_data, "Map", "Game", self.players, 30,
                                            self.stop, self.events.append, skip_smoke=True,
                                            process_started=processes.append)
            self.assertEqual((match_path / "cache" / "ArchiveCache17.lua").read_text(encoding="utf-8"),
                             "cached")
            self.assertIn("without a confirmed result", summary)
            self.assertEqual(processes, [popen.return_value])
        smoke.assert_not_called()
        popen.assert_called_once()

    @patch("app.headless.subprocess.Popen")
    def test_smoke_reports_its_engine_process(self, popen):
        popen.return_value.poll.return_value = 0
        popen.return_value.wait.return_value = 0
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            engine = root / "engine"
            engine.mkdir()
            (engine / "spring-headless.exe").touch()
            processes = []
            summary, _ = run_match(engine, root / "game", root / "local", "Map", "Game", self.players, 30,
                                   self.stop, self.events.append, process_started=processes.append)
        self.assertIn("Smoke test failed", summary)
        self.assertEqual(processes, [popen.return_value])
        popen.assert_called_once()

    @patch("app.headless.subprocess.Popen")
    def test_failed_smoke_persists_compilation_error_telemetry(self, popen):
        process = popen.return_value
        process.poll.return_value = process.wait.return_value = 0

        def launch(command, **kwargs):
            path = Path(command[command.index("--write-dir") + 1])
            (path / "infolog.txt").write_text(
                "main.as (12, 7) : ERR Unexpected token\n", encoding="utf-8",
            )
            return process

        popen.side_effect = launch
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "spring-headless.exe").touch()
            passed, _, run = headless._run_smoke(work, work, work / "local", "Map", "Game", self.players, self.stop)
            metadata = json.loads((run / "result.json").read_text(encoding="utf-8"))
        self.assertFalse(passed)
        self.assertEqual(metadata["telemetry"]["ai_script_errors"], 1)

    def _run_udp_match_scenario(self, *, events, poll_results, sendto_error=None, record_demo=False):
        clock = {"now": 10.0}
        event_iter = iter(events)
        poll_iter = iter(poll_results)
        sent = []
        last_poll = {"value": 0}

        class FakeSocket:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def bind(self, _addr):
                pass

            def getsockname(self):
                return ("127.0.0.1", 54321)

            def settimeout(self, _timeout):
                pass

            def setblocking(self, _blocking):
                pass

            def recvfrom(self, _size):
                item = next(event_iter, BlockingIOError())
                if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], (int, float)):
                    clock["now"] = float(item[0])
                    payload = item[1]
                else:
                    payload = item
                if isinstance(payload, BaseException):
                    raise payload
                return payload

            def sendto(self, data, addr):
                sent.append((data, addr))
                if sendto_error is not None:
                    raise sendto_error
                return len(data)

        def poll():
            try:
                last_poll["value"] = next(poll_iter)
            except StopIteration:
                last_poll["value"] = 0
            return last_poll["value"]

        process = unittest.mock.Mock()
        process.poll.side_effect = poll
        process.wait.return_value = 0

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "spring-headless.exe").touch()
            with (
                patch("app.headless.subprocess.Popen", return_value=process),
                patch("app.headless.socket.socket", return_value=FakeSocket()),
                patch("app.headless.time.monotonic", side_effect=lambda: clock["now"]),
            ):
                summary, run = run_match(
                    root, root, root, "Map", "Game", self.players, 1, self.stop,
                    skip_smoke=True, record_demo=record_demo,
                )
            details = json.loads((run / "result.json").read_text(encoding="utf-8"))
        return summary, details, sent, process

    def test_match_ignores_udp_connection_reset_after_game_over_kill(self):
        peer = ("127.0.0.1", 55555)
        summary, details, sent, process = self._run_udp_match_scenario(
            events=[
                (10.0, (b"\x00", peer)),
                (10.0, (bytes([3, 4, 0, 1]), peer)),
                (41.0, TimeoutError("timed out")),
                (42.0, ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")),
                (43.0, ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")),
                (43.0, BlockingIOError()),
            ],
            poll_results=[None, None, None, None, 0],
        )
        self.assertIn("Winner: side 2.", summary)
        self.assertEqual(details["winning_sides"], [1])
        self.assertEqual(details["engine_exit"], 0)
        self.assertEqual(details["finish_cause"], "game_over")
        self.assertEqual(sent, [(b"/kill", peer)])
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    def test_match_ignores_kill_sendto_oserror(self):
        peer = ("127.0.0.1", 55555)
        summary, details, sent, process = self._run_udp_match_scenario(
            events=[
                (10.0, (b"\x00", peer)),
                (10.0, (bytes([3, 4, 0, 1]), peer)),
                (41.0, TimeoutError("timed out")),
                (42.0, BlockingIOError()),
            ],
            poll_results=[None, None, None, 0],
            sendto_error=OSError("network unreachable"),
        )
        self.assertIn("Winner: side 2.", summary)
        self.assertEqual(details["winning_sides"], [1])
        self.assertEqual(details["engine_exit"], 0)
        self.assertEqual(details["finish_cause"], "game_over")
        self.assertEqual(sent, [(b"/kill", peer)])
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    def test_record_demo_uses_extended_game_over_grace(self):
        peer = ("127.0.0.1", 55555)
        summary, details, sent, process = self._run_udp_match_scenario(
            events=[
                (10.0, (b"\x00", peer)),
                (10.0, (bytes([3, 4, 0, 1]), peer)),
                (45.0, TimeoutError("timed out")),
                (50.0, BlockingIOError()),
            ],
            poll_results=[None, None, None, 0],
            record_demo=True,
        )
        self.assertIn("Winner: side 2.", summary)
        self.assertEqual(details["winning_sides"], [1])
        self.assertEqual(details["engine_exit"], 0)
        self.assertEqual(details["finish_cause"], "game_over")
        self.assertEqual(sent, [])
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    @patch("app.headless._run_match")
    @patch("app.headless._run_smoke")
    def test_smoke_error_reports_elapsed_time_and_remains_an_error(self, smoke, match):
        smoke.side_effect = MatchError("Cannot start smoke test")
        with patch("app.headless.time.monotonic", side_effect=[10, 13]):
            with self.assertRaisesRegex(MatchError, "Cannot start smoke test"):
                self.run_match()
        self.assertEqual((self.events[-1].phase, self.events[-1].summary, self.events[-1].seconds),
                         ("smoke", "Failed", 3))
        match.assert_not_called()

    @patch("app.headless._run_match")
    @patch("app.headless._run_smoke")
    def test_match_error_reports_elapsed_time_and_remains_an_error(self, smoke, match):
        smoke.return_value = True, "Smoke test passed.", Path("smoke")
        match.side_effect = MatchError("Engine failed")
        with patch("app.headless.time.monotonic", side_effect=[10, 15, 20, 27]):
            with self.assertRaisesRegex(MatchError, "Engine failed"):
                self.run_match()
        self.assertEqual((self.events[-1].phase, self.events[-1].summary, self.events[-1].seconds),
                         ("match", "Failed", 7))

    @patch("app.headless._run_match")
    @patch("app.headless._run_smoke")
    def test_stop_after_smoke_does_not_start_match(self, smoke, match):
        def finish_smoke(*_args, **_kwargs):
            self.stop.set()
            return True, "Smoke test passed.", Path("smoke")

        smoke.side_effect = finish_smoke
        with patch("app.headless.time.monotonic", side_effect=[10, 14]):
            summary, _ = self.run_match()
        self.assertIn("match not started", summary)
        self.assertEqual(self.events[0].summary, "Passed")
        self.assertEqual(self.events[-1].summary, "Not started (stopped)")
        match.assert_not_called()


class MultiAIRosterScriptTests(unittest.TestCase):
    def test_build_script_supports_2v2_and_asymmetric_rosters(self):
        players_2v2 = [
            Player("MyAI", "1", "hard", "Armada", 0, "My AI"),
            Player("BARb", "stable", "medium", "Cortex", 0, "BARbarIAn"),
            Player("MyAI", "1", "fast", "Legion", 1, "My AI"),
            Player("BARb", "stable", "hard", "Armada", 1, "BARbarIAn"),
        ]
        script_2v2 = headless.build_script("Map", "Game", players_2v2, 30)
        for index in range(4):
            self.assertIn(f"[AI{index}]", script_2v2)
            self.assertIn(f"[TEAM{index}]", script_2v2)
        self.assertIn("profile=fast;", script_2v2)
        self.assertEqual(script_2v2.count("AllyTeam=0;"), 2)
        self.assertEqual(script_2v2.count("AllyTeam=1;"), 2)

        asymmetric = players_2v2[:3]
        script_2v1 = headless.build_script("Map", "Game", asymmetric, 20)
        self.assertIn("[AI2]", script_2v1)
        self.assertNotIn("[AI3]", script_2v1)
        self.assertEqual(script_2v1.count("AllyTeam=0;"), 2)
        self.assertEqual(script_2v1.count("AllyTeam=1;"), 1)

    def test_native_profile_load_satisfies_smoke_check_and_telemetry(self):
        players = [
            Player("ScratchAI", "1-0123456789abcdef", "default", "Armada", 0, "Scratch AI"),
            Player("BARb", "stable", "hard", "Cortex", 1, "BARbarIAn"),
        ]
        log = "\n".join((
            "[f=-000001] Skirmish AI <Scratch AI-1-0123456789abcdef>: Load profile: default",
            "[f=-000001] Skirmish AI <Scratch AI-1-0123456789abcdef>: Scratch AI (0) initialized!",
            "[f=-000001] Skirmish AI <BARbarIAn-stable>: Load script: LuaRules/Configs/BARb/stable/script/hard/main.as",
            "[f=-000001] Skirmish AI <BARbarIAn-stable>: BARb 1.6.29 (1) Initialized!",
        ))
        self.assertEqual(headless._smoke_load_errors(log, players), [])
        with tempfile.TemporaryDirectory() as directory:
            summary = headless.match_telemetry(Path(directory), players, log, log)
        self.assertEqual(summary["ai_script_errors"], 0)
        self.assertEqual(summary["teams"][0]["profile_loaded"], "default")
        self.assertEqual(summary["teams"][1]["profile_loaded"], "hard")

    def test_smoke_detects_fetch_skirmish_ai_unknown_error(self):
        players = [
            Player("Zathras", "1-02ed7e17a3178610", "zathras", "Armada", 0, "Zathras"),
            Player("BARb", "stable", "hard", "Cortex", 1, "BARbarIAn"),
        ]
        log = "\n".join((
            "[f=-000001] [EOH::CreateSkirmishAI(id=0)]",
            "[f=-000001] [AIWrapper::PreInit][AI=0 team=0] creating callbacks",
            "[f=-000001] Error: [FetchSkirmishAILibrary] unknown skirmish AI   specified",
            "[f=-000001] Skirmish AI <BARbarIAn-stable>: Load script: LuaRules/Configs/BARb/stable/script/hard/main.as",
        ))
        errors = headless._smoke_unknown_ai_errors(log, players)
        self.assertEqual(len(errors), 1)
        self.assertIn("Zathras:1-02ed7e17a3178610", errors[0])
        self.assertIn("Refresh installed content", errors[0])

        named_log = "[f=-000001] Error: [FetchSkirmishAILibrary] unknown skirmish AI FooBar-1 specified"
        self.assertEqual(
            headless._smoke_unknown_ai_errors(named_log, players),
            ["The engine could not find installed AI version(s): FooBar-1. Refresh installed content or reinstall the AI."],
        )

        unmapped_log = "[f=-000001] Error: [FetchSkirmishAILibrary] unknown skirmish AI   specified"
        self.assertEqual(
            headless._smoke_unknown_ai_errors(unmapped_log, players),
            ["The engine reported an unknown Skirmish AI ([FetchSkirmishAILibrary]). Refresh installed content or reinstall the AI."],
        )

    def test_early_metrics_parse_without_affecting_team_stats(self):
        players = [
            Player("AI", "1", "hard", "Armada", 0, "AI"),
            Player("AI", "1", "hard", "Cortex", 1, "AI"),
        ]
        log = "\n".join((
            "[f=0018000] Team 0 stats: damageDealt=1234.500000, damageReceived=800.000000, metalProduced=3500.000000, energyProduced=42000.000000",
            "[f=0018000] Team 1 stats: damageDealt=900.000000, damageReceived=1200.000000, metalProduced=3100.000000, energyProduced=39000.000000",
            "[f=0018000] Studio early metrics: team=0 energyStallSec=12 metalStallSec=45 anyStallSec=50 mexActive=7 mexLost=1",
            "[f=0018000] Studio early metrics: team=1 energyStallSec=30 metalStallSec=20 anyStallSec=44 mexActive=6 mexLost=3",
        ))
        with tempfile.TemporaryDirectory() as directory:
            summary = headless.match_telemetry(Path(directory), players, log, log)
        s0 = summary["teams"][0]["stats"]
        s1 = summary["teams"][1]["stats"]
        self.assertEqual(s0["damage_dealt"], 1234.5)
        self.assertEqual(s0["metal_produced"], 3500.0)
        self.assertEqual(s0["energy_stall_sec"], 12.0)
        self.assertEqual(s0["metal_stall_sec"], 45.0)
        self.assertEqual(s0["any_stall_sec"], 50.0)
        self.assertEqual(s0["mex_active"], 7)
        self.assertEqual(s0["mex_lost"], 1)
        self.assertEqual(s1["energy_stall_sec"], 30.0)
        self.assertEqual(s1["metal_stall_sec"], 20.0)
        self.assertEqual(s1["any_stall_sec"], 44.0)
        self.assertEqual(s1["mex_active"], 6)
        self.assertEqual(s1["mex_lost"], 3)

    def test_build_script_handicap_emits_only_when_positive_and_validates(self):
        players = [
            Player("AI0", "1", "hard", "Armada", 0, "AI0", handicap=0),
            Player("AI1", "1", "hard", "Cortex", 1, "AI1", handicap=25),
        ]
        script = headless.build_script("Map", "Game", players, 20)
        team0 = script.split("[TEAM0]")[1].split("}")[0]
        team1 = script.split("[TEAM1]")[1].split("}")[0]
        self.assertNotIn("Handicap=", team0)
        self.assertIn("Handicap=25;", team1)

        for bad in (-1, 101, True, 12.5):
            with self.subTest(bad=bad):
                bad_players = [
                    Player("AI0", "1", "hard", "Armada", 0, "AI0"),
                    Player("AI1", "1", "hard", "Cortex", 1, "AI1", handicap=bad),  # type: ignore[arg-type]
                ]
                with self.assertRaises(MatchError):
                    headless.build_script("Map", "Game", bad_players, 20)


if __name__ == "__main__":
    unittest.main()
