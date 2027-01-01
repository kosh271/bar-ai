"""Studio's local Cargo build recipe for Windows x64 Rust AIs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

from . import native_build, native_runtime, projects


ENGINE = native_build.ENGINE
ENGINE_REVISION = native_build.ENGINE_REVISION
RECIPE = native_runtime.RUST_WINDOWS_X64
BUILD_TIMEOUT = native_build.BUILD_TIMEOUT
MAX_CARGO_JSON_BYTES = 16 * 1024 * 1024
RUST_INSTALL_URL = "https://www.rust-lang.org/tools/install"
SDK_CRATE = Path(__file__).with_name("templates") / "recoil-ai-sdk"
_WINDOWS_TARGETS = ("x86_64-pc-windows-msvc", "x86_64-pc-windows-gnullvm", "x86_64-pc-windows-gnu")
_DEFAULT_CARGO_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SDK_INLINE_RE = re.compile(
    r'(?m)^([ \t]*recoil_ai_sdk[ \t]*=[ \t]*\{[^}\r\n]*?\bpath[ \t]*=[ \t]*")([^"\r\n]*)("[^}\r\n]*\})'
)


def _probe(args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=15,
        check=False,
        errors="replace",
        env=env,
        creationflags=_DEFAULT_CARGO_FLAGS,
    )


def _sanitized_windows_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip PATH entries containing non-MSVC `link.exe` (e.g. MSYS2/Git usr/bin) on Windows."""
    env = dict(os.environ if base_env is None else base_env)
    if os.name != "nt":
        return env
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    raw_path = env.get(path_key, "")
    if not raw_path:
        return env
    kept: list[str] = []
    for entry in raw_path.split(os.pathsep):
        cleaned = entry.strip()
        if not cleaned:
            continue
        candidate = Path(cleaned) / "link.exe"
        if candidate.is_file():
            normalized = cleaned.replace("/", "\\").casefold()
            # Keep genuine Visual Studio / MSVC / Windows SDK directories; drop POSIX usr/bin shims.
            if "\\usr\\bin" in normalized or "\\msys" in normalized or "\\cygwin" in normalized or "\\gnuwin32" in normalized:
                continue
        kept.append(cleaned)
    env[path_key] = os.pathsep.join(kept)
    return env


def _target_ready(target: str) -> bool:
    try:
        probe = _probe(["rustc", "--print", "target-libdir", "--target", target])
    except (OSError, subprocess.TimeoutExpired):
        return False
    libdir = probe.stdout.strip()
    return probe.returncode == 0 and bool(libdir) and Path(libdir).is_dir()


def _msvc_linker_ready(env: dict[str, str] | None = None) -> bool:
    sanitized = _sanitized_windows_env(env)
    path_key = next((key for key in sanitized if key.upper() == "PATH"), "PATH")
    if shutil.which("link.exe", path=sanitized.get(path_key)):
        return True
    if os.name != "nt":
        return False
    for root_var in ("ProgramFiles", "ProgramFiles(x86)"):
        root = sanitized.get(root_var) or os.environ.get(root_var)
        if not root:
            continue
        vs_root = Path(root) / "Microsoft Visual Studio"
        if not vs_root.is_dir():
            continue
        for candidate in vs_root.glob("*/*/VC/Tools/MSVC/*/bin/Hostx64/x64/link.exe"):
            if candidate.is_file() and not projects._is_link(candidate):
                return True
    return False


def _parse_host(verbose_version: str) -> str:
    for line in verbose_version.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    return ""


def _parse_rustc_version(verbose_version: str) -> str:
    first = next((line.strip() for line in verbose_version.splitlines() if line.strip()), "")
    return first


