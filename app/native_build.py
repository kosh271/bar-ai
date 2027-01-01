"""Studio's pinned Recoil Windows build recipe."""

from __future__ import annotations

import csv
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import threading
import time
from typing import BinaryIO
from uuid import uuid4

from . import native_runtime, projects


@dataclass(frozen=True)
class EngineTarget:
    engine: str
    version: str
    revision: str
    commit_time: int


SUPPORTED_ENGINES: dict[str, EngineTarget] = {
    "recoil_2026.09.03": EngineTarget(
        engine="recoil_2026.09.03",
        version="2026.09.03",
        revision="8688dcc2690a8db4e6624dd516ef5da8cf3c5ec8",
        commit_time=1794862867,
    ),
    "recoil_2026.11.06": EngineTarget(
        engine="recoil_2026.11.06",
        version="2026.11.06",
        revision="62c096dd46a2f81012f0098f70149d74ee0531d1",
        commit_time=1795517711,
    ),
}

ENGINE = "recoil_2026.09.03"
ENGINE_REVISION = SUPPORTED_ENGINES[ENGINE].revision
ENGINE_COMMIT_TIME = SUPPORTED_ENGINES[ENGINE].commit_time
RECIPE = native_runtime.RECOIL_WINDOWS_X64
COMPILER_IMAGE = (
    "ghcr.io/beyond-all-reason/recoil-build-amd64-windows"
    "@sha256:3ba630ac0c181a95dde522c3a4a81df2302914c7c4e6674e6bde0d4f6bf058ef"
)
BUILD_TIMEOUT = 30 * 60
DOCKER_CLEANUP_TIMEOUT = 15
DEFAULT_BUILD_JOBS = 4
DEFAULT_BUILD_MEMORY_MIB = 8192
MAX_BUILD_JOBS = 32
BUILD_BASE_MEMORY_MIB = 4096      # room for the 3g artifacts tmpfs + 512m /tmp + slack
BUILD_JOB_MEMORY_MIB = 1536
COMPILER_CACHE_MAX_SIZE = "5G"
MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_CLEANUP_LOG_BYTES = 4096
MAX_ENGINE_ARCHIVE_BYTES = 1024 * 1024 * 1024
SYMBOLS = "SkirmishAI.symbols.dll"
MAX_SYMBOL_BYTES = 512 * 1024 * 1024
MAX_DLL_ARCHIVE_BYTES = native_runtime.MAX_DLL_BYTES + MAX_SYMBOL_BYTES + 1024 * 1024

_FETCH_ENGINE = """set -euo pipefail
umask 022
engine=$(mktemp -d)
trap 'rm -rf -- "$engine"' EXIT
cd "$engine"
export GIT_TERMINAL_PROMPT=0 GIT_ALLOW_PROTOCOL=https
git init --quiet
git remote add origin https://github.com/beyond-all-reason/RecoilEngine.git
git fetch --depth=1 origin "$1" >&2
git checkout --quiet --detach FETCH_HEAD
test "$(git rev-parse HEAD)" = "$1"
git submodule update --init --recursive --depth 1 --jobs 4 >&2
printf '%s\n' "${RECOIL_VERSION:-2026.09.03}" > VERSION
tar --format=gnu --sort=name --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner \\
    --exclude=.git --exclude=./AI/Skirmish/BARb -cf - .
"""

