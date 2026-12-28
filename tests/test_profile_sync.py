"""Tests for app.profile_sync."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from app import profile_sync, projects


class ProfileSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.project = self.root / "MyAI"
        self.project.mkdir()
        (self.project / "project.json").write_text(
            '{"short_name": "MyAI", "name": "My AI", "default_profile": "main"}\n',
            encoding="utf-8",
        )
        for key, display in (("main", "Main"), ("alt1", "Alt One"), ("alt2", "Alt Two")):
            pdir = self.project / "profiles" / key
            (pdir / "config").mkdir(parents=True)
            (pdir / "script").mkdir(parents=True)
            (pdir / "profile.json").write_text(f'{{"name": "{display}"}}\n', encoding="utf-8")
            (pdir / "config" / "ai.json").write_text(
                f'{{\n  // Comment preserved\n  "profile_name": "{display}",\n  "threshold": 1.0,\n}}\n',
                encoding="utf-8",
            )

    def test_sync_updates_siblings_and_preserves_profile_name_and_comments(self):
        main_cfg = self.project / "profiles" / "main" / "config" / "ai.json"
        main_cfg.write_text(
            '{\n  // Comment preserved\n  "profile_name": "Main",\n  "threshold": 2.5,\n}\n',
            encoding="utf-8",
        )
        result = profile_sync.sync_profile_file(self.project, "main", "config/ai.json")
        self.assertEqual(sorted(result["updated"]), ["alt1", "alt2"])
        self.assertEqual(result["unchanged"], [])
        self.assertEqual(result["skipped"], [])

        alt1_text = (self.project / "profiles" / "alt1" / "config" / "ai.json").read_text(encoding="utf-8")
        alt2_text = (self.project / "profiles" / "alt2" / "config" / "ai.json").read_text(encoding="utf-8")
        self.assertIn('"profile_name": "Alt One"', alt1_text)
        self.assertIn('"profile_name": "Alt Two"', alt2_text)
        self.assertIn('"threshold": 2.5,', alt1_text)
        self.assertIn("// Comment preserved", alt1_text)

        # Second call is a no-op
        result2 = profile_sync.sync_profile_file(self.project, "main", "config/ai.json")
        self.assertEqual(result2["updated"], [])
        self.assertEqual(sorted(result2["unchanged"]), ["alt1", "alt2"])

    def test_sync_rejects_traversal_and_private_paths(self):
        for bad in ("../other.json", "config\\ai.json", ".git/config", "config/CON.json", "a.tmp"):
            with self.subTest(bad=bad):
                with self.assertRaises(projects.ProjectError):
                    profile_sync.sync_profile_file(self.project, "main", bad)


if __name__ == "__main__":
    unittest.main()
