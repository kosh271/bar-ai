"""Studio-managed native build regressions."""

from pathlib import Path
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from app import native_build

_REAL_DOCKER_CAPACITY = native_build._docker_capacity


def _tar(name, data, *, file_type=tarfile.REGTYPE, extra=()):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for member, contents in ((name, data), *extra):
            entry = tarfile.TarInfo(member)
            entry.type = file_type
            entry.size = len(contents)
            archive.addfile(entry, io.BytesIO(contents))
    return output.getvalue()


def _built(data):
    """What the compile container returns: the DLL and its unstripped twin."""
    return _tar("SkirmishAI.dll", data, extra=[(native_build.SYMBOLS, b"unstripped " + data)])


class NativeBuildTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.zip"
        self.dll = self.root / "result.dll"
        self.log = self.root / "build.log"
        self.stop = threading.Event()
        capacity_patcher = patch("app.native_build._docker_capacity", return_value=None)
        capacity_patcher.start()
        self.addCleanup(capacity_patcher.stop)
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
                capture.write_bytes(_built(dll_bytes))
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
        self.assertIn("--memory=8192m", compile)
        self.assertIn("BUILD_JOBS=4", compile)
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
        symbols = self.log.with_name(f"symbols-{receipt['dll_sha256'][:16]}.dll")
        self.assertEqual(symbols.read_bytes(), b"unstripped " + dll_bytes)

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

    def test_managed_image_is_built_with_only_trusted_inputs_and_reused(self):
        manifest = "sha256:" + "a" * 64
        config = "sha256:" + "b" * 64

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0):
            commands.append(args)
            if args[1:3] == ["image", "inspect"]:
                self.assertIn(args[-1], {manifest, config})
                return 0 if args[-1] == image_id else 1
            if args[1:3] == ["buildx", "build"]:
                context = Path(args[-1])
                self.assertEqual([path.name for path in context.iterdir()], ["Dockerfile"])
                dockerfile = (context / "Dockerfile").read_text(encoding="utf-8").splitlines()
                self.assertEqual(dockerfile[0], f"FROM {native_build.COMPILER_IMAGE}")
                self.assertEqual(json.loads(dockerfile[-1].removeprefix("RUN "))[-1], native_build.ENGINE_REVISION)
                metadata = {"containerimage.digest": manifest, "containerimage.config.digest": config}
                Path(args[args.index("--metadata-file") + 1]).write_text(json.dumps(metadata), encoding="ascii")
            if args[1] == "run":
                self.assertIn(image_id, args)
                self.assertNotIn(native_build.MANAGED_IMAGE, args)
                self.assertIn("--network=none", args)
                mounts = [args[i + 1] for i, arg in enumerate(args) if arg == "--mount"]
                self.assertEqual(len(mounts), 2)
                self.assertTrue(any(mount.endswith("target=/input-source.tar,readonly") for mount in mounts))
                self.assertIn(
                    f"type=volume,source={native_build.COMPILER_CACHE_VOLUME},target=/build/cache",
                    mounts,
                )
                self.assertNotIn("CCACHE_DISABLE=1", args)
                self.assertIn(f"CCACHE_MAXSIZE={native_build.COMPILER_CACHE_MAX_SIZE}", args)
                self.assertEqual(args[-1], native_build._MANAGED_ENGINE_ARCHIVE)
                capture.write_bytes(_built(b"validated fixture"))
            return 0

        for store, image_id in (("containerd", manifest), ("classic", config)):
            with (self.subTest(store=store), patch("app.native_build._run", side_effect=run),
                  patch("app.native_build._remove_container"), patch("app.native_runtime.validate_dll")):
                cache = self.root / store
                commands = []
                for number in range(2):
                    output = self.root / f"{store}-{number}.dll"
                    native_build.build(
                        self.runtime, output, self.log, stop=self.stop,
                        managed=True, image_cache=cache, compiler_cache=True,
                    )
                    self.assertTrue(output.is_file())
                self.assertEqual(sum(args[1:3] == ["buildx", "build"] for args in commands), 1)
                self.assertEqual([args[1] for args in commands[-2:]], ["image", "run"])
                self.assertEqual(commands[-2][-1], image_id)

    def test_cancel_stops_child_processes_with_inherited_output(self):
        started = self.root / "started"
        finished = self.root / "finished"
        child = (
            "from pathlib import Path; import time; "
            f"Path({str(started)!r}).touch(); time.sleep(3); Path({str(finished)!r}).touch()"
        )
        parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(10)"

        def cancel_when_running():
            until = time.monotonic() + 6
            while not started.exists() and time.monotonic() < until:
                time.sleep(0.01)
            self.stop.set()

        monitor = threading.Thread(target=cancel_when_running)
        monitor.start()
        try:
            began = time.monotonic()
            with self.assertRaises(native_build.BuildCancelled):
                native_build._run([sys.executable, "-c", parent], native_build._BuildLog(io.BytesIO()),
                                  self.stop, began + 10)
        finally:
            monitor.join()
        self.assertTrue(started.is_file())
        self.assertFalse(finished.exists())

    def test_managed_build_prerequisites_include_buildx(self):
        with (patch("app.native_build.shutil.which", return_value="docker"),
              patch("app.native_build.subprocess.run") as run):
            run.return_value = subprocess.CompletedProcess([], 0, stdout="linux\n")
            missing = native_build.prerequisites()
            self.assertFalse(missing["ready"])
            self.assertTrue(missing["legacy_ready"])
            self.assertIn("Buildx", missing["message"])
            run.return_value = subprocess.CompletedProcess([], 0, stdout="linux buildx\n")
            self.assertTrue(native_build.prerequisites()["ready"])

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
            native_build._extract_dll(archive, self.dll, self.root / "symbols.dll")
        self.assertFalse(self.dll.exists())

    def test_result_must_include_the_symbol_copy(self):
        archive = self.root / "result.tar"
        archive.write_bytes(_tar("SkirmishAI.dll", b"stripped only"))
        with self.assertRaisesRegex(native_build.BuildError, "symbol copy"):
            native_build._extract_dll(archive, self.dll, self.root / "symbols.dll")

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

    def test_build_resources_scale_with_docker_capacity(self):
        cases = [
            (None, 16, (4, 8192)),
            ((32, 31538200576), 32, (13, 24064)),
            ((8, 64 * 1024**3), 16, (8, 16384)),
            ((32, 8 * 1024**3), 32, (4, 10240)),
            ((2, 64 * 1024**3), 2, (2, 8192)),
        ]
        for capacity, host_cpus, expected in cases:
            with self.subTest(capacity=capacity, host_cpus=host_cpus):
                self.assertEqual(native_build._build_resources(capacity, host_cpus), expected)
        jobs, _ = native_build._build_resources((64, 256 * 1024**3), 64)
        self.assertEqual(jobs, 32)

    def test_docker_capacity_parses_and_falls_back(self):
        with patch("app.native_build.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout="32 31538200576\n")
            self.assertEqual(_REAL_DOCKER_CAPACITY(), (32, 31538200576))
            run.return_value = subprocess.CompletedProcess([], 0, stdout="not numbers\n")
            self.assertIsNone(_REAL_DOCKER_CAPACITY())
            run.return_value = subprocess.CompletedProcess([], 1, stdout="32 31538200576\n")
            self.assertIsNone(_REAL_DOCKER_CAPACITY())
            run.side_effect = OSError("docker unavailable")
            self.assertIsNone(_REAL_DOCKER_CAPACITY())

    def test_default_build_does_not_mount_compiler_cache_volume(self):
        commands = []

        def run(args, _log, _stop, _deadline, *, capture=None, capture_limit=0):
            commands.append(args)
            if "--network=bridge" in args:
                capture.write_bytes(_tar("VERSION", b"2026.09.03\n"))
            if "--network=none" in args:
                capture.write_bytes(_built(b"validated fixture"))
            return 0

        with (
            patch("app.native_build._run", side_effect=run),
            patch("app.native_build._remove_container"),
            patch("app.native_runtime.validate_dll"),
        ):
            native_build.build(self.runtime, self.dll, self.log, stop=self.stop)

        compile = next(args for args in commands if args[1] == "run" and "--network=none" in args)
        mounts = [compile[i + 1] for i, arg in enumerate(compile) if arg == "--mount"]
        self.assertFalse(any("type=volume" in mount for mount in mounts))
        self.assertIn("CCACHE_DISABLE=1", compile)

    def test_compiler_input_archive_normalizes_host_file_metadata(self):
        inputs = []
        for name in ("first", "second"):
            scratch = self.root / name
            scratch.mkdir()
            archive_path = scratch / "input.tar"
            native_build._pack_sources(self.runtime, archive_path, scratch / "unpacked")
            with tarfile.open(archive_path) as archive:
                for entry in archive:
                    self.assertEqual((entry.uid, entry.gid, entry.mtime), (0, 0, native_build.ENGINE_COMMIT_TIME))
            inputs.append(archive_path.read_bytes())
        self.assertEqual(inputs[0], inputs[1])

    def test_supports_multiple_pinned_recoil_engines_with_distinct_caches(self):
        target_new = native_build.resolve_engine("recoil_2026.11.06")
        target_old = native_build.resolve_engine("recoil_2026.09.03")
        self.assertEqual(target_new.version, "2026.11.06")
        self.assertEqual(target_new.revision, "62c096dd46a2f81012f0098f70149d74ee0531d1")
        self.assertEqual(target_new.commit_time, 1795517711)
        self.assertNotEqual(native_build._managed_image(target_new), native_build._managed_image(target_old))
        self.assertNotEqual(
            native_build._compiler_cache_volume(target_new),
            native_build._compiler_cache_volume(target_old),
        )
        with (patch("app.native_build.shutil.which", return_value="docker"),
              patch("app.native_build.subprocess.run") as run):
            run.return_value = subprocess.CompletedProcess([], 0, stdout="linux buildx\n")
            prereqs = native_build.prerequisites()
        self.assertIn("recoil_2026.09.03", prereqs["supported_engines"])
        self.assertIn("recoil_2026.11.06", prereqs["supported_engines"])

        manifest = "sha256:" + "c" * 64
        captured = []
        built_image = False

        def run_build(args, _log, _stop, _deadline, *, capture=None, capture_limit=0):
            nonlocal built_image
            captured.append(args)
            if args[1:3] == ["image", "inspect"]:
                return 0 if built_image and args[-1] == manifest else 1
            if args[1:3] == ["buildx", "build"]:
                context = Path(args[-1])
                dockerfile = (context / "Dockerfile").read_text(encoding="utf-8").splitlines()
                self.assertIn("RECOIL_VERSION=2026.11.06", dockerfile[2])
                self.assertEqual(json.loads(dockerfile[-1].removeprefix("RUN "))[-1], target_new.revision)
                Path(args[args.index("--metadata-file") + 1]).write_text(
                    json.dumps({"containerimage.digest": manifest}), encoding="ascii"
                )
                built_image = True
                return 0
            if args[1] == "run":
                self.assertIn(f"SOURCE_DATE_EPOCH={target_new.commit_time}", args)
                mounts = [args[i + 1] for i, arg in enumerate(args) if arg == "--mount"]
                self.assertIn(
                    f"type=volume,source={native_build._compiler_cache_volume(target_new)},target=/build/cache",
                    mounts,
                )
                capture.write_bytes(_built(b"validated 2026.11.06 fixture"))
            return 0

        runtime_new = SimpleNamespace(**{**vars(self.runtime), "engine": "recoil_2026.11.06"})
        with (patch("app.native_build._run", side_effect=run_build),
              patch("app.native_build._remove_container"),
              patch("app.native_runtime.validate_dll")):
            receipt = native_build.build(
                runtime_new, self.root / "new.dll", self.log, stop=self.stop,
                managed=True, image_cache=self.root / "images", compiler_cache=True,
            )
        self.assertEqual(receipt["engine"], "recoil_2026.11.06")
        self.assertEqual(receipt["engine_revision"], target_new.revision)
        self.assertTrue(any(
            args[1:3] == ["buildx", "build"] and native_build._managed_image(target_new) in args
            for args in captured
        ))


if __name__ == "__main__":
    unittest.main()