def prerequisites() -> dict:
    result = {
        "ready": False,
        "legacy_ready": False,
        "engine": ENGINE,
        "supported_engines": list(native_build.supported_engines()),
        "toolchain": "rust",
        "install_url": RUST_INSTALL_URL,
        "install_command": "winget install --id Rustlang.Rustup --exact" if os.name == "nt" else "",
    }
    if shutil.which("cargo") is None or shutil.which("rustc") is None:
        return {**result, "message": "Install Rust (rustup/cargo) to generate Rust DLLs."}
    try:
        rustc_probe = _probe(["rustc", "-vV"])
        cargo_probe = _probe(["cargo", "--version"])
    except (OSError, subprocess.TimeoutExpired):
        return {**result, "message": "Rust is installed, but Studio could not run rustc or cargo."}
    if rustc_probe.returncode or cargo_probe.returncode:
        return {**result, "message": "Rust is installed, but Studio could not probe rustc or cargo."}
    host = _parse_host(rustc_probe.stdout)
    rustc_version = _parse_rustc_version(rustc_probe.stdout)
    override = os.environ.get("BAR_AI_RUST_TARGET", "").strip()
    if override:
        if override not in _WINDOWS_TARGETS:
            return {**result, "message": f"Unsupported BAR_AI_RUST_TARGET: {override}."}
        if override == "x86_64-pc-windows-msvc" and not _msvc_linker_ready():
            return {
                **result,
                "message": (
                    "BAR_AI_RUST_TARGET is x86_64-pc-windows-msvc, "
                    "but Visual Studio C++ Build Tools (link.exe) were not found."
                ),
            }
        if override != host and not _target_ready(override):
            return {
                **result,
                "message": f"Install Rust target {override} (rustup target add {override}).",
            }
        target = override
        cross_target = "" if override == host else override
    elif host == "x86_64-pc-windows-msvc":
        if _msvc_linker_ready():
            target = host
            cross_target = ""
        else:
            fallback = next(
                (c for c in ("x86_64-pc-windows-gnullvm", "x86_64-pc-windows-gnu") if _target_ready(c)),
                "",
            )
            if not fallback:
                return {
                    **result,
                    "message": (
                        "Install Visual Studio C++ Build Tools (link.exe) or add a GNU target "
                        "(rustup target add x86_64-pc-windows-gnullvm)."
                    ),
                }
            target = fallback
            cross_target = fallback
    elif host in ("x86_64-pc-windows-gnullvm", "x86_64-pc-windows-gnu"):
        target = host
        cross_target = ""
    else:
        available = next(
            (c for c in ("x86_64-pc-windows-gnullvm", "x86_64-pc-windows-gnu", "x86_64-pc-windows-msvc")
             if _target_ready(c)),
            "",
        )
        if not available:
            return {
                **result,
                "message": (
                    "Install a Windows x64 Rust target "
                    "(for example: rustup target add x86_64-pc-windows-gnullvm)."
                ),
            }
        target = available
        cross_target = available
    detail = f", target {cross_target}" if cross_target else ""
    return {
        **result,
        "ready": True,
        "legacy_ready": True,
        "target": target,
        "cross_target": cross_target,
        "rustc_version": rustc_version,
        "message": f"Rust ready ({rustc_version or target}{detail}).",
    }


def _rewrite_sdk_dependency(manifest: Path, sdk_dir: Path) -> None:
    text = manifest.read_text(encoding="utf-8")
    if not _SDK_INLINE_RE.search(text):
        return
    if projects._is_link(sdk_dir) or not (sdk_dir / "Cargo.toml").is_file():
        raise native_build.BuildError("Studio's built-in recoil_ai_sdk crate is missing.")
    resolved = sdk_dir.resolve().as_posix()
    updated = _SDK_INLINE_RE.sub(lambda match: f"{match.group(1)}{resolved}{match.group(3)}", text)
    if updated != text:
        with manifest.open("w", encoding="utf-8", newline="") as out:
            out.write(updated)


