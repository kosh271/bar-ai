"""Studio-managed native build regressions."""

from pathlib import Path
import hashlib
import io
import subprocess
import tarfile
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from app import native_build


def _tar(name, data, *, file_type=tarfile.REGTYPE):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        entry = tarfile.TarInfo(name)
        entry.type = file_type
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))
    return output.getvalue()


class NativeBuildTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.zip"
        self.dll = self.root / "result.dll"
        self.log = self.root / "build.log"
        self.stop = threading.Event()
        self._write_source("CircuitAI-pinned/")

    def _write_source(self, prefix):
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr(prefix + "CMakeLists.txt", "message(STATUS test)\n")
            archive.writestr(prefix + "src/AIExport.cpp", "// fixture\n")
            archive.writestr(prefix + "data/AIInfo.lua", "-- fixture\n")
        self.runtime = SimpleNamespace(
            engine=native_build.ENGINE,
            recipe=native_build.RECIPE,
            source=self.source,
            source_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest(),
            dll=None,
        )

    def test_compiler_is_offline_and_publishes_only_validated_dll(self):
        commands = []
        limits = {}
        dll_bytes = b"stub validated by the runtime PE checker"

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0):
            commands.append(args)
            if "--network=bridge" in args:
                capture.write_bytes(_tar("VERSION", b"2026.09.03\n"))
            if "--network=none" in args:
                limits["result"] = capture_limit
                self.assertEqual(capture.name, "result.tar")
                capture.write_bytes(_tar("SkirmishAI.dll", dll_bytes))
            return 0

        with (
            patch("app.native_build._run", side_effect=run),
            patch("app.native_build._remove_container"),
            patch("app.native_runtime.validate_dll") as validate,
        ):
            receipt = native_build.build(self.runtime, self.dll, self.log, stop=self.stop)

        prep, compile = [args for args in commands if args[1] == "run"]
        self.assertIn("--network=bridge", prep)
        self.assertNotIn("--mount", prep)
        self.assertIn("--network=none", compile)
        self.assertIn("--cap-drop=ALL", compile)
        self.assertIn("--security-opt=no-new-privileges", compile)
        self.assertIn("--user=65534:65534", compile)
        self.assertIn("--read-only", compile)
        self.assertIn("--cpus=4", compile)
        self.assertIn("--memory=8g", compile)
        self.assertIn("CCACHE_DISABLE=1", compile)
        self.assertIn("/build/artifacts:rw,exec,nosuid,nodev,mode=1777,size=3g", compile)
        self.assertIn("/tmp:rw,exec,nosuid,nodev,mode=1777,size=512m", compile)
        self.assertIn(native_build.COMPILER_IMAGE, compile)
        self.assertNotIn("--privileged", compile)
        mounts = [compile[i + 1] for i, arg in enumerate(compile) if arg == "--mount"]
        self.assertEqual(len(mounts), 2)
        self.assertTrue(all(mount.endswith(",readonly") for mount in mounts))
        self.assertTrue(any("target=/input-engine.tar,readonly" in mount for mount in mounts))
        self.assertTrue(any("target=/input-source.tar,readonly" in mount for mount in mounts))
        self.assertEqual(limits["result"], native_build.MAX_DLL_ARCHIVE_BYTES)
        self.assertFalse(any(args[1:3] == ["container", "cp"] for args in commands))
        validate.assert_called_once()
        self.assertEqual(self.dll.read_bytes(), dll_bytes)
        self.assertEqual(receipt["dll_sha256"], hashlib.sha256(dll_bytes).hexdigest())
        self.assertEqual(receipt["source_sha256"], self.runtime.source_sha256)
        self.assertEqual(receipt["engine_revision"], native_build.ENGINE_REVISION)

    def test_checks_sources_before_starting_docker(self):
        cases = [
            ("recipe", "uploaded-shell-command", "recipe"),
            ("engine", "recoil_unsupported", "2026.09.03"),
            ("source_sha256", "0" * 64, "source.*changed"),
            ("dll", self.root / "supplied.dll", "already.*DLL"),
        ]
        for field, value, message in cases:
            with self.subTest(field=field), patch("app.native_build._run") as run:
                runtime = SimpleNamespace(**{**vars(self.runtime), field: value})
                with self.assertRaisesRegex(native_build.BuildError, message):
                    native_build.build(runtime, self.dll, self.log, stop=self.stop)
                run.assert_not_called()
                self.assertFalse(self.dll.exists())

    def test_user_cancellation_does_not_start_docker(self):
        self.stop.set()
        with patch("app.native_build._run") as run:
            with self.assertRaises(native_build.BuildCancelled):
                native_build.build(self.runtime, self.dll, self.log, stop=self.stop)
        run.assert_not_called()
        self.assertFalse(self.dll.exists())

    def test_compile_failure_cleans_both_containers_without_publishing(self):
        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0):
            if capture:
                capture.write_bytes(_tar("VERSION", b"2026.09.03\n"))
            return 7 if "--network=none" in args else 0

        with (
            patch("app.native_build._run", side_effect=run),
            patch("app.native_build._remove_container") as cleanup,
        ):
            with self.assertRaisesRegex(native_build.BuildError, "Compiling.*exit code 7"):
                native_build.build(self.runtime, self.dll, self.log, stop=self.stop)
        self.assertEqual(cleanup.call_count, 2)
        self.assertFalse(self.dll.exists())

    def test_container_cleanup_reports_daemon_failure_with_recovery_command(self):
        output = io.BytesIO()
        log = native_build._BuildLog(output)
        name = "bar-ai-native-fixture"
        errors = (
            (b"Error response from daemon: No such container: bar-ai-native-fixture\n", b""),
            (b"failed to connect to the docker API\n", b"docker container rm --force bar-ai-native-fixture"),
        )
        for response, expected in errors:
            with self.subTest(response=response), patch("app.native_build.subprocess.run") as run:
                output.seek(0)
                output.truncate()
                run.return_value = subprocess.CompletedProcess([], 1, stdout=response)
                native_build._remove_container(name, log)
                if expected:
                    self.assertIn(expected, output.getvalue())
                    self.assertIn(response.strip(), output.getvalue())
                else:
                    self.assertEqual(output.getvalue(), b"")

    def test_cleanup_notice_has_space_after_log_truncation(self):
        output = io.BytesIO()
        log = native_build._BuildLog(output)
        name = "bar-ai-native-fixture"
        log.write(b"x" * native_build.MAX_LOG_BYTES)
        with patch("app.native_build.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 1, stdout=b"daemon unavailable")
            native_build._remove_container(name, log)
        self.assertTrue(b"docker container rm --force bar-ai-native-fixture" in output.getvalue())
        self.assertLessEqual(len(output.getvalue()), native_build.MAX_LOG_BYTES)

    def test_result_must_be_a_single_regular_file(self):
        archive = self.root / "result.tar"
        archive.write_bytes(_tar("SkirmishAI.dll", b"", file_type=tarfile.SYMTYPE))
        with self.assertRaisesRegex(native_build.BuildError, "regular.*SkirmishAI.dll"):
            native_build._extract_dll(archive, self.dll)
        self.assertFalse(self.dll.exists())

    def test_source_archive_accepts_flat_tree_and_one_wrapper(self):
        for prefix in ("", "CircuitAI-tree/"):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory(dir=self.root) as directory:
                self._write_source(prefix)
                scratch = Path(directory)
                native_build._pack_sources(self.runtime, scratch / "sources.tar", scratch / "unpacked")
                with tarfile.open(scratch / "sources.tar") as archive:
                    self.assertEqual(
                        {entry.name for entry in archive if entry.isfile()},
                        {"CMakeLists.txt", "src/AIExport.cpp", "data/AIInfo.lua"},
                    )


if __name__ == "__main__":
    unittest.main()
