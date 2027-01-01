"""Runtime attachments and background native builds for Studio."""

from __future__ import annotations

import os
import re
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

from . import cpp_workspace, native_build, native_runtime, projects, rust_build, rust_workspace

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_NINJA_PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\]\s*(.+)$")
_PROGRESS_TAIL_BYTES = 8192


def parse_build_progress(tail: str) -> dict | None:
    """Extract the latest output line and optional [current/total] progress from a build log tail."""
    cleaned = _ANSI_CSI_RE.sub("", tail)
    lines = [line.strip() for line in re.split(r"\r\n|\n|\r", cleaned)]
    lines = [line for line in lines if line]
    if not lines:
        return None
    detail = lines[-1][:160]
    for line in reversed(lines):
        match = _NINJA_PROGRESS_RE.match(line)
        if not match:
            continue
        current = int(match.group(1))
        total = int(match.group(2))
        if total > 0 and 0 <= current <= total:
            return {"current": current, "total": total, "detail": detail}
    return {"detail": detail}


def describe(project: Path) -> tuple[str, native_runtime.Runtime | None]:
    runtime = native_runtime.attached(project)
    if runtime is None:
        return "stock", None
    return "project", runtime


class RuntimeBuilds:
    def __init__(self, directory: Path, projects_root: Path, lock):
        self.directory = directory
        self.projects_root = projects_root
        self.lock = lock
        self.job = None
        self.cpp_jobs: dict[str, dict] = {}
        self.input_fingerprint = ""
        self.output_fingerprint = ""
        self.stop = threading.Event()
        self.worker: threading.Thread | None = None
        self.timings: dict[str, tuple[float, float | None]] = {}

    def _read_progress(self, job_id: str) -> dict | None:
        if not job_id or projects._is_link(self.directory):
            return None
        run_dir = self.directory / job_id
        if run_dir.parent != self.directory or projects._is_link(run_dir):
            return None
        log_path = run_dir / "build.log"
        if projects._is_link(log_path) or not log_path.is_file():
            return None
        try:
            with log_path.open("rb") as stream:
                size = stream.seek(0, os.SEEK_END)
                stream.seek(max(0, size - _PROGRESS_TAIL_BYTES))
                data = stream.read(_PROGRESS_TAIL_BYTES)
        except OSError:
            return None
        return parse_build_progress(data.decode("utf-8", errors="replace"))

    def describe_job(self, job: dict, *, include_progress: bool = True) -> dict:
        snapshot = dict(job)
        job_id = snapshot.get("id")
        timing = self.timings.get(job_id) if isinstance(job_id, str) else None
        if timing is not None:
            started, finished = timing
            elapsed = max(0.0, (finished if finished is not None else time.monotonic()) - started)
            snapshot["elapsed_seconds"] = round(elapsed, 1)
        if include_progress and snapshot.get("state") == "running" and isinstance(job_id, str):
            progress = self._read_progress(job_id)
            if progress:
                snapshot["progress"] = progress
        return snapshot

    def job_status(self, job_id: str) -> dict:
        return self.describe_job(self.get_job(job_id))

    def status(self, project: Path) -> dict:
        scope, runtime = describe(project)
        relevant = self.job and self.job["project"] == project.name
        job = None
        if relevant:
            fingerprint = runtime.fingerprint if runtime is not None else None
            if fingerprint in {self.input_fingerprint, self.output_fingerprint}:
                job = self.describe_job(self.job)
            elif self.job["state"] == "running":
                job = self.describe_job({
                    **self.job,
                    "previous": True,
                    "message": "Building the previous attachment. Its DLL will not replace the current runtime.",
                })
        return {"scope": scope, "runtime": runtime.summary() if runtime is not None else None,
                "build": job}

    def log_path(self, job_id: str) -> Path:
        self.get_job(job_id)
        return self.directory / job_id / "build.log"

    def get_job(self, job_id: str) -> dict:
        job = self.cpp_jobs.get(job_id)
        if job is None and self.job and self.job["id"] == job_id:
            job = self.job
        if job is None:
            raise projects.ProjectError("That build is no longer in Studio's build status.")
        return job

    def cpp_job(self, project: str) -> dict | None:
        job = self.job
        if job and job.get("cpp") and job["project"] == project and job["state"] == "running":
            return job
        return next((job for job in reversed(self.cpp_jobs.values()) if job["project"] == project), None)

    def start(self, project: Path, on_start, on_finish) -> None:
        if self.worker is not None and self.worker.is_alive():
            raise projects.ProjectError("A native build is already running.")
        _scope, runtime = describe(project)
        if runtime is None or runtime.source is None or not runtime.recipe:
            raise projects.ProjectError("Attach a source ZIP and select a supported build recipe first.")
        if runtime.dll is not None:
            raise projects.ProjectError("This runtime already has a DLL.")
        self._launch(project, runtime, on_start, on_finish)

    def start_cpp(self, project: Path, on_start, on_finish, *, restart: str = "", fast: bool = False,
                  engine: str = "") -> None:
        previous = self.job
        if restart and (not previous or previous["id"] != restart or previous["project"] != project.name
                        or not previous.get("cpp") or previous.get("restarting")):
            raise projects.ProjectError("The running build changed. Refresh its status before restarting.")
        if previous and previous["state"] == "running" and not restart:
            raise projects.ProjectError("A native build is already running.")
        target = native_build.resolve_engine(engine)
        has_cpp = cpp_workspace.enabled(project)
        has_rust = rust_workspace.enabled(project)
        if has_cpp and has_rust:
            raise projects.ProjectError("An AI project cannot contain both cpp and rust source folders.")
        language = "rust" if has_rust else "cpp"
        if language == "rust":
            rust_workspace.source_files(project / rust_workspace.DIRECTORY)
        else:
            cpp_workspace.source_files(project / cpp_workspace.DIRECTORY)
        self._launch(project, native_runtime.attached(project), on_start, on_finish,
                     cpp=True, language=language, fast=fast, engine=target.engine)

    def _launch(self, project, runtime, on_start, on_finish, *, cpp=False, language="cpp", fast=False,
                engine: str = "") -> None:
        job_id = uuid4().hex
        self.directory.mkdir(parents=True, exist_ok=True)
        if projects._is_link(self.directory):
            raise projects.ProjectError("Native build storage cannot be a link.")
        run = self.directory / job_id
        run.mkdir()
        log = run / "build.log"
        log.touch()
        stop = threading.Event()
        if not on_start():
            raise projects.ProjectError("Studio is shutting down.")
        previous, previous_stop = self.worker, self.stop
        restarting = bool(self.job and self.job["state"] == "running")
        if restarting:
            message = "Cancelling the previous compilation before restarting."
        elif cpp and language == "rust":
            message = "Building Rust AI with local Cargo toolchain."
        else:
            message = "Building with the managed Recoil Docker recipe."
        job = {"id": job_id, "project": project.name, "state": "running", "message": message}
        if cpp:
            job.update(cpp=True, restarting=restarting, language=language)
            if engine:
                job["engine"] = engine
            if language == "rust" and fast:
                job["fast"] = True
        worker = threading.Thread(
            target=self._run, args=(job, runtime, run, stop, on_finish, previous),
            name=f"studio-native-build-{job_id[:8]}", daemon=True,
        )
        try:
            worker.start()
        except RuntimeError:
            on_finish()
            raise
        self.worker, self.stop, self.job = worker, stop, job
        self.timings[job_id] = (time.monotonic(), None)
        if len(self.timings) > 64:
            del self.timings[next(iter(self.timings))]
        if cpp:
            self.cpp_jobs[job_id] = job
            if len(self.cpp_jobs) > 32:
                del self.cpp_jobs[next(iter(self.cpp_jobs))]
        self.input_fingerprint = runtime.fingerprint if runtime is not None else None
        self.output_fingerprint = ""
        if restarting:
            previous_stop.set()

    def cancel(self, job_id: str) -> dict:
        if self.job is None or self.job["id"] != job_id or self.job["state"] != "running":
            raise projects.ProjectError("That native build is no longer running.")
        self.stop.set()
        self.job["message"] = "Cancelling the native build."
        return self.describe_job(self.job)

    def cancel_for(self, project_key: str) -> None:
        if self.job and self.job["state"] == "running" and self.job["project"] == project_key:
            self.cancel(self.job["id"])

    def shutdown(self) -> bool:
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker is not None:
            worker.join(timeout=35)
        return worker is None or not worker.is_alive()

    def _run(self, job, original, run, stop, on_finish, previous) -> None:
        project_key = job["project"]
        cpp = job.get("cpp", False)
        language = job.get("language", "cpp")
        state, message = "failed", "Native build failed."
        try:
            if previous is not None:
                previous.join()
            with tempfile.TemporaryDirectory(prefix=".staging-", dir=run) as temporary:
                scratch = Path(temporary)
                with self.lock:
                    if stop.is_set():
                        raise native_build.BuildCancelled("Native build cancelled.")
                    if cpp:
                        build_msg = ("Building Rust AI with local Cargo toolchain." if language == "rust"
                                     else "Building with the managed Recoil Docker recipe.")
                        job.update(restarting=False, message=build_msg)
                    project = projects.project_path(self.projects_root, project_key)
                    runtime = self._current_attachment(project, original)
                    snapshot = scratch / "runtime"
                    if cpp:
                        archive = scratch / "source.zip"
                        if language == "rust":
                            contents = rust_workspace.capture(project)
                            source_url, source_revision = rust_workspace.source_provenance(project)
                        else:
                            contents = cpp_workspace.capture(project)
                            source_url, source_revision = cpp_workspace.source_provenance(project)
                    else:
                        native_runtime.copy_bundle(runtime, snapshot)
                        runtime = native_runtime.read(snapshot)
                        if runtime.fingerprint != original.fingerprint:
                            raise projects.ProjectError("The native runtime changed before the build started.")
                if cpp:
                    if language == "rust":
                        rust_workspace.write_snapshot(contents, archive)
                        recipe = rust_build.RECIPE
                        engine = job.get("engine") or rust_build.ENGINE
                    else:
                        cpp_workspace.write_snapshot(contents, archive)
                        recipe = native_build.RECIPE
                        engine = job.get("engine") or native_build.ENGINE
                    del contents
                    runtime = native_runtime.create_bundle(
                        snapshot, engine=engine, recipe=recipe, source=archive,
                        source_url=source_url, source_revision=source_revision,
                    )
                output = scratch / "built.dll"
                if (cpp and language == "rust") or runtime.recipe == native_runtime.RUST_WINDOWS_X64:
                    fast = bool(job.get("fast", False))
                    cache_name = "shared-fast" if fast else "shared"
                    receipt = rust_build.build(
                        runtime, output, run / "build.log", stop=stop,
                        target_cache=(self.directory / "rust-target" / cache_name) if cpp else None,
                        stage_dir=(self.directory / "rust-stage" / project_key) if cpp else None,
                        fast=fast,
                    )
                else:
                    options = {"managed": True, "image_cache": self.directory / "images", "compiler_cache": True} if cpp else {}
                    receipt = native_build.build(runtime, output, run / "build.log", stop=stop, **options)
                if cpp:
                    source_kind = native_runtime.RUST_SOURCE_KIND if language == "rust" else native_runtime.CPP_SOURCE_KIND
                    receipt.update(source_kind=source_kind)
                with self.lock:
                    if stop.is_set():
                        raise native_build.BuildCancelled("Native build cancelled.")
                    project = projects.project_path(self.projects_root, project_key)
                    self._current_attachment(project, original)
                    bundle = native_runtime.create_bundle(
                        scratch / "completed", engine=runtime.engine, recipe=runtime.recipe, dll=output,
                        source=runtime.source, source_url=runtime.source_url, source_revision=runtime.source_revision,
                        build=receipt,
                    )
                    native_runtime.set_runtime(project, bundle.path)
                    self.output_fingerprint = bundle.fingerprint
                state, message = "completed", "DLL built and saved. Install the AI to use it in a match."
        except native_build.BuildCancelled as error:
            state, message = "cancelled", str(error)
        except (OSError, ValueError, projects.ProjectError) as error:
            message = str(error)
        finally:
            with self.lock:
                job.update(state=state, message=message[:1000])
                timing = self.timings.get(job["id"])
                if timing is not None:
                    self.timings[job["id"]] = (timing[0], time.monotonic())
            on_finish()

    @staticmethod
    def _current_attachment(project, original) -> native_runtime.Runtime | None:
        _, current = describe(project)
        if current != original:
            raise projects.ProjectError("The native runtime changed during the build. Build the current source again.")
        return current