_COMPILE = """set -euo pipefail
work=/build/artifacts/studio
mkdir "$work"
{
    mkdir "$work/src"
    tar --no-same-owner -xf "${1:-/input-engine.tar}" -C "$work/src"
    mkdir -p "$work/src/AI/Skirmish/BARb"
    tar --no-same-owner -xf /input-source.tar -C "$work/src/AI/Skirmish/BARb"
    if [ -z "${CCACHE_DISABLE:-}" ]; then ccache --zero-stats; fi
    cmake -S "$work/src" -B "$work/out" -G Ninja '-DAI_EXCLUDE_REGEX=^CppTestAI$' \
        -DUSERDOCS_PLAIN=ON -DCMAKE_BUILD_TYPE=Release \
        '-DCMAKE_C_FLAGS_RELEASE=-O3 -DNDEBUG -g1' '-DCMAKE_CXX_FLAGS_RELEASE=-O3 -DNDEBUG -g1'
    cmake --build "$work/out" --target BARb --parallel "$BUILD_JOBS"
    if [ -z "${CCACHE_DISABLE:-}" ]; then ccache --show-stats; fi
    dll="$work/out/AI/Skirmish/BARb/data/SkirmishAI.dll"
    # Keep an unstripped twin so a crash offset from infolog.txt can be resolved:
    # x86_64-w64-mingw32-addr2line -f -C -i -e SkirmishAI.symbols.dll <image base + offset>
    cp "$dll" /build/artifacts/SkirmishAI.symbols.dll
    x86_64-w64-mingw32-strip --strip-debug --strip-unneeded "$dll"
    cp "$dll" /build/artifacts/SkirmishAI.dll
} >&2
tar -cf - -C /build/artifacts -- SkirmishAI.dll SkirmishAI.symbols.dll
"""

_MANAGED_ENGINE_ARCHIVE = "/opt/studio-recoil.tar"


def supported_engines() -> tuple[str, ...]:
    return tuple(SUPPORTED_ENGINES)


def resolve_engine(engine: str | None = None) -> EngineTarget:
    if not engine:
        return SUPPORTED_ENGINES[ENGINE]
    target = SUPPORTED_ENGINES.get(engine)
    if target is None:
        supported = ", ".join(SUPPORTED_ENGINES)
        raise BuildError(f"Unsupported Recoil engine {engine!r}. Supported engines: {supported}.")
    return target


def _managed_dockerfile(target: EngineTarget) -> str:
    return (
        f"FROM {COMPILER_IMAGE}\nUSER root\n"
        f"ENV SOURCE_DATE_EPOCH={target.commit_time} RECOIL_VERSION={target.version}\nRUN "
        + json.dumps(["bash", "-c", f"{{\n{_FETCH_ENGINE}}} > {_MANAGED_ENGINE_ARCHIVE}\n"
                      f"chmod 644 {_MANAGED_ENGINE_ARCHIVE}", "studio-recoil", target.revision])
        + "\n"
    )


def _managed_recipe(target: EngineTarget) -> str:
    return hashlib.sha256(_managed_dockerfile(target).encode()).hexdigest()[:24]


def _managed_image(target: EngineTarget) -> str:
    return f"bar-ai-studio/recoil:{_managed_recipe(target)}"


def _compiler_cache_volume(target: EngineTarget) -> str:
    return f"bar-ai-studio-ccache-{_managed_recipe(target)}"


_MANAGED_DOCKERFILE = _managed_dockerfile(SUPPORTED_ENGINES[ENGINE])
_MANAGED_RECIPE = _managed_recipe(SUPPORTED_ENGINES[ENGINE])
MANAGED_IMAGE = _managed_image(SUPPORTED_ENGINES[ENGINE])
COMPILER_CACHE_VOLUME = _compiler_cache_volume(SUPPORTED_ENGINES[ENGINE])
_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")
DOCKER_INSTALL_URL = (
    "https://docs.docker.com/desktop/setup/install/windows-install/" if os.name == "nt"
    else "https://docs.docker.com/get-docker/"
)
_DOCKER_INFO = '{{.OSType}}{{range .ClientInfo.Plugins}}{{if and (eq .Name "buildx") (not .Err)}} buildx{{end}}{{end}}'


