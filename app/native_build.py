"""Studio's pinned Recoil Windows build recipe."""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from typing import BinaryIO
from uuid import uuid4

from . import native_runtime, projects


ENGINE = "recoil_2026.09.03"
ENGINE_REVISION = "8688dcc2690a8db4e6624dd516ef5da8cf3c5ec8"
RECIPE = native_runtime.RECOIL_WINDOWS_X64
COMPILER_IMAGE = (
    "ghcr.io/beyond-all-reason/recoil-build-amd64-windows"
    "@sha256:3ba630ac0c181a95dde522c3a4a81df2302914c7c4e6674e6bde0d4f6bf058ef"
)
BUILD_TIMEOUT = 30 * 60
DOCKER_CLEANUP_TIMEOUT = 15
MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_CLEANUP_LOG_BYTES = 4096
MAX_ENGINE_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_DLL_ARCHIVE_BYTES = native_runtime.MAX_DLL_BYTES + 1024 * 1024

_FETCH_ENGINE = """set -euo pipefail
engine=$(mktemp -d)
cd "$engine"
export GIT_TERMINAL_PROMPT=0 GIT_ALLOW_PROTOCOL=https
git init --quiet
git remote add origin https://github.com/beyond-all-reason/RecoilEngine.git
git fetch --depth=1 origin "$1" >&2
git checkout --quiet --detach FETCH_HEAD
test "$(git rev-parse HEAD)" = "$1"
git submodule update --init --recursive --depth 1 --jobs 4 >&2
printf '%s\n' '2026.09.03' > VERSION
tar --exclude=.git --exclude=./AI/Skirmish/BARb -cf - .
"""

_COMPILE = """set -euo pipefail
work=$(mktemp -d /build/artifacts/studio.XXXXXX)
{
    mkdir "$work/src"
    tar --no-same-owner -xf /input-engine.tar -C "$work/src"
    mkdir -p "$work/src/AI/Skirmish/BARb"
    tar --no-same-owner -xf /input-source.tar -C "$work/src/AI/Skirmish/BARb"
    cmake -S "$work/src" -B "$work/out" -G Ninja '-DAI_EXCLUDE_REGEX=^CppTestAI$' \
        -DUSERDOCS_PLAIN=ON -DCMAKE_BUILD_TYPE=Release
    cmake --build "$work/out" --target BARb --parallel 4
    dll="$work/out/AI/Skirmish/BARb/data/SkirmishAI.dll"
    x86_64-w64-mingw32-strip --strip-debug --strip-unneeded "$dll"
    cp "$dll" /build/artifacts/SkirmishAI.dll
} >&2
tar -cf - -C /build/artifacts -- SkirmishAI.dll
"""


class BuildError(projects.ProjectError):
    """A native build could not be prepared or completed."""


class BuildCancelled(BuildError):
    """The user cancelled a native build."""


class _BuildLog:
    def __init__(self, file: BinaryIO):
        self.file = file
        self.remaining = MAX_LOG_BYTES - MAX_CLEANUP_LOG_BYTES
        self.cleanup_remaining = MAX_CLEANUP_LOG_BYTES

    def write(self, data: bytes) -> None:
        if not self.remaining:
            return
        marker = b"\n[Remaining build output exceeded Studio's log limit.]\n"
        if len(data) > self.remaining - len(marker):
            self.file.write(data[:self.remaining - len(marker)] + marker)
            self.remaining = 0
        else:
            self.file.write(data)
            self.remaining -= len(data)
        self.file.flush()

    def write_cleanup(self, data: bytes) -> None:
        data = data[:self.cleanup_remaining]
        self.file.write(data)
        self.cleanup_remaining -= len(data)
        self.file.flush()


def _check_stop(stop: threading.Event, deadline: float) -> None:
    if stop.is_set():
        raise BuildCancelled("Native build cancelled.")
    if time.monotonic() >= deadline:
        raise BuildError("The native build reached its 30-minute time limit.")


