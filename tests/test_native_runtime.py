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

    def test_profile_override_and_explicit_stock_survive_rename_and_duplicate(self):
        default = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, None, default.path)
        self.assertEqual(native_runtime.effective(self.project, self.profile).fingerprint, default.fingerprint)
        own = self.bundle(name="own", source=self.source)
        native_runtime.set_runtime(self.project, self.profile, own.path)
        self.assertEqual(native_runtime.effective(self.project, self.profile).summary()["state"], "source_only")
        duplicate = projects.clone_profile(self.project, "Clone", "hard")
        native_runtime.set_runtime(self.project, self.profile, None, stock=True)
        projects.rename_profile(self.project, "hard", "Renamed")
        self.assertIsNone(native_runtime.effective(self.project, self.profile))
        self.assertEqual(native_runtime.effective(self.project, duplicate).fingerprint, own.fingerprint)
        native_runtime.set_runtime(self.project, self.profile, None)
        self.assertEqual(native_runtime.effective(self.project, self.profile).fingerprint, default.fingerprint)

    def test_legacy_stock_profile_does_not_open_a_broken_ai_attachment(self):
        native_runtime.set_runtime(self.project, self.profile, None, stock=True)
        folder = self.project / native_runtime.RUNTIME_DIR
        folder.mkdir()
        manifest = folder / native_runtime.MANIFEST
        manifest.write_text("{ broken", encoding="utf-8")
        self.assertIsNone(native_runtime.effective(self.project, self.profile))
        with self.assertRaises(projects.ProjectError):
            native_runtime.effective(self.project)
        manifest.write_text('{"build":{"source_kind":"studio-cpp"}}', encoding="utf-8")
        with self.assertRaises(projects.ProjectError):
            native_runtime.effective(self.project, self.profile)

    def test_failed_cleanup_after_activation_does_not_report_a_failed_replacement(self):
        old = self.bundle(dll=self.dll)
        new = self.bundle(name="newer", dll=self.dll, source=self.source)
        native_runtime.set_runtime(self.project, None, old.path)
        with (patch("app.projects._delete_tree", side_effect=PermissionError("locked")),
              self.assertLogs("app.native_runtime", level="WARNING")):
            native_runtime.set_runtime(self.project, None, new.path)
        self.assertEqual(native_runtime.attached(self.project).fingerprint, new.fingerprint)

    def test_standalone_profile_export_attaches_inherited_runtime(self):
        bundle = self.bundle(dll=self.dll, source=self.source)
        native_runtime.set_runtime(self.project, None, bundle.path)
        data = io.BytesIO()
        profile_exchange.write_archive(self.profile, data)
        destination = self.root / "Destination"
        self.write_project(destination)
        profile = profile_exchange.load_archive(destination, "Imported", data)
        imported = native_runtime.effective(destination, profile)
        self.assertEqual(imported.fingerprint, bundle.fingerprint)
        self.assertEqual(imported.dll.read_bytes(), self.dll.read_bytes())
        self.assertEqual(imported.source.read_bytes(), self.source.read_bytes())
        self.assertEqual(native_runtime.effective(destination), None)

    def test_legacy_profile_import_uses_stock_in_custom_destination(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for filename in ("profile.json", "config/main.json", "script/init.as", "script/main.as"):
                archive.write(self.profile / filename, filename)
        bundle = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, None, bundle.path)
        imported = profile_exchange.load_archive(self.project, "Imported", data)
        self.assertIsNone(native_runtime.effective(self.project, imported))
        exported = io.BytesIO()
        profile_exchange.write_archive(imported, exported)
        with zipfile.ZipFile(exported) as archive:
            self.assertEqual(json.loads(archive.read("profile.json"))["native"], "stock")

    def test_project_archive_retains_default_and_profile_runtime(self):
        default = self.bundle(dll=self.dll)
        own = self.bundle(name="own", source=self.source)
        native_runtime.set_runtime(self.project, None, default.path)
        native_runtime.set_runtime(self.project, self.profile, own.path)
        data = io.BytesIO()
        project_archive.write(self.project, data)
        project = project_archive.load(self.root / "imported", data)
        self.assertEqual(native_runtime.effective(project).fingerprint, default.fingerprint)
        self.assertEqual(native_runtime.effective(project, project / "profiles" / "hard").fingerprint,
                         own.fingerprint)

    def test_merge_uses_chosen_runtime_and_can_pin_stock(self):
        bundle = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, None, bundle.path)
        _, files = profile_exchange.read(self.profile)
        other = self.bundle(name="other", source=self.source)
        merged = profile_exchange.save_merge(self.project, "Custom", files, runtime=other)
        stock = profile_exchange.save_merge(self.project, "Stock", files, force_stock=True)
        self.assertEqual(native_runtime.effective(self.project, merged).fingerprint, other.fingerprint)
        self.assertIsNone(native_runtime.effective(self.project, stock))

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
        native_runtime.set_runtime(self.project, None, bundle.path)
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

    def test_failed_stock_change_restores_the_profile_runtime(self):
        bundle = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, self.profile, bundle.path)
        with patch.object(projects, "_replace_metadata", side_effect=projects.ProjectError("simulated failure")):
            with self.assertRaisesRegex(projects.ProjectError, "simulated failure"):
                native_runtime.set_runtime(self.project, self.profile, None, stock=True)
        self.assertEqual(native_runtime.effective(self.project, self.profile).fingerprint, bundle.fingerprint)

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
        self.assertIsNone(native_runtime.effective(self.project, self.profile))
        saved = io.BytesIO()
        project_archive.write(self.project, saved)
        imported = project_archive.load(self.root / "imported", saved)
        self.assertEqual((imported / "runtime" / "notes.txt").read_text(encoding="utf-8"), "keep me")
        self.assertIsNone(native_runtime.effective(imported))

    def test_runtime_switch_preserves_unmanaged_directory(self):
        folder = self.profile / "runtime"
        folder.mkdir()
        notes = folder / "notes.txt"
        notes.write_text("keep me", encoding="utf-8")
        native_runtime.set_runtime(self.project, self.profile, None, stock=True)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep me")
        bundle = self.bundle(dll=self.dll)
        with self.assertRaisesRegex(projects.ProjectError, "already exists"):
            native_runtime.set_runtime(self.project, self.profile, bundle.path)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep me")

    def test_runtime_switch_refuses_malformed_attachment(self):
        folder = self.profile / "runtime"
        folder.mkdir()
        manifest = folder / "runtime.json"
        manifest.write_text("not a manifest", encoding="utf-8")
        notes = folder / "notes.txt"
        notes.write_text("keep me", encoding="utf-8")
        with self.assertRaises(projects.ProjectError):
            native_runtime.set_runtime(self.project, self.profile, None, stock=True)
        self.assertEqual(notes.read_text(encoding="utf-8"), "keep me")

    def test_runtime_switch_rechecks_directory_after_staging_a_copy(self):
        current = self.bundle(dll=self.dll)
        native_runtime.set_runtime(self.project, self.profile, current.path)
        replacement = self.bundle(name="replacement", source=self.source)
        notes = self.profile / "runtime" / "notes.txt"
        copy = native_runtime.copy_bundle

        def add_notes(runtime, destination):
            copy(runtime, destination)
            notes.write_text("just added", encoding="utf-8")

        with patch.object(native_runtime, "copy_bundle", side_effect=add_notes):
            with self.assertRaises(projects.ProjectError):
                native_runtime.set_runtime(self.project, self.profile, replacement.path)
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
