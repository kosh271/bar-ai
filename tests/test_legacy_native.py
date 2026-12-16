import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import cpp_workspace, legacy_native, native_runtime, project_archive, project_history, projects


class LegacyNativeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.projects_root = self.root / "projects"
        self.projects_root.mkdir()
        self.project = self.projects_root / "ExampleAI"
        self.hard = self._write_profile(self.project, "hard", "Hard")
        self.easy = self._write_profile(self.project, "easy", "Easy")
        (self.project / "project.json").write_text(json.dumps({
            "name": "Example AI",
            "short_name": "ExampleAI",
            "default_profile": "hard",
        }), encoding="utf-8")

        self.dll = self.root / "Example.dll"
        dll = bytearray(512)
        dll[:2] = b"MZ"
        struct.pack_into("<I", dll, 0x3c, 0x80)
        dll[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", dll, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
        struct.pack_into("<H", dll, 0x98, 0x20b)
        self.dll.write_bytes(dll)

        self.source_zip = self.root / "Source.zip"
        with zipfile.ZipFile(self.source_zip, "w") as archive:
            archive.writestr("Example/CMakeLists.txt", "cmake_minimum_required(VERSION 3.27)")

    @staticmethod
    def _write_profile(project: Path, key: str, name: str, *, extra: dict | None = None) -> Path:
        profile = project / "profiles" / key
        (profile / "config").mkdir(parents=True)
        (profile / "script").mkdir()
        (profile / "config" / "ai.json").write_text('{"test": 1}\n', encoding="utf-8")
        for script in ("init.as", "main.as"):
            (profile / "script" / script).write_text("// script\n", encoding="utf-8")
        meta = {"name": name, **(extra or {})}
        (profile / "profile.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return profile

    @staticmethod
    def _write_cpp(owner: Path, text: str = "int main() { return 0; }\n") -> None:
        (owner / "cpp" / "src").mkdir(parents=True)
        (owner / "cpp" / "data").mkdir()
        (owner / "cpp" / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.27)\n", encoding="utf-8")
        (owner / "cpp" / "data" / "AIInfo.lua").write_text("return {}\n", encoding="utf-8")
        (owner / "cpp" / "src" / "AIExport.cpp").write_text(text, encoding="utf-8")

    def _bundle(self, name: str = "bundle", *, with_dll: bool = True, with_source: bool = True) -> Path:
        return native_runtime.create_bundle(
            self.root / name,
            engine="recoil_2026.09.03",
            recipe="recoil-windows-x64",
            dll=self.dll if with_dll else None,
            source=self.source_zip if with_source else None,
            source_url="https://example.com/barb",
            source_revision="abc123",
        ).path

    def _write_legacy_receipt_runtime(self, owner: Path, *, source_profile: str = "hard", valid_other: bool = True) -> None:
        bundle = self._bundle(f"rt-{owner.name}")
        native_runtime.copy_bundle(native_runtime.read(bundle), owner / "runtime")
        manifest = owner / "runtime" / "runtime.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["build"] = {
            "recipe": "recoil-windows-x64",
            "engine": "recoil_2026.09.03",
            "engine_revision": "recoil_2026.09.03",
            "compiler_image": "ghcr.io/beyond-all-reason/bar-ai-compiler:latest",
            "build_type": "Release",
            "source_sha256": data["source_sha256"] if valid_other else "0" * 64,
            "dll_sha256": data["dll_sha256"],
            "source_kind": native_runtime.CPP_SOURCE_KIND,
            "source_profile": source_profile,
        }
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def test_clean_project_returns_none(self):
        self.assertIsNone(legacy_native.inspect_project(self.project))
        self._write_cpp(self.project)
        native_runtime.set_runtime(self.project, self._bundle())
        self.assertIsNone(legacy_native.inspect_project(self.project))

    def test_detects_all_legacy_artifacts_and_conflicts(self):
        self._write_legacy_receipt_runtime(self.project, source_profile="hard")
        self._write_cpp(self.hard)
        self._write_cpp(self.easy)
        native_runtime.copy_bundle(native_runtime.read(self._bundle("rt-easy")), self.easy / "runtime")
        (self.easy / "profile.json").write_text(
            json.dumps({"name": "Easy", "source": "BAR", "native": "stock"}),
            encoding="utf-8",
        )

        status = legacy_native.inspect_project(self.project)
        self.assertIsNotNone(status)
        self.assertTrue(status["has_project_runtime"])
        self.assertFalse(status["has_project_cpp"])
        self.assertEqual(status["legacy_receipt"], {"source_profile": "hard", "valid_without_source_profile": True})
        self.assertEqual([item["key"] for item in status["profile_cpp"]], ["easy", "hard"])
        self.assertEqual([item["key"] for item in status["profile_runtimes"]], ["easy"])
        self.assertEqual(status["stock_overrides"], [
            {"key": "easy", "name": "Easy", "path": "profiles/easy/profile.json", "value": "stock"}
        ])
        self.assertFalse(status["can_auto_upgrade"])
        self.assertEqual(status["auto_upgrade_steps"], [])

    def test_link_detection_blocks_auto_upgrade_and_refuses_migration(self):
        cpp_link = self.hard / "cpp"
        with patch("app.projects._is_link", side_effect=lambda p: p == cpp_link):
            cpp_link.mkdir()
            status = legacy_native.inspect_project(self.project)
            self.assertTrue(status["profile_cpp"][0]["link"])
            self.assertFalse(status["can_auto_upgrade"])
            with self.assertRaises(projects.ProjectError):
                legacy_native.migrate_project(
                    self.projects_root, self.project, "promote_cpp", profile="hard",
                )

    def test_auto_upgrade_promotes_cpp_cleans_receipt_creates_checkpoint_and_allows_export(self):
        project_history.ensure(self.project)
        self._write_legacy_receipt_runtime(self.project, source_profile="hard")
        self._write_cpp(self.hard)

        status = legacy_native.inspect_project(self.project)
        self.assertTrue(status["can_auto_upgrade"])
        self.assertEqual(len(status["auto_upgrade_steps"]), 2)

        with self.assertRaises(projects.ProjectError) as ctx:
            native_runtime.attached(self.project)
        self.assertIn("build.source_profile", str(ctx.exception))

        result = legacy_native.migrate_project(self.projects_root, self.project, "auto_upgrade")
        self.assertIsNone(result["legacy_native"])
        self.assertTrue(result["checkpoint"])
        self.assertFalse((self.hard / "cpp").exists())
        self.assertTrue((self.project / "cpp" / "src" / "AIExport.cpp").is_file())

        checkpoints = project_history.list_checkpoints(self.project)
        self.assertEqual(checkpoints[0]["description"], legacy_native.BACKUP_CHECKPOINT_DESCRIPTION)
        self.assertIsNotNone(native_runtime.attached(self.project))

        buf = io.BytesIO()
        project_archive.write(self.project, buf)
        self.assertGreater(buf.tell(), 0)

    def test_clean_receipt_rolls_back_if_runtime_invalid(self):
        self._write_legacy_receipt_runtime(self.project, source_profile="hard", valid_other=False)
        manifest = self.project / "runtime" / "runtime.json"
        before = manifest.read_bytes()
        with self.assertRaises(projects.ProjectError):
            legacy_native.migrate_project(self.projects_root, self.project, "clean_receipt")
        self.assertEqual(manifest.read_bytes(), before)

    def test_promote_and_remove_profile_cpp(self):
        self._write_cpp(self.hard, "// hard\n")
        self._write_cpp(self.easy, "// easy\n")

        legacy_native.migrate_project(self.projects_root, self.project, "promote_cpp", profile="hard")
        self.assertTrue((self.project / "cpp" / "src" / "AIExport.cpp").is_file())
        self.assertFalse((self.hard / "cpp").exists())

        with self.assertRaises(projects.ProjectError):
            legacy_native.migrate_project(self.projects_root, self.project, "promote_cpp", profile="easy")

        legacy_native.migrate_project(self.projects_root, self.project, "promote_cpp", profile="easy", replace=True)
        self.assertEqual((self.project / "cpp" / "src" / "AIExport.cpp").read_text(encoding="utf-8"), "// easy\n")
        self.assertFalse((self.easy / "cpp").exists())

        self._write_cpp(self.hard, "// stale\n")
        with self.assertRaises(projects.ProjectError):
            legacy_native.migrate_project(self.projects_root, self.project, "remove_profile_cpp", profile="hard")
        legacy_native.migrate_project(
            self.projects_root, self.project, "remove_profile_cpp", profile="hard", confirm=True,
        )
        self.assertFalse((self.hard / "cpp").exists())

    def test_promote_and_remove_profile_runtime_replaces_legacy_receipt_runtime(self):
        self._write_legacy_receipt_runtime(self.project, source_profile="hard")
        easy_bundle = self._bundle("rt-easy", with_dll=False)
        native_runtime.copy_bundle(native_runtime.read(easy_bundle), self.easy / "runtime")

        with self.assertRaises(projects.ProjectError):
            legacy_native.migrate_project(self.projects_root, self.project, "promote_runtime", profile="easy")

        result = legacy_native.migrate_project(
            self.projects_root, self.project, "promote_runtime", profile="easy", replace=True,
        )
        self.assertIsNone(result["legacy_native"])
        self.assertFalse((self.easy / "runtime").exists())
        self.assertEqual(native_runtime.attached(self.project).fingerprint, native_runtime.read(easy_bundle).fingerprint)

        native_runtime.copy_bundle(native_runtime.read(self._bundle("rt-hard")), self.hard / "runtime")
        with self.assertRaises(projects.ProjectError):
            legacy_native.migrate_project(self.projects_root, self.project, "remove_profile_runtime", profile="hard")
        legacy_native.migrate_project(
            self.projects_root, self.project, "remove_profile_runtime", profile="hard", confirm=True,
        )
        self.assertFalse((self.hard / "runtime").exists())

    def test_clear_stock_override_preserves_name_and_source(self):
        (self.easy / "profile.json").write_text(
            json.dumps({"name": "Easy", "source": "BAR 2026", "native": "stock"}),
            encoding="utf-8",
        )
        result = legacy_native.migrate_project(
            self.projects_root, self.project, "clear_stock_override", profile="easy",
        )
        self.assertIsNone(result["legacy_native"])
        meta = json.loads((self.easy / "profile.json").read_text(encoding="utf-8"))
        self.assertEqual(meta, {"name": "Easy", "source": "BAR 2026"})

    def test_split_profile_with_cpp_runtime_and_stock_override(self):
        self._write_cpp(self.easy, "// split cpp\n")
        easy_rt = self._bundle("rt-split")
        native_runtime.copy_bundle(native_runtime.read(easy_rt), self.easy / "runtime")

        result = legacy_native.migrate_project(
            self.projects_root,
            self.project,
            "split_profile",
            profile="easy",
            name="Easy Split AI",
            remove_from_source=True,
        )
        self.assertEqual(result["removed_profile"], "easy")
        self.assertEqual(result["created_project"]["key"], "EasySplitAI")
        self.assertFalse(self.easy.exists())
        split = self.projects_root / "EasySplitAI"
        self.assertTrue((split / "cpp" / "src" / "AIExport.cpp").is_file())
        self.assertIsNotNone(native_runtime.attached(split))
        self.assertEqual([k for k, _ in projects.list_profiles(split)], ["easy"])

        # Splitting a stock-override profile keeps it without runtime/ and clears the flag on source when kept.
        (self.hard / "profile.json").write_text(
            json.dumps({"name": "Hard", "native": "stock"}),
            encoding="utf-8",
        )
        with self.assertRaises(projects.ProjectError):
            legacy_native.migrate_project(
                self.projects_root,
                self.project,
                "split_profile",
                profile="hard",
                name="Hard Stock",
                remove_from_source=True,
            )
        self.assertFalse((self.projects_root / "HardStock").exists())

        result2 = legacy_native.migrate_project(
            self.projects_root,
            self.project,
            "split_profile",
            profile="hard",
            name="Hard Stock",
            remove_from_source=False,
        )
        self.assertNotIn("removed_profile", result2)
        self.assertIsNone(result2["legacy_native"])
        hard_stock = self.projects_root / "HardStock"
        self.assertIsNone(native_runtime.attached(hard_stock))
        self.assertNotIn("native", json.loads((hard_stock / "profiles" / "hard" / "profile.json").read_text()))
        self.assertNotIn("native", json.loads((self.hard / "profile.json").read_text()))


if __name__ == "__main__":
    unittest.main()