def _sync_crate(source: Path, destination: Path) -> Path:
    if projects._is_link(destination) or (destination.exists() and not destination.is_dir()):
        raise native_build.BuildError("The Rust staging directory must be a regular directory.")
    destination.mkdir(parents=True, exist_ok=True)
    resolved_dest = destination.resolve()

    src_files: dict[str, Path] = {}
    src_dirs: set[str] = set()
    for root, dirs, names in os.walk(source):
        parent = Path(root)
        for d in dirs:
            p = parent / d
            if projects._is_link(p):
                raise native_build.BuildError("Staged Rust sources cannot contain links.")
            src_dirs.add(p.relative_to(source).as_posix())
        for name in names:
            p = parent / name
            if projects._is_link(p):
                raise native_build.BuildError("Staged Rust sources cannot contain links.")
            src_files[p.relative_to(source).as_posix()] = p

    for root, dirs, names in os.walk(resolved_dest, topdown=False):
        parent = Path(root)
        for name in names:
            p = parent / name
            if projects._is_link(p):
                raise native_build.BuildError("The Rust staging directory cannot contain links.")
            rel = p.relative_to(resolved_dest).as_posix()
            if rel not in src_files:
                p.unlink()
        for d in dirs:
            p = parent / d
            if projects._is_link(p):
                raise native_build.BuildError("The Rust staging directory cannot contain links.")
            rel = p.relative_to(resolved_dest).as_posix()
            if rel not in src_dirs and not any(p.iterdir()):
                p.rmdir()

    for rel, src_path in src_files.items():
        dst_path = resolved_dest / rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        data = src_path.read_bytes()
        if not dst_path.is_file() or dst_path.read_bytes() != data:
            dst_path.write_bytes(data)

    return resolved_dest


def _unpack_crate(runtime: native_runtime.Runtime, extracted: Path) -> Path:
    source = runtime.source
    if source is None:
        raise native_build.BuildError("Attach a native source ZIP before building.")
    copy = extracted.parent / "build-source.zip"
    if projects._is_link(source):
        raise native_build.BuildError("The native source ZIP cannot be a link.")
    with source.open("rb") as supplied, copy.open("xb") as snapshot:
        for chunk in iter(lambda: supplied.read(1024 * 1024), b""):
            if snapshot.tell() + len(chunk) > native_runtime.MAX_SOURCE_BYTES:
                raise native_build.BuildError("The native source ZIP exceeds its size limit.")
            snapshot.write(chunk)
    if native_runtime.sha256(copy) != runtime.source_sha256:
        raise native_build.BuildError("The native source ZIP changed. Attach it again before building.")
    extracted.mkdir()
    native_runtime.extract_source(copy, extracted)
    possible = [extracted, *(path for path in extracted.iterdir() if path.is_dir())]
    candidates = [
        path for path in possible
        if (path / "Cargo.toml").is_file() and (path / "src").is_dir()
    ]
    if len(candidates) != 1:
        raise native_build.BuildError("The source ZIP needs one Rust crate with Cargo.toml and src.")
    return candidates[0]


def _extract_cdylib_dll(cargo_json: Path, target_dir: Path) -> Path:
    resolved_target = target_dir.resolve()
    candidates: list[Path] = []
    try:
        lines = cargo_json.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as error:
        raise native_build.BuildError(f"Could not read Cargo build metadata: {error}") from error
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("reason") != "compiler-artifact":
            continue
        target = event.get("target")
        crate_types = target.get("crate_types") if isinstance(target, dict) else None
        if not isinstance(crate_types, list) or "cdylib" not in crate_types:
            continue
        filenames = event.get("filenames")
        if not isinstance(filenames, list):
            continue
        for item in filenames:
            if isinstance(item, str) and item.lower().endswith(".dll"):
                candidates.append(Path(item))
    unique = list(dict.fromkeys(candidates))
    if len(unique) != 1:
        raise native_build.BuildError("Cargo build must produce one cdylib SkirmishAI DLL.")
    dll = unique[0]
    if projects._is_link(dll) or not dll.is_file():
        raise native_build.BuildError("Cargo did not produce a regular DLL file.")
    resolved_dll = dll.resolve()
    if not resolved_dll.is_relative_to(resolved_target):
        raise native_build.BuildError("Cargo produced a DLL outside its target directory.")
    return resolved_dll