def prerequisites() -> dict:
    result = {"ready": False, "legacy_ready": False, "engine": ENGINE,
              "supported_engines": list(supported_engines()),
              "install_url": DOCKER_INSTALL_URL,
              "install_command": "winget install --id Docker.DockerDesktop --exact" if os.name == "nt" else ""}
    if shutil.which("docker") is None:
        return {**result, "message": "Install Docker to generate DLLs."}
    try:
        probe = subprocess.run(
            ["docker", "info", "--format", _DOCKER_INFO], capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=4, check=False, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {**result, "message": "Docker is installed. Start Docker and check that Studio can reach it."}
    if probe.returncode:
        return {**result, "message": "Docker is installed. Start Docker and check that Studio can reach it."}
    system, _, builder = probe.stdout.strip().partition(" ")
    if system != "linux":
        return {**result, "message": "Switch Docker to Linux containers to generate DLLs."}
    if builder != "buildx":
        install = ("winget upgrade --id Docker.DockerDesktop --exact" if os.name == "nt" else "")
        return {**result, "legacy_ready": True, "message": "Install Docker Buildx to generate DLLs.",
                "install_url": "https://docs.docker.com/build/concepts/overview/#buildx", "install_command": install}
    return {**result, "ready": True, "legacy_ready": True, "message": "Docker is ready."}


def _docker_capacity() -> tuple[int, int] | None:
    try:
        probe = subprocess.run(
            ["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=4,
            check=False, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if probe.returncode:
        return None
    parts = probe.stdout.strip().split()
    if len(parts) != 2:
        return None
    try:
        ncpu, mem_bytes = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if ncpu <= 0 or mem_bytes <= 0:
        return None
    return ncpu, mem_bytes


def _build_resources(capacity: tuple[int, int] | None, host_cpus: int | None) -> tuple[int, int]:
    if capacity is None:
        return DEFAULT_BUILD_JOBS, DEFAULT_BUILD_MEMORY_MIB
    ncpu, mem_bytes = capacity
    cpu_cap = max(1, min(host_cpus or 1, ncpu, MAX_BUILD_JOBS))
    mem_cap = (mem_bytes * 85 // 100 // (1024 * 1024) - BUILD_BASE_MEMORY_MIB) // BUILD_JOB_MEMORY_MIB
    jobs = max(min(DEFAULT_BUILD_JOBS, cpu_cap), min(cpu_cap, mem_cap))
    memory = max(DEFAULT_BUILD_MEMORY_MIB, BUILD_BASE_MEMORY_MIB + jobs * BUILD_JOB_MEMORY_MIB)
    return jobs, memory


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


class _WindowsJob:
    """Keep the CLI and its Buildx child in one Windows Job Object."""

    def __init__(self, process: subprocess.Popen):
        kernel = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        kernel.TerminateJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(self.handle, process._handle) and process.poll() is None:
            error = ctypes.WinError(ctypes.get_last_error())
            kernel.CloseHandle(self.handle)
            raise error

    def close(self) -> None:
        try:
            if not self.kernel.TerminateJobObject(self.handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self.kernel.CloseHandle(self.handle)


def _run(args: list[str], log: _BuildLog, stop: threading.Event, deadline: float, *,
         capture: Path | None = None, capture_limit: int = 0,
         env: dict[str, str] | None = None, cwd: Path | None = None) -> int:
    """Drain output while allowing cancellation and bounding files received from subprocesses."""
    _check_stop(stop, deadline)
    try:
        process = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if capture is None else subprocess.PIPE,
            env=env, cwd=cwd,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt",
        )
    except FileNotFoundError as error:
        raise BuildError(f"{args[0]} is required for this native build.") from error
    try:
        job = _WindowsJob(process) if os.name == "nt" else None
    except OSError:
        process.kill()
        process.wait(timeout=5)
        raise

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
        if job is not None:
            job.close()
        elif process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if process.poll() is None:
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


def _pack_sources(runtime: native_runtime.Runtime, archive: Path, extracted: Path,
                  *, commit_time: int = ENGINE_COMMIT_TIME) -> None:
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

    def normalized(entry: tarfile.TarInfo) -> tarfile.TarInfo:
        entry.uid = entry.gid = 0
        entry.uname = entry.gname = ""
        entry.mtime = commit_time
        entry.mode = 0o755 if entry.isdir() else 0o644
        return entry

    with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT) as packed:
        for child in sorted(candidates[0].iterdir()):
            packed.add(child, child.name, filter=normalized)
    archive.chmod(0o644)


def _extract_dll(archive: Path, output: Path, symbols: Path) -> None:
    """Accept only the DLL and its unstripped twin, both regular files."""
    invalid = "Docker must return a regular SkirmishAI.dll and its symbol copy, and nothing else."
    expected = (("SkirmishAI.dll", output, native_runtime.MAX_DLL_BYTES), (SYMBOLS, symbols, MAX_SYMBOL_BYTES))
    try:
        with tarfile.open(archive, "r:") as packed:
            for name, path, limit in expected:
                entry = packed.next()
                if entry is None or not entry.isfile() or entry.name != name or not 0 < entry.size <= limit:
                    raise BuildError(invalid)
                with packed.extractfile(entry) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target, 64 * 1024)
            if packed.next() is not None:
                raise BuildError(invalid)
    except tarfile.TarError as error:
        raise BuildError("Docker returned an invalid DLL archive.") from error


def _read_image_id(path: Path) -> str:
    if projects._is_link(path) or not path.is_file():
        return ""
    with path.open("rb") as stream:
        value = stream.read(80).decode("ascii", errors="replace").strip()
    return value if _IMAGE_ID.fullmatch(value) else ""


def _prepare_managed_image(scratch: Path, log: _BuildLog, stop: threading.Event, deadline: float,
                           image_cache: Path | None,
                           target: EngineTarget = SUPPORTED_ENGINES[ENGINE]) -> str:
    def image_available(image_id: str) -> bool:
        return _run(["docker", "image", "inspect", "--format", "{{.Id}}", image_id],
                    log, stop, deadline) == 0

    recipe_hash = _managed_recipe(target)
    recorded = None
    if image_cache is not None:
        image_cache.mkdir(parents=True, exist_ok=True)
        if projects._is_link(image_cache):
            raise BuildError("The Docker image cache cannot be a link.")
        recorded = image_cache / f"{recipe_hash}.iid"
        cached_id = _read_image_id(recorded)
        if cached_id and image_available(cached_id):
            return cached_id

    context = scratch / "image"
    context.mkdir()
    (context / "Dockerfile").write_text(_managed_dockerfile(target), encoding="utf-8", newline="\n")
    metadata_file = scratch / "image.json"
    log.write(f"Preparing the Studio image with pinned Recoil {target.version} source and Windows compiler.\n".encode("utf-8"))
    _require(_run([
        "docker", "buildx", "build", "--platform=linux/amd64", "--load", "--tag", _managed_image(target),
        "--metadata-file", str(metadata_file), str(context),
    ], log, stop, deadline), "Preparing the Studio Docker image")
    try:
        with metadata_file.open("rb") as stream:
            metadata = json.loads(stream.read(256 * 1024))
    except (OSError, ValueError) as error:
        raise BuildError("Docker did not return the Studio build image metadata.") from error
    if not isinstance(metadata, dict):
        raise BuildError("Docker returned invalid Studio build image metadata.")
    # Docker's containerd store uses the manifest digest. The classic store uses
    # the config digest. Use an immutable identity from this build in either case.
    for field in ("containerimage.digest", "containerimage.config.digest"):
        image_id = metadata.get(field)
        if isinstance(image_id, str) and _IMAGE_ID.fullmatch(image_id) and image_available(image_id):
            break
    else:
        raise BuildError("Docker did not load the Studio build image into the local image store.")
    if recorded is not None:
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=image_cache) as temporary:
            staged = Path(temporary) / recorded.name
            staged.write_text(image_id + "\n", encoding="ascii")
            os.replace(staged, recorded)
    return image_id


def build(runtime: native_runtime.Runtime, output: Path, log: Path, *,
          stop: threading.Event, managed: bool = False, image_cache: Path | None = None,
          compiler_cache: bool = False) -> dict[str, str]:
    """Build a source-only runtime using Studio's recipe and publish a validated DLL."""
    deadline = time.monotonic() + BUILD_TIMEOUT
    _check_stop(stop, deadline)
    if runtime.recipe != RECIPE:
        raise BuildError("This native runtime does not use a Studio-supported build recipe.")
    target = resolve_engine(runtime.engine)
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
            _pack_sources(runtime, packed_sources, scratch / "unpacked", commit_time=target.commit_time)
            if managed:
                image = _prepare_managed_image(scratch, writer, stop, deadline, image_cache, target=target)
                engine_mount = []
                compile_args = ["studio-recoil", _MANAGED_ENGINE_ARCHIVE]
            else:
                _fetch_engine(packed_engine, writer, stop, deadline, target=target)
                image = COMPILER_IMAGE
                engine_mount = ["--mount", _readonly_mount(packed_engine, "/input-engine.tar")]
                compile_args = []

            _check_stop(stop, deadline)
            jobs, memory = _build_resources(_docker_capacity(), os.cpu_count())
            writer.write(b"Building BARb in an offline container.\n")
            writer.write(f"Compiling with {jobs} parallel jobs ({memory} MiB container memory limit).\n".encode("ascii"))
            cache_args = (
                [
                    "--env", f"CCACHE_MAXSIZE={COMPILER_CACHE_MAX_SIZE}",
                    "--mount", f"type=volume,source={_compiler_cache_volume(target)},target=/build/cache",
                ]
                if compiler_cache
                else ["--env", "CCACHE_DISABLE=1"]
            )
            name = "bar-ai-native-" + uuid4().hex
            result = scratch / "result.tar"
            try:
                _require(_run([
                    *_container(name, "none"), "--user=65534:65534",
                    "--read-only", f"--memory={memory}m", f"--cpus={jobs}",
                    "--tmpfs", "/build/artifacts:rw,exec,nosuid,nodev,mode=1777,size=3g",
                    "--tmpfs", "/tmp:rw,exec,nosuid,nodev,mode=1777,size=512m",
                    "--env", f"BUILD_JOBS={jobs}",
                    "--env", f"SOURCE_DATE_EPOCH={target.commit_time}",
                    *cache_args,
                    *engine_mount,
                    "--mount", _readonly_mount(packed_sources, "/input-source.tar"),
                    image, "bash", "-c", _COMPILE, *compile_args,
                ], writer, stop, deadline, capture=result,
                    capture_limit=MAX_DLL_ARCHIVE_BYTES), "Compiling the BARb target")
            finally:
                _remove_container(name, writer)
            dll, symbols = scratch / "SkirmishAI.dll", scratch / SYMBOLS
            _extract_dll(result, dll, symbols)
            native_runtime.validate_dll(dll)
            digest = native_runtime.sha256(dll)
            _check_stop(stop, deadline)
            writer.write(f"\nBuilt SkirmishAI.dll with SHA-256 {digest}.\n".encode("ascii"))
            # BAR names an installed AI folder after this hash, so a crash log leads back here.
            kept = log.with_name(f"symbols-{digest[:16]}.dll")
            os.replace(symbols, kept)
            writer.write(f"Debug symbols kept as {kept.name}.\n".encode("ascii"))
            os.link(dll, output)
    except BuildError:
        raise
    except (OSError, subprocess.SubprocessError, tarfile.TarError, UnicodeError, projects.ProjectError) as error:
        raise BuildError(f"Cannot build native runtime: {error}") from error
    return {
        "recipe": RECIPE, "engine": target.engine, "engine_revision": target.revision,
        "compiler_image": COMPILER_IMAGE, "build_type": "Release",
        "source_sha256": runtime.source_sha256, "dll_sha256": digest,
    }


def _fetch_engine(archive: Path, log: _BuildLog, stop: threading.Event, deadline: float,
                  target: EngineTarget = SUPPORTED_ENGINES[ENGINE]) -> None:
    log.write(b"Preparing the pinned Windows compiler image.\n")
    if _run(["docker", "image", "inspect", "--format", "{{.Id}}", COMPILER_IMAGE], log, stop, deadline):
        _require(_run(["docker", "pull", COMPILER_IMAGE], log, stop, deadline),
                 "Downloading the pinned Docker image")
    _check_stop(stop, deadline)
    log.write(f"Fetching the pinned Recoil {target.version} release and its submodules.\n".encode("utf-8"))
    name = "bar-ai-engine-" + uuid4().hex
    try:
        _require(_run(
            [*_container(name, "bridge"),
             "--env", f"SOURCE_DATE_EPOCH={target.commit_time}",
             "--env", f"RECOIL_VERSION={target.version}",
             COMPILER_IMAGE, "bash", "-c", _FETCH_ENGINE, "studio-recoil", target.revision],
            log, stop, deadline, capture=archive, capture_limit=MAX_ENGINE_ARCHIVE_BYTES,
        ), "Fetching the pinned Recoil sources")
    finally:
        _remove_container(name, log)
