"""Runtime attachments and background native builds for Studio."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from uuid import uuid4

from . import native_build, native_runtime, projects


def describe(project: Path, profile: Path | None) -> tuple[str, native_runtime.Runtime | None]:
    runtime = native_runtime.effective(project, profile)
    if runtime is None:
        return "stock", None
    return ("profile" if profile is not None and runtime.path.parent == profile else "project"), runtime


class RuntimeBuilds:
    def __init__(self, directory: Path, projects_root: Path, lock):
        self.directory = directory
        self.projects_root = projects_root
        self.lock = lock
        self.job = None
        self.input_fingerprint = ""
        self.output_fingerprint = ""
        self.stop = threading.Event()
        self.worker: threading.Thread | None = None

    def status(self, project: Path, profile: Path | None) -> dict:
        scope, runtime = describe(project, profile)
        profile_key = profile.name if profile is not None else ""
        relevant = self.job and self.job["project"] == project.name and (
            self.job["profile"] == profile_key or (scope == "project" and not self.job["profile"])
        )
        job = None
        if relevant:
            fingerprint = runtime.fingerprint if runtime is not None else None
            if fingerprint in {self.input_fingerprint, self.output_fingerprint}:
                job = dict(self.job)
            elif self.job["state"] == "running":
                job = {**self.job, "previous": True,
                       "message": "Building the previous attachment. Its DLL will not replace the current runtime."}
        return {"scope": scope, "runtime": runtime.summary() if runtime is not None else None,
                "build": job}

    def log_path(self, job_id: str) -> Path:
        job = self.job
        if job is None or job["id"] != job_id:
            raise projects.ProjectError("That build is no longer in Studio's build status.")
        return self.directory / job_id / "build.log"

    def start(self, project: Path, profile: Path | None, on_start, on_finish) -> None:
        if self.worker is not None and self.worker.is_alive():
            raise projects.ProjectError("A native build is already running.")
        scope, runtime = describe(project, profile)
        if runtime is None or runtime.source is None or not runtime.recipe:
            raise projects.ProjectError("Attach a source ZIP and select a supported build recipe first.")
        if runtime.dll is not None:
            raise projects.ProjectError("This runtime already has a DLL.")
        target = profile if scope == "profile" else None
        job_id = uuid4().hex
        self.directory.mkdir(parents=True, exist_ok=True)
        if projects._is_link(self.directory):
            raise projects.ProjectError("Native build storage cannot be a link.")
        run = self.directory / job_id
        run.mkdir()
        log = run / "build.log"
        log.touch()
        stop = threading.Event()
        self.stop = stop
        self.input_fingerprint = runtime.fingerprint
        self.output_fingerprint = ""
        self.job = {"id": job_id, "project": project.name, "profile": target.name if target else "",
                    "state": "running", "message": "Building with the managed Recoil Docker recipe."}
        if not on_start():
            self.job.update(state="failed", message="Studio is shutting down.")
            raise projects.ProjectError(self.job["message"])
        self.worker = threading.Thread(
            target=self._run, args=(project.name, target.name if target else "", runtime, run, stop, on_finish),
            name=f"studio-native-build-{job_id[:8]}", daemon=True,
        )
        try:
            self.worker.start()
        except RuntimeError:
            self.job.update(state="failed", message="Could not start the native build.")
            on_finish()
            raise

    def cancel(self, job_id: str) -> dict:
        if self.job is None or self.job["id"] != job_id or self.job["state"] != "running":
            raise projects.ProjectError("That native build is no longer running.")
        self.stop.set()
        self.job["message"] = "Cancelling the native build."
        return dict(self.job)

    def cancel_for(self, project_key: str, profile_key: str | None = None) -> None:
        if (self.job and self.job["state"] == "running" and self.job["project"] == project_key
                and (profile_key is None or self.job["profile"] == profile_key)):
            self.cancel(self.job["id"])

    def shutdown(self) -> bool:
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker is not None:
            worker.join(timeout=35)
        return worker is None or not worker.is_alive()

    def _run(self, project_key, profile_key, original, run, stop, on_finish) -> None:
        state, message = "failed", "Native build failed."
        try:
            with tempfile.TemporaryDirectory(prefix=".staging-", dir=run) as temporary:
                scratch = Path(temporary)
                with self.lock:
                    project, profile = self._current(project_key, profile_key)
                    runtime = self._current_attachment(project, profile, original)
                    snapshot = scratch / "runtime"
                    native_runtime.copy_bundle(runtime, snapshot)
                    runtime = native_runtime.read(snapshot)
                    if runtime.fingerprint != original.fingerprint:
                        raise projects.ProjectError("The native runtime changed before the build started.")
                output = scratch / "built.dll"
                receipt = native_build.build(runtime, output, run / "build.log", stop=stop)
                with self.lock:
                    if stop.is_set():
                        raise native_build.BuildCancelled("Native build cancelled.")
                    project, profile = self._current(project_key, profile_key)
                    self._current_attachment(project, profile, original)
                    bundle = native_runtime.create_bundle(
                        scratch / "completed", engine=runtime.engine, recipe=runtime.recipe, dll=output,
                        source=runtime.source, source_url=runtime.source_url, source_revision=runtime.source_revision,
                        build=receipt,
                    )
                    native_runtime.set_runtime(project, profile, bundle.path)
                    self.output_fingerprint = bundle.fingerprint
                state, message = "completed", "DLL built and saved. Install the AI to use it in a match."
        except native_build.BuildCancelled as error:
            state, message = "cancelled", str(error)
        except (OSError, ValueError, projects.ProjectError) as error:
            message = str(error)
        finally:
            with self.lock:
                self.job.update(state=state, message=message[:1000])
            on_finish()

    def _current(self, project_key: str, profile_key: str) -> tuple[Path, Path | None]:
        project = projects.project_path(self.projects_root, project_key)
        return project, projects._profile_path(project, profile_key) if profile_key else None

    @staticmethod
    def _current_attachment(project, profile, original) -> native_runtime.Runtime:
        _, current = describe(project, profile)
        if current is None or current.path != original.path or current.fingerprint != original.fingerprint:
            raise projects.ProjectError("The native runtime changed during the build. Build the current source again.")
        return current