def build(
    runtime: native_runtime.Runtime,
    output: Path,
    log: Path,
    *,
    stop: threading.Event,
    target_cache: Path | None = None,
    stage_dir: Path | None = None,
    cargo_home: Path | None = None,
    offline: bool = False,
    fast: bool = False,
) -> dict[str, str]:
    """Build a Rust SkirmishAI source bundle using local Cargo and publish a validated DLL."""
    deadline = time.monotonic() + BUILD_TIMEOUT
    native_build._check_stop(stop, deadline)
    if runtime.recipe != RECIPE:
        raise native_build.BuildError("This native runtime does not use Studio's Rust build recipe.")
    target = native_build.resolve_engine(runtime.engine)
    if runtime.dll is not None:
        raise native_build.BuildError("This runtime already supplies a DLL.")
    if os.path.lexists(output):
        raise native_build.BuildError("The DLL staging output already exists.")
    info = prerequisites()
    if not info["ready"]:
        raise native_build.BuildError(info["message"])
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        with (tempfile.TemporaryDirectory(prefix=".rust-build-", dir=output.parent) as temporary,
              log.open("wb") as log_file):
            scratch = Path(temporary)
            writer = native_build._BuildLog(log_file)
            crate = _unpack_crate(runtime, scratch / "unpacked")
            _rewrite_sdk_dependency(crate / "Cargo.toml", SDK_CRATE)
            if stage_dir is not None:
                crate = _sync_crate(crate, stage_dir)
            if target_cache is not None:
                target_cache.mkdir(parents=True, exist_ok=True)
                if projects._is_link(target_cache):
                    raise native_build.BuildError("The Rust target cache cannot be a link.")
                target_dir = target_cache.resolve()
            else:
                target_dir = (scratch / "target").resolve()
                target_dir.mkdir()
            env = _sanitized_windows_env()
            env["CARGO_TARGET_DIR"] = str(target_dir)
            if cargo_home is not None:
                cargo_home.mkdir(parents=True, exist_ok=True)
                if projects._is_link(cargo_home):
                    raise native_build.BuildError("The Cargo home directory cannot be a link.")
                env["CARGO_HOME"] = str(cargo_home.resolve())
            command = [
                "cargo", "build", "--release",
                "--manifest-path", str(crate / "Cargo.toml"),
                "--message-format=json-render-diagnostics",
            ]
            if fast:
                command.extend([
                    "--config", "profile.release.lto=false",
                    "--config", "profile.release.codegen-units=16",
                    "--config", "profile.release.opt-level=2",
                ])
            if (crate / "Cargo.lock").is_file():
                command.append("--locked")
            if (crate / "vendor").is_dir():
                command.extend([
                    "--offline",
                    "--config", 'source.crates-io.replace-with="vendored-sources"',
                    "--config", 'source.vendored-sources.directory="vendor"',
                ])
            elif offline:
                command.append("--offline")
            if info.get("cross_target"):
                command.extend(["--target", info["cross_target"]])
            label = "Rust AI (fast: opt-level=2, no LTO)" if fast else "Rust AI"
            writer.write(f"Building {label} with {info.get('rustc_version') or 'local cargo'}.\n".encode("utf-8"))
            cargo_json = scratch / "cargo.jsonl"
            native_build._require(
                native_build._run(
                    command, writer, stop, deadline,
                    capture=cargo_json, capture_limit=MAX_CARGO_JSON_BYTES,
                    env=env, cwd=crate,
                ),
                "Compiling the Rust AI target",
            )
            built_dll = _extract_cdylib_dll(cargo_json, target_dir)
            staged_dll = scratch / "SkirmishAI.dll"
            shutil.copyfile(built_dll, staged_dll)
            native_runtime.validate_dll(staged_dll)
            digest = native_runtime.sha256(staged_dll)
            native_build._check_stop(stop, deadline)
            writer.write(f"\nBuilt SkirmishAI.dll with SHA-256 {digest}.\n".encode("ascii"))
            staged_dll.rename(output)
    except native_build.BuildError:
        raise
    except (OSError, subprocess.SubprocessError, projects.ProjectError) as error:
        raise native_build.BuildError(f"Cannot build Rust runtime: {error}") from error
    return {
        "recipe": RECIPE,
        "engine": target.engine,
        "engine_revision": target.revision,
        "compiler_image": f"local:{info.get('rustc_version') or info.get('target') or 'cargo'}",
        "build_type": "ReleaseFast" if fast else "Release",
        "source_sha256": runtime.source_sha256,
        "dll_sha256": digest,
    }
