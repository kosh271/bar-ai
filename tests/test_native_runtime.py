import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import native_runtime, profile_exchange, project_archive, projects


class NativeRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "Example"
        self.profile = self.write_project(self.project)
        self.dll = self.root / "Example.dll"
        dll = bytearray(512)
        dll[:2] = b"MZ"
        struct.pack_into("<I", dll, 0x3c, 0x80)
        dll[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", dll, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
        struct.pack_into("<H", dll, 0x98, 0x20b)
        self.dll.write_bytes(dll)
        self.source = self.root / "Source.zip"
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("Example/CMakeLists.txt", "cmake_minimum_required(VERSION 3.27)")

    @staticmethod
    def write_project(project):
        profile = project / "profiles" / "hard"
        (profile / "config").mkdir(parents=True)
        (profile / "script").mkdir()
        (profile / "config" / "main.json").write_text("{}", encoding="utf-8")
        for name in ("init.as", "main.as"):
            (profile / "script" / name).write_text("// script", encoding="utf-8")
        (profile / "profile.json").write_text('{"name":"Hard"}', encoding="utf-8")
        (project / "project.json").write_text(json.dumps(
            {"name": project.name, "short_name": project.name, "default_profile": "hard"},
        ), encoding="utf-8")
        return profile

    def bundle(self, *, name="new", dll=None, source=None):
        return native_runtime.create_bundle(
            self.root / name, engine="recoil_2026.09.03", recipe="recoil-windows-x64",
            dll=dll, source=source, source_url="https://example.com/barb", source_revision="abc123",
        )

    def test_project_runtime_attach_replace_and_remove(self):
        first = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, first.path)
        self.assertEqual(native_runtime.effective(self.project).fingerprint, first.fingerprint)
        second = self.bundle(name="second", source=self.source)
        native_runtime.set_runtime(self.project, second.path)
        self.assertEqual(native_runtime.effective(self.project).summary()["state"], "source_only")
        duplicate = projects.clone_profile(self.project, "Clone", "hard")
        self.assertFalse((duplicate / native_runtime.RUNTIME_DIR).exists())
        native_runtime.set_runtime(self.project, None)
        self.assertIsNone(native_runtime.effective(self.project))

    def test_broken_project_attachment_raises_project_error(self):
        folder = self.project / native_runtime.RUNTIME_DIR
        folder.mkdir()
        manifest = folder / native_runtime.MANIFEST
        manifest.write_text("{ broken", encoding="utf-8")
        with self.assertRaises(projects.ProjectError):
            native_runtime.effective(self.project)

    def test_failed_cleanup_after_activation_does_not_report_a_failed_replacement(self):
        old = self.bundle(dll=self.dll)
        new = self.bundle(name="newer", dll=self.dll, source=self.source)
        native_runtime.set_runtime(self.project, old.path)
        with (patch("app.projects._delete_tree", side_effect=PermissionError("locked")),
              self.assertLogs("app.native_runtime", level="WARNING")):
            native_runtime.set_runtime(self.project, new.path)
        self.assertEqual(native_runtime.attached(self.project).fingerprint, new.fingerprint)

    def test_standalone_profile_export_omits_runtime_and_cpp_and_import_rejects_them(self):
        from app import cpp_workspace

        bundle = self.bundle(dll=self.dll, source=self.source)
        native_runtime.set_runtime(self.project, bundle.path)
        cpp_workspace.enable(self.project, template="scratch")
        data = io.BytesIO()
        profile_exchange.write_archive(self.profile, data)
        with zipfile.ZipFile(data) as archive:
            names = set(archive.namelist())
            self.assertFalse(any(name.startswith(("runtime/", "cpp/")) for name in names))
            self.assertNotIn("native", json.loads(archive.read("profile.json")))
        destination = self.root / "Destination"
        self.write_project(destination)
        profile = profile_exchange.load_archive(destination, "Imported", data)
        self.assertFalse((profile / native_runtime.RUNTIME_DIR).exists())
        self.assertFalse((profile / cpp_workspace.DIRECTORY).exists())
        self.assertIsNone(native_runtime.effective(destination))

        for extra_name, extra_bytes in (("runtime/runtime.json", b"{}"), ("cpp/CMakeLists.txt", b"cmake")):
            bad = io.BytesIO(data.getvalue())
            with zipfile.ZipFile(bad, "a") as archive:
                archive.writestr(extra_name, extra_bytes)
            with self.assertRaisesRegex(projects.ProjectError, "only metadata, configuration, and scripts"):
                profile_exchange.load_archive(destination, f"Bad {extra_name}", bad)

    def test_project_archive_retains_project_runtime_and_cpp_and_rejects_profile_native_dirs(self):
        from app import cpp_workspace

        default = self.bundle(dll=self.dll, source=self.source)
        native_runtime.set_runtime(self.project, default.path)
        cpp_workspace.enable(self.project, template="scratch")
        data = io.BytesIO()
        project_archive.write(self.project, data)
        project = project_archive.load(self.root / "imported", data)
        self.assertEqual(native_runtime.effective(project).fingerprint, default.fingerprint)
        self.assertTrue(cpp_workspace.enabled(project))

        bad_cpp = io.BytesIO(data.getvalue())
        with zipfile.ZipFile(bad_cpp, "a") as archive:
            archive.writestr("profiles/hard/cpp/CMakeLists.txt", "cmake")
        with self.assertRaisesRegex(projects.ProjectError, "AI project level"):
            project_archive.load(self.root / "imported-bad-cpp", bad_cpp)

        bad_rt = io.BytesIO(data.getvalue())
        with zipfile.ZipFile(bad_rt, "a") as archive:
            archive.writestr("profiles/hard/runtime/notes.txt", "stale")
        with self.assertRaisesRegex(projects.ProjectError, "AI project level"):
            project_archive.load(self.root / "imported-bad-rt", bad_rt)

    def test_merge_creates_profile_without_copying_runtime(self):
        bundle = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, bundle.path)
        _, files = profile_exchange.read(self.profile)
        merged = profile_exchange.save_merge(self.project, "Merged", files)
        self.assertFalse((merged / native_runtime.RUNTIME_DIR).exists())
        self.assertNotIn("native", json.loads((merged / "profile.json").read_text(encoding="utf-8")))
        self.assertEqual(native_runtime.effective(self.project).fingerprint, bundle.fingerprint)

    def test_invalid_dll_and_traversal_source_fail_before_publication(self):
        self.dll.write_bytes(b"arbitrary bytes")
        with self.assertRaisesRegex(projects.ProjectError, "DLL"):
            self.bundle(dll=self.dll)
        self.assertFalse((self.root / "new").exists())
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("../outside.txt", "")
        with self.assertRaisesRegex(projects.ProjectError, "Unsafe workspace path"):
            self.bundle(source=self.source)
        self.assertFalse((self.root / "new").exists())

    def test_project_zip_rejects_runtime_hash_changes(self):
        bundle = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, bundle.path)
        original = io.BytesIO()
        project_archive.write(self.project, original)
        changed = io.BytesIO()
        with zipfile.ZipFile(original) as source, zipfile.ZipFile(changed, "w") as target:
            for member in source.namelist():
                contents = source.read(member)
                target.writestr(member, contents + (b"changed" if member == "runtime/SkirmishAI.dll" else b""))
        with self.assertRaisesRegex(projects.ProjectError, "SHA-256"):
            project_archive.load(self.root / "imported", changed)
        self.assertEqual(list((self.root / "imported").iterdir()), [])

    def test_failed_runtime_removal_restores_the_project_runtime(self):
        bundle = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, bundle.path)
        with patch.object(native_runtime, "read", side_effect=projects.ProjectError("simulated failure")):
            with self.assertRaisesRegex(projects.ProjectError, "simulated failure"):
                native_runtime.set_runtime(self.project, None)
        self.assertEqual(native_runtime.effective(self.project).fingerprint, bundle.fingerprint)

    def test_source_crc_failure_is_rejected_before_publication(self):
        contents = self.source.read_bytes()
        changed = contents.replace(b"cmake_minimum_required", b"Cmake_minimum_required", 1)
        self.assertNotEqual(contents, changed)
        self.source.write_bytes(changed)
        with self.assertRaisesRegex(projects.ProjectError, "CRC"):
            self.bundle(source=self.source)
        self.assertFalse((self.root / "new").exists())

    def test_project_exchange_preserves_unmanaged_runtime_directory(self):
        folder = self.project / "runtime"
        folder.mkdir()
        (folder / "notes.txt").write_text("keep me", encoding="utf-8")
        self.assertIsNone(native_runtime.effective(self.project))
        saved = io.BytesIO()
        project_archive.write(self.project, saved)
        imported = project_archive.load(self.root / "imported", saved)
        self.assertEqual((imported / "runtime" / "notes.txt").read_text(encoding="utf-8"), "keep me")
        self.assertIsNone(native_runtime.effective(imported))

    def test_runtime_switch_preserves_unmanaged_directory(self):
        folder = self.project / "runtime"
        folder.mkdir()
        notes = folder / "notes.txt"
        notes.write_text("keep me", encoding="utf-8")
        native_runtime.set_runtime(self.project, None)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep me")
        bundle = self.bundle(dll=self.dll)
        with self.assertRaisesRegex(projects.ProjectError, "already exists"):
            native_runtime.set_runtime(self.project, bundle.path)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep me")

    def test_runtime_switch_refuses_malformed_attachment(self):
        folder = self.project / "runtime"
        folder.mkdir()
        manifest = folder / "runtime.json"
        manifest.write_text("not a manifest", encoding="utf-8")
        notes = folder / "notes.txt"
        notes.write_text("keep me", encoding="utf-8")
        with self.assertRaises(projects.ProjectError):
            native_runtime.set_runtime(self.project, None)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep me")

    def test_runtime_switch_rechecks_directory_after_staging_a_copy(self):
        current = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, current.path)
        replacement = self.bundle(name="replacement", source=self.source)
        notes = self.project / "runtime" / "notes.txt"
        copy = native_runtime.copy_bundle

        def add_notes(runtime, destination):
            copy(runtime, destination)
            notes.write_text("just added", encoding="utf-8")

        with patch.object(native_runtime, "copy_bundle", side_effect=add_notes):
            with self.assertRaises(projects.ProjectError):
                native_runtime.set_runtime(self.project, replacement.path)
        self.assertEqual(notes.read_text(encoding="utf-8"), "just added")

    def test_source_and_workspace_archives_reject_bzip2(self):
        with zipfile.ZipFile(self.source, "w", compression=zipfile.ZIP_BZIP2) as archive:
            archive.writestr("CMakeLists.txt", "cmake_minimum_required(VERSION 3.27)")
        with self.assertRaisesRegex(projects.ProjectError, "compression"):
            self.bundle(source=self.source)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", compression=zipfile.ZIP_BZIP2) as archive:
            for path in self.project.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(self.project).as_posix())
        with self.assertRaisesRegex(projects.ProjectError, "compression"):
            project_archive.load(self.root / "imported", packed)
