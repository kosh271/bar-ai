"""Runtime attachments and background native builds for Studio."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from uuid import uuid4

from . import cpp_workspace, native_build, native_runtime, projects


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
        self.cpp_jobs: dict[str, dict] = {}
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
        self.get_job(job_id)
        return self.directory / job_id / "build.log"

    def get_job(self, job_id: str) -> dict:
        job = self.cpp_jobs.get(job_id)
        if job is None and self.job and self.job["id"] == job_id:
            job = self.job
        if job is None:
            raise projects.ProjectError("That build is no longer in Studio's build status.")
        return job

    def cpp_job(self, project: str, profile: str, *, selected: bool) -> dict | None:
        job = self.job
        if (not selected and job and job.get("cpp") and job["project"] == project and job["state"] == "running"):
            return job
        return next((job for job in reversed(self.cpp_jobs.values())
                     if (job["project"], job["profile"]) == (project, profile)), None)

    def start(self, project: Path, profile: Path | None, on_start, on_finish) -> None:
        if self.worker is not None and self.worker.is_alive():
            raise projects.ProjectError("A native build is already running.")
        scope, runtime = describe(project, profile)
        if runtime is None or runtime.source is None or not runtime.recipe:
            raise projects.ProjectError("Attach a source ZIP and select a supported build recipe first.")
        if runtime.dll is not None:
            raise projects.ProjectError("This runtime already has a DLL.")
        target = profile if scope == "profile" else None
        self._launch(project, target, runtime, on_start, on_finish)

    def start_cpp(self, project: Path, profile: Path, on_start, on_finish, *, restart: str = "",
                  selected: bool = False) -> None:
        previous = self.job
        if restart and (not previous or previous["id"] != restart or previous["project"] != project.name
                        or not previous.get("cpp") or previous.get("restarting")
                        or (selected and previous["profile"] != profile.name)):
            raise projects.ProjectError("The running build changed. Refresh its status before restarting.")
        if previous and previous["state"] == "running" and not restart:
            raise projects.ProjectError("A native build is already running.")
        cpp_workspace.source_files(profile / cpp_workspace.DIRECTORY)
        self._launch(project, profile, native_runtime.attached(project), on_start, on_finish, cpp=True)

    def _launch(self, project, profile, runtime, on_start, on_finish, *, cpp=False) -> None:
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
        message = "Cancelling the previous compilation before restarting." if restarting else (
            "Building with the managed Recoil Docker recipe."
        )
        job = {"id": job_id, "project": project.name, "profile": profile.name if profile else "",
               "state": "running", "message": message}
        if cpp:
            job.update(cpp=True, restarting=restarting)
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

    def _run(self, job, original, run, stop, on_finish, previous) -> None:
        project_key, profile_key = job["project"], job["profile"]
        cpp = job.get("cpp", False)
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
                        job.update(restarting=False, message="Building with the managed Recoil Docker recipe.")
                    project, profile = self._current(project_key, profile_key)
                    runtime = self._current_attachment(project, None if cpp else profile, original)
                    snapshot = scratch / "runtime"
                    if cpp:
                        archive = scratch / "source.zip"
                        contents = cpp_workspace.capture(profile)
                        source_url, source_revision = cpp_workspace.source_provenance(profile)
                    else:
                        native_runtime.copy_bundle(runtime, snapshot)
                        runtime = native_runtime.read(snapshot)
                        if runtime.fingerprint != original.fingerprint:
                            raise projects.ProjectError("The native runtime changed before the build started.")
                if cpp:
                    cpp_workspace.write_snapshot(contents, archive)
                    del contents
                    runtime = native_runtime.create_bundle(
                        snapshot, engine=native_build.ENGINE, recipe=native_build.RECIPE, source=archive,
                        source_url=source_url, source_revision=source_revision,
                    )
                output = scratch / "built.dll"
                options = {"managed": True, "image_cache": self.directory / "images"} if cpp else {}
                receipt = native_build.build(runtime, output, run / "build.log", stop=stop, **options)
                if cpp:
                    receipt.update(source_kind=native_runtime.CPP_SOURCE_KIND, source_profile=profile_key)
                with self.lock:
                    if stop.is_set():
                        raise native_build.BuildCancelled("Native build cancelled.")
                    project, profile = self._current(project_key, profile_key)
                    target = None if cpp else profile
                    self._current_attachment(project, target, original)
                    bundle = native_runtime.create_bundle(
                        scratch / "completed", engine=runtime.engine, recipe=runtime.recipe, dll=output,
                        source=runtime.source, source_url=runtime.source_url, source_revision=runtime.source_revision,
                        build=receipt,
                    )
                    native_runtime.set_runtime(project, target, bundle.path)
                    self.output_fingerprint = bundle.fingerprint
                state, message = "completed", "DLL built and saved. Install the AI to use it in a match."
        except native_build.BuildCancelled as error:
            state, message = "cancelled", str(error)
        except (OSError, ValueError, projects.ProjectError) as error:
            message = str(error)
        finally:
            with self.lock:
                job.update(state=state, message=message[:1000])
            on_finish()

    def _current(self, project_key: str, profile_key: str) -> tuple[Path, Path | None]:
        project = projects.project_path(self.projects_root, project_key)
        return project, projects._profile_path(project, profile_key) if profile_key else None

    @staticmethod
    def _current_attachment(project, profile, original) -> native_runtime.Runtime | None:
        _, current = describe(project, profile)
        if current != original:
            raise projects.ProjectError("The native runtime changed during the build. Build the current source again.")
        return current
