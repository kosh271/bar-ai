"""Studio-managed local Cargo build tests for Rust SkirmishAIs."""

from pathlib import Path
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from app import native_build, native_runtime, rust_build


class RustBuildTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.zip"
        self.dll = self.root / "result.dll"
        self.log = self.root / "build.log"
        self.stop = threading.Event()
        self._write_source()

    def _write_source(self):
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("Cargo.toml", "[package]\nname = 'scratch_ai'\nversion = '0.1.0'\nedition = '2021'\n")
            archive.writestr("src/lib.rs", "// fixture\n")
            archive.writestr("data/AIInfo.lua", "-- fixture\n")
        self.runtime = SimpleNamespace(
            engine=rust_build.ENGINE,
            recipe=rust_build.RECIPE,
            source=self.source,
            source_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest(),
            dll=None,
        )

    def test_prerequisites_checks_cargo_rustc_and_windows_target(self):
        with patch("app.rust_build.shutil.which", return_value=None):
            missing = rust_build.prerequisites()
        self.assertFalse(missing["ready"])
        self.assertEqual(missing["toolchain"], "rust")
        self.assertIn("Install Rust", missing["message"])

        def probe_msvc(args, **_kwargs):
            if args == ["rustc", "-vV"]:
                return subprocess.CompletedProcess(args, 0, "rustc 1.93.1\nhost: x86_64-pc-windows-msvc\n", "")
            return subprocess.CompletedProcess(args, 0, "cargo 1.93.1\n", "")

        with (
            patch("app.rust_build.shutil.which", return_value="C:/cargo.exe"),
            patch("app.rust_build._probe", side_effect=probe_msvc),
            patch("app.rust_build._msvc_linker_ready", return_value=True),
        ):
            ready = rust_build.prerequisites()
        self.assertTrue(ready["ready"])
        self.assertEqual(ready["target"], "x86_64-pc-windows-msvc")
        self.assertEqual(ready["cross_target"], "")

        with (
            patch("app.rust_build.shutil.which", return_value="C:/cargo.exe"),
            patch("app.rust_build._probe", side_effect=probe_msvc),
            patch("app.rust_build._msvc_linker_ready", return_value=False),
            patch("app.rust_build._target_ready", side_effect=lambda t: t == "x86_64-pc-windows-gnullvm"),
        ):
            fallback_ready = rust_build.prerequisites()
        self.assertTrue(fallback_ready["ready"])
        self.assertEqual(fallback_ready["target"], "x86_64-pc-windows-gnullvm")
        self.assertEqual(fallback_ready["cross_target"], "x86_64-pc-windows-gnullvm")

        with (
            patch("app.rust_build.shutil.which", return_value="C:/cargo.exe"),
            patch("app.rust_build._probe", side_effect=probe_msvc),
            patch("app.rust_build._msvc_linker_ready", return_value=False),
            patch("app.rust_build._target_ready", return_value=False),
        ):
            missing_linker = rust_build.prerequisites()
        self.assertFalse(missing_linker["ready"])
        self.assertIn("Build Tools", missing_linker["message"])

        # _target_ready must reject non-existent target-libdir even when rustc returns exit code 0.
        fake_missing_dir = self.root / "no-such-rustlib"
        with patch(
            "app.rust_build._probe",
            return_value=subprocess.CompletedProcess(["rustc"], 0, str(fake_missing_dir) + "\n", ""),
        ):
            self.assertFalse(rust_build._target_ready("x86_64-pc-windows-gnullvm"))

        def probe_linux_without_target(args, **_kwargs):
            if args == ["rustc", "-vV"]:
                return subprocess.CompletedProcess(args, 0, "rustc 1.93.1\nhost: x86_64-unknown-linux-gnu\n", "")
            if args == ["cargo", "--version"]:
                return subprocess.CompletedProcess(args, 0, "cargo 1.93.1\n", "")
            return subprocess.CompletedProcess(args, 1, "", "")

        with (
            patch("app.rust_build.shutil.which", return_value="/usr/bin/cargo"),
            patch("app.rust_build._probe", side_effect=probe_linux_without_target),
        ):
            missing_target = rust_build.prerequisites()
        self.assertFalse(missing_target["ready"])
        self.assertIn("Windows x64 Rust target", missing_target["message"])

    def test_sanitized_windows_env_drops_posix_link_directories(self):
        if os.name != "nt":
            self.skipTest("Windows PATH sanitization applies only on Windows.")
        msys_dir = self.root / "msys64" / "usr" / "bin"
        msvc_dir = self.root / "VC" / "Tools" / "MSVC" / "bin" / "Hostx64" / "x64"
        cargo_dir = self.root / "cargo" / "bin"
        for directory in (msys_dir, msvc_dir, cargo_dir):
            directory.mkdir(parents=True)
        (msys_dir / "link.exe").write_bytes(b"")
        (msvc_dir / "link.exe").write_bytes(b"")

        env = rust_build._sanitized_windows_env({
            "PATH": os.pathsep.join((str(msys_dir), str(cargo_dir), str(msvc_dir))),
        })
        parts = env["PATH"].split(os.pathsep)
        self.assertNotIn(str(msys_dir), parts)
        self.assertIn(str(cargo_dir), parts)
        self.assertIn(str(msvc_dir), parts)

    def test_build_publishes_validated_dll_using_isolated_target_cache(self):
        cache = self.root / "target-cache"
        dll_bytes = b"validated rust dll fixture"
        captured_calls = []

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0, env=None, cwd=None):
            self.assertTrue((cwd / "Cargo.toml").is_file())
            captured_calls.append((args, capture_limit, env, cwd))
            target_dir = Path(env["CARGO_TARGET_DIR"])
            built = target_dir / "release" / "skirmish_ai.dll"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(dll_bytes)
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(built)],
            }) + "\n", encoding="utf-8")
            return 0

        prereqs = {
            "ready": True,
            "legacy_ready": True,
            "engine": rust_build.ENGINE,
            "toolchain": "rust",
            "target": "x86_64-pc-windows-msvc",
            "cross_target": "",
            "rustc_version": "rustc 1.93.1",
            "message": "Rust ready",
        }
        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll") as validate,
        ):
            receipt = rust_build.build(self.runtime, self.dll, self.log, stop=self.stop, target_cache=cache)

        self.assertEqual(len(captured_calls), 1)
        args, limit, env, cwd = captured_calls[0]
        self.assertEqual(args[:3], ["cargo", "build", "--release"])
        self.assertEqual(limit, rust_build.MAX_CARGO_JSON_BYTES)
        self.assertEqual(Path(env["CARGO_TARGET_DIR"]), cache.resolve())
        validate.assert_called_once()
        self.assertEqual(self.dll.read_bytes(), dll_bytes)
        self.assertEqual(receipt["recipe"], rust_build.RECIPE)
        self.assertEqual(receipt["compiler_image"], "local:rustc 1.93.1")
        self.assertEqual(receipt["dll_sha256"], hashlib.sha256(dll_bytes).hexdigest())
        self.assertEqual(receipt["source_sha256"], self.runtime.source_sha256)

    def test_build_resolves_relative_target_cache(self):
        dll_bytes = b"validated relative cache dll"

        def run(_args, _log, _stop, _deadline, *, capture=None, capture_limit=0, env=None, cwd=None):
            target_dir = Path(env["CARGO_TARGET_DIR"])
            self.assertTrue(target_dir.is_absolute())
            built = target_dir / "release" / "skirmish_ai.dll"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(dll_bytes)
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(built)],
            }) + "\n", encoding="utf-8")
            return 0

        prereqs = {
            "ready": True, "legacy_ready": True, "engine": rust_build.ENGINE,
            "toolchain": "rust", "target": "x86_64-pc-windows-msvc", "cross_target": "",
            "rustc_version": "rustc 1.93.1", "message": "Rust ready",
        }
        old_cwd = os.getcwd()
        os.chdir(self.root)
        try:
            with (
                patch("app.rust_build.prerequisites", return_value=prereqs),
                patch("app.native_build._run", side_effect=run),
                patch("app.native_runtime.validate_dll"),
            ):
                receipt = rust_build.build(
                    self.runtime, self.dll, self.log, stop=self.stop,
                    target_cache=Path("relative-cache"),
                )
        finally:
            os.chdir(old_cwd)
        self.assertEqual(receipt["dll_sha256"], hashlib.sha256(dll_bytes).hexdigest())

    def test_build_checks_inputs_and_rejects_bad_cargo_outputs(self):
        prereqs = {
            "ready": True, "legacy_ready": True, "engine": rust_build.ENGINE,
            "toolchain": "rust", "target": "x86_64-pc-windows-msvc", "cross_target": "",
            "rustc_version": "rustc 1.93.1", "message": "Rust ready",
        }
        cases = [
            ("recipe", "recoil-windows-x64", "Rust build recipe"),
            ("engine", "recoil_other", "2026.09.03"),
            ("source_sha256", "0" * 64, "source.*changed"),
            ("dll", self.root / "supplied.dll", "already.*DLL"),
        ]
        with patch("app.rust_build.prerequisites", return_value=prereqs):
            for field, value, message in cases:
                with self.subTest(field=field):
                    runtime = SimpleNamespace(**{**vars(self.runtime), field: value})
                    with self.assertRaisesRegex(native_build.BuildError, message):
                        rust_build.build(runtime, self.dll, self.log, stop=self.stop)

        outside_dll = self.root / "outside.dll"
        outside_dll.write_bytes(b"escape")

        def run_outside(_args, _log, _stop, _deadline, *, capture=None, **_kwargs):
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(outside_dll)],
            }) + "\n", encoding="utf-8")
            return 0

        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run_outside),
        ):
            with self.assertRaisesRegex(native_build.BuildError, "outside its target"):
                rust_build.build(self.runtime, self.dll, self.log, stop=self.stop)
        self.assertFalse(self.dll.exists())

    def test_stage_dir_preserves_unchanged_mtimes_and_cleans_stale_files(self):
        stage_dir = self.root / "stage"
        stage_dir.mkdir()
        stale = stage_dir / "src" / "old.rs"
        stale.parent.mkdir(parents=True)
        stale.write_text("// stale\n", encoding="utf-8")

        prereqs = {
            "ready": True, "legacy_ready": True, "engine": rust_build.ENGINE,
            "toolchain": "rust", "target": "x86_64-pc-windows-msvc", "cross_target": "",
            "rustc_version": "rustc 1.93.1", "message": "Rust ready",
        }
        dll_bytes = b"staged rust dll"
        cache = self.root / "shared-cache"

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0, env=None, cwd=None):
            self.assertEqual(cwd.resolve(), stage_dir.resolve())
            self.assertIn("--locked", args)
            target_dir = Path(env["CARGO_TARGET_DIR"])
            built = target_dir / "release" / "skirmish_ai.dll"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(dll_bytes)
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(built)],
            }) + "\n", encoding="utf-8")
            return 0

        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("Cargo.toml", "[package]\nname = 'scratch_ai'\nversion = '0.1.0'\nedition = '2021'\n")
            archive.writestr("Cargo.lock", "# lock\n")
            archive.writestr("src/lib.rs", "// fixture\n")
            archive.writestr("data/AIInfo.lua", "-- fixture\n")
        self.runtime.source_sha256 = hashlib.sha256(self.source.read_bytes()).hexdigest()

        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll"),
        ):
            rust_build.build(self.runtime, self.dll, self.log, stop=self.stop, target_cache=cache, stage_dir=stage_dir)

        self.assertFalse(stale.exists())
        lib_path = stage_dir / "src" / "lib.rs"
        os.utime(lib_path, (1_700_000_000, 1_700_000_000))
        first_mtime = lib_path.stat().st_mtime

        self.dll.unlink()
        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll"),
        ):
            rust_build.build(self.runtime, self.dll, self.log, stop=self.stop, target_cache=cache, stage_dir=stage_dir)

        self.assertEqual(lib_path.stat().st_mtime, first_mtime)

    def test_vendor_offline_cargo_home_and_sdk_dependency_rewriting(self):
        prereqs = {
            "ready": True, "legacy_ready": True, "engine": rust_build.ENGINE,
            "toolchain": "rust", "target": "x86_64-pc-windows-msvc", "cross_target": "",
            "rustc_version": "rustc 1.93.1", "message": "Rust ready",
        }
        dll_bytes = b"vendored rust dll"
        cache = self.root / "target-cache"
        cargo_home = self.root / "cargo-home"
        captured = []

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0, env=None, cwd=None):
            captured.append((args, env, (cwd / "Cargo.toml").read_text(encoding="utf-8")))
            target_dir = Path(env["CARGO_TARGET_DIR"])
            built = target_dir / "release" / "skirmish_ai.dll"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(dll_bytes)
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(built)],
            }) + "\n", encoding="utf-8")
            return 0

        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr(
                "Cargo.toml",
                '[package]\nname = "scratch_ai"\nversion = "0.1.0"\nedition = "2021"\n'
                '[dependencies]\nrecoil_ai_sdk = { version = "0.1.0", path = "../../../app/templates/recoil-ai-sdk" }\n',
            )
            archive.writestr("src/lib.rs", "// fixture\n")
            archive.writestr("data/AIInfo.lua", "-- fixture\n")
            archive.writestr("vendor/dummy/Cargo.toml", "[package]\nname='dummy'\nversion='0.1.0'\n")
        self.runtime.source_sha256 = hashlib.sha256(self.source.read_bytes()).hexdigest()

        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll"),
        ):
            rust_build.build(
                self.runtime, self.dll, self.log, stop=self.stop,
                target_cache=cache, cargo_home=cargo_home,
            )

        args, env, cargo_toml = captured[0]
        self.assertNotIn("--locked", args)
        self.assertIn("--offline", args)
        self.assertIn('source.crates-io.replace-with="vendored-sources"', args)
        self.assertEqual(Path(env["CARGO_HOME"]), cargo_home.resolve())
        self.assertIn(rust_build.SDK_CRATE.resolve().as_posix(), cargo_toml)

        # Explicit offline=True without vendor/ passes --offline, and standalone Cargo.toml is untouched.
        self._write_source()
        self.dll.unlink()
        captured.clear()
        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll"),
        ):
            rust_build.build(self.runtime, self.dll, self.log, stop=self.stop, target_cache=cache, offline=True)
        args2, _env2, cargo_toml2 = captured[0]
        self.assertIn("--offline", args2)
        self.assertNotIn("recoil_ai_sdk", cargo_toml2)

    def test_fast_build_adds_release_fast_cargo_flags(self):
        prereqs = {
            "ready": True, "legacy_ready": True, "engine": rust_build.ENGINE,
            "toolchain": "rust", "target": "x86_64-pc-windows-msvc", "cross_target": "",
            "rustc_version": "rustc 1.93.1", "message": "Rust ready",
        }
        dll_bytes = b"fast rust dll"
        captured_args = []

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0, env=None, cwd=None):
            captured_args.append(args)
            target_dir = Path(env["CARGO_TARGET_DIR"])
            built = target_dir / "release" / "skirmish_ai.dll"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(dll_bytes)
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(built)],
            }) + "\n", encoding="utf-8")
            return 0

        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll"),
        ):
            receipt = rust_build.build(self.runtime, self.dll, self.log, stop=self.stop, fast=True)

        args = captured_args[0]
        self.assertIn("profile.release.lto=false", args)
        self.assertIn("profile.release.codegen-units=16", args)
        self.assertIn("profile.release.opt-level=2", args)
        self.assertEqual(receipt["build_type"], "ReleaseFast")

    def test_build_supports_recoil_2026_11_06_target(self):
        def probe_msvc(args, **_kwargs):
            if args == ["rustc", "-vV"]:
                return subprocess.CompletedProcess(args, 0, "rustc 1.93.1\nhost: x86_64-pc-windows-msvc\n", "")
            return subprocess.CompletedProcess(args, 0, "cargo 1.93.1\n", "")

        with (
            patch("app.rust_build.shutil.which", return_value="C:/cargo.exe"),
            patch("app.rust_build._probe", side_effect=probe_msvc),
            patch("app.rust_build._msvc_linker_ready", return_value=True),
        ):
            prereqs = rust_build.prerequisites()
        self.assertIn("recoil_2026.09.03", prereqs["supported_engines"])
        self.assertIn("recoil_2026.11.06", prereqs["supported_engines"])

        dll_bytes = b"rust 2026.11.06 dll"

        def run(_args, _log, _stop, _deadline, *, capture=None, capture_limit=0, env=None, cwd=None):
            target_dir = Path(env["CARGO_TARGET_DIR"])
            built = target_dir / "release" / "skirmish_ai.dll"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(dll_bytes)
            capture.write_text(json.dumps({
                "reason": "compiler-artifact",
                "target": {"crate_types": ["cdylib"]},
                "filenames": [str(built)],
            }) + "\n", encoding="utf-8")
            return 0

        runtime_new = SimpleNamespace(**{**vars(self.runtime), "engine": "recoil_2026.11.06"})
        with (
            patch("app.rust_build.prerequisites", return_value=prereqs),
            patch("app.native_build._run", side_effect=run),
            patch("app.native_runtime.validate_dll"),
        ):
            receipt = rust_build.build(runtime_new, self.dll, self.log, stop=self.stop)

        self.assertEqual(receipt["engine"], "recoil_2026.11.06")
        self.assertEqual(receipt["engine_revision"], native_build.resolve_engine("recoil_2026.11.06").revision)


if __name__ == "__main__":
    unittest.main()
