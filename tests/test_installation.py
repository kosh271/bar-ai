import hashlib
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.installation import (
    BEGIN,
    LOBBY_FILE,
    InstallationError,
    _lobby_content,
    inspect_status,
    install,
    list_managed,
    remove,
    remove_installed,
)
from app.projects import (
    clone_profile, create_project, create_rust_project, create_scratch_project, rename_project, set_default_profile,
)


TEST_DIR = Path(__file__).resolve().parent
AI_INFO = """local infos = {
{ key = 'shortName', value = 'BARb' },
{ key = 'version', value = 'stable' },
{ key = 'name', value = 'BARbarIAn' },
}
return infos
"""
AI_OPTIONS = """local options = {
{key='profile', def='hard'},
{key='game_config', def=true},
}
return options
"""
LOBBY = """local subnameMap = { ['Existing 1'] = 'Existing' }
local function GetAiSimpleName(name)
    return subnameMap[name]
end
local simpleAiOrder = { ['Existing 1'] = 7 }
local aiTooltip = { ['Existing 1'] = 'Kept' }
return { GetAiSimpleName = GetAiSimpleName, simpleAiOrder = simpleAiOrder, aiTooltip = aiTooltip }
"""


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.data = root / "data"
        self.engine = "engine1"
        self.stock = self.data / "engine" / self.engine / "AI" / "Skirmish" / "BARb" / "stable"
        self.stock.mkdir(parents=True)
        (self.stock / "AIInfo.lua").write_text(AI_INFO, encoding="utf-8")
        (self.stock / "AIOptions.lua").write_text(AI_OPTIONS, encoding="utf-8")
        (self.stock / "SkirmishAI.dll").write_bytes(b"stock DLL")
        source = root / "source"
        for directory in ("config/hard", "script/hard"):
            (source / directory).mkdir(parents=True)
        (source / "config" / "base.json").write_text("{}", encoding="utf-8")
        (source / "script" / "hard" / "init.as").write_text("init", encoding="utf-8")
        (source / "script" / "hard" / "main.as").write_text("main", encoding="utf-8")
        self.project = create_project(root / "projects", "My AI", source)
        self.target = self.stock.parent.parent / "MyAI" / "1"
        self.lobby = self.data / LOBBY_FILE

    def test_install_update_and_remove_keep_project_and_other_lobby_entries(self):
        self.lobby.parent.mkdir(parents=True)
        self.lobby.write_text(LOBBY, encoding="utf-8")
        clone_profile(self.project, "Fast", "hard")
        confirmations = []
        def confirm(message):
            confirmations.append(message)
            return True

        result = install(self.project, self.data, self.engine, confirm)
        self.assertEqual(result.path, self.target)
        self.assertTrue(result.changed)
        self.assertEqual(len(confirmations), 1)
        self.assertEqual((self.target / "SkirmishAI.dll").read_bytes(), b"stock DLL")
        info = (self.target / "AIInfo.lua").read_text(encoding="utf-8")
        self.assertIn("value = 'MyAI'", info)
        self.assertIn("value = '1'", info)
        options = (self.target / "AIOptions.lua").read_text(encoding="utf-8")
        self.assertIn("key = 'fast', name = 'Fast'", options)
        self.assertIn("option.def = false", options)
        self.assertTrue((self.target / "script" / "fast" / "main.as").is_file())
        self.assertIn("['Existing 1'] = 'Existing'", self.lobby.read_text())
        self.assertIn("subnameMap['MyAI 1'] = 'My AI'", self.lobby.read_text())
        self.assertEqual((self.stock / "AIInfo.lua").read_text(), AI_INFO)

        unchanged = install(
            self.project, self.data, self.engine,
            lambda _message: self.fail("unexpected confirmation"),
        )
        self.assertEqual(unchanged.path, self.target)
        self.assertFalse(unchanged.changed)

        (self.project / "profiles" / "hard" / "script" / "main.as").write_text("edited")
        updated = install(self.project, self.data, self.engine, lambda _message: self.fail("unexpected confirmation"))
        self.assertTrue(updated.changed)
        self.assertEqual((self.target / "script" / "hard" / "main.as").read_text(), "edited")
        remove(self.project, self.data, self.engine, lambda _message: self.fail("unexpected confirmation"))
        self.assertFalse(self.target.exists())
        self.assertEqual(self.lobby.read_text(), LOBBY)
        self.assertTrue(self.project.is_dir())

    def test_new_lobby_override_is_removed_after_last_ai(self):
        install(self.project, self.data, self.engine, lambda _message: True)
        self.assertIn("VFS.ZIP", self.lobby.read_text())
        remove(self.project, self.data, self.engine, lambda _message: True)
        self.assertFalse(self.lobby.exists())

    def test_game_profile_key_keeps_the_workspace_key_loadable(self):
        profile = self.project / "profiles" / "hard"
        (profile / "profile.json").write_text('{"name":"PracTac-D","game_key":"PracTac-D"}')
        (profile / "config" / "base.json").write_text('{"value":1}')
        clone_profile(self.project, "Independent", "hard")

        result = install(self.project, self.data, self.engine, lambda _message: True)
        options = (result.path / "AIOptions.lua").read_text()
        self.assertIn("option.def = 'PracTac-D'", options)
        self.assertIn("key = 'PracTac-D', name = 'PracTac-D'", options)
        self.assertIn("key = 'independent', name = 'Independent'", options)
        self.assertNotIn("key = 'hard', name", options)
        self.assertIn({"key": "PracTac-D", "name": "PracTac-D"}, result.entries[0]["profiles"])
        for key in ("PracTac-D", "hard"):
            self.assertEqual((result.path / "script" / key / "main.as").read_text(), "main")
            self.assertEqual((result.path / "config" / key / "base.json").read_text(), '{"value":1}')
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "up_to_date")

    def native_runtime(self, content, engine=None):
        digest = hashlib.sha256(content).hexdigest() if content is not None else None
        dll = self.project.parent / f"{digest}.dll" if digest else None
        if dll:
            dll.write_bytes(content)
        details = {"dll_sha256": digest, "source_sha256": "a" * 64}
        return SimpleNamespace(engine=engine or self.engine, dll=dll, dll_sha256=digest, from_cpp=False,
                               source_sha256=details["source_sha256"], summary=lambda: details)

    def test_native_project_deploys_all_profiles_and_removes_one_version(self):
        clone_profile(self.project, "Custom", "hard")
        clone_profile(self.project, "Same DLL", "hard")
        runtime = self.native_runtime(b"custom DLL")
        version = "1-" + runtime.dll_sha256[:16]
        custom = self.target.parent / version
        unmanaged = self.target.parent / "stable"
        unmanaged.mkdir(parents=True)
        (unmanaged / "notes").write_text("keep")
        with patch("app.native_runtime.attached", return_value=runtime):
            result = install(self.project, self.data, self.engine, lambda _message: True)
            self.assertEqual(result.path, custom)
            self.assertEqual({item["version"] for item in result.entries}, {version})
            self.assertEqual((custom / "SkirmishAI.dll").read_bytes(), b"custom DLL")
            self.assertFalse(self.target.exists())
            self.assertTrue((custom / "script" / "hard" / "main.as").is_file())
            self.assertTrue((custom / "script" / "custom" / "main.as").is_file())
            self.assertIn("value = '" + version + "'", (custom / "AIInfo.lua").read_text())
            manifest = json.loads((custom / ".bar-ai-editor.json").read_text())
            self.assertEqual(set(manifest["native"]), {"hard", "custom", "same-dll"})
            self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "up_to_date")
            self.assertFalse(install(self.project, self.data, self.engine, lambda _: False).changed)
            rows, issues = list_managed(self.data, (self.engine,))
            self.assertEqual(issues, [])
            self.assertEqual({row["version"] for row in rows}, {version})
            remove_installed(self.project.name, self.data, self.engine, lambda _: False, version=version)
            self.assertFalse(custom.exists())
            self.assertEqual((unmanaged / "notes").read_text(), "keep")

    def test_failed_native_runtime_update_rolls_back_all_versions_and_the_shared_lobby(self):
        clone_profile(self.project, "Custom", "hard")
        first = self.native_runtime(b"first native DLL")
        with patch("app.native_runtime.attached", return_value=first):
            result = install(self.project, self.data, self.engine, lambda _: True)
            old_version = result.entries[0]["version"]
            previous_lobby = self.lobby.read_bytes()
        (self.project / "profiles" / "hard" / "script" / "main.as").write_text("new")
        second = self.native_runtime(b"second native DLL")
        new_version = "1-" + second.dll_sha256[:16]
        with patch("app.native_runtime.attached", return_value=second):
            with patch("app.installation._write_lobby", side_effect=OSError("locked")):
                with self.assertRaisesRegex(OSError, "locked"):
                    install(self.project, self.data, self.engine, lambda _: True)
        self.assertFalse((self.target.parent / new_version).exists())
        self.assertEqual((self.target.parent / old_version / "SkirmishAI.dll").read_bytes(), b"first native DLL")
        self.assertEqual((self.target.parent / old_version / "script" / "hard" / "main.as").read_text(), "main")
        self.assertEqual(self.lobby.read_bytes(), previous_lobby)

    def test_source_only_and_incompatible_profiles_never_get_a_stock_dll(self):
        clone_profile(self.project, "Second", "hard")
        pending = self.native_runtime(None)
        with patch("app.native_runtime.attached", return_value=pending):
            status = inspect_status(self.project, self.data, self.engine)
            self.assertEqual(status["status"], "build_required")
            self.assertEqual({item["key"] for item in status["pending_profiles"]}, {"hard", "second"})
            with self.assertRaisesRegex(InstallationError, "Build"):
                install(self.project, self.data, self.engine, lambda _: True)
        incompatible = self.native_runtime(b"custom DLL", "some-other-engine")
        with patch("app.native_runtime.attached", return_value=incompatible):
            self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "incompatible_engine")
            with self.assertRaisesRegex(InstallationError, "some-other-engine"):
                install(self.project, self.data, self.engine, lambda _: True)
        self.assertFalse(self.target.exists())

    def test_reads_the_project_runtime_once_per_deployment_plan(self):
        from app import native_runtime

        clone_profile(self.project, "Inherited", "hard")
        clone_profile(self.project, "Other", "hard")
        project_runtime = self.native_runtime(b"project DLL")
        with patch("app.native_runtime.attached", return_value=project_runtime) as read:
            result = install(self.project, self.data, self.engine, lambda _: True)
        self.assertEqual(sum(call.args == (self.project,) for call in read.call_args_list), 1)
        groups = {entry["version"]: {profile["key"] for profile in entry["profiles"]}
                  for entry in result.entries}
        self.assertEqual(groups, {
            "1-" + project_runtime.dll_sha256[:16]: {"hard", "inherited", "other"},
        })

    def test_parameter_sweep_preserves_a_native_attachment_after_project_default_changes(self):
        from app import headless, native_runtime, studio_sweeps
        from app.studio_experiments import run_provenance

        fixture = self.project.parent / "native.dll"
        binary = bytearray(0x200)
        binary[:2] = b"MZ"
        struct.pack_into("<I", binary, 0x3C, 0x80)
        binary[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", binary, 0x84, 0x8664, 1, 0, 0, 0, 0xF0, 0x2022)
        struct.pack_into("<H", binary, 0x98, 0x20B)
        fixture.write_bytes(binary)
        source = fixture.with_suffix(".zip")
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("CMakeLists.txt", "# fixture")
        runtime = native_runtime.create_bundle(self.project / native_runtime.RUNTIME_DIR,
                                               engine=self.engine, dll=fixture, source=source)
        config = self.project / "profiles" / "hard" / "config" / "base.json"
        config.write_text('{"weight": 1}', encoding="utf-8")
        player = headless.Player(self.project.name, "1", "hard", "Armada", 0, "Test AI")
        spec = {"project": self.project.name, "profile": "hard", "path": "config/base.json",
                "line": 1, "column": 12, "values": [2, 3]}
        workspace = self.data.parent / "sweep"
        with studio_sweeps.prepare(self.project.parent, workspace, spec, player, self.stock.parents[3]) as prepared:
            candidate = prepared.variants[0].player
            directory = prepared.engine_dir / "AI" / "Skirmish" / candidate.short_name / candidate.version
            self.assertEqual((directory / "SkirmishAI.dll").read_bytes(), binary)
            self.assertEqual(prepared.promotion["runtime_fingerprint"], runtime.fingerprint)
            recorded = run_provenance(prepared.engine_dir, ["Map"], [candidate])["ais"][0]
            self.assertEqual(recorded["dll_sha256"], runtime.dll_sha256)
            self.assertEqual(recorded["sources"][candidate.profile]["source_sha256"], runtime.source_sha256)
            promotion = prepared.promotion
        promoted = studio_sweeps.promote(self.project.parent, workspace, promotion, "v1", "Winner")
        self.assertFalse((promoted / native_runtime.RUNTIME_DIR).exists())
        self.assertEqual(native_runtime.effective(self.project).fingerprint, runtime.fingerprint)
        native_runtime.set_runtime(self.project, None)
        with self.assertRaisesRegex(headless.MatchError, "active DLL differs"):
            studio_sweeps.promote(self.project.parent, workspace, promotion, "v1", "Too Late")

    def test_renamed_project_and_new_default_reuse_the_installed_identifier(self):
        install(self.project, self.data, self.engine, lambda _message: True)
        clone_profile(self.project, "Faster", "hard")
        rename_project(self.project, "Renamed AI")
        set_default_profile(self.project, "faster")
        result = install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(result.path, self.target)
        self.assertIn("value = 'MyAI'", (self.target / "AIInfo.lua").read_text(encoding="utf-8"))
        self.assertIn("value = 'Renamed AI'", (self.target / "AIInfo.lua").read_text(encoding="utf-8"))
        self.assertIn("option.def = 'faster'", (self.target / "AIOptions.lua").read_text(encoding="utf-8"))

    def test_unmanaged_and_modified_ai_requires_confirmation(self):
        self.target.mkdir(parents=True)
        (self.target / "important").write_text("keep")
        with self.assertRaisesRegex(InstallationError, "cancelled"):
            install(self.project, self.data, self.engine, lambda _message: False)
        self.assertEqual((self.target / "important").read_text(), "keep")
        install(self.project, self.data, self.engine, lambda _message: True)
        (self.target / "script" / "hard" / "main.as").write_text("local change")
        with self.assertRaisesRegex(InstallationError, "cancelled"):
            remove(self.project, self.data, self.engine, lambda _message: False)
        self.assertEqual((self.target / "script" / "hard" / "main.as").read_text(), "local change")

    def test_unsupported_shared_file_is_never_replaced(self):
        self.lobby.parent.mkdir(parents=True)
        self.lobby.write_text("return { custom = true }\n", encoding="utf-8")
        with self.assertRaisesRegex(InstallationError, "unsupported structure"):
            install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(self.lobby.read_text(), "return { custom = true }\n")
        self.assertFalse(self.target.exists())

    def test_existing_lobby_entry_cannot_be_taken_over(self):
        existing = LOBBY.replace("Existing 1", "MyAI 1")
        with self.assertRaisesRegex(InstallationError, "unmanaged entry"):
            _lobby_content(existing, "MyAI 1", "New")

    def test_lobby_write_failure_rolls_back_existing_ai(self):
        install(self.project, self.data, self.engine, lambda _message: True)
        (self.project / "profiles" / "hard" / "script" / "main.as").write_text("updated")
        original_info = (self.target / "AIInfo.lua").read_text()
        original_lobby = self.lobby.read_text()
        with patch("app.installation._write_lobby", side_effect=OSError("locked")):
            with self.assertRaisesRegex(OSError, "locked"):
                install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual((self.target / "AIInfo.lua").read_text(), original_info)
        self.assertEqual(self.lobby.read_text(), original_lobby)
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["1"])

    def test_locked_ai_is_not_partially_replaced(self):
        install(self.project, self.data, self.engine, lambda _message: True)
        (self.project / "profiles" / "hard" / "script" / "main.as").write_text("updated")
        original_info = (self.target / "AIInfo.lua").read_text()
        original_lobby = self.lobby.read_text()
        with patch.object(Path, "rename", side_effect=PermissionError("DLL locked")):
            with self.assertRaisesRegex(PermissionError, "DLL locked"):
                install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual((self.target / "AIInfo.lua").read_text(), original_info)
        self.assertEqual(self.lobby.read_text(), original_lobby)
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["1"])

    def test_failed_rollback_retains_the_previous_installation(self):
        install(self.project, self.data, self.engine, lambda _message: True)
        (self.project / "profiles" / "hard" / "script" / "main.as").write_text("updated")
        original_rename = Path.rename
        calls = 0

        def fail_rollback(path, destination):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("rollback locked")
            return original_rename(path, destination)

        with patch("app.installation._write_lobby", side_effect=OSError("lobby locked")):
            with patch.object(Path, "rename", fail_rollback):
                with self.assertRaisesRegex(InstallationError, "retained for recovery"):
                    install(self.project, self.data, self.engine, lambda _message: True)
        staging = list(self.target.parent.glob(".bar-ai-stage-*"))
        self.assertEqual(len(staging), 1)
        self.assertEqual((staging[0] / "previous" / "SkirmishAI.dll").read_bytes(), b"stock DLL")

    def test_concurrent_change_is_not_overwritten(self):
        self.target.mkdir(parents=True)
        important = self.target / "important"
        important.write_text("before")

        def confirm(_message):
            important.write_text("changed by another process")
            return True

        with self.assertRaisesRegex(InstallationError, "changed during installation"):
            install(self.project, self.data, self.engine, confirm)
        self.assertEqual(important.read_text(), "changed by another process")
        self.assertFalse(self.lobby.exists())

    def test_lobby_entry_remains_while_another_engine_has_this_ai(self):
        other = self.data / "engine" / "engine2" / "AI" / "Skirmish" / "BARb" / "stable"
        other.mkdir(parents=True)
        for name in ("AIInfo.lua", "AIOptions.lua", "SkirmishAI.dll"):
            (other / name).write_bytes((self.stock / name).read_bytes())
        install(self.project, self.data, self.engine, lambda _message: True)
        install(self.project, self.data, "engine2", lambda _message: True)
        remove(self.project, self.data, self.engine, lambda _message: True)
        self.assertIn("MyAI 1", self.lobby.read_text())
        remove(self.project, self.data, "engine2", lambda _message: True)
        self.assertFalse(self.lobby.exists())

    def test_damaged_editor_entries_are_not_overwritten(self):
        install(self.project, self.data, self.engine, lambda _message: True)
        content = self.lobby.read_text().replace(BEGIN, BEGIN + " modified")
        self.lobby.write_text(content, encoding="utf-8")
        with self.assertRaisesRegex(InstallationError, "modified"):
            install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(self.lobby.read_text(), content)

    def test_other_version_or_interrupted_transaction_blocks_changes(self):
        self.target.parent.mkdir(parents=True)
        (self.target.parent / "other").mkdir()
        with self.assertRaisesRegex(InstallationError, "Another version"):
            install(self.project, self.data, self.engine, lambda _message: True)
        (self.target.parent / "other").rmdir()
        (self.target.parent / ".bar-ai-stage-recovery").mkdir()
        with self.assertRaisesRegex(InstallationError, "interrupted"):
            install(self.project, self.data, self.engine, lambda _message: True)

    def test_inspect_status_reports_sync_states_without_mutating_files(self):
        before = inspect_status(self.project, self.data, self.engine)
        self.assertEqual(before["status"], "not_installed")
        self.assertFalse(before["installed"])
        self.assertFalse(before["managed"])
        self.assertFalse(self.target.exists())

        install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "up_to_date")

        main_script = self.project / "profiles" / "hard" / "script" / "main.as"
        main_script.write_text("edited locally", encoding="utf-8")
        out_of_date = inspect_status(self.project, self.data, self.engine)
        self.assertEqual(out_of_date["status"], "out_of_date")
        self.assertTrue(out_of_date["installed"])
        self.assertTrue(out_of_date["managed"])
        self.assertEqual((self.target / "script" / "hard" / "main.as").read_text(encoding="utf-8"), "main")

        install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "up_to_date")

        clone_profile(self.project, "Rush", "hard")
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "out_of_date")
        install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "up_to_date")

        self.lobby.unlink()
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "out_of_date")
        install(self.project, self.data, self.engine, lambda _message: True)
        self.assertEqual(inspect_status(self.project, self.data, self.engine)["status"], "up_to_date")

        (self.target / "script" / "hard" / "main.as").write_text("external edit", encoding="utf-8")
        modified = inspect_status(self.project, self.data, self.engine)
        self.assertEqual(modified["status"], "modified_externally")
        self.assertTrue(modified["installed"])
        self.assertTrue(modified["managed"])

        (self.target / ".bar-ai-editor.json").unlink()
        unmanaged = inspect_status(self.project, self.data, self.engine)
        self.assertEqual(unmanaged["status"], "modified_externally")
        self.assertTrue(unmanaged["installed"])
        self.assertFalse(unmanaged["managed"])

    def test_scratch_project_requires_native_build_before_install(self):
        from app import native_build

        scratch = create_scratch_project(self.project.parent, "Scratch AI")
        wrong_engine = inspect_status(scratch, self.data, self.engine)
        self.assertEqual(wrong_engine["status"], "incompatible_engine")

        matching_stock = self.data / "engine" / native_build.ENGINE / "AI" / "Skirmish" / "BARb" / "stable"
        matching_stock.mkdir(parents=True)
        for name in ("AIInfo.lua", "AIOptions.lua", "SkirmishAI.dll"):
            (matching_stock / name).write_bytes((self.stock / name).read_bytes())

        status = inspect_status(scratch, self.data, native_build.ENGINE)
        self.assertEqual(status["status"], "build_required")
        self.assertFalse(status["installed"])
        self.assertEqual(status["deployments"], [])
        self.assertEqual(len(status["pending_profiles"]), 1)
        self.assertEqual(status["pending_profiles"][0]["status"], "build_required")

    def test_rust_project_requires_native_build_before_install(self):
        from app import native_build

        rust_project = create_rust_project(self.project.parent, "Rust AI")
        wrong_engine = inspect_status(rust_project, self.data, self.engine)
        self.assertEqual(wrong_engine["status"], "incompatible_engine")

        matching_stock = self.data / "engine" / native_build.ENGINE / "AI" / "Skirmish" / "BARb" / "stable"
        matching_stock.mkdir(parents=True)
        for name in ("AIInfo.lua", "AIOptions.lua", "SkirmishAI.dll"):
            (matching_stock / name).write_bytes((self.stock / name).read_bytes())

        status = inspect_status(rust_project, self.data, native_build.ENGINE)
        self.assertEqual(status["status"], "build_required")
        self.assertFalse(status["installed"])
        self.assertEqual(status["deployments"], [])
        self.assertEqual(len(status["pending_profiles"]), 1)
        self.assertEqual(status["pending_profiles"][0]["status"], "build_required")

    def test_champion_pinning_preserves_version_across_installs_and_status(self):
        from app import native_runtime
        from app.installation import list_pinned, pin_version, unpin_version

        def attach_dll(payload: bytes) -> str:
            with tempfile.TemporaryDirectory() as tmp:
                dll = Path(tmp) / "SkirmishAI.dll"
                dll.write_bytes(payload)
                with patch("app.native_runtime.validate_dll"):
                    bundle = native_runtime.create_bundle(
                        Path(tmp) / "bundle",
                        engine=self.engine,
                        recipe=native_runtime.RUST_WINDOWS_X64,
                        dll=dll,
                    )
                    native_runtime.set_runtime(self.project, bundle.path)
                    return f"1-{bundle.dll_sha256[:16]}"

        with patch("app.native_runtime.validate_dll"):
            v1 = attach_dll(b"champion-dll-v1")
            res1 = install(self.project, self.data, self.engine, lambda _msg: True)
            self.assertEqual(res1.entries[0]["version"], v1)

            pinned = pin_version(self.data, self.engine, self.project.name, v1)
            self.assertEqual(pinned, (v1,))
            self.assertEqual(list_pinned(self.data, self.engine, self.project.name), (v1,))

            v2 = attach_dll(b"challenger-dll-v2")
            self.assertNotEqual(v1, v2)
            res2 = install(self.project, self.data, self.engine, lambda _msg: True)
            self.assertEqual(res2.entries[0]["version"], v2)
            self.assertEqual(res2.removed_versions, ())
            parent = self.data / "engine" / self.engine / "AI" / "Skirmish" / self.project.name
            self.assertTrue((parent / v1).is_dir())
            self.assertTrue((parent / v2).is_dir())

            status = inspect_status(self.project, self.data, self.engine)
            self.assertEqual(status["status"], "up_to_date")
            self.assertEqual(status["pinned_versions"], [v1])

            from app.installation import describe_managed_versions
            desc = describe_managed_versions(self.data, self.engine, self.project.parent)
            self.assertEqual(desc[(self.project.name, v1)], {"managed": True, "pinned": True, "is_current": False})
            self.assertEqual(desc[(self.project.name, v2)], {"managed": True, "pinned": False, "is_current": True})

            rows, issues = list_managed(self.data, (self.engine,), projects_root=self.project.parent)
            self.assertEqual(issues, [])
            by_ver = {row["version"]: row for row in rows if row["project"] == self.project.name}
            self.assertEqual((by_ver[v1]["pinned"], by_ver[v1]["is_current"]), (True, False))
            self.assertEqual((by_ver[v2]["pinned"], by_ver[v2]["is_current"]), (False, True))

            unpinned = unpin_version(self.data, self.engine, self.project.name, v1)
            self.assertEqual(unpinned, ())
            res3 = install(self.project, self.data, self.engine, lambda _msg: True)
            self.assertEqual(res3.removed_versions, (v1,))
            self.assertFalse((parent / v1).exists())


if __name__ == "__main__":
    unittest.main()
