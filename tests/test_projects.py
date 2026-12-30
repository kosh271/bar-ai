import io
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import cpp_workspace, native_runtime, project_archive, project_history, projects, rust_workspace

from app.projects import (
    ProjectError,
    clone_profile,
    create_profile_from_hard,
    create_project,
    create_rust_project,
    create_scratch_project,
    list_profiles,
    list_projects,
    profile_files,
)

TEST_DIR = Path(__file__).resolve().parent


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.stock = self.root / "stock"
        self.projects = self.root / "projects"
        for directory in (Path("config") / "hard", Path("script") / "hard" / "manager"):
            (self.stock / directory).mkdir(parents=True)
        (self.stock / "config" / "base.json").write_text("// shared JSON", encoding="utf-8")
        (self.stock / "config" / "unit.json").write_text("shared", encoding="utf-8")
        (self.stock / "config" / "hard" / "unit.json").write_text("hard", encoding="utf-8")
        (self.stock / "script" / "common.as").write_text('#include "unit.as"\n', encoding="utf-8")
        (self.stock / "script" / "unit.as").write_text("shared unit\n", encoding="utf-8")
        (self.stock / "script" / "hard" / "init.as").write_text(
            '#include "../common.as"\n', encoding="utf-8"
        )
        (self.stock / "script" / "hard" / "main.as").write_text(
            '#include "manager/work.as"\n', encoding="utf-8"
        )
        (self.stock / "script" / "hard" / "manager" / "work.as").write_text(
            '#include "../../unit.as"\n', encoding="utf-8"
        )

    def test_project_import_refuses_undeployable_identifiers(self):
        for short_name, profile_key in (("Example", "Hard"), ("Example", "hard--fast"), ("BARb", "hard")):
            with self.subTest(short_name=short_name, profile_key=profile_key):
                bundle = io.BytesIO()
                with zipfile.ZipFile(bundle, "w") as archive:
                    archive.writestr("project.json", json.dumps({
                        "name": "Example", "short_name": short_name, "default_profile": profile_key,
                    }))
                    prefix = f"profiles/{profile_key}"
                    archive.writestr(f"{prefix}/profile.json", '{"name":"Hard"}')
                    for name, data in (("config/settings.json", "{}"), ("script/init.as", ""), ("script/main.as", "")):
                        archive.writestr(f"{prefix}/{name}", data)
                with self.assertRaises(ProjectError):
                    project_archive.load(self.projects, bundle)
                self.assertFalse((self.projects / short_name).exists())

    def test_create_clones_shared_files_and_rewrites_includes(self):
        project = create_project(self.projects, "My AI", self.stock)
        profile = project / "profiles" / "hard"
        self.assertEqual(list_projects(self.projects), [("MyAI", "My AI")])
        self.assertEqual(list_profiles(project), [("hard", "Hard")])
        self.assertEqual((profile / "config" / "base.json").read_text(), "// shared JSON")
        self.assertEqual((profile / "config" / "unit.json").read_text(), "hard")
        self.assertEqual((profile / "script" / "init.as").read_text(), '#include "__shared__/common.as"\n')
        self.assertEqual((profile / "script" / "manager" / "work.as").read_text(),
                         '#include "../__shared__/unit.as"\n')
        self.assertEqual((profile / "script" / "__shared__" / "common.as").read_text(),
                         '#include "unit.as"\n')
        self.assertIn(Path("script") / "__shared__" / "unit.as", profile_files(profile))

    def test_profile_copies_are_independent(self):
        project = create_project(self.projects, "My AI", self.stock)
        source = project / "profiles" / "hard"
        cloned = clone_profile(project, "My Custom Profile", "hard")
        fresh = create_profile_from_hard(project, "Fresh Hard", self.stock)
        (source / "script" / "__shared__" / "unit.as").write_text("changed", encoding="utf-8")
        self.assertEqual((cloned / "script" / "__shared__" / "unit.as").read_text(), "shared unit\n")
        self.assertEqual((fresh / "script" / "__shared__" / "unit.as").read_text(), "shared unit\n")
        self.assertIn(("my-custom-profile", "My Custom Profile"), list_profiles(project))

    def test_missing_include_fails_without_partial_project(self):
        (self.stock / "script" / "hard" / "init.as").write_text(
            '#include "../missing.as"\n', encoding="utf-8"
        )
        with self.assertRaisesRegex(ProjectError, "Script include not found"):
            create_project(self.projects, "My AI", self.stock)
        self.assertEqual(list(self.projects.iterdir()), [])

    def test_include_outside_stock_script_tree_is_rejected(self):
        (self.stock / "outside.as").write_text("outside", encoding="utf-8")
        (self.stock / "script" / "hard" / "init.as").write_text(
            '#include "../../outside.as"\n', encoding="utf-8"
        )
        with self.assertRaisesRegex(ProjectError, "Script include not found"):
            create_project(self.projects, "My AI", self.stock)
        self.assertEqual(list(self.projects.iterdir()), [])

    def test_duplicate_and_reserved_names_are_rejected(self):
        create_project(self.projects, "My AI", self.stock)
        with self.assertRaisesRegex(ProjectError, "already exists"):
            create_project(self.projects, "my ai", self.stock)
        with self.assertRaisesRegex(ProjectError, "reserved Windows"):
            create_project(self.projects, "CON", self.stock)

    def test_zip_export_omits_history_and_staging(self):
        project = create_project(self.projects, "My AI", self.stock)
        (project / ".git").mkdir()
        (project / ".git" / "config").touch()
        (project / ".staging-old").mkdir()
        (project / ".staging-old" / "private.txt").touch()
        (project / "save.tmp").touch()
        output = io.BytesIO()
        project_archive.write(project, output)
        with zipfile.ZipFile(output) as archive:
            self.assertIn("project.json", archive.namelist())
            self.assertTrue(all(not name.startswith((".git", ".staging-")) for name in archive.namelist()))
            self.assertNotIn("save.tmp", archive.namelist())
        with self.assertRaisesRegex(ProjectError, "already exists"):
            project_archive.load(self.projects, output)

    def test_zip_import_refuses_unsafe_members_and_cleans_staging(self):
        link = zipfile.ZipInfo("profiles/current")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for entries in (
            ["../escaped.txt"], ["C:/outside.txt"], ["payload/NUL.txt"], [".git/config"],
            ["Profiles/file", "profiles/other"], ["file", "file/child"], [link],
        ):
            with self.subTest(entries=entries):
                blob = io.BytesIO()
                with zipfile.ZipFile(blob, "w") as archive:
                    for name in entries:
                        archive.writestr(name, "data")
                with self.assertRaises(ProjectError):
                    project_archive.load(self.projects, blob)
                self.assertEqual(list(self.projects.iterdir()), [])
                self.assertFalse((self.projects / "escaped.txt").exists())
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as archive:
            archive.writestr("large", "0123456789")
        with patch.object(projects, "MAX_WORKSPACE_FILE_BYTES", 5):
            with self.assertRaisesRegex(ProjectError, "size limit"):
                project_archive.load(self.projects, blob)
        self.assertEqual(list(self.projects.iterdir()), [])

    def test_zip_import_refuses_invalid_unicode_before_publication(self):
        files = {
            "project.json": '{"name":"My AI","short_name":"MyAI","default_profile":"hard"}',
            "profiles/hard/profile.json": '{"name":"Hard"}',
            "profiles/hard/config/test.json": "{}",
            "profiles/hard/script/init.as": "// init",
            "profiles/hard/script/main.as": "// main",
        }
        for path, bad in (
            ("project.json", r'{"name":"My AI\ud800","short_name":"MyAI","default_profile":"hard"}'),
            ("profiles/hard/profile.json", r'{"name":"Hard\ud800"}'),
            ("profiles/hard/script/main.as", b"\xff"),
        ):
            with self.subTest(path=path):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as output:
                    for name, content in {**files, path: bad}.items():
                        output.writestr(name, content)
                with self.assertRaisesRegex(ProjectError, "Unicode|UTF-8"):
                    project_archive.load(self.projects, archive)
                self.assertEqual(list(self.projects.iterdir()), [])

    def test_create_scratch_project_populates_minimal_cpp_and_roundtrips_zip(self):
        project = create_scratch_project(self.projects, "Scratch Bot")
        self.assertEqual(project.name, "ScratchBot")
        metadata = projects.project_metadata(project)
        self.assertEqual(metadata, {
            "name": "Scratch Bot",
            "short_name": "ScratchBot",
            "default_profile": "default",
        })
        profile = project / "profiles" / "default"
        self.assertEqual(list_profiles(project), [("default", "Default")])
        self.assertEqual(
            {path.as_posix() for path in profile_files(profile)},
            {"config/ai.json", "script/init.as", "script/main.as"},
        )
        self.assertTrue(cpp_workspace.enabled(project))
        self.assertFalse(cpp_workspace.enabled(profile))
        files = cpp_workspace.source_files(project / "cpp")
        self.assertEqual(set(files), {
            "CMakeLists.txt",
            "VERSION",
            "data/AIInfo.lua",
            "data/AIOptions.lua",
            "src/AIExport.cpp",
            "src/AIExport.h",
            "src/ScratchAI.cpp",
            "src/ScratchAI.h",
        })
        self.assertFalse(any(name.startswith("src/circuit/") for name in files))
        self.assertEqual(cpp_workspace.source_provenance(project), ("", cpp_workspace.SCRATCH_TEMPLATE_REVISION))

        cloned = clone_profile(project, "Variant", "default")
        self.assertFalse((cloned / "cpp").exists())

        runtime = native_runtime.attached(project)
        self.assertIsNotNone(runtime)
        self.assertIsNone(runtime.dll)
        self.assertIsNotNone(runtime.source)
        self.assertEqual(runtime.recipe, "")

        archive = io.BytesIO()
        project_archive.write(project, archive)
        archive.seek(0)
        reimported_root = self.root / "reimported"
        reimported_root.mkdir()
        reimported = project_archive.load(reimported_root, archive)
        self.assertTrue(cpp_workspace.enabled(reimported))
        self.assertFalse(cpp_workspace.enabled(reimported / "profiles" / "default"))
        self.assertIsNotNone(native_runtime.attached(reimported))

        with self.assertRaisesRegex(ProjectError, "already exists"):
            create_scratch_project(self.projects, "scratch bot")
        with self.assertRaisesRegex(ProjectError, "reserved Windows"):
            create_scratch_project(self.projects, "CON")
        self.assertEqual([entry.name for entry in self.projects.iterdir()], ["ScratchBot"])

    def test_create_rust_project_populates_minimal_rust_and_roundtrips_zip(self):
        project = create_rust_project(self.projects, "Rust Bot")
        self.assertEqual(project.name, "RustBot")
        metadata = projects.project_metadata(project)
        self.assertEqual(metadata, {
            "name": "Rust Bot",
            "short_name": "RustBot",
            "default_profile": "default",
        })
        profile = project / "profiles" / "default"
        self.assertEqual(list_profiles(project), [("default", "Default")])
        self.assertEqual(
            {path.as_posix() for path in profile_files(profile)},
            {"config/ai.json", "script/init.as", "script/main.as"},
        )
        self.assertTrue(rust_workspace.enabled(project))
        self.assertFalse(cpp_workspace.enabled(project))
        self.assertFalse(rust_workspace.enabled(profile))
        files = rust_workspace.source_files(project / "rust")
        self.assertEqual(set(files), {
            "Cargo.toml",
            "VERSION",
            "data/AIInfo.lua",
            "data/AIOptions.lua",
            "src/lib.rs",
        })
        self.assertEqual(rust_workspace.source_provenance(project), ("", rust_workspace.SCRATCH_TEMPLATE_REVISION))

        # Local Cargo target/ outputs inside rust/ are ignored by source discovery and archive export,
        # while direct read_file access to rust/target/ stays blocked.
        target_dummy = project / "rust" / "target" / "debug" / "dummy.rlib"
        target_dummy.parent.mkdir(parents=True, exist_ok=True)
        target_dummy.write_bytes(b"rlib")
        self.assertEqual(set(rust_workspace.source_files(project / "rust")), set(files))
        with self.assertRaisesRegex(ProjectError, "Choose an existing source file"):
            rust_workspace.read_file(project, "target/debug/dummy.rlib")

        with self.assertRaisesRegex(ProjectError, "already uses a Rust"):
            cpp_workspace.enable(project)

        cloned = clone_profile(project, "Variant", "default")
        self.assertFalse((cloned / "rust").exists())

        runtime = native_runtime.attached(project)
        self.assertIsNotNone(runtime)
        self.assertIsNone(runtime.dll)
        self.assertIsNotNone(runtime.source)
        self.assertEqual(runtime.recipe, "")

        archive = io.BytesIO()
        project_archive.write(project, archive)
        archive.seek(0)
        reimported_root = self.root / "reimported-rust"
        reimported_root.mkdir()
        reimported = project_archive.load(reimported_root, archive)
        self.assertTrue(rust_workspace.enabled(reimported))
        self.assertFalse((reimported / "rust" / "target").exists())
        self.assertFalse(rust_workspace.enabled(reimported / "profiles" / "default"))
        self.assertIsNotNone(native_runtime.attached(reimported))

        with self.assertRaisesRegex(ProjectError, "already exists"):
            create_rust_project(self.projects, "rust bot")
        with self.assertRaisesRegex(ProjectError, "reserved Windows"):
            create_rust_project(self.projects, "CON")
        self.assertEqual([entry.name for entry in self.projects.iterdir()], ["RustBot"])

    def test_rename_directory_retries_transient_windows_locks(self):
        def win_permission_error(winerror):
            error = PermissionError("Access is denied")
            error.winerror = winerror
            return error

        source = self.root / "stage"
        target = self.root / "dest"
        source.mkdir()
        (source / "marker.txt").write_text("ok", encoding="utf-8")
        real_rename = Path.rename
        transient = [win_permission_error(5), win_permission_error(32)]

        def flaky_rename(path, destination):
            if path == source and transient:
                raise transient.pop(0)
            return real_rename(path, destination)

        with patch("app.projects.os.name", "nt"), \
             patch("app.projects.time.sleep") as sleep, \
             patch.object(Path, "rename", flaky_rename):
            projects.rename_directory(source, target)
        self.assertFalse(source.exists())
        self.assertEqual((target / "marker.txt").read_text(encoding="utf-8"), "ok")
        self.assertEqual(sleep.call_count, 2)

        for code in (13, None):
            with self.subTest(winerror=code):
                err = win_permission_error(code)
                with patch("app.projects.os.name", "nt"), \
                     patch("app.projects.time.sleep") as sleep, \
                     patch.object(Path, "rename", side_effect=err):
                    with self.assertRaises(PermissionError):
                        projects.rename_directory(target, source)
                sleep.assert_not_called()

        with patch("app.projects.os.name", "nt"), \
             patch("app.projects.time.sleep") as sleep, \
             patch.object(Path, "rename", side_effect=win_permission_error(5)):
            with self.assertRaises(PermissionError):
                projects.rename_directory(target, source)
        self.assertEqual(sleep.call_count, 24)

    def test_zip_import_retries_rename_and_initializes_history_after_publish(self):
        project = create_project(self.projects, "My AI", self.stock)
        archive = io.BytesIO()
        project_archive.write(project, archive)
        archive.seek(0)

        destination = self.root / "imported"
        destination.mkdir()
        real_rename = Path.rename
        real_ensure = project_history.ensure
        history_paths = []
        failed_once = False

        def flaky_rename(path, target):
            nonlocal failed_once
            if target == destination / "MyAI" and not failed_once:
                failed_once = True
                error = PermissionError("Access is denied")
                error.winerror = 5
                raise error
            return real_rename(path, target)

        def spy_ensure(path):
            history_paths.append(path)
            return real_ensure(path)

        with patch("app.projects.os.name", "nt"), \
             patch("app.projects.time.sleep") as sleep, \
             patch.object(Path, "rename", flaky_rename), \
             patch.object(project_archive.project_history, "ensure", side_effect=spy_ensure):
            imported = project_archive.load(destination, archive)

        self.assertTrue(failed_once)
        sleep.assert_called_once()
        self.assertEqual(imported, destination / "MyAI")
        self.assertEqual(history_paths, [imported])
        self.assertTrue(all(".staging-" not in p.name for p in history_paths))
        self.assertTrue((imported / ".git").is_dir())
        self.assertEqual([entry.name for entry in destination.iterdir()], ["MyAI"])

    def test_zip_import_cleans_target_when_history_initialization_fails(self):
        project = create_project(self.projects, "My AI", self.stock)
        archive = io.BytesIO()
        project_archive.write(project, archive)
        archive.seek(0)

        destination = self.root / "imported-fail"
        destination.mkdir()
        with patch.object(project_archive.project_history, "ensure",
                          side_effect=project_history.HistoryError("git unavailable")):
            with self.assertRaisesRegex(project_history.HistoryError, "git unavailable"):
                project_archive.load(destination, archive)
        self.assertEqual(list(destination.iterdir()), [])

    def test_design_ui_metadata_validation_and_persistence(self):
        project = create_project(self.projects, "Custom UI", self.stock)
        # Omitted when unset
        self.assertNotIn("design_ui", projects.project_metadata(project))

        # Valid key persists across rename and default profile change
        self.assertEqual(projects.set_design_ui(project, "  Zathras  "), "zathras")
        self.assertEqual(projects.project_metadata(project)["design_ui"], "zathras")
        projects.rename_project(project, "Custom UI Two")
        self.assertEqual(projects.project_metadata(project)["design_ui"], "zathras")
        second = clone_profile(project, "Alt", "hard")
        projects.set_default_profile(project, second.name)
        self.assertEqual(projects.project_metadata(project)["design_ui"], "zathras")

        # Clearing removes key from project.json
        self.assertEqual(projects.set_design_ui(project, ""), "")
        self.assertNotIn("design_ui", projects.project_metadata(project))

        # Invalid keys rejected
        for bad in ("bad/key", "UPPER CASE", "-leading", "a" * 33):
            with self.assertRaisesRegex(ProjectError, "design_ui"):
                projects.set_design_ui(project, bad)

        # Empty/null on disk is treated as unset
        meta_path = project / "project.json"
        for value in ("", None):
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            data["design_ui"] = value
            meta_path.write_text(json.dumps(data), encoding="utf-8")
            self.assertNotIn("design_ui", projects.project_metadata(project))

        # Corrupt value on disk raises ProjectError
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        data["design_ui"] = "../escape"
        meta_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ProjectError, "Invalid design_ui"):
            projects.project_metadata(project)


if __name__ == "__main__":
    unittest.main()
