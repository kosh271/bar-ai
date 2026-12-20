"""Test native duel evidence handling without needing BAR or a DLL."""

import json
import tempfile
from argparse import Namespace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from ai.Vein.duel import SCENARIOS, outcome, run, stage, start_script
from ai.Vein.install import LEGACY_FILES, MISSION_FILE


def engine_log() -> str:
    """Minimal valid two-team trace with archive checksums and loaded model files."""
    lines = [
        "[f=-000001] [PreGame::StartServer]",
        "mod-checksum=12345678",
        "map-checksum=abcdef01",
        "VEIN_TEAM frame=0 team=0 mex=0",
        "VEIN_TEAM frame=0 team=1 mex=0",
    ]
    for side, name in enumerate(("VeinNew", "VeinOld")):
        for message in ("loaded factory weights from profile JSON", "loaded defense-weights.json",
                        "loaded air-weights.json", "Native profile loaded: survey"):
            lines.append(f"[f=-000001] Skirmish AI <{name}-0.1>: Vein | {message} [ai={side}]")
    return "\n".join(lines) + "\n"


class DuelTests(TestCase):
    def test_staging_preserves_old_checkpoints_and_records_new_mission_weights(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            for filename in LEGACY_FILES:
                (source / filename).write_text('"Vein"', encoding="utf-8")
            old = stage(source, root / "staged", "VeinOld")
            (source / MISSION_FILE).write_text("{}", encoding="utf-8")
            new = stage(source, root / "staged", "VeinNew")
            self.assertEqual(set(old), set(LEGACY_FILES))
            self.assertEqual(set(new) - set(old), {MISSION_FILE})
            self.assertEqual(new["SkirmishAI.dll"], old["SkirmishAI.dll"])

    def test_swaps_players_while_preserving_factions_and_custom_starts(self):
        args = Namespace(game="Beyond All Reason test", seed=12345, baseline=True, minutes=5)
        for side in (0, 1):
            script = start_script(SCENARIOS["close"], side, args)
            self.assertIn(f"ShortName=VeinNew;\nVersion=0.1;\nTeam={side};", script)
            self.assertIn("AllyTeam=1;\nStartPosX=1250;\nStartPosZ=590;\nSide=Legion;", script)
            self.assertIn("FixedRNGSeed=12345;\nStartPosType=3;", script)
            self.assertIn("debugcommands=9000:quitforce;", script)
            self.assertNotIn("cheat", script)
        args.baseline = None
        self.assertIn("profile=hard;\ncheating=0;", start_script(SCENARIOS["titan"], 1, args))

    def test_post_game_activity_and_opponent_events_do_not_count(self):
        log = engine_log() + (
            "[f=100] Skirmish AI <VeinNew-0.1>: Vein | completed Defense\n"
            "[f=101] Skirmish AI <VeinOld-0.1>: Vein | completed Defense\n"
            "VEIN_RESULT frame=102 winners=0\n"
            "[f=103] Skirmish AI <VeinNew-0.1>: Vein | completed Defense\n"
        )
        result = outcome(log, 0, 500, True)
        self.assertEqual(result["result"], "win")
        self.assertEqual(result["frame"], 102)
        self.assertEqual(result["events"]["completed Defense"], 1)

    def test_time_limit_is_distinct_from_draw_and_premature_shutdown(self):
        log = engine_log()
        self.assertEqual(outcome(log + "VEIN_LIMIT frame=500", 0, 500, True)["result"], "limit")
        self.assertEqual(outcome(log + "VEIN_RESULT frame=101 winners=", 0, 500, True)["result"], "draw")
        for suffix in ("", "VEIN_LIMIT frame=499", "VEIN_RESULT frame=499 winners=2"):
            with self.assertRaises(ValueError):
                outcome(log + suffix, 0, 500, True)

    def test_wrong_team_missing_weights_or_missing_archive_invalidate_a_result(self):
        log = engine_log() + "VEIN_RESULT frame=400 winners=1"
        self.assertEqual(outcome(log, 0, 500, True)["result"], "loss")
        for marker in ("[ai=0]", "loaded air-weights.json", "map-checksum", "VEIN_TEAM frame=0 team=1"):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                outcome(log.replace(marker, ""), 0, 500, True)

    def test_trace_flag_passes_vein_trace_dir_and_records_trace_filenames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            engine = data / "engine" / "recoil_2026.09.03"
            (engine / "AI/Skirmish/BARb/stable").mkdir(parents=True)
            (engine / "AI/Skirmish/BARb/stable/SkirmishAI.dll").write_bytes(b"dll")
            (data / "cache").mkdir(parents=True)
            output = root / "out"
            output.mkdir()
            (output / "AI/Skirmish/VeinNew/0.1").mkdir(parents=True)
            (output / "manifest.json").write_text(json.dumps({"packages": {}}), encoding="utf-8")

            captured_env = {}

            def fake_run(cmd, *, cwd, env, stdout, stderr, timeout, check):
                captured_env.update(env)
                log_text = engine_log().replace("VeinOld-0.1", "BARb-stable") + "hard AngelScript Rules!\nVEIN_RESULT frame=100 winners=0\n"
                stdout.write(log_text.encode("utf-8"))
                (output / "titan-0" / "vein-ai0.jsonl").write_text("{}\n", encoding="utf-8")

            args = Namespace(
                data=data, output=output, baseline=None, game="Beyond All Reason test",
                seed=12345, minutes=5, timeout=30, trace=True,
            )
            with patch("ai.Vein.duel.subprocess.run", side_effect=fake_run):
                result = run(args, "titan", 0)
            self.assertEqual(captured_env["VEIN_TRACE_DIR"], str(output / "titan-0"))
            self.assertEqual(result["traces"], ["vein-ai0.jsonl"])