def _run(args: list[str], log: _BuildLog, stop: threading.Event, deadline: float, *,
         capture: Path | None = None, capture_limit: int = 0) -> int:
    """Drain output while allowing cancellation and bounding files received from Docker."""
    _check_stop(stop, deadline)
    try:
        process = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if capture is None else subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as error:
        raise BuildError(f"{args[0]} is required for this native build.") from error

    errors: list[Exception] = []

    def drain(stream: BinaryIO, target: Path | None = None) -> None:
        try:
            with stream:
                if target is None:
                    for chunk in iter(lambda: stream.read1(64 * 1024), b""):
                        log.write(chunk)
                    return
                with target.open("xb") as output:
                    for chunk in iter(lambda: stream.read1(64 * 1024), b""):
                        if output.tell() + len(chunk) > capture_limit:
                            raise BuildError("Native build output exceeded its size limit.")
                        output.write(chunk)
        except (OSError, BuildError) as error:
            errors.append(error)

    assert process.stdout is not None
    workers = [threading.Thread(target=drain, args=(process.stdout, capture), daemon=True)]
    if process.stderr is not None:
        workers.append(threading.Thread(target=drain, args=(process.stderr,), daemon=True))
    for worker in workers:
        worker.start()
    try:
        while process.poll() is None:
            if errors:
                raise errors[0]
            _check_stop(stop, deadline)
            stop.wait(0.15)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for worker in workers:
            worker.join(timeout=5)
    if errors:
        raise errors[0]
    if any(worker.is_alive() for worker in workers):
        raise BuildError("The native build process left an output stream open.")
    _check_stop(stop, deadline)
    return process.returncode


def _require(code: int, operation: str) -> None:
    if code:
        raise BuildError(f"{operation} failed (exit code {code}). See the build log.")


def _remove_container(name: str, log: _BuildLog) -> None:
    command = ["docker", "container", "rm", "--force", name]
    try:
        result = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, timeout=DOCKER_CLEANUP_TIMEOUT, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not result.returncode:
            return
        details = result.stdout.decode("utf-8", "replace").strip()
        if details in (f"No such container: {name}", f"Error response from daemon: No such container: {name}"):
            return
        details = details[:1000] or f"exit code {result.returncode}"
    except (OSError, subprocess.TimeoutExpired) as error:
        details = str(error)
    recovery = f"\nDocker could not remove {name}. When Docker is available, run: {' '.join(command)}\n"
    log.write_cleanup(recovery.encode("utf-8") + details.encode("utf-8", "replace")[:1000] + b"\n")


def _readonly_mount(path: Path, target: str) -> str:
    fields = io.StringIO()
    csv.writer(fields, lineterminator="").writerow(
        ("type=bind", f"source={path.resolve()}", f"target={target}", "readonly")
    )
    return fields.getvalue()


def _container(name: str, network: str) -> list[str]:
    return [
        "docker", "run", "--name", name, "--pull=never", "--platform=linux/amd64",
        f"--network={network}", "--log-driver=none", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=256",
    ]


def _pack_sources(runtime: native_runtime.Runtime, archive: Path, extracted: Path) -> None:
    source = runtime.source
    if source is None:
        raise BuildError("Attach a native source ZIP before building.")
    # Validate the same bytes used for extraction, even if an external editor
    # replaces the saved attachment while the build is waiting to start.
    copy = extracted.parent / "build-source.zip"
    if projects._is_link(source):
        raise BuildError("The native source ZIP cannot be a link.")
    with source.open("rb") as supplied, copy.open("xb") as snapshot:
        for chunk in iter(lambda: supplied.read(1024 * 1024), b""):
            if snapshot.tell() + len(chunk) > native_runtime.MAX_SOURCE_BYTES:
                raise BuildError("The native source ZIP exceeds its size limit.")
            snapshot.write(chunk)
    if native_runtime.sha256(copy) != runtime.source_sha256:
        raise BuildError("The native source ZIP changed. Attach it again before building.")
    extracted.mkdir()
    native_runtime.extract_source(copy, extracted)
    possible = [extracted, *(path for path in extracted.iterdir() if path.is_dir())]
    candidates = [
        path for path in possible
        if (path / "CMakeLists.txt").is_file() and (path / "src").is_dir() and (path / "data").is_dir()
    ]
    if len(candidates) != 1:
        raise BuildError("The source ZIP needs one BARb source tree with CMakeLists.txt, src and data.")
    with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT) as packed:
        for child in sorted(candidates[0].iterdir()):
            packed.add(child, child.name)


def _extract_dll(archive: Path, output: Path) -> None:
    """Accept only the one regular file returned by Docker cp."""
    try:
        with tarfile.open(archive, "r:") as packed:
            entry = packed.next()
            if (entry is None or not entry.isfile() or entry.name != "SkirmishAI.dll"
                    or not 0 < entry.size <= native_runtime.MAX_DLL_BYTES or packed.next() is not None):
                raise BuildError("Docker must return one regular SkirmishAI.dll.")
            with packed.extractfile(entry) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target, 64 * 1024)
    except tarfile.TarError as error:
        raise BuildError("Docker returned an invalid DLL archive.") from error


def build(runtime: native_runtime.Runtime, output: Path, log: Path, *,
          stop: threading.Event) -> dict[str, str]:
    """Build a source-only runtime using Studio's recipe and publish a validated DLL."""
    deadline = time.monotonic() + BUILD_TIMEOUT
    _check_stop(stop, deadline)
    if runtime.recipe != RECIPE:
        raise BuildError("This native runtime does not use a Studio-supported build recipe.")
    if runtime.engine != ENGINE:
        raise BuildError(f"This recipe builds against Recoil 2026.09.03 ({ENGINE}).")
    if runtime.dll is not None:
        raise BuildError("This runtime already supplies a DLL.")
    if os.path.lexists(output):
        raise BuildError("The DLL staging output already exists.")
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        with (tempfile.TemporaryDirectory(prefix=".native-build-", dir=output.parent) as temporary,
              log.open("wb") as log_file):
            scratch = Path(temporary)
            writer = _BuildLog(log_file)
            packed_sources, packed_engine = scratch / "source.tar", scratch / "engine.tar"
            _pack_sources(runtime, packed_sources, scratch / "unpacked")
            writer.write(b"Preparing the pinned Windows compiler image.\n")
            if _run(["docker", "image", "inspect", "--format", "{{.Id}}", COMPILER_IMAGE],
                    writer, stop, deadline):
                _require(_run(["docker", "pull", COMPILER_IMAGE], writer, stop, deadline),
                         "Downloading the pinned Docker image")
            _check_stop(stop, deadline)
            writer.write(b"Fetching the pinned Recoil release and its submodules.\n")
            name = "bar-ai-engine-" + uuid4().hex
            try:
                _require(_run(
                    [*_container(name, "bridge"), COMPILER_IMAGE, "bash", "-c",
                     _FETCH_ENGINE, "studio-recoil", ENGINE_REVISION],
                    writer, stop, deadline, capture=packed_engine, capture_limit=MAX_ENGINE_ARCHIVE_BYTES,
                ), "Fetching the pinned Recoil sources")
            finally:
                _remove_container(name, writer)

            _check_stop(stop, deadline)
            writer.write(b"Building BARb in an offline container.\n")
            name = "bar-ai-native-" + uuid4().hex
            result = scratch / "result.tar"
            try:
                _require(_run([
                    *_container(name, "none"), "--user=65534:65534",
                    "--read-only", "--memory=8g", "--cpus=4",
                    "--tmpfs", "/build/artifacts:rw,exec,nosuid,nodev,mode=1777,size=3g",
                    "--tmpfs", "/tmp:rw,exec,nosuid,nodev,mode=1777,size=512m",
                    "--env", "CCACHE_DISABLE=1",
                    "--mount", _readonly_mount(packed_engine, "/input-engine.tar"),
                    "--mount", _readonly_mount(packed_sources, "/input-source.tar"),
                    COMPILER_IMAGE, "bash", "-c", _COMPILE,
                ], writer, stop, deadline, capture=result,
                    capture_limit=MAX_DLL_ARCHIVE_BYTES), "Compiling the BARb target")
            finally:
                _remove_container(name, writer)
            dll = scratch / "SkirmishAI.dll"
            _extract_dll(result, dll)
            native_runtime.validate_dll(dll)
            digest = native_runtime.sha256(dll)
            _check_stop(stop, deadline)
            writer.write(f"\nBuilt SkirmishAI.dll with SHA-256 {digest}.\n".encode("ascii"))
            os.link(dll, output)
    except BuildError:
        raise
    except (OSError, subprocess.SubprocessError, tarfile.TarError, UnicodeError, projects.ProjectError) as error:
        raise BuildError(f"Cannot build native runtime: {error}") from error
    return {
        "recipe": RECIPE, "engine": ENGINE, "engine_revision": ENGINE_REVISION,
        "compiler_image": COMPILER_IMAGE, "build_type": "Release",
        "source_sha256": runtime.source_sha256, "dll_sha256": digest,
    }
