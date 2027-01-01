import gzip
import hashlib
import io
import json
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from contextlib import nullcontext, redirect_stderr
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from app.game_sources import GameSource
from app.projects import create_project
from app.settings import Settings, save_settings
from app.studio_server import StudioServer
from app.studio_matches import MatchService
from app.studio_storage import operation_lease


TEST_DIR = Path(__file__).resolve().parent


class StudioServerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        stock = root / "stock"
        (stock / "config" / "hard").mkdir(parents=True)
        (stock / "script" / "hard").mkdir(parents=True)
        (stock / "config" / "hard" / "settings.json").write_bytes(b'{\r\n  "name": "\xc3\xa9"\r\n}\r\n')
        (stock / "script" / "hard" / "init.as").write_text("init", encoding="utf-8")
        (stock / "script" / "hard" / "main.as").write_text("main", encoding="utf-8")
        self.projects = root / "projects"
        create_project(self.projects, "Example AI", stock)
        self.settings = root / "settings.json"
        self.studio = root / "studio"
        self.studio.mkdir()
        (self.studio / "index.html").write_text("editor", encoding="utf-8")
        self.server = StudioServer(
            ("127.0.0.1", 0),
            projects_root=self.projects,
            settings_path=self.settings,
            studio_root=self.studio,
        )
        self.server.match_service = MatchService(root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close_server)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def _close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _request(self, path, *, method="GET", body=None, token=True, headers=None):
        request_headers = dict(headers or {})
        if token:
            request_headers["X-Workshop-Token"] = self.server.session_token
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.base + path, data=data, headers=request_headers, method=method,
        )
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        return response.status, json.loads(response.read().decode("utf-8")) if (
            response.headers.get_content_type() == "application/json"
        ) else response.read().decode("utf-8"), response.headers

    def _native_source_upload(self, suffix=""):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("CMakeLists.txt", f"# Fixture {suffix}")
            output.writestr("src/AIExport.cpp", "// Fixture")
            output.writestr("data/AIInfo.lua", "return {}")
        source = archive.getvalue()
        metadata = {
            "engine": "recoil_2026.09.03", "recipe": "recoil-windows-x64",
            "dll_bytes": 0, "source_bytes": len(source),
        }
        return json.dumps(metadata).encode() + b"\n" + source

    def test_cpp_source_tools_are_bound_to_the_selected_project_and_snapshot_only_sources(self):
        from app import cpp_workspace, projects

        selected = "/api/cpp/selected"
        key = {"project": "ExampleAI"}
        project = self.projects / key["project"]
        profile = projects._profile_path(project, "hard")
        other = projects.clone_profile(project, "Other", "hard")
        config = profile / "config" / "settings.json"
        unchanged = config.read_bytes()
        self.assertEqual(self._request(selected)[0], 400)
        self.assertEqual(self._request("/api/preferences", method="POST", body={
            "workspace": {**key, "profile": "hard"},
        })[0], 200)
        self.assertEqual(self._request(selected, token=False)[0], 401)
        self.assertFalse(self._request(selected)[1]["enabled"])
        self.assertEqual(self._request(selected, method="POST", body={**key, "profile": "hard", "action": "enable"})[0], 400)
        self.assertEqual(self._request(selected, method="POST", body={"project": "OtherAI", "action": "enable"})[0], 400)
        status, result, _ = self._request(selected, method="POST", body={**key, "action": "enable"})
        self.assertEqual((status, result["enabled"], result["valid"]), (200, True, True))
        self.assertGreater(result["source_files"], 400)
        self.assertTrue((project / "cpp").is_dir())
        self.assertFalse((profile / "cpp").exists())
        self.assertFalse((other / "cpp").exists())
        self.assertEqual(self._request(selected, method="POST", body={**key, "action": "enable"})[0], 400)
        source_query = selected + "?project=ExampleAI&action=read&path="
        self.assertEqual(self._request(source_query + "../project.json")[0], 400)
        source = self._request(source_query + "CMakeLists.txt")[1]
        replacement = {**key, "action": "save", "path": source["path"], "sha256": source["sha256"],
                       "text": source["text"] + "\n# Edited by MCP\n"}
        self.assertEqual(self._request(selected, method="POST", body=replacement)[0], 200)
        self.assertEqual(self._request(selected, method="POST", body=replacement)[0], 400)
        vendor_path = "src/lib/angelscript/source/as_callfunc_arm.cpp"
        vendor = self._request(source_query + vendor_path)[1]
        self.assertEqual(vendor["encoding"], "latin-1")
        encoded = (project / "cpp" / vendor_path).read_bytes()
        vendor_edit = "\n// MCP edit\n"
        self.assertEqual(self._request(selected, method="POST", body={
            **key, "action": "save", "path": vendor_path, "sha256": vendor["sha256"],
            "text": vendor["text"] + vendor_edit,
        })[0], 200)
        self.assertEqual((project / "cpp" / vendor_path).read_bytes(), encoded + vendor_edit.encode("ascii"))
        self.assertEqual(config.read_bytes(), unchanged)
        with tempfile.TemporaryDirectory(dir=self.settings.parent) as scratch:
            first, second = Path(scratch) / "one.zip", Path(scratch) / "two.zip"
            captured = cpp_workspace.capture(project)
            cpp_workspace.write_snapshot(captured, first)
            cpp_workspace.write_snapshot(cpp_workspace.capture(project), second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
        latest = self._request(source_query + "CMakeLists.txt")[1]
        replacement.update(sha256=latest["sha256"], text=latest["text"] + "# exceeds workspace limit\n")
        with patch.object(projects, "MAX_WORKSPACE_BYTES", sum(len(data) for data in captured.values()) + 1):
            self.assertEqual(self._request(selected, method="POST", body=replacement)[0], 400)
        self.assertEqual(self._request(source_query + "CMakeLists.txt")[1]["sha256"], latest["sha256"])
        (project / "cpp" / "CMakeCache.txt").touch()
        invalid = self._request(selected)[1]
        self.assertFalse(invalid["valid"])
        self.assertIn("CMakeCache.txt", invalid["error"])

    def test_cpp_dll_is_rebuilt_and_activated_for_the_ai_only_after_success(self):
        from app import installation, native_build, native_runtime, profile_exchange, project_archive, projects

        key = {"project": "ExampleAI"}
        project = self.projects / key["project"]
        hard = project / "profiles" / "hard"
        other = projects.clone_profile(project, "Legacy", "hard")
        other_project = create_project(self.projects, "Other AI", self.projects.parent / "stock")
        self.assertEqual(self._request("/api/cpp", method="POST", body={**key, "action": "enable"})[0], 200)
        self.assertEqual(self._request("/api/preferences", method="POST", body={
            "workspace": {**key, "profile": "hard"},
        })[0], 200)
        compiling, cancelled = threading.Event(), threading.Event()
        snapshots = []

        def fake_build(runtime, output, log, *, stop, managed, image_cache, compiler_cache=False):
            self.assertTrue(managed)
            self.assertTrue(compiler_cache)
            snapshots.append(runtime.source_sha256)
            count = len(snapshots)
            if count == 3:
                raise native_build.BuildError("compiler rejected the C++")
            if count == 4:
                compiling.set()
                if stop.wait(10):
                    cancelled.set()
                # A compiler that completed in the cancellation window must not publish.
            if count == 5:
                self.assertTrue(cancelled.is_set())
            dll = bytearray(512)
            dll[:2] = b"MZ"
            struct.pack_into("<I", dll, 0x3c, 0x80)
            dll[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<HHIIIHH", dll, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
            struct.pack_into("<H", dll, 0x98, 0x20b)
            dll[-1] = count
            output.write_bytes(dll)
            log.write_text(f"Compiled fixture {count}", encoding="utf-8")
            return {"recipe": runtime.recipe, "engine": runtime.engine, "engine_revision": "fixture",
                    "compiler_image": "fixture", "build_type": "Release",
                    "source_sha256": runtime.source_sha256, "dll_sha256": hashlib.sha256(dll).hexdigest()}

        def start(expected_status=200, **fields):
            status, result, _ = self._request("/api/cpp", method="POST", body={**key, "action": "build", **fields})
            self.assertEqual(status, expected_status, result)
            return result.get("build")

        def complete(job, expected="completed"):
            self.server.runtime_builds.worker.join(10)
            result = self._request(f"/api/runtime/job?id={job['id']}")[1]["build"]
            self.assertEqual(result["state"], expected, result)

        requirements = {"ready": True, "engine": native_build.ENGINE}
        with patch("app.studio_server.native_build.prerequisites", return_value={"ready": False, "message": "Start Docker."}):
            start(expected_status=400)
        with (patch("app.studio_server.native_build.prerequisites", return_value=requirements),
              patch("app.studio_runtime.native_build.build", side_effect=fake_build)):
            first = start()
            complete(first)
            active = native_runtime.attached(project)
            self.assertTrue(active.from_cpp)
            self.assertNotIn("source_profile", active.build)
            self.assertEqual(native_runtime.effective(project), active)
            groups, pending = installation._deployments(project, "Example AI", "hard", native_build.ENGINE)
            self.assertFalse(pending)
            self.assertEqual([group.profiles for group in groups], [[("hard", "Hard"), ("legacy", "Legacy")]])
            complete(start())
            second = native_runtime.attached(project)
            self.assertEqual(active.source_sha256, second.source_sha256)
            self.assertNotEqual(active.dll_sha256, second.dll_sha256)
            complete(start(), "failed")
            self.assertEqual(native_runtime.attached(project), second)

            running = start()
            self.assertTrue(compiling.wait(8))
            start(expected_status=400)
            self.assertFalse(cancelled.is_set())
            with (project / "cpp" / "CMakeLists.txt").open("a", encoding="utf-8") as source:
                source.write("\n# Save changes while the build is running\n")
            restarted = start(restart=running["id"])
            self.assertNotEqual(restarted["id"], running["id"])
            complete(restarted)

        newest = native_runtime.attached(project)
        self.assertNotEqual(newest.source_sha256, second.source_sha256)
        self.assertEqual(newest.dll.read_bytes()[-1], 5)
        self.assertFalse(self._request("/api/cpp?project=ExampleAI")[1]["dll_stale"])
        cmake = project / "cpp" / "CMakeLists.txt"
        saved_cmake = cmake.read_bytes()
        cmake.write_bytes(saved_cmake + b"\n# Edit after DLL build\n")
        self.assertTrue(self._request("/api/cpp?project=ExampleAI")[1]["dll_stale"])
        cmake.write_bytes(saved_cmake)
        self.assertFalse(self._request("/api/cpp?project=ExampleAI")[1]["dll_stale"])
        self.assertEqual(set(path.name for path in newest.path.iterdir()), {"runtime.json", "SkirmishAI.dll", "source.zip"})
        log_url = "/api/cpp/selected?project=ExampleAI&action=log&offset=0&id="
        log = self._request(log_url + restarted["id"])[1]
        self.assertEqual(log["text"], "Compiled fixture 5")
        self.assertEqual(self._request(log_url + first["id"])[1]["text"], "Compiled fixture 1")
        self.assertEqual(self._request(f"/api/runtime/log?id={first['id']}&download=1")[1], "Compiled fixture 1")
        self.assertEqual(self._request("/api/preferences", method="POST", body={
            "workspace": {**key, "profile": "legacy"},
        })[0], 200)
        self.assertEqual(self._request(log_url + first["id"])[1]["text"], "Compiled fixture 1")
        self.assertEqual(self._request("/api/preferences", method="POST", body={
            "workspace": {"project": other_project.name, "profile": "hard"},
        })[0], 200)
        self.assertEqual(self._request(log_url + first["id"])[0], 400)
        self.assertEqual(self._request(log_url.replace("project=ExampleAI", f"project={other_project.name}") + first["id"])[0], 400)
        ai_zip = io.BytesIO()
        project_archive.write(project, ai_zip)
        with zipfile.ZipFile(ai_zip) as archive:
            self.assertIn("cpp/CMakeLists.txt", archive.namelist())
            self.assertEqual(archive.read("runtime/SkirmishAI.dll"), newest.dll.read_bytes())
        profile_zip = io.BytesIO()
        profile_exchange.write_archive(hard, profile_zip)
        with zipfile.ZipFile(profile_zip) as archive:
            self.assertFalse(any(name.startswith(("cpp/", "runtime/")) for name in archive.namelist()))
        imported = profile_exchange.load_archive(project, "Round Trip", profile_zip)
        self.assertFalse((imported / "cpp").exists())
        self.assertFalse((imported / "runtime").exists())

    def test_parse_build_progress(self):
        from app.studio_runtime import parse_build_progress

        self.assertIsNone(parse_build_progress(""))
        self.assertIsNone(parse_build_progress("   \r\n\n  "))

        ninja = parse_build_progress(
            "[12/362] Building CXX object foo.cpp.obj\n[142/362] Building CXX object bar.cpp.obj\n"
        )
        self.assertEqual(ninja, {
            "current": 142,
            "total": 362,
            "detail": "[142/362] Building CXX object bar.cpp.obj",
        })

        cargo = parse_build_progress(
            "\x1b[1;32m   Compiling\x1b[0m recoil_ai_sdk v0.1.0\r"
            "\x1b[1;32m   Compiling\x1b[0m rust_bot v0.1.0\n"
        )
        self.assertEqual(cargo, {"detail": "Compiling rust_bot v0.1.0"})

    def test_native_build_status_reports_live_progress_and_elapsed_time(self):
        from app import native_build

        project = self.projects / "ExampleAI"
        self.assertEqual(self._request("/api/cpp", method="POST", body={"project": "ExampleAI", "action": "enable"})[0], 200)
        entered, finish = threading.Event(), threading.Event()
        dll = bytearray(512)
        dll[:2] = b"MZ"
        struct.pack_into("<I", dll, 0x3c, 0x80)
        dll[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", dll, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
        struct.pack_into("<H", dll, 0x98, 0x20b)

        def fake_build(runtime, output, log, *, stop, managed=False, image_cache=None, compiler_cache=False):
            log.write_text("[1/362] Building A\n[142/362] Building CXX object foo.cpp.obj\n", encoding="utf-8")
            entered.set()
            finish.wait(10)
            output.write_bytes(dll)
            return {
                "recipe": runtime.recipe, "engine": runtime.engine, "engine_revision": "fixture",
                "compiler_image": "fixture", "build_type": "Release",
                "source_sha256": runtime.source_sha256, "dll_sha256": hashlib.sha256(dll).hexdigest(),
            }

        requirements = {"ready": True, "engine": native_build.ENGINE}
        with (patch("app.studio_server.native_build.prerequisites", return_value=requirements),
              patch("app.studio_runtime.native_build.build", side_effect=fake_build)):
            try:
                status, response, _ = self._request("/api/cpp", method="POST", body={"project": "ExampleAI", "action": "build"})
                self.assertEqual(status, 200)
                job_id = response["build"]["id"]
                self.assertTrue(entered.wait(15))
                job_state = self._request(f"/api/runtime/job?id={job_id}")[1]["build"]
                self.assertEqual(job_state["state"], "running")
                self.assertIsInstance(job_state.get("elapsed_seconds"), (int, float))
                self.assertGreaterEqual(job_state["elapsed_seconds"], 0)
                self.assertEqual(job_state["progress"], {
                    "current": 142,
                    "total": 362,
                    "detail": "[142/362] Building CXX object foo.cpp.obj",
                })
                cpp_state = self._request("/api/cpp?project=ExampleAI")[1]["build"]
                self.assertEqual(cpp_state["progress"], job_state["progress"])
                self.assertIsInstance(cpp_state.get("elapsed_seconds"), (int, float))
            finally:
                finish.set()
            self.server.runtime_builds.worker.join(10)
        done = self._request(f"/api/runtime/job?id={job_id}")[1]["build"]
        self.assertEqual(done["state"], "completed")
        self.assertIsInstance(done.get("elapsed_seconds"), (int, float))
        self.assertNotIn("progress", done)

    def test_native_runtime_upload_and_remove_at_project_level(self):
        target = "/api/runtime?project=ExampleAI"
        upload = "/api/runtime/attach?project=ExampleAI"
        blob = self._native_source_upload()
        self.assertEqual(self._request(target, token=False)[0], 401)
        self.assertEqual(self._request(upload, method="POST", body=blob, token=False)[0], 401)
        self.assertEqual(self._request(target + "&profile=hard")[0], 400)
        self.assertEqual(self._request(upload + "&profile=hard", method="POST", body=blob)[0], 400)
        self.assertEqual(self._request(target)[1]["scope"], "stock")
        self.assertEqual(self._request(upload, method="POST", body=blob[:-1])[0], 400)
        self.assertEqual(self._request(target)[1]["scope"], "stock")
        status, project, _ = self._request(upload, method="POST", body=blob)
        self.assertEqual((status, project["scope"], project["runtime"]["state"]), (200, "project", "source_only"))
        self.assertEqual(self._request("/api/runtime", method="POST", body={
            "project": "ExampleAI", "profile": "hard", "action": "stock",
        })[0], 400)
        self.assertEqual(self._request("/api/runtime", method="POST", body={"project": "ExampleAI", "action": "remove"})[1]["scope"], "stock")

    def test_native_build_does_not_publish_after_the_attachment_changes(self):
        upload = "/api/runtime/attach?project=ExampleAI"
        self.assertEqual(self._request(upload, method="POST", body=self._native_source_upload())[0], 200)
        entered, finish = threading.Event(), threading.Event()

        def fake_build(runtime, output, log, *, stop):
            entered.set()
            finish.wait(10)
            return {"source_sha256": runtime.source_sha256}

        with patch("app.studio_runtime.native_build.build", side_effect=fake_build):
            try:
                status, job, _ = self._request("/api/runtime", method="POST", body={"project": "ExampleAI", "action": "build"})
                self.assertEqual(status, 200)
                self.assertTrue(entered.wait(15))
                self.assertEqual(self._request(upload, method="POST", body=self._native_source_upload("second"))[0], 200)
            finally:
                finish.set()
            for _ in range(100):
                state = self._request(f"/api/runtime/job?id={job['build']['id']}")[1]["build"]
                if state["state"] != "running":
                    break
                time.sleep(0.02)
        self.assertEqual(state["id"], job["build"]["id"])
        self.assertEqual(state["state"], "failed")
        self.assertIn("changed", state["message"])
        attachment = self._request("/api/runtime?project=ExampleAI")[1]
        self.assertIsNone(attachment["build"])
        self.assertEqual(attachment["runtime"]["state"], "source_only")

    def test_native_build_publishes_the_dll_and_keeps_its_source(self):
        upload = "/api/runtime/attach?project=ExampleAI"
        original = self._request(upload, method="POST", body=self._native_source_upload())[1]["runtime"]
        dll = bytearray(512)
        dll[:2] = b"MZ"
        struct.pack_into("<I", dll, 0x3c, 0x80)
        dll[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", dll, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
        struct.pack_into("<H", dll, 0x98, 0x20b)
        digest = hashlib.sha256(dll).hexdigest()

        def fake_build(runtime, output, log, *, stop):
            output.write_bytes(dll)
            log.write_text("built", encoding="utf-8")
            return {"recipe": runtime.recipe, "engine": runtime.engine, "engine_revision": "fixture",
                    "compiler_image": "fixture", "build_type": "Release",
                    "source_sha256": runtime.source_sha256, "dll_sha256": digest}

        with patch("app.studio_runtime.native_build.build", side_effect=fake_build):
            status, response, _ = self._request("/api/runtime", method="POST", body={"project": "ExampleAI", "action": "build"})
            self.assertEqual(status, 200)
            job_id = response["build"]["id"]
            for _ in range(100):
                build = self._request(f"/api/runtime/job?id={job_id}")[1]["build"]
                if build["state"] != "running":
                    break
                time.sleep(0.02)
        self.assertEqual(build["state"], "completed", build)
        current = self._request("/api/runtime?project=ExampleAI")[1]["runtime"]
        self.assertEqual(current["source_sha256"], original["source_sha256"])
        self.assertEqual(current["dll_sha256"], digest)
        self.assertEqual(current["build"]["dll_sha256"], digest)
        self.assertEqual(self._request(f"/api/runtime/log?id={job_id}")[1]["tail"], "built")
        self.assertEqual(self._request(f"/api/runtime/job?id={job_id}&output=tail")[1]["tail"], "built")
        dl_status, dl_body, dl_headers = self._request(f"/api/runtime/job?id={job_id}&output=download")
        self.assertEqual(dl_status, 200)
        self.assertEqual(dl_body, "built")
        self.assertIn('filename="build.log"', dl_headers.get("Content-Disposition", ""))
        self.assertEqual(self._request(f"/api/runtime/job?id={job_id}&output=invalid")[0], 400)

    def test_native_build_cancel_uses_job_id_even_if_the_attachment_is_unreadable(self):
        from app.native_build import BuildCancelled

        upload = "/api/runtime/attach?project=ExampleAI"
        self.assertEqual(self._request(upload, method="POST", body=self._native_source_upload())[0], 200)
        entered = threading.Event()

        def fake_build(runtime, output, log, *, stop):
            entered.set()
            self.assertTrue(stop.wait(5))
            raise BuildCancelled("Cancelled test build.")

        with patch("app.studio_runtime.native_build.build", side_effect=fake_build):
            status, response, _ = self._request("/api/runtime", method="POST", body={"project": "ExampleAI", "action": "build"})
            self.assertEqual(status, 200)
            self.assertTrue(entered.wait(5))
            job_id = response["build"]["id"]
            manifest = self.projects / "ExampleAI" / "runtime" / "runtime.json"
            manifest.write_text("invalid", encoding="utf-8")
            self.assertEqual(self._request("/api/runtime/job", method="POST", body={"id": job_id})[0], 200)
            for _ in range(100):
                job = self._request(f"/api/runtime/job?id={job_id}")[1]["build"]
                if job["state"] != "running":
                    break
                time.sleep(0.02)
        self.assertEqual(job["state"], "cancelled")

    def test_merge_preview_tracks_ai_runtime_without_copying_to_profile(self):
        project = "ExampleAI"
        create_project(self.projects, "Stock AI", self.projects.parent / "stock")
        upload = f"/api/runtime/attach?project={project}"
        self.assertEqual(self._request(upload, method="POST", body=self._native_source_upload())[0], 200)
        request = {"project": project, "profile": "hard", "other_project": "StockAI",
                   "other_profile": "hard", "prefer": "selected"}
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        self.assertTrue(preview["runtime"]["differs"])
        self.assertTrue(preview["runtime"]["ai"])
        self.assertIsNotNone(preview["runtime"]["selected"])
        self.assertEqual(self._request(upload, method="POST", body=self._native_source_upload("second"))[0], 200)
        self.assertEqual(self._request("/api/profile/merge", method="POST", body={
            **request, "name": "Combined", "revision": preview["revision"],
        })[0], 409)
        _, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        status, _, _ = self._request("/api/profile/merge", method="POST", body={
            **request, "name": "Combined", "revision": preview["revision"],
        })
        self.assertEqual(status, 200)
        self.assertFalse((self.projects / project / "profiles" / "combined" / "runtime").exists())
        _, result, _ = self._request(f"/api/runtime?project={project}")
        self.assertEqual((result["scope"], result["runtime"]), ("project", preview["runtime"]["selected"]))

    def test_invalid_workspace_entries_leave_healthy_profiles_accessible(self):
        (self.projects / "Scratch").mkdir()
        project = self.projects / "ExampleAI"
        (project / "profiles" / "broken").mkdir()
        status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual([entry["key"] for entry in state["projects"]], ["ExampleAI"])
        self.assertEqual([entry["key"] for entry in state["projects"][0]["profiles"]], ["hard"])
        self.assertEqual(
            {(entry["project"], entry.get("profile")) for entry in state["project_issues"]},
            {("Scratch", None), ("ExampleAI", "broken")},
        )
        self.assertEqual(self._request("/api/profile?project=ExampleAI&profile=hard")[0], 200)
        self.assertEqual(self._request("/api/profile?project=ExampleAI&profile=broken")[0], 400)

    def test_experiment_literal_preview_checks_the_saved_profile_and_full_number(self):
        source = self.projects / "ExampleAI" / "profiles" / "hard" / "script" / "main.as"
        contents = '\ufeffstring label = "🦎"; const float delay = 150.0f;'.encode()
        source.write_bytes(contents)
        payload = {"project": "ExampleAI", "profile": "hard", "path": "script/main.as", "line": 1,
                   "column": 43, "sha256": hashlib.sha256(contents).hexdigest()}
        endpoint = "/api/experiment/literal"
        self.assertEqual(self._request(endpoint, method="POST", body=payload, token=False)[0], 401)
        status, preview, _ = self._request(endpoint, method="POST", body=payload)
        self.assertEqual((status, preview), (200, {"column": 41, "length": 6}))
        source.write_bytes(contents.replace(b"150.0f", b"5.0f"))
        status, error, _ = self._request(endpoint, method="POST", body=payload)
        self.assertEqual(status, 400)
        self.assertIn("Reload the profile", error["error"])

    def test_played_games_imports_local_replays_and_reads_team_totals(self):
        root = self.settings.parent / "bar"
        demos = root / "data" / "demos"
        save_settings(self.settings, Settings(str(root), "fixture"))
        self.assertEqual(self._request("/api/replays")[1]["source"], "missing")
        demos.mkdir(parents=True)

        def demo(map_name, game_id, timestamp, opponent, *, with_stats=True):
            setup = f"""
                [GAME] {{
                    mapname="{map_name}"; gametype=Fixture BAR;
                    [MODOPTIONS] {{ [PLAYER7] {{name=Nested; team=2;}} }}
                    [ALLYTEAM7] {{}} [ALLYTEAM4] {{}}
                    [TEAM9] {{allyteam=7; side=Cortex;}}
                    [TEAM2] {{allyteam=4; side=Armada;}}
                    [TEAM5] {{allyteam=4;}}
                    [PLAYER2] {{name="Alice; Example"; team=2;}}
                    [PLAYER3] {{name=Co-player; team=2;}}
                    [PLAYER4] {{name=Observer; team=9; spectator=1;}}
                    {opponent}
                }}
            """.encode()
            packets = b"network stream"
            player_stats = bytes(40) if with_stats else b""
            winners = bytes([1]) if with_stats else b""
            first = struct.pack("<i12f7i", 450, *range(1, 20))
            last = struct.pack("<i12f7i", 900, *range(11, 30))
            stats = struct.pack("<3I", 2, 0, 1) + first + last + first if with_stats else b""
            header = struct.pack("<16sii256s16sQ12i", b"spring demofile", 5, 352, b"2026.09.03", game_id, timestamp,
                                 len(setup), len(packets), 31, 40, 2 if with_stats else 0, len(player_stats), 20,
                                 3 if with_stats else 0, len(stats), 80, 15, len(winners))
            return gzip.compress(header + setup + packets + winners + player_stats + stats)

        human = "[PLAYER8] {name=Bob; team=9;}"
        original = demo("Fixture Canyon", b"p" * 16, 100, human)
        (demos / "played.sdfz").write_bytes(original)
        (demos / "copy.sdfz").write_bytes(demo("Fixture Canyon", b"p" * 16, 100, human, with_stats=False))
        (demos / "broken.sdfz").write_bytes(b"broken")
        self.assertEqual(self._request("/api/replays", token=False)[0], 401)
        status, payload, _ = self._request("/api/replays?query=alice+bob&mode=pvp&limit=1")
        self.assertEqual(status, 200)
        self.assertEqual((payload["total"], payload["skipped"]), (1, 1))
        self.assertEqual(payload["games"][0]["filename"], "played.sdfz")
        self.assertEqual(payload["games"][0]["sides"][0]["players"], ["Alice; Example", "Co-player"])
        self.assertEqual(payload["games"][0]["sides"][1]["players"], ["Bob"])
        self.assertEqual(self._request("/api/replays?query=Observer")[1]["total"], 0)
        self.assertEqual(self._request("/api/replays/details?file=../played.sdfz")[0], 400)
        self.assertEqual(self._request("/api/replays?mode=pvp&mode=vs-ai")[0], 400)

        api_path = "/api/replays/details?file=played.sdfz"
        result = self._request(api_path)[1]["game"]
        self.assertEqual(result["winners"], [1])
        self.assertEqual([(team["team"], team["ally_team"]) for team in result["teams"]], [(0, 0), (2, 1)])
        first, second = result["teams"]
        self.assertEqual(first["sample_seconds"], 30)
        self.assertEqual(first["stats"]["metal_used"], 11)
        self.assertEqual(first["stats"]["energy_produced"], 14)
        self.assertEqual(first["stats"]["damage_dealt"], 21)
        self.assertEqual(first["stats"]["units_killed"], 29)
        self.assertEqual(second["stats"]["damage_dealt"], 11)

        replay_name = "New vs AI & friends.sdfz"
        (demos / replay_name).write_bytes(demo("Fixture Ridge", b"a" * 16, 200,
                                               "[AI0] {name=Fixture AI; team=9;}", with_stats=False))
        games = self._request("/api/replays?limit=1")[1]
        self.assertEqual((games["total"], games["next_offset"]), (2, 1))
        self.assertEqual(games["games"][0]["mode"], "vs-ai")
        self.assertEqual(self._request("/api/replays?offset=1&limit=1")[1]["games"][0]["filename"], "played.sdfz")
        detail = self._request("/api/replays/details?" + urllib.parse.urlencode({"file": replay_name}))[1]["game"]
        self.assertFalse(detail["has_stats"])
        self.assertIsNone(detail["winners"])
        self.assertEqual(detail["teams"][1]["bots"], ["Fixture AI"])

        (demos / "played.sdfz").write_bytes(original[:-4])
        result = self._request(api_path)[1]["game"]
        self.assertFalse(result["has_stats"])
        self.assertTrue(all("stats" not in team for team in result["teams"]))
        (demos / replay_name).unlink()
        self.assertEqual(self._request("/api/replays")[1]["total"], 1)

    def test_storage_and_paged_history_use_the_same_run_artifacts(self):
        root = self.server.match_service.local_data / "matches"
        for name in ("match-first", "match-second"):
            run = root / name
            run.mkdir(parents=True)
            payload = {"result": "Draw.", "telemetry": {"end_frame": 1800, "duration": "01:00"}}
            if name == "match-first":
                demos = run / "demos"
                demos.mkdir()
                (demos / "game.sdfz").write_bytes(b"demo")
                payload["replays"] = [{"path": "demos/game.sdfz", "size_bytes": 4}]
            (run / "result.json").write_text(json.dumps(payload), encoding="utf-8")

        self.assertEqual(self._request("/api/storage")[0], 404)
        self.assertEqual(self._request("/api/storage", method="POST", body={"action": "cleanup_all", "confirm": True})[0], 404)

        status, history, _ = self._request("/api/match/history?offset=0&limit=1")
        self.assertEqual(status, 200)
        self.assertEqual((history["total_entries"], history["total_runs"], history["next_offset"]), (2, 2, 1))
        self.assertGreater(history["total_bytes"], 0)
        first = history["history"][0]
        self.assertEqual(first["run_dir"], "match-first")
        self.assertEqual(first["simulated_seconds"], 60.0)
        self.assertEqual(first["replays"], [{"path": "demos/game.sdfz", "size_bytes": 4}])
        self.assertGreater(first["artifact_bytes"], 0)

        status, removed_one, _ = self._request("/api/match/history/delete", method="POST", body={"id": "match-second"})
        self.assertEqual((status, removed_one), (200, {"removed": 1, "removed_artifacts": ["match-second"]}))
        self.assertFalse((root / "match-second").exists())

        # Pin the remaining run with a replay and verify delete all removes it too
        (root / "match-first" / ".studio-pinned").write_bytes(b"")
        status, cleared, _ = self._request("/api/match/history/delete", method="POST", body={"all": True})
        self.assertEqual((status, cleared), (200, {"removed": 1, "removed_artifacts": ["match-first"]}))
        self.assertFalse((root / "match-first").exists())
        status, empty, _ = self._request("/api/match/history?offset=0&limit=10")
        self.assertEqual((status, empty["total_runs"], empty["total_bytes"], empty["total_entries"]), (200, 0, 0, 0))

    def test_experiment_status_and_history_can_omit_large_game_lists(self):
        service = self.server.match_service
        experiment_id = "e" * 32
        record = {"id": experiment_id, "mode": "tournament", "state": "completed",
                  "games": [{"index": 1}, {"index": 2}], "schedule": [{"index": i} for i in range(1, 5)]}
        workspace = service._experiment_workspace(experiment_id)
        workspace.mkdir(parents=True)
        service._save_experiment(workspace, record, None)
        service._state.update(id=experiment_id, operation="experiment", state="completed", experiment=record,
                              result={"summary": "Experiment complete.", "experiment": record})
        status, snapshot, _ = self._request("/api/match/status?experiment_details=0")
        self.assertEqual(status, 200)
        self.assertNotIn("games", snapshot["experiment"])
        self.assertNotIn("schedule", snapshot["experiment"])
        self.assertEqual(snapshot["result"], {"summary": "Experiment complete."})
        status, page, _ = self._request(f"/api/experiment/history?id={experiment_id}&offset=1&limit=2")
        self.assertEqual(status, 200)
        self.assertEqual(page["experiment"]["games"], [{"index": 2}])
        self.assertEqual(page["experiment"]["schedule"], [{"index": 2}, {"index": 3}])
        self.assertEqual((page["total_games"], page["next_game_offset"]), (4, 3))
        self.assertEqual(self._request(f"/api/experiment/history?id={experiment_id}")[1]["experiment"], record)

    def test_delete_experiment_results_preserves_active_experiments_and_match_artifacts(self):
        service = self.server.match_service
        older, current = "1" * 32, "2" * 32
        for experiment_id in (older, current):
            workspace = service._experiment_workspace(experiment_id)
            workspace.mkdir(parents=True)
            service._save_experiment(workspace, {"id": experiment_id, "state": "completed"}, None)
        match = service.local_data / "matches" / "match-retained"
        match.mkdir(parents=True)
        unrelated = service.local_data / "experiments" / "unrelated"
        unrelated.mkdir()
        service._state.update(id=current, operation="experiment", state="running")
        endpoint = "/api/experiment/delete"
        self.assertEqual(self._request(endpoint, method="POST", body={"all": True}, token=False)[0], 401)
        for body in ({"all": True}, {"id": current}, {"id": "../matches"}, {"all": False}):
            self.assertEqual(self._request(endpoint, method="POST", body=body)[0], 400)
        self.assertEqual(self._request(endpoint, method="POST", body={"id": older})[:2],
                         (200, {"removed": 1}))
        self.assertEqual(self._request("/api/experiment/history?id=" + older)[0], 400)
        service._state.update(state="completed")
        with operation_lease(service.root, service.local_data):
            self.assertEqual(self._request(endpoint, method="POST", body={"all": True})[0], 400)
        self.assertEqual(self._request(endpoint, method="POST", body={"all": True})[:2],
                         (200, {"removed": 1}))
        self.assertEqual(self._request("/api/experiment/history")[:2], (200, {"experiments": []}))
        self.assertEqual(service.status()["state"], "idle")
        self.assertTrue(match.is_dir())
        self.assertTrue(unrelated.is_dir())

    def test_delete_all_experiments_keeps_failed_cleanup_visible_for_retry(self):
        service = self.server.match_service
        blocked, other = "3" * 32, "4" * 32
        for experiment_id in (blocked, other):
            workspace = service._experiment_workspace(experiment_id)
            workspace.mkdir(parents=True)
            service._save_experiment(workspace, {"id": experiment_id, "state": "completed"}, None)
        sweep = service._experiment_workspace(blocked) / "sweep"
        sweep.mkdir()
        with patch("app.studio_matches.rmtree", side_effect=PermissionError("Files are in use.")):
            status, result, _ = self._request("/api/experiment/delete", method="POST", body={"all": True})
        self.assertEqual((status, result), (200, {
            "removed": 1, "failed": [{"id": blocked, "error": "Files are in use."}],
        }))
        self.assertEqual([item["id"] for item in service.experiment_history()], [blocked])
        self.assertEqual(self._request("/api/experiment/delete", method="POST", body={"id": blocked})[:2],
                         (200, {"removed": 1}))
        self.assertFalse(sweep.exists())

    def test_save_accepts_multiple_files_with_large_json_encoding_overhead(self):
        project = self.projects / "ExampleAI" / "profiles" / "hard"
        edits = {"script/init.as": "é" * (1200 * 1024), "script/main.as": "\\" * (410 * 1024)}
        entries = [
            {"path": name, "text": content, "sha256": hashlib.sha256((project / name).read_bytes()).hexdigest()}
            for name, content in edits.items()
        ]
        status, response, _ = self._request("/api/save", method="POST", body={
            "project": "ExampleAI", "profile": "hard", "files": entries,
        })
        self.assertEqual(status, 200)
        for name, content in edits.items():
            self.assertEqual((project / name).read_bytes(), content.encode("utf-8"))
            self.assertIn(name, [entry["path"] for entry in response["files"]])

    def test_save_cannot_grow_an_entire_profile_past_the_archive_limit(self):
        project = self.projects / "ExampleAI" / "profiles" / "hard"
        (project / "script" / "main.as").write_bytes(b"x" * 950)
        initial = (project / "script" / "init.as").read_bytes()
        with patch("app.projects.MAX_WORKSPACE_BYTES", 1000):
            body = {"project": "ExampleAI", "profile": "hard", "files": [{
                "path": "script/init.as", "text": "x" * 50, "sha256": hashlib.sha256(initial).hexdigest(),
            }]}
            status, response, _ = self._request("/api/save", method="POST", body=body)
        self.assertEqual(status, 400)
        self.assertIn("size limit", response["error"])
        self.assertEqual((project / "script" / "init.as").read_bytes(), initial)

    def test_api_requires_token_and_rejects_cross_origin(self):
        status, _, _ = self._request("/api/state", token=False)
        self.assertEqual(status, 401)
        status, _, _ = self._request(
            "/api/client/heartbeat", method="POST", body={"client_id": "tab-one"}, token=False,
        )
        self.assertEqual(status, 401)
        status, _, _ = self._request(
            "/api/state", headers={"Origin": "http://attacker.example"},
        )
        self.assertEqual(status, 403)
        status, _, _ = self._request("/api/state", headers={"Host": "attacker.example"})
        self.assertEqual(status, 403)
        status, state, headers = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["projects"][0]["key"], "ExampleAI")
        self.assertIsNone(state["settings"])
        self.assertIn("no-store", headers["Cache-Control"])
        status, bootstrap, _ = self._request("/session.js", token=False)
        self.assertEqual(status, 200)
        self.assertIn("window.WORKSHOP_TOKEN", bootstrap)
        self.assertIn(self.server.session_token, bootstrap)
        status, _, _ = self._request(
            "/session.js", token=False, headers={"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(status, 403)

    def test_profile_zip_and_merge_preview_round_trip(self):
        project = self.projects / "ExampleAI"
        original = project / "profiles" / "hard"
        source_text = b'{\r\n  // keep this comment\r\n  "nested": {"shared": [1, 2], "left": true,},\r\n}\r\n'
        (original / "config" / "settings.json").write_bytes(source_text)
        query = "project=ExampleAI&profile=hard"
        headers = {"X-Workshop-Token": self.server.session_token}
        with urllib.request.urlopen(urllib.request.Request(
            f"{self.base}/api/profile/export?{query}", headers=headers,
        )) as response:
            archive = response.read()
        other_project = create_project(self.projects, "Other AI", self.projects.parent / "stock")
        url = f"{self.base}/api/profile/import?project=OtherAI&name=Variant"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers, data=archive)) as response:
            self.assertEqual(json.load(response)["profile"], "variant")
        variant = other_project / "profiles" / "variant"
        self.assertEqual((variant / "config" / "settings.json").read_bytes(), source_text)
        with self.assertRaises(urllib.error.HTTPError) as duplicate:
            urllib.request.urlopen(urllib.request.Request(url, headers=headers, data=archive))
        self.assertEqual(duplicate.exception.code, 400)
        invalid = io.BytesIO(archive)
        with zipfile.ZipFile(invalid, "a") as zipped:
            zipped.writestr("unexpected/empty/", "")
        invalid_url = f"{self.base}/api/profile/import?project=OtherAI&name=Invalid"
        with self.assertRaises(urllib.error.HTTPError) as unexpected:
            urllib.request.urlopen(urllib.request.Request(invalid_url, headers=headers, data=invalid.getvalue()))
        self.assertEqual(unexpected.exception.code, 400)
        self.assertEqual({path.name for path in (other_project / "profiles").iterdir()}, {"hard", "variant"})

        (variant / "config" / "settings.json").write_text(
            '{"nested":{"shared":[3],"right":true},"extra":17}', encoding="utf-8",
        )
        (variant / "script" / "main.as").write_text("variant main", encoding="utf-8")
        (variant / "script" / "extra.as").write_text("extra", encoding="utf-8")
        request = {"project": "ExampleAI", "profile": "hard", "other_project": "OtherAI",
                   "other_profile": "variant", "prefer": "selected"}
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        self.assertEqual([file["path"] for file in preview["files"] if file["conflicts"]],
                         ["config/settings.json", "script/main.as"])
        self.assertEqual(preview["files"][0]["conflicts"][0]["preferred"], "[1, 2]")
        changed_script = variant / "script" / "extra.as"
        changed_script.write_text("updated extra", encoding="utf-8")
        commit = {**request, "name": "Merged", "revision": preview["revision"]}
        status, _, _ = self._request("/api/profile/merge", method="POST", body=commit)
        self.assertEqual(status, 409)
        self.assertFalse((project / "profiles" / "merged").exists())

        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        commit = {**request, "name": "Keep Hard", "revision": preview["revision"]}
        status, result, _ = self._request("/api/profile/merge", method="POST", body=commit)
        self.assertEqual(status, 200)
        preferred = project / "profiles" / result["profile"] / "config" / "settings.json"
        combined = preferred.read_bytes()
        self.assertIn(b"// keep this comment\r\n", combined)
        self.assertIn(b'"shared": [1, 2]', combined)
        self.assertIn(b'"right":true', combined)

        (original / "config" / "Case.json").write_text('{"selected": true}', encoding="utf-8")
        (variant / "config" / "case.json").write_text('{"other": true}', encoding="utf-8")
        (original / "config" / "escaped.json").write_text(r'{"\ud800": 1}', encoding="utf-8")
        (variant / "config" / "escaped.json").write_text(r'{"\ud800": 2}', encoding="utf-8")
        request["prefer"] = "other"
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        self.assertEqual([file["path"] for file in preview["files"] if file["action"] == "omitted"],
                         ["config/Case.json"])
        escaped = next(file for file in preview["files"] if file["path"] == "config/escaped.json")
        self.assertEqual(escaped["conflicts"][0]["setting"], r"/\ud800")
        commit = {**request, "name": "Merged", "revision": preview["revision"]}
        status, result, _ = self._request("/api/profile/merge", method="POST", body=commit)
        self.assertEqual(status, 200)
        merged = project / "profiles" / result["profile"]
        self.assertEqual(json.loads((merged / "config" / "settings.json").read_text(encoding="utf-8")),
                         {"nested": {"shared": [3], "left": True, "right": True}, "extra": 17})
        self.assertEqual((merged / "script" / "main.as").read_text(encoding="utf-8"), "variant main")
        self.assertEqual((merged / "script" / "extra.as").read_text(encoding="utf-8"), "updated extra")
        self.assertEqual({path.name for path in (merged / "config").iterdir()},
                         {"case.json", "escaped.json", "settings.json"})
        self.assertEqual((original / "config" / "settings.json").read_bytes(), source_text)
        (variant / "script" / "main.as").unlink()
        status, error, _ = self._request("/api/profile/merge", method="POST", body={**commit, "name": "Missing source"})
        self.assertEqual(status, 409)
        self.assertIn("Preview the merge again", error["error"])
        self.assertFalse((project / "profiles" / "missing-source").exists())

    def test_merge_preview_keeps_factory_weights_with_their_roster(self):
        project = self.projects / "ExampleAI"
        base = project / "profiles" / "hard"
        other = project / "profiles" / "variant"
        shutil.copytree(base, other)

        def factory(profile, name, fields):
            (profile / "config" / name).write_text(
                json.dumps({"factory": {"armlab": fields}}), encoding="utf-8",
            )

        factory(base, "factory.json", {"unit": ["armrock", "armham"], "land": {"tier1": [1, 2]}})
        factory(other, "factory.json", {"unit": ["armham", "armrock"], "land": {"tier2": [3, 4]}})
        factory(other, "factory_leg.json", {"land": {"tier3": [5, 6]}})
        for profile, end in ((base, 1), (other, 2)):
            (profile / "config" / "long.json").write_text(json.dumps({"values": [0] * 90 + [end]}))
        for profile, value in ((base, 1), (other, "1")):
            text = json.dumps({"queue": [0] * 90 + [{"rate": value}]})
            if profile == other:
                text = text.replace(', 0, {"rate":', ',\t0, {"rate":')
            (profile / "config" / "nested.json").write_text(text)
        (base / "config" / "response.json").write_text('{"response":{"riot":{"vs":["raider","skirmish"]}}}')
        (other / "config" / "response.json").write_text(
            '{"response":{"riot":{"vs":["skirmish","raider"],"ratio":[3,1]}}}',
        )

        request = {"project": "ExampleAI", "profile": "hard", "other_project": "ExampleAI",
                   "other_profile": "variant", "prefer": "selected"}
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        candidate = {file["path"]: file["text"] for file in preview["candidate"]}
        self.assertEqual(candidate["config/factory.json"], (base / "config" / "factory.json").read_text())
        self.assertNotIn("config/factory_leg.json", candidate)
        self.assertEqual(candidate["config/response.json"], (base / "config" / "response.json").read_text())
        conflict = next(file for file in preview["files"] if file["path"] == "config/long.json")["conflicts"][0]
        self.assertEqual(conflict["location"], "Array index 90")
        self.assertEqual((conflict["preferred"], conflict["other"]), ("1", "2"))
        nested = next(file for file in preview["files"] if file["path"] == "config/nested.json")["conflicts"][0]
        self.assertEqual(nested["location"], "Array index 90")
        self.assertEqual((nested["preferred"], nested["other"]), ('{"rate": 1}', '{"rate": "1"}'))

        request["prefer"] = "other"
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        candidate = {file["path"]: file["text"] for file in preview["candidate"]}
        self.assertEqual(candidate["config/factory.json"], (other / "config" / "factory.json").read_text())
        self.assertIn("config/factory_leg.json", candidate)

        factory(other, "factory.json", {"unit": ["armrock", "armham"], "land": {"tier2": [3, 4]}})
        for profile in (base, other):
            factory(profile, "factory_leg.json", {"unit": ["armham", "armrock"]})
        (base / "script" / "init.as").write_text('@data.profile = @(array<string> = {"factory", "factory_leg"});')
        (other / "script" / "init.as").write_text('@data.profile = @(array<string> = {"factory_leg", "factory"});')
        request["prefer"] = "selected"
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        candidate = {file["path"]: file["text"] for file in preview["candidate"]}
        self.assertEqual(candidate["config/factory.json"], (base / "config" / "factory.json").read_text())

        for profile in (base, other):
            (profile / "script" / "init.as").write_text('@data.profile = @(array<string> = {"custom"});')
        factory(base, "custom.json", {"unit": ["armrock", "armham"]})
        factory(other, "custom.json", {"unit": ["armham", "armrock"], "land": {"tier2": [9, 1]}})
        status, preview, _ = self._request("/api/profile/merge-preview", method="POST", body=request)
        self.assertEqual(status, 200)
        candidate = {file["path"]: file["text"] for file in preview["candidate"]}
        self.assertEqual(candidate["config/custom.json"], (base / "config" / "custom.json").read_text())

    def test_experiment_endpoints_require_a_token_and_pass_validated_requests(self):
        start_path = "/api/experiment/start"
        start_options = {"starting_metal": 2000, "starting_energy": 5000, "starter_base": True, "build_turret": True}
        spec = {"bar_root": "bar", "engine": "engine", "game": "Game", "maps": ["Map"], "minutes": 1,
                "game_limit": 2, "seconds_limit": 60, "mode": "tournament", "players": [],
                "start_options": start_options}
        for path, method, body in (
            (start_path, "POST", spec),
            ("/api/experiment/history", "GET", None),
            ("/api/experiment/pause", "POST", {"paused": True}),
            ("/api/experiment/promote", "POST", {"id": "e", "candidate_id": "v1", "name": "Winner"}),
        ):
            with self.subTest(path=path):
                self.assertEqual(self._request(path, method=method, body=body, token=False)[0], 401)
        service = self.server.match_service
        with patch.object(service, "start_experiment", return_value={"operation": "experiment"}) as start:
            self.assertEqual(self._request(start_path, method="POST", body={})[0], 400)
            self.assertEqual(self._request(start_path, method="POST", body=spec)[1]["operation"], "experiment")
            start.assert_called_once_with("bar", "engine", "Game", ["Map"], 1, 2, 60, "tournament", [],
                                          sweep=None, parallel_games=None, start_options=start_options, record_demo=False)
            spec = {key: value for key, value in spec.items() if key not in ("game_limit", "seconds_limit")}
            spec.update(limit_mode="resolution", win_rate_step=5)
            self.assertEqual(self._request(start_path, method="POST", body=spec)[0], 200)
            self.assertEqual(start.call_args.args[5:7], (None, None))
            self.assertEqual(start.call_args.kwargs["limit_mode"], "resolution")
            self.assertEqual(start.call_args.kwargs["win_rate_step"], 5)
            spec.pop("win_rate_step")
            spec.update(limit_mode="faction_pairings", games_per_faction_pair=3)
            self.assertEqual(self._request(start_path, method="POST", body=spec)[0], 200)
            self.assertEqual(start.call_args.kwargs["limit_mode"], "faction_pairings")
            self.assertEqual(start.call_args.kwargs["games_per_faction_pair"], 3)
            spec.pop("games_per_faction_pair")
            spec.update(limit_mode="full_coverage")
            self.assertEqual(self._request(start_path, method="POST", body=spec)[0], 200)
            self.assertEqual(start.call_args.kwargs["limit_mode"], "full_coverage")
        self.assertEqual(self._request("/api/experiment/history")[1], {"experiments": []})
        self.assertEqual(self._request("/api/experiment/pause", method="POST", body={"id": "e", "paused": 1})[0], 400)
        self.assertEqual(self._request("/api/experiment/pause", method="POST", body={"paused": True})[0], 400)
        with patch.object(service, "pause_experiment", return_value={}) as pause:
            self.assertEqual(self._request("/api/experiment/pause", method="POST", body={"id": "e", "paused": True})[0], 200)
            pause.assert_called_once_with(True, "e")
        with patch.object(service, "cancel", return_value={}) as cancel:
            self.assertEqual(self._request("/api/match/cancel", method="POST", body={"id": "e"})[0], 200)
            cancel.assert_called_once_with("e")
        with patch.object(service, "is_busy", return_value=True):
            for path in ("/api/install", "/api/remove"):
                self.assertIn("experiment", self._request(path, method="POST", body={})[1]["error"])
        with patch.object(service, "promote_experiment", return_value={"project": "AI", "profile": "winner"}) as promote:
            self.assertEqual(self._request("/api/experiment/promote", method="POST",
                                           body={"id": "e", "candidate_id": "v1", "name": "Winner"})[0], 200)
            promote.assert_called_once_with("e", "v1", "Winner")

    def test_match_start_requires_a_boolean_replay_flag(self):
        payload = {"bar_root": "bar", "engine": "engine", "game": "Game", "map_name": "Map",
                   "players": [], "minutes": 1, "skip_smoke": True}
        with patch.object(self.server.match_service, "start", return_value={}) as start:
            self.assertEqual(self._request("/api/match/start", method="POST", body=payload)[0], 200)
            self.assertIs(start.call_args.kwargs["record_demo"], False)
            self.assertIs(start.call_args.kwargs["record_telemetry"], False)
            self.assertEqual(self._request("/api/match/start", method="POST",
                                           body={**payload, "record_demo": True, "record_telemetry": True,
                                                 "parallel_games": 3})[0], 200)
            self.assertIs(start.call_args.kwargs["record_demo"], True)
            self.assertIs(start.call_args.kwargs["record_telemetry"], True)
            self.assertEqual(start.call_args.kwargs["parallel_games"], 3)
            for invalid in (None, "false", 1, []):
                self.assertEqual(self._request("/api/match/start", method="POST",
                                               body={**payload, "record_demo": invalid})[0], 400)
                self.assertEqual(self._request("/api/match/start", method="POST",
                                               body={**payload, "record_telemetry": invalid})[0], 400)
            self.assertEqual(start.call_count, 2)

    def test_match_cancel_game_targets_an_authenticated_queue_and_game(self):
        path = "/api/match/cancel-game"
        body = {"id": "queue", "game_index": 3}
        with patch.object(self.server.match_service, "cancel_game", return_value={"state": "running"}) as cancel:
            self.assertEqual(self._request(path, method="POST", body=body, token=False)[0], 401)
            self.assertEqual(self._request(path, method="POST", body={**body, "game_index": True})[0], 400)
            status, snapshot, _ = self._request(path, method="POST", body=body)
        self.assertEqual((status, snapshot["state"]), (200, "running"))
        cancel.assert_called_once_with("queue", 3)

    def test_match_parallel_setting_accepts_zero_and_enforces_detected_cores(self):
        path = "/api/match/parallel"
        with patch.object(self.server.match_service, "_processor_cores", 4):
            status, snapshot, _ = self._request(path, method="POST", body={"parallel_games": 0})
            self.assertEqual((status, snapshot["parallel_games"]), (200, 0))
            _, state, _ = self._request("/api/state")
            self.assertEqual(state["game_capacity"]["processor_cores"], 4)
            self.assertEqual(state["game_capacity"]["parallel_games"], 0)
            self.assertEqual(self._request(path, method="POST", body={"parallel_games": 5})[0], 400)

    def test_server_close_waits_for_active_engine_operation_to_cancel(self):
        started = threading.Event()
        service = self.server.match_service

        def experiment():
            started.set()
            if not service._stop.wait(2):
                raise RuntimeError("Studio did not signal cancellation")
            return {}, {}, "cancelled"

        service._launch("experiment", experiment)
        self.assertTrue(started.wait(1))
        with patch("app.studio_server.ThreadingHTTPServer.server_close"):
            self.server.server_close()
        self.assertEqual(service.status()["state"], "cancelled")

    def test_match_log_endpoint_pages_bounded_raw_artifacts(self):
        url = "/api/match/logs?run_id=match-logs&file="
        run = self.server.match_service.local_data / "matches" / "match-logs"
        run.mkdir(parents=True)
        (run / "infolog.txt").write_bytes(b"Skirmish AI <BARb>: Load script: main.as\n" +
                                         b"Warning: shader setup\n" * 9000)
        for name in ("stdout.txt", "result.json"):
            (run / name).write_bytes(b"{}\n")
            self.assertEqual(self._request(url + name)[1]["lines"][0]["text"], "{}")
        status, _, _ = self._request(url + "infolog.txt", token=False)
        self.assertEqual(status, 401)
        status, page, _ = self._request(url + "infolog.txt")
        self.assertEqual(status, 200)
        self.assertEqual(page["lines"][0]["category"], "ai_script")
        self.assertLessEqual(page["next_offset"], 64 * 1024)
        status, next_page, _ = self._request(url + f"infolog.txt&offset={page['next_offset']}")
        self.assertEqual(status, 200)
        self.assertEqual(next_page["lines"][0]["text"], "Warning: shader setup")
        self.assertEqual(next_page["lines"][0]["category"], "engine_warning")
        raw = "\x00" * 32767 + "é\n"
        (run / "stdout.txt").write_bytes(raw.encode("utf-8"))
        _, before, headers = self._request(url + "stdout.txt")
        self.assertLess(int(headers["Content-Length"]), 256 * 1024)
        self.assertFalse(before["ends_with_newline"])
        _, after, _ = self._request(url + f"stdout.txt&offset={before['next_offset']}")
        self.assertEqual(before["lines"][0]["text"] + after["lines"][0]["text"], raw.rstrip("\n"))

    def test_match_log_endpoint_rejects_paths_and_links(self):
        prefix = "/api/match/logs?"
        matches = self.server.match_service.local_data / "matches"
        run = matches / "match-logs"
        run.mkdir(parents=True)
        private = matches.parent / "private.txt"
        private.write_text("private", encoding="utf-8")
        for query in (
            "run_id=..%2F..&file=infolog.txt",
            "run_id=match-logs&file=..%2Fprivate.txt",
            "run_id=match-logs&file=stdout.txt&offset=-1",
            "run_id=match-logs&file=stdout.txt&file=infolog.txt",
        ):
            with self.subTest(query=query):
                self.assertEqual(self._request(prefix + query)[0], 400)
        try:
            (run / "infolog.txt").symlink_to(private)
            (matches / "smoke-other").symlink_to(run, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"Cannot create symlinks: {error}")
        for run_id in ("match-logs", "smoke-other"):
            with self.subTest(run_id=run_id):
                self.assertEqual(self._request(prefix + f"run_id={run_id}&file=infolog.txt")[0], 400)

    @unittest.skipUnless(shutil.which("git"), "Git is required for project history")
    def test_checkpoint_diff_endpoint_auth_and_revision_validation(self):
        endpoint = "/api/history/diff"
        body = {"project": "ExampleAI"}
        self.assertEqual(self._request(endpoint, method="POST", body=body, token=False)[0], 401)
        self.assertEqual(self._request(endpoint, method="POST", body=body)[0], 400)
        self._request("/api/state")
        profile = self.projects / "ExampleAI" / "profiles" / "hard"
        (profile / "script" / "init.as").write_text("updated content", encoding="utf-8")
        status, diff, _ = self._request(endpoint, method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(diff["paths"], ["profiles/hard/script/init.as"])
        self.assertIn("+updated content", diff["patch"])
        self.assertEqual(self._request(endpoint, method="POST", body={**body, "commit": "HEAD"})[0], 400)

    @unittest.skipUnless(shutil.which("git"), "Git is required for project import")
    def test_project_mutations_and_zip_round_trip(self):
        def manage(action, **payload):
            return self._request("/api/project/manage", method="POST", body={
                "project": "ExampleAI", "action": action, **payload,
            })

        self.assertEqual(manage("rename_project", name="A renamed project")[0], 200)
        status, copied, _ = self._request("/api/clone", method="POST", body={
            "project": "ExampleAI", "profile": "hard", "name": "New profile",
        })
        self.assertEqual(status, 200)
        profile = copied["profile"]
        self.assertEqual(manage("rename_profile", profile=profile, name="Renamed profile")[0], 200)
        self.assertEqual(manage("delete_profile", profile="hard", confirm=True)[0], 400)
        self.assertEqual(manage("set_default", profile=profile)[0], 200)
        self.assertEqual(manage("delete_profile", profile="hard", confirm=True)[0], 200)
        self.assertEqual(manage("delete_profile", profile=profile, confirm=True)[0], 400)
        self.assertEqual(manage("delete_project")[0], 400)
        headers = {"X-Workshop-Token": self.server.session_token}
        request = urllib.request.Request(self.base + "/api/project/export?project=ExampleAI", headers=headers)
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.headers.get_content_type(), "application/zip")
            archive = response.read()
        deleted, detail, _ = manage("delete_project", confirm=True)
        self.assertEqual(deleted, 200, detail)
        import_request = urllib.request.Request(
            self.base + "/api/project/import", data=archive, headers=headers, method="POST",
        )
        with urllib.request.urlopen(import_request) as response:
            self.assertEqual(json.load(response), {"project": "ExampleAI", "profile": profile})
        state = self._request("/api/state")[1]
        self.assertEqual(state["projects"][0]["name"], "A renamed project")
        self.assertEqual(state["projects"][0]["default_profile"], profile)
        checkpoints = self._request("/api/history", method="POST", body={"project": "ExampleAI"})[1]
        self.assertEqual(len(checkpoints["checkpoints"]), 1)

    def test_workspace_preferences_survive_requests_after_selection_disappears(self):
        workspace = {"project": "UnavailableAI", "profile": "missing"}
        payload = {"workspace": workspace}
        self.assertEqual(self._request("/api/preferences", method="POST", body=payload, token=False)[0], 401)
        self.assertEqual(self._request("/api/preferences", method="POST", body=payload)[0], 200)
        from app.settings import load_studio_preferences
        self.assertEqual(load_studio_preferences(self.settings.with_name("studio-preferences.json")), payload)
        status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["preferences"], payload)
        self.assertEqual(state["projects"][0]["key"], "ExampleAI")
        self.assertEqual(self._request("/api/preferences", method="POST", body={"workspace": []})[0], 400)

    def test_faction_pairing_budget_preferences_round_trip(self):
        draft = {"game": "Game", "maps": ["Map"], "minutes": 12, "game_limit": 24, "seconds_limit": None,
                 "players": [], "limit_mode": "faction_pairings", "games_per_faction_pair": 3}
        payload = {"tournament": draft}
        self.assertEqual(self._request("/api/preferences", method="POST", body=payload)[0], 200)
        self.assertEqual(self._request("/api/state")[1]["preferences"], payload)
        invalid = {"tournament": {**draft, "games_per_faction_pair": True}}
        self.assertEqual(self._request("/api/preferences", method="POST", body=invalid)[0], 400)

    def test_start_box_preferences_round_trip_and_validate(self):
        start_options = {
            "starting_metal": 2000, "starting_energy": 5000,
            "starter_base": True, "build_turret": True, "start_box": "east_west",
        }
        draft = {
            "game": "Game", "maps": ["Map"], "minutes": 12, "game_limit": 24, "seconds_limit": None,
            "players": [], "start_options": start_options,
        }
        payload = {"tournament": draft}
        self.assertEqual(self._request("/api/preferences", method="POST", body=payload)[0], 200)
        self.assertEqual(self._request("/api/state")[1]["preferences"], payload)
        invalid = {"tournament": {**draft, "start_options": {**start_options, "start_box": "invalid"}}}
        self.assertEqual(self._request("/api/preferences", method="POST", body=invalid)[0], 400)

    def test_match_presets_endpoint_returns_vibes_preset(self):
        status, body, _ = self._request("/api/match/presets")
        self.assertEqual(status, 200)
        presets = body["presets"]
        ids = [p["id"] for p in presets]
        self.assertIn("vibes", ids)
        vibes = next(p for p in presets if p["id"] == "vibes")
        self.assertEqual(vibes["label"], "Vibes")
        self.assertEqual(vibes["default_button_label"], "Vibes default")
        self.assertIn("mod_option_fields", vibes)
        self.assertEqual(vibes["start_options"]["deathmode"], "com")
        self.assertEqual(vibes["start_options"]["start_box"], "default")
        self.assertTrue(vibes["start_options"]["extra_units"])
        self.assertTrue(vibes["start_options"]["tweakdefs"])
        self.assertTrue(vibes["start_options"]["tweakunits"])
        self.assertEqual(vibes["mod_option_fields"]["deathmode"], "com")
        self.assertTrue(vibes["mod_option_fields"]["extra_units"])

    def test_closing_one_tab_keeps_server_open_until_last_tab_closes(self):
        with (
            patch.object(self.server, "_schedule_client_expiry_locked"),
            patch.object(self.server, "_schedule_shutdown_locked") as schedule_shutdown,
        ):
            for client_id in ("tab-one", "tab-two"):
                status, response, _ = self._request(
                    "/api/client/heartbeat", method="POST", body={"client_id": client_id},
                )
                self.assertEqual(status, 200)
                self.assertEqual(response, {"ok": True})
            status, _, _ = self._request(
                "/api/client/close", method="POST", body={"client_id": "tab-one"},
            )
            self.assertEqual(status, 200)
            schedule_shutdown.assert_not_called()
            status, _, _ = self._request(
                "/api/client/close", method="POST", body={"client_id": "tab-two"},
            )
            self.assertEqual(status, 200)
            schedule_shutdown.assert_called_once()

    def test_browser_idle_shutdown_waits_for_unattended_work(self):
        with (
            patch.object(self.server.match_service, "is_busy", side_effect=[True, False]),
            patch.object(self.server, "_schedule_shutdown_locked") as retry,
            patch.object(self.server, "shutdown") as shutdown,
        ):
            self.server._shutdown_if_idle()
            retry.assert_called_once()
            shutdown.assert_not_called()
            self.server._shutdown_if_idle()
            shutdown.assert_called_once()

    def test_expired_page_heartbeat_schedules_server_shutdown(self):
        with (
            patch("app.studio_server.time.monotonic", return_value=0),
            patch.object(self.server, "_schedule_client_expiry_locked"),
            patch.object(self.server, "_schedule_shutdown_locked") as schedule_shutdown,
        ):
            self.server.register_client("abandoned-tab")
            with patch("app.studio_server.time.monotonic", return_value=120):
                self.server._expire_clients()
            schedule_shutdown.assert_called_once()
            self.assertEqual(self.server._clients, {})

    def test_server_does_not_log_expected_client_disconnects(self):
        error = ConnectionResetError("client closed the connection")
        with (
            patch("app.studio_server.sys.exc_info", return_value=(ConnectionResetError, error, None)),
            redirect_stderr(io.StringIO()) as output,
        ):
            self.server.handle_error(None, None)
        self.assertEqual(output.getvalue(), "")

    def test_authenticated_api_request_with_client_header_refreshes_liveness(self):
        with (
            patch.object(self.server, "_schedule_client_expiry_locked"),
            patch("app.studio_server.CLIENT_SHUTDOWN_DELAY", 60),
        ):
            self.server.register_client("tab-one")
            self.server.close_client("tab-one")
            self.assertIsNotNone(self.server._shutdown_timer)
            self.assertEqual(self.server._clients, {})

            # Invalid format or unauthenticated request must not register the client.
            self.assertEqual(self._request("/api/settings", headers={"X-Workshop-Client": "bad client!"})[0], 200)
            self.assertEqual(self.server._clients, {})
            self.assertEqual(
                self._request("/api/settings", token=False, headers={"X-Workshop-Client": "tab-one"})[0],
                401,
            )
            self.assertEqual(self.server._clients, {})

            # Valid authenticated GET refreshes client liveness and cancels pending shutdown.
            status, _, _ = self._request("/api/settings", headers={"X-Workshop-Client": "tab-one"})
            self.assertEqual(status, 200)
            self.assertIn("tab-one", self.server._clients)
            self.assertIsNone(self.server._shutdown_timer)

            # /api/client/close with X-Workshop-Client still closes the client instead of re-registering it.
            status, _, _ = self._request(
                "/api/client/close",
                method="POST",
                body={"client_id": "tab-one"},
                headers={"X-Workshop-Client": "tab-one"},
            )
            self.assertEqual(status, 200)
            self.assertNotIn("tab-one", self.server._clients)

    def test_connection_close_header_emitted_when_handler_closes_socket(self):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(
                "POST",
                "/api/save",
                body=b"{}",
                headers={
                    "Host": f"127.0.0.1:{self.server.server_port}",
                    "X-Workshop-Token": self.server.session_token,
                    "Content-Type": "application/json",
                    "Transfer-Encoding": "chunked",
                },
            )
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 400)
            self.assertEqual(response.getheader("Connection"), "close")
        finally:
            conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            with self.server._client_lock:
                self.server._shutdown_started = True
            try:
                conn.request(
                    "GET",
                    "/api/settings",
                    headers={
                        "Host": f"127.0.0.1:{self.server.server_port}",
                        "X-Workshop-Token": self.server.session_token,
                    },
                )
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, 503)
                self.assertEqual(response.getheader("Connection"), "close")
            finally:
                with self.server._client_lock:
                    self.server._shutdown_started = False
        finally:
            conn.close()

    def test_state_includes_default_installation_guess(self):
        guessed = Path("C:/Users/example/AppData/Local/Programs/Beyond-All-Reason")
        with patch("app.studio_server.discovery.default_root", return_value=guessed):
            status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["default_bar_root"], str(guessed))

        with patch("app.studio_server.discovery.default_root", return_value=None):
            status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertIsNone(state["default_bar_root"])

    def test_unit_icons_are_authenticated_and_use_selected_installation(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Install Pillow to test unit icon conversion.")
        root = self.settings.parent / "bar"
        folder = root / "data" / "games" / "BAR.sdd" / "unitpics"
        folder.mkdir(parents=True)
        Image.new("RGB", (2, 2), "red").save(folder / "armck.dds", format="DDS")
        save_settings(self.settings, Settings(str(root), "engine"))
        self.assertEqual(self._request("/api/unit-icons", token=False)[0], 401)
        self.assertTrue(self._request("/api/unit-icons")[1]["available"])
        self.assertEqual(self._request("/api/unit-icon/armck", token=False)[0], 401)
        self.assertEqual(self._request("/api/unit-icon/missing")[0], 404)
        self.assertEqual(self._request("/api/unit-icon/armck.dds")[0], 400)
        request = urllib.request.Request(
            self.base + "/api/unit-icon/ARMCK",
            headers={"X-Workshop-Token": self.server.session_token},
        )
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.headers.get_content_type(), "image/png")
            with Image.open(io.BytesIO(response.read())) as image:
                self.assertEqual(image.getpixel((0, 0))[:3], (255, 0, 0))
        other_root = self.settings.parent / "other-bar"
        other_folder = other_root / "data" / "games" / "BAR.sdd" / "unitpics"
        other_folder.mkdir(parents=True)
        Image.new("RGB", (2, 2), "blue").save(other_folder / "armck.dds", format="DDS")
        save_settings(self.settings, Settings(str(other_root), "engine"))
        with urllib.request.urlopen(request) as response:
            with Image.open(io.BytesIO(response.read())) as image:
                self.assertEqual(image.getpixel((0, 0))[:3], (0, 0, 255))

    def test_latest_catalog_requires_token_and_reads_existing_scan(self):
        folder = self.server.match_service.local_data / "scans" / "catalog-test"
        folder.mkdir(parents=True)
        catalog = {"game": "Game", "units": [{"id": "armlab", "name": "Bot Lab", "builds": []}], "warnings": []}
        (folder / "units.json").write_text(json.dumps(catalog), encoding="utf-8")
        self.assertEqual(self._request("/api/catalog/latest", token=False)[0], 401)
        status, data, _ = self._request("/api/catalog/latest")
        self.assertEqual(status, 200)
        self.assertEqual(data["catalog"], catalog)

    def test_profile_round_trips_utf8_and_newlines_and_detects_conflicts(self):
        status, result, _ = self._request("/api/profile?project=ExampleAI&profile=hard")
        self.assertEqual(status, 200)
        file_data = next(item for item in result["files"] if item["path"] == "config/settings.json")
        self.assertEqual(file_data["text"], '{\r\n  "name": "é"\r\n}\r\n')
        self.assertEqual(file_data["sha256"], hashlib.sha256(file_data["text"].encode("utf-8")).hexdigest())

        updated_text = file_data["text"].replace("é", "ø")
        save_body = {
            "project": "ExampleAI",
            "profile": "hard",
            "files": [{
                "path": file_data["path"],
                "text": updated_text,
                "sha256": file_data["sha256"],
            }],
        }
        status, _, _ = self._request("/api/save", method="POST", body=save_body)
        self.assertEqual(status, 200)
        saved_path = self.projects / "ExampleAI" / "profiles" / "hard" / "config" / "settings.json"
        self.assertEqual(saved_path.read_bytes(), updated_text.encode("utf-8"))

        save_body["files"][0]["text"] = "stale"
        status, error, _ = self._request("/api/save", method="POST", body=save_body)
        self.assertEqual(status, 400)
        self.assertIn("changed outside", error["error"])
        self.assertEqual(saved_path.read_bytes(), updated_text.encode("utf-8"))

    def test_save_rejects_traversal_and_duplicate_paths_without_changes(self):
        profile = self.projects / "ExampleAI" / "profiles" / "hard"
        target = profile / "config" / "settings.json"
        original = target.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        base = {"project": "ExampleAI", "profile": "hard"}
        traversal = dict(base, files=[{"path": "../outside", "text": "x", "sha256": digest}])
        status, _, _ = self._request("/api/save", method="POST", body=traversal)
        self.assertEqual(status, 400)
        duplicate = dict(base, files=[
            {"path": "config/settings.json", "text": "x", "sha256": digest},
            {"path": "config/settings.json", "text": "y", "sha256": digest},
        ])
        status, _, _ = self._request("/api/save", method="POST", body=duplicate)
        self.assertEqual(status, 400)
        self.assertEqual(target.read_bytes(), original)

    @unittest.skipUnless(shutil.which("git"), "Git is required for project history")
    def test_clone_project_copies_all_profiles_and_updates_only_the_copy(self):
        source = self.projects / "ExampleAI"
        (source / "profiles" / "hard" / "script" / "nested").mkdir()
        (source / "profiles" / "hard" / "script" / "nested" / "custom.as").write_text(
            "independent", encoding="utf-8"
        )
        clone_source = source / "profiles" / "hard"
        from app.projects import clone_profile

        clone_profile(source, "Fast", "hard")
        self.assertEqual(self._request("/api/state")[0], 200)
        original_log = self._request("/api/history", method="POST", body={"project": "ExampleAI"})[1]["checkpoints"]
        status, result, _ = self._request(
            "/api/clone-project",
            method="POST",
            body={"project": "ExampleAI", "name": "Copied AI"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result, {"project": "CopiedAI", "name": "Copied AI"})
        copied = self.projects / "CopiedAI"
        self.assertTrue((copied / ".git").is_dir())
        self.assertEqual(self._request("/api/state")[0], 200)
        copied_log = self._request("/api/history", method="POST", body={"project": "CopiedAI"})[1]["checkpoints"]
        self.assertEqual(len(copied_log), 1)
        self.assertNotEqual(copied_log[0]["id"], original_log[0]["id"])
        self.assertEqual(json.loads((copied / "project.json").read_text())["short_name"], "CopiedAI")
        self.assertEqual(json.loads((copied / "project.json").read_text())["name"], "Copied AI")
        self.assertEqual(
            {path.name for path in (copied / "profiles").iterdir()},
            {path.name for path in (source / "profiles").iterdir()},
        )
        copied_file = copied / "profiles" / "hard" / "script" / "nested" / "custom.as"
        self.assertEqual(copied_file.read_text(encoding="utf-8"), "independent")
        copied_file.write_text("changed", encoding="utf-8")
        self.assertEqual(
            (clone_source / "script" / "nested" / "custom.as").read_text(encoding="utf-8"),
            "independent",
        )
        status, error, _ = self._request(
            "/api/clone-project",
            method="POST",
            body={"project": "ExampleAI", "name": "Copied AI"},
        )
        self.assertEqual(status, 400)
        self.assertIn("already exists", error["error"])

    @unittest.skipUnless(shutil.which("git"), "Git is required for project history")
    def test_project_history_initializes_checkpoints_and_refuses_dirty_restore(self):
        status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertIsNone(state["projects"][0]["history_error"])
        status, history, _ = self._request("/api/history", method="POST", body={"project": "ExampleAI"})
        self.assertEqual(status, 200)
        baseline = history["checkpoints"][0]["id"]
        target = self.projects / "ExampleAI" / "profiles" / "hard" / "config" / "settings.json"
        target.write_text('{"name":"new"}', encoding="utf-8")
        status, history, _ = self._request("/api/history/checkpoint", method="POST",
                                           body={"project": "ExampleAI", "description": "New settings"})
        self.assertEqual(status, 200)
        self.assertEqual(history["checkpoints"][0]["description"], "New settings")
        target.write_text("external edit", encoding="utf-8")
        body = {"project": "ExampleAI", "commit": baseline, "confirm": True}
        status, _, _ = self._request("/api/history/restore", method="POST",
                                     body={"project": "ExampleAI", "commit": baseline})
        self.assertEqual(status, 400)
        status, error, _ = self._request("/api/history/restore", method="POST", body=body)
        self.assertEqual(status, 400)
        self.assertIn("uncheckpointed", error["error"])
        self.assertEqual(target.read_text(encoding="utf-8"), "external edit")
        target.write_text('{"name":"new"}', encoding="utf-8")
        self.assertEqual(self._request("/api/history/restore", method="POST", body=body)[0], 200)
        self.assertIn('"name": "é"', target.read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("git"), "Git is required for project history")
    def test_unmanaged_git_is_reported_without_blocking_profile(self):
        project = self.projects / "ExampleAI"
        subprocess.run(["git", "init", "--quiet", str(project)], check=True)
        status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertIn("not managed", state["projects"][0]["history_error"])
        self.assertEqual(self._request("/api/profile?project=ExampleAI&profile=hard")[0], 200)
        self.assertFalse((project / ".git" / "bar-ai-studio-history").exists())

    def test_match_service_status_scan_and_cancel_errors(self):
        status, state, _ = self._request("/api/match/status")
        self.assertEqual(status, 200)
        self.assertEqual(state["state"], "idle")
        status, error, _ = self._request("/api/match/cancel", method="POST")
        self.assertEqual(status, 400)
        self.assertIn("No scan or match is running", error["error"])
        status, error, _ = self._request(
            "/api/match/start", method="POST",
            body={"bar_root": "unused"},
        )
        self.assertEqual(status, 400)
        self.assertIn("Missing required", error["error"])

        status, started, _ = self._request(
            "/api/match/scan", method="POST",
            body={"bar_root": str(self.projects / "missing-bar-root"), "engine": "missing"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(started["operation"], "scan")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status, state, _ = self._request("/api/match/status")
            if state["state"] == "failed":
                break
            time.sleep(0.02)
        self.assertEqual(state["state"], "failed")
        self.assertIn("BAR data directory not found", state["error"])

    def test_match_cache_endpoint_requires_token_and_returns_saved_content(self):
        content = {"games": ["Game"]}
        with patch.object(self.server.match_service, "cached_content", return_value=content) as cached:
            body = {"bar_root": "C:\\BAR", "engine": "engine"}
            self.assertEqual(self._request("/api/match/cache", method="POST", body=body, token=False)[0], 401)
            status, result, _ = self._request("/api/match/cache", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(result, {"content": content})
        cached.assert_called_once_with("C:\\BAR", "engine")

    def test_install_prompts_are_confirmed_one_at_a_time_before_changes(self):
        install_temp = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(install_temp.cleanup)
        bar_root = Path(install_temp.name)
        data = bar_root / "data"
        engine = "engine1"
        stock = data / "engine" / engine / "AI" / "Skirmish" / "BARb" / "stable"
        stock.mkdir(parents=True)
        (stock / "AIInfo.lua").write_text(
            "local infos = {\n"
            "{ key = 'shortName', value = 'BARb' },\n"
            "{ key = 'version', value = 'stable' },\n"
            "{ key = 'name', value = 'BARbarIAn' },\n"
            "}\nreturn infos\n",
            encoding="utf-8",
        )
        (stock / "AIOptions.lua").write_text(
            "local options = {\n{key='profile', def='hard'},\n{key='game_config', def=true},\n}\nreturn options\n",
            encoding="utf-8",
        )
        (stock / "SkirmishAI.dll").write_bytes(b"stock")
        (data / "engine" / engine / "spring-headless.exe").write_bytes(b"engine")
        (data / "launcher_cfg.json").write_text('{"config":"setup1"}', encoding="utf-8")
        (data / "config.json").write_text(json.dumps({
            "setups": [{"package": {"id": "setup1"}, "launch": {"engine": engine}}],
        }), encoding="utf-8")
        lobby = data / "LuaMenu" / "configs" / "gameConfig" / "byar" / "aiSimpleName.lua"
        lobby.parent.mkdir(parents=True)
        lobby.write_text(
            "local subnameMap = { ['Existing 1'] = 'Existing' }\n"
            "local function GetAiSimpleName(name)\n    return subnameMap[name]\nend\n"
            "local simpleAiOrder = { ['Existing 1'] = 7 }\n"
            "local aiTooltip = { ['Existing 1'] = 'Existing' }\n"
            "return { GetAiSimpleName = GetAiSimpleName, simpleAiOrder = simpleAiOrder, "
            "aiTooltip = aiTooltip }\n",
            encoding="utf-8",
        )
        old_lobby = lobby.read_text(encoding="utf-8")
        target = data / "engine" / engine / "AI" / "Skirmish" / "ExampleAI" / "1"
        target.mkdir(parents=True)
        (target / "important.txt").write_text("keep until confirmed", encoding="utf-8")

        first_prompt = (
            "Extend the existing shared lobby AI-name file without replacing its entries?\n\n"
            + str(lobby)
        )
        second_prompt = (
            "Replace the existing unmanaged AI files?\n\n"
            + str(target)
            + "\n\nThe replaced files will not be restored on removal."
        )
        body = {"project": "ExampleAI", "bar_root": str(bar_root), "engine": engine, "confirmations": []}
        status, response, _ = self._request("/api/install", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(response, {"confirmation": first_prompt})
        self.assertEqual(lobby.read_text(encoding="utf-8"), old_lobby)
        self.assertEqual((target / "important.txt").read_text(encoding="utf-8"), "keep until confirmed")

        body["confirmations"] = [first_prompt]
        status, response, _ = self._request("/api/install", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(response, {"confirmation": second_prompt})
        self.assertEqual(lobby.read_text(encoding="utf-8"), old_lobby)
        self.assertEqual((target / "important.txt").read_text(encoding="utf-8"), "keep until confirmed")

        body["confirmations"] = [first_prompt, second_prompt]
        status, response, _ = self._request("/api/install", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(response["engine"], engine)
        self.assertTrue((target / "AIInfo.lua").is_file())
        self.assertIn("Existing 1", lobby.read_text(encoding="utf-8"))
        self.assertIn("ExampleAI 1", lobby.read_text(encoding="utf-8"))

        body["confirmations"] = []
        status, response, _ = self._request("/api/install", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertFalse(response["changed"])

        body["confirm"] = True
        status, error, _ = self._request("/api/install", method="POST", body=body)
        self.assertEqual(status, 400)
        self.assertIn("confirm boolean is no longer supported", error["error"])

    def test_remove_returns_confirmation_then_removes_selected_project(self):
        bar_root = self.projects / "bar-root"
        data = bar_root / "data"
        target = data / "engine" / "engine1" / "AI" / "Skirmish" / "ExampleAI" / "1"
        (data / "engine" / "engine1").mkdir(parents=True)
        prompt = "Installed AI files have been modified. Remove them anyway?\n\n" + str(target)
        found = SimpleNamespace(data=data, engines=("engine1",))

        def remove_with_confirmation(short_name, selected_data, engine, confirm):
            self.assertEqual(short_name, "ExampleAI")
            self.assertEqual(selected_data, data)
            self.assertEqual(engine, "engine1")
            confirm(prompt)
            return target

        body = {
            "project": "ExampleAI", "bar_root": str(bar_root), "engine": "engine1",
            "confirmations": [],
        }
        with (
            patch("app.studio_server.discovery.discover", return_value=found),
            patch("app.studio_server.installation.remove_installed", side_effect=remove_with_confirmation) as remove,
        ):
            status, response, _ = self._request("/api/remove", method="POST", body=body)
            self.assertEqual(status, 200)
            self.assertEqual(response, {"confirmation": prompt})
            remove.assert_called_once()

            body["confirmations"] = [prompt]
            status, response, _ = self._request("/api/remove", method="POST", body=body)
            self.assertEqual(status, 200)
            self.assertEqual(response, {
                "path": str(target), "project": "ExampleAI", "engine": "engine1", "cache_updated": False,
            })
            self.assertEqual(remove.call_count, 2)

    def test_sources_and_create_project_use_a_fresh_exact_source_label(self):
        source_data = self.projects / "bar-data"
        found = SimpleNamespace(data=source_data, game_directory=source_data / "games" / "BAR.sdd")
        source = GameSource("BAR (byar:stable, 12345678)", "BAR", source_data, "1" * 32)
        stock = self.projects / "extracted-stock"
        created = self.projects / "FreshAI"
        with (
            patch("app.studio_server.discovery.discover", return_value=found) as discover,
            patch("app.studio_server.game_sources.list_game_sources", return_value=([source], source)) as listed,
            patch("app.studio_server.game_sources.stock_directory", return_value=nullcontext(stock)) as extracted,
            patch("app.studio_server.projects.create_project", return_value=created) as create,
            patch("app.studio_server.StudioRequestHandler._initialize_history", return_value=None),
        ):
            status, response, _ = self._request(
                "/api/sources", method="POST", body={"bar_root": "C:/BAR"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(response, {
                "sources": [{"label": source.label, "game_name": "BAR"}],
                "suggested": source.label,
            })
            status, response, _ = self._request(
                "/api/create-project", method="POST",
                body={"bar_root": "C:/BAR", "source": source.label, "name": "Fresh AI"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(response, {"project": "FreshAI", "profile": "hard", "name": "Fresh AI"})
            self.assertEqual(discover.call_count, 2)
            self.assertEqual(listed.call_count, 2)
            extracted.assert_called_once_with(source, self.projects)
            create.assert_called_once_with(
                self.projects, "Fresh AI", stock, source_label=source.label,
            )

        with (
            patch("app.studio_server.discovery.discover", return_value=found),
            patch("app.studio_server.game_sources.list_game_sources", return_value=([], None)),
            patch("app.studio_server.projects.create_project") as create,
        ):
            status, error, _ = self._request(
                "/api/create-project", method="POST",
                body={"bar_root": "C:/BAR", "source": source.label, "name": "Fresh AI"},
            )
            self.assertEqual(status, 400)
            self.assertIn("source is no longer available", error["error"])
            create.assert_not_called()

    def test_create_project_with_scratch_template_initializes_minimal_cpp_project(self):
        with patch("app.studio_server.StudioRequestHandler._initialize_history", return_value=None):
            status, response, _ = self._request(
                "/api/create-project", method="POST",
                body={"template": "scratch", "name": "Scratch Bot"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(response, {
                "project": "ScratchBot",
                "profile": "default",
                "name": "Scratch Bot",
            })
            cpp_status_code, cpp_info, _ = self._request("/api/cpp?project=ScratchBot")
            self.assertEqual(cpp_status_code, 200)
            self.assertTrue(cpp_info["enabled"])
            self.assertTrue(cpp_info["valid"])
            self.assertEqual(self._request("/api/cpp?project=ScratchBot&profile=default")[0], 400)

            bad_status, bad_error, _ = self._request(
                "/api/create-project", method="POST",
                body={"template": "unknown", "name": "Bad Bot"},
            )
            self.assertEqual(bad_status, 400)
            self.assertIn("valid AI template", bad_error["error"])

    def test_create_project_with_rust_template_initializes_minimal_rust_project_and_builds(self):
        from app import native_runtime, rust_build

        with patch("app.studio_server.StudioRequestHandler._initialize_history", return_value=None):
            status, response, _ = self._request(
                "/api/create-project", method="POST",
                body={"template": "rust", "name": "Rust Bot"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(response, {
                "project": "RustBot",
                "profile": "default",
                "name": "Rust Bot",
            })
            cpp_status_code, cpp_info, _ = self._request("/api/cpp?project=RustBot")
            self.assertEqual(cpp_status_code, 200)
            self.assertTrue(cpp_info["enabled"])
            self.assertTrue(cpp_info["valid"])
            self.assertEqual(cpp_info["language"], "rust")
            self.assertEqual(cpp_info["directory"], "rust")
            self.assertEqual(self._request("/api/cpp?project=RustBot&profile=default")[0], 400)

            self.assertEqual(self._request("/api/preferences", method="POST", body={
                "workspace": {"project": "RustBot", "profile": "default"},
            })[0], 200)
            listed = self._request("/api/cpp/selected?project=RustBot&action=list")[1]["files"]
            self.assertIn("src/lib.rs", listed)
            lib_file = self._request("/api/cpp/selected?project=RustBot&action=read&path=src%2Flib.rs")[1]
            self.assertIn("handleEvent", lib_file["text"])
            saved_status, saved, _ = self._request("/api/cpp/selected", method="POST", body={
                "project": "RustBot", "action": "save",
                "path": "src/lib.rs", "sha256": lib_file["sha256"],
                "text": lib_file["text"] + "\n// edited\n",
            })
            self.assertEqual(saved_status, 200)
            self.assertNotEqual(saved["sha256"], lib_file["sha256"])

            prereqs = {
                "ready": True, "legacy_ready": True, "engine": rust_build.ENGINE,
                "toolchain": "rust", "message": "Rust ready",
            }
            with patch("app.rust_build.prerequisites", return_value=prereqs) as rust_prereqs:
                p_status, p_body, _ = self._request("/api/cpp?project=RustBot&action=prerequisites")
                self.assertEqual(p_status, 200)
                self.assertEqual(p_body["prerequisites"]["toolchain"], "rust")
                rust_prereqs.assert_called_once()

                def fake_rust_build(runtime, output, log_path, *, stop, target_cache=None, stage_dir=None, **_kwargs):
                    self.assertEqual(runtime.recipe, native_runtime.RUST_WINDOWS_X64)
                    self.assertIsNotNone(target_cache)
                    self.assertEqual(target_cache.name, "shared")
                    self.assertIsNotNone(stage_dir)
                    self.assertEqual(stage_dir.name, "RustBot")
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_path.write_text("Compiled Rust fixture", encoding="utf-8")
                    dll_bytes = bytearray(512)
                    dll_bytes[:2] = b"MZ"
                    struct.pack_into("<I", dll_bytes, 0x3c, 0x80)
                    dll_bytes[0x80:0x84] = b"PE\0\0"
                    struct.pack_into("<HHIIIHH", dll_bytes, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
                    struct.pack_into("<H", dll_bytes, 0x98, 0x20b)
                    output.write_bytes(dll_bytes)
                    return {
                        "recipe": rust_build.RECIPE,
                        "engine": rust_build.ENGINE,
                        "engine_revision": rust_build.ENGINE_REVISION,
                        "compiler_image": "local:rustc-test",
                        "build_type": "Release",
                        "source_sha256": runtime.source_sha256,
                        "dll_sha256": hashlib.sha256(dll_bytes).hexdigest(),
                    }

                with patch("app.rust_build.build", side_effect=fake_rust_build):
                    b_status, b_body, _ = self._request("/api/cpp", method="POST", body={
                        "project": "RustBot", "action": "build",
                    })
                    self.assertEqual(b_status, 200)
                    self.assertEqual(b_body["build"]["language"], "rust")
                    self.server.runtime_builds.worker.join(10)

            after_build = self._request("/api/cpp?project=RustBot")[1]
            self.assertFalse(after_build["dll_stale"])
            attached = native_runtime.attached(self.projects / "RustBot")
            self.assertTrue(attached.from_rust)

            # Editing a Rust source marks the built DLL stale until rebuilt
            cargo = self.projects / "RustBot" / "rust" / "Cargo.toml"
            cargo.write_bytes(cargo.read_bytes() + b"\n# stale check\n")
            self.assertTrue(self._request("/api/cpp?project=RustBot")[1]["dll_stale"])

            # Having both cpp/ and rust/ reports an explicit status error
            (self.projects / "RustBot" / "cpp").mkdir()
            both_status, both_body, _ = self._request("/api/cpp?project=RustBot")
            self.assertEqual(both_status, 200)
            self.assertFalse(both_body["valid"])
            self.assertIn("both cpp and rust", both_body["error"])

    def test_state_and_migrate_native_endpoints_detect_and_upgrade_legacy_projects(self):
        # Modern project omits legacy_native
        status, state, _ = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertNotIn("legacy_native", state["projects"][0])

        # Add legacy per-profile cpp/ and stock override
        project = self.projects / "ExampleAI"
        hard = project / "profiles" / "hard"
        (hard / "cpp" / "src").mkdir(parents=True)
        (hard / "cpp" / "data").mkdir()
        (hard / "cpp" / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.27)\n", encoding="utf-8")
        (hard / "cpp" / "data" / "AIInfo.lua").write_text("return {}\n", encoding="utf-8")
        (hard / "cpp" / "src" / "AIExport.cpp").write_text("int x = 1;\n", encoding="utf-8")
        self._request("/api/clone", method="POST", body={"project": "ExampleAI", "profile": "hard", "name": "Easy"})
        easy = project / "profiles" / "easy"
        (easy / "profile.json").write_text(json.dumps({"name": "Easy", "native": "stock"}), encoding="utf-8")

        for endpoint in ("/api/state", "/api/projects"):
            code, payload, _ = self._request(endpoint)
            self.assertEqual(code, 200)
            legacy = payload["projects"][0]["legacy_native"]
            self.assertTrue(legacy["can_auto_upgrade"])
            self.assertEqual([item["key"] for item in legacy["profile_cpp"]], ["hard"])
            self.assertEqual([item["key"] for item in legacy["stock_overrides"]], ["easy"])

        # Auth and request validation
        self.assertEqual(
            self._request("/api/project/migrate-native", method="POST",
                          body={"project": "ExampleAI", "action": "auto_upgrade"}, token=False)[0],
            401,
        )
        self.assertEqual(
            self._request("/api/project/migrate-native", method="POST",
                          body={"project": "ExampleAI", "action": "auto_upgrade", "replace": "yes"})[0],
            400,
        )

        # Refused while a native build is running for this project
        self.server.runtime_builds.job = {"id": "b1", "project": "ExampleAI", "state": "running"}
        try:
            busy_status, busy_body, _ = self._request(
                "/api/project/migrate-native", method="POST",
                body={"project": "ExampleAI", "action": "auto_upgrade"},
            )
            self.assertEqual(busy_status, 400)
            self.assertIn("running native build", busy_body["error"])
        finally:
            self.server.runtime_builds.job = None

        # Auto-upgrade succeeds and clears legacy_native
        up_status, up_body, _ = self._request(
            "/api/project/migrate-native", method="POST",
            body={"project": "ExampleAI", "action": "auto_upgrade"},
        )
        self.assertEqual(up_status, 200)
        self.assertIsNone(up_body["legacy_native"])
        self.assertTrue((project / "cpp" / "src" / "AIExport.cpp").is_file())
        self.assertFalse((hard / "cpp").exists())
        self.assertNotIn("legacy_native", self._request("/api/state")[1]["projects"][0])

        # Split profile via endpoint creates a new project
        (easy / "cpp" / "src").mkdir(parents=True)
        (easy / "cpp" / "data").mkdir()
        (easy / "cpp" / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.27)\n", encoding="utf-8")
        (easy / "cpp" / "data" / "AIInfo.lua").write_text("return {}\n", encoding="utf-8")
        (easy / "cpp" / "src" / "AIExport.cpp").write_text("int y = 2;\n", encoding="utf-8")
        split_status, split_body, _ = self._request(
            "/api/project/migrate-native", method="POST",
            body={
                "project": "ExampleAI",
                "action": "split_profile",
                "profile": "easy",
                "name": "Easy Native",
                "remove_from_source": True,
            },
        )
        self.assertEqual(split_status, 200)
        self.assertEqual(split_body["created_project"]["key"], "EasyNative")
        self.assertEqual(split_body["removed_profile"], "easy")
        self.assertTrue((self.projects / "EasyNative" / "cpp" / "src" / "AIExport.cpp").is_file())


class StudioInstallSeriesHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        stock = self.root / "stock"
        (stock / "config" / "hard").mkdir(parents=True)
        (stock / "script" / "hard").mkdir(parents=True)
        (stock / "config" / "hard" / "settings.json").write_text("{}", encoding="utf-8")
        (stock / "script" / "hard" / "init.as").write_text("init", encoding="utf-8")
        (stock / "script" / "hard" / "main.as").write_text("main", encoding="utf-8")
        self.projects = self.root / "projects"
        create_project(self.projects, "Example AI", stock)
        self.settings = self.root / "settings.json"
        self.studio = self.root / "studio"
        self.studio.mkdir()
        (self.studio / "index.html").write_text("editor", encoding="utf-8")
        self.server = StudioServer(
            ("127.0.0.1", 0),
            projects_root=self.projects,
            settings_path=self.settings,
            studio_root=self.studio,
        )
        self.server.match_service = MatchService(self.root, projects_root=self.projects)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close_server)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def _close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _request(self, path, *, method="GET", body=None, token=True):
        headers = {"X-Workshop-Token": self.server.session_token} if token else {}
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        return response.status, json.loads(response.read().decode("utf-8"))

    def _setup_bar(self):
        bar_root = self.root / "bar"
        data = bar_root / "data"
        engine = "engine1"
        stock = data / "engine" / engine / "AI" / "Skirmish" / "BARb" / "stable"
        stock.mkdir(parents=True)
        (stock / "AIInfo.lua").write_text(
            "local infos = {\n"
            "{ key = 'shortName', value = 'BARb' },\n"
            "{ key = 'version', value = 'stable' },\n"
            "{ key = 'name', value = 'BARbarIAn' },\n"
            "}\nreturn infos\n",
            encoding="utf-8",
        )
        (stock / "AIOptions.lua").write_text(
            "local options = {\n{key='profile', def='hard'},\n{key='game_config', def=true},\n}\nreturn options\n",
            encoding="utf-8",
        )
        (stock / "SkirmishAI.dll").write_bytes(b"stock")
        (data / "engine" / engine / "spring-headless.exe").write_bytes(b"engine")
        (data / "launcher_cfg.json").write_text('{"config":"setup1"}', encoding="utf-8")
        (data / "config.json").write_text(json.dumps({
            "setups": [{"package": {"id": "setup1"}, "launch": {"engine": engine}}],
        }), encoding="utf-8")
        return bar_root, data, engine

    def test_first_install_and_orphan_removal_reconcile_live_and_saved_inventory(self):
        bar_root, data, engine = self._setup_bar()
        content = {
            "maps": [{"name": "Map", "width": 512, "height": 512}],
            "games": ["Game"],
            "ais": [{"short_name": "BARb", "version": "stable", "name": "BARbarIAn", "profiles": []}],
            "warnings": [],
        }
        with patch("app.studio_matches.headless.scan_content", return_value=content):
            self.assertEqual(self._request("/api/match/scan", method="POST", body={
                "bar_root": str(bar_root), "engine": engine,
            })[0], 200)
            deadline = time.monotonic() + 4
            while self.server.match_service.is_busy("scan") and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(self.server.match_service.status()["state"], "completed")
        body = {"project": "ExampleAI", "bar_root": str(bar_root), "engine": engine, "confirmations": []}
        status, response = self._request("/api/install", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertTrue(response["cache_updated"])
        target = Path(response["path"])
        cached = self.server.match_service.cached_content(bar_root, engine)
        self.assertEqual({entry["short_name"] for entry in cached["ais"]}, {"BARb", "ExampleAI"})
        self.assertEqual(self.server.match_service.status()["result"]["content"], cached)
        second_engine = "engine2"
        shutil.copytree(data / "engine" / engine / "AI" / "Skirmish" / "BARb",
                        data / "engine" / second_engine / "AI" / "Skirmish" / "BARb")
        status, second = self._request("/api/install", method="POST", body={**body, "engine": second_engine})
        self.assertEqual(status, 200)
        second_target = Path(second["path"])
        invalid_target = second_target.parent.parent / "DamagedAI" / "1"
        invalid_target.mkdir(parents=True)
        (invalid_target / ".bar-ai-editor.json").write_text("{broken", encoding="utf-8")

        status, _ = self._request("/api/project/manage", method="POST", body={
            "action": "delete_project", "project": "ExampleAI", "confirm": True,
        })
        self.assertEqual(status, 200)
        status, response = self._request("/api/installations/managed", method="POST", body={
            "bar_root": str(bar_root),
        })
        self.assertEqual(status, 200)
        self.assertEqual([(entry["project"], entry["engine"]) for entry in response["installations"]],
                         [("ExampleAI", engine), ("ExampleAI", second_engine)])
        self.assertEqual(len(response["issues"]), 1)
        self.assertIn("DamagedAI", response["issues"][0])
        status, response = self._request("/api/remove", method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertTrue(response["cache_updated"])
        self.assertFalse(target.exists())
        self.assertTrue(second_target.exists())
        cached = MatchService(self.projects.parent).cached_content(bar_root, engine)
        self.assertEqual([entry["short_name"] for entry in cached["ais"]], ["BARb"])
        self.assertEqual(self.server.match_service.status()["result"]["content"], cached)

    def test_install_is_rejected_while_scan_can_publish_stale_content(self):
        bar_root, _data, engine = self._setup_bar()
        scan_started = threading.Event()
        scan_continue = threading.Event()

        def scan(*_args, **_kwargs):
            scan_started.set()
            scan_continue.wait(timeout=5)
            return {"maps": [], "games": [], "ais": [], "warnings": []}

        with patch("app.studio_matches.headless.scan_content", side_effect=scan):
            try:
                body = {"bar_root": str(bar_root), "engine": engine}
                self.assertEqual(self._request("/api/match/scan", method="POST", body=body)[0], 200)
                self.assertTrue(scan_started.wait(timeout=3))
                status, response = self._request("/api/install", method="POST", body={
                    **body, "project": "ExampleAI", "confirmations": [],
                })
                self.assertEqual(status, 400)
                self.assertIn("scan", response["error"].lower())
            finally:
                scan_continue.set()

    def test_install_status_endpoint_and_cache_sync_on_install(self):
        self.assertEqual(self._request("/api/install-status?project=ExampleAI", token=False)[0], 401)
        status, info = self._request("/api/install-status?project=ExampleAI")
        self.assertEqual(status, 200)
        self.assertEqual(info["status"], "not_configured")

        bar_root, data, engine = self._setup_bar()
        save_settings(self.settings, Settings(str(bar_root), engine))
        status, info = self._request("/api/install-status?project=ExampleAI")
        self.assertEqual((status, info["status"]), (200, "not_installed"))

        # Pre-seed scan cache with ExampleAI
        from app.settings import save_content_cache
        cache_path = self.server.match_service._content_cache_path(data, engine)
        save_content_cache(cache_path, data, engine, {
            "maps": [{"name": "Map", "width": 512, "height": 512}],
            "games": ["Game"],
            "ais": [{"short_name": "ExampleAI", "version": "1", "name": "Example AI",
                     "profiles": [{"key": "hard", "name": "Hard"}]}],
            "warnings": [],
        })

        # Clone a profile and install via /api/install -> updates cache without rescan
        self._request("/api/clone", method="POST", body={"project": "ExampleAI", "profile": "hard", "name": "Fast"})
        status, install_res = self._request("/api/install", method="POST", body={
            "project": "ExampleAI", "bar_root": str(bar_root), "engine": engine, "confirmations": [],
        })
        self.assertEqual(status, 200)
        self.assertTrue(install_res["changed"])
        self.assertTrue(install_res["cache_updated"])

        cached = self.server.match_service.cached_content(bar_root, engine)
        self.assertEqual([p["key"] for p in cached["ais"][0]["profiles"]], ["fast", "hard"])

        status, info = self._request("/api/install-status?project=ExampleAI")
        self.assertEqual((status, info["status"]), (200, "up_to_date"))

        # Edit saved project file -> out_of_date
        (self.projects / "ExampleAI" / "profiles" / "hard" / "script" / "main.as").write_text("edited", encoding="utf-8")
        status, info = self._request("/api/install-status?project=ExampleAI")
        self.assertEqual((status, info["status"]), (200, "out_of_date"))

        # Edit installed file -> modified_externally
        installed_main = data / "engine" / engine / "AI" / "Skirmish" / "ExampleAI" / "1" / "script" / "hard" / "main.as"
        installed_main.write_text("external", encoding="utf-8")
        status, info = self._request("/api/install-status?project=ExampleAI")
        self.assertEqual((status, info["status"]), (200, "modified_externally"))

    def test_cpp_build_engine_selection_and_install_status_mismatch_metadata(self):
        from app import cpp_workspace, native_build, native_runtime

        bar_root, data, old_engine = self._setup_bar()
        new_engine = "recoil_2026.11.06"
        for eng in ("recoil_2026.09.03", new_engine):
            eng_dir = data / "engine" / eng / "AI" / "Skirmish" / "BARb" / "stable"
            eng_dir.mkdir(parents=True, exist_ok=True)
            (eng_dir / "SkirmishAI.dll").write_bytes(b"stock")
            (eng_dir / "AIInfo.lua").write_text("", encoding="utf-8")
            (data / "engine" / eng / "spring-headless.exe").write_bytes(b"exe")

        project = self.projects / "ExampleAI"
        cpp_workspace.enable(project)
        save_settings(self.settings, Settings(str(bar_root), new_engine))

        def fake_build(runtime, output, log, **_kwargs):
            dll = bytearray(512)
            dll[:2] = b"MZ"
            struct.pack_into("<I", dll, 0x3c, 0x80)
            dll[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<HHIIIHH", dll, 0x84, 0x8664, 1, 0, 0, 0, 0xf0, 0x2022)
            struct.pack_into("<H", dll, 0x98, 0x20b)
            output.write_bytes(dll)
            log.write_text(f"Built for {runtime.engine}", encoding="utf-8")
            target = native_build.resolve_engine(runtime.engine)
            return {
                "recipe": runtime.recipe, "engine": target.engine, "engine_revision": target.revision,
                "compiler_image": "fixture", "build_type": "Release",
                "source_sha256": runtime.source_sha256, "dll_sha256": hashlib.sha256(dll).hexdigest(),
            }

        prereqs = {
            "ready": True, "engine": native_build.ENGINE,
            "supported_engines": list(native_build.supported_engines()),
        }
        with (patch("app.studio_server.native_build.prerequisites", return_value=prereqs),
              patch("app.studio_runtime.native_build.build", side_effect=fake_build)):
            # Default build follows settings.json (recoil_2026.11.06)
            status, body = self._request("/api/cpp", method="POST", body={"project": "ExampleAI", "action": "build"})
            self.assertEqual(status, 200, body)
            self.assertEqual(body["build"]["engine"], new_engine)
            self.server.runtime_builds.worker.join(10)
            self.assertEqual(native_runtime.attached(project).engine, new_engine)

            # Unsupported engine returns 400
            bad_status, bad_body = self._request("/api/cpp", method="POST", body={
                "project": "ExampleAI", "action": "build", "engine": "recoil_9999.01.01",
            })
            self.assertEqual(bad_status, 400)
            self.assertIn("Unsupported Recoil engine", bad_body["error"])

            # Explicit older engine builds for recoil_2026.09.03
            status, body = self._request("/api/cpp", method="POST", body={
                "project": "ExampleAI", "action": "build", "engine": "recoil_2026.09.03",
            })
            self.assertEqual(status, 200, body)
            self.assertEqual(body["build"]["engine"], "recoil_2026.09.03")
            self.server.runtime_builds.worker.join(10)
            self.assertEqual(native_runtime.attached(project).engine, "recoil_2026.09.03")

        # Install status exposes mismatch metadata while settings.json targets recoil_2026.11.06
        status, info = self._request("/api/install-status?project=ExampleAI")
        self.assertEqual(status, 200)
        self.assertEqual(info["status"], "incompatible_engine")
        self.assertEqual(info["selected_engine"], new_engine)
        self.assertEqual(info["runtime_engine"], "recoil_2026.09.03")
        self.assertTrue(info["runtime_engine_installed"])
        self.assertTrue(info["can_rebuild"])
        self.assertEqual(info["rebuild_language"], "cpp")
        self.assertIn(new_engine, info["supported_build_engines"])

    def test_pin_unpin_managed_metadata_and_remove_old_version(self):
        from app import native_runtime
        from app.settings import save_content_cache

        bar_root, data, engine = self._setup_bar()
        save_settings(self.settings, Settings(str(bar_root), engine))
        project_dir = self.projects / "ExampleAI"

        def attach_dll(payload: bytes) -> str:
            with tempfile.TemporaryDirectory() as tmp:
                dll = Path(tmp) / "SkirmishAI.dll"
                dll.write_bytes(payload)
                with patch("app.native_runtime.validate_dll"):
                    bundle = native_runtime.create_bundle(
                        Path(tmp) / "bundle",
                        engine=engine,
                        recipe=native_runtime.RUST_WINDOWS_X64,
                        dll=dll,
                    )
                    native_runtime.set_runtime(project_dir, bundle.path)
                    return f"1-{bundle.dll_sha256[:16]}"

        with patch("app.native_runtime.validate_dll"):
            v1 = attach_dll(b"old-dll-v1")
            status, inst1 = self._request("/api/install", method="POST", body={
                "project": "ExampleAI", "bar_root": str(bar_root), "engine": engine, "confirmations": [],
            })
            self.assertEqual(status, 200)

            # Pin v1 via HTTP endpoint (auth required + validation)
            pin_body = {"project": "ExampleAI", "bar_root": str(bar_root), "engine": engine, "version": v1, "pinned": True}
            self.assertEqual(self._request("/api/installations/pin", method="POST", body=pin_body, token=False)[0], 401)
            self.assertEqual(self._request("/api/installations/pin", method="POST", body={**pin_body, "pinned": "yes"})[0], 400)
            status, pinned_res = self._request("/api/installations/pin", method="POST", body=pin_body)
            self.assertEqual(status, 200)
            self.assertEqual(pinned_res["pinned_versions"], [v1])

            # Install v2 -> v1 remains installed alongside v2
            v2 = attach_dll(b"new-dll-v2")
            status, _ = self._request("/api/install", method="POST", body={
                "project": "ExampleAI", "bar_root": str(bar_root), "engine": engine, "confirmations": [],
            })
            self.assertEqual(status, 200)

            # Managed list exposes pinned and is_current
            status, managed = self._request("/api/installations/managed", method="POST", body={"bar_root": str(bar_root)})
            self.assertEqual(status, 200)
            by_ver = {row["version"]: row for row in managed["installations"]}
            self.assertEqual((by_ver[v1]["pinned"], by_ver[v1]["is_current"]), (True, False))
            self.assertEqual((by_ver[v2]["pinned"], by_ver[v2]["is_current"]), (False, True))

            # /api/match/cache enriches managed AIs and leaves stock BARb untouched
            cache_path = self.server.match_service._content_cache_path(data, engine)
            save_content_cache(cache_path, data, engine, {
                "maps": [{"name": "Map", "width": 512, "height": 512}],
                "games": ["Game"],
                "ais": [
                    {"short_name": "ExampleAI", "version": v1, "name": "Example AI", "profiles": [{"key": "hard", "name": "Hard"}]},
                    {"short_name": "ExampleAI", "version": v2, "name": "Example AI", "profiles": [{"key": "hard", "name": "Hard"}]},
                    {"short_name": "BARb", "version": "stable", "name": "BARbarIAn", "profiles": [{"key": "hard", "name": "Hard"}]},
                ],
                "warnings": [],
            })
            status, cache_res = self._request("/api/match/cache", method="POST", body={"bar_root": str(bar_root), "engine": engine})
            self.assertEqual(status, 200)
            ais = cache_res["content"]["ais"]
            self.assertEqual((ais[0]["managed"], ais[0]["pinned"], ais[0]["is_current"]), (True, True, False))
            self.assertEqual((ais[1]["managed"], ais[1]["pinned"], ais[1]["is_current"]), (True, False, True))
            self.assertNotIn("managed", ais[2])
            self.assertNotIn("pinned", ais[2])
            self.assertNotIn("is_current", ais[2])

            # Reject pin/unpin while a match is active
            with patch.object(self.server.match_service, "is_busy", side_effect=lambda op: op == "match"):
                self.assertEqual(self._request("/api/installations/pin", method="POST", body={**pin_body, "pinned": False})[0], 400)

            # Unpin v1 via HTTP endpoint
            status, unpin_res = self._request("/api/installations/pin", method="POST", body={**pin_body, "pinned": False})
            self.assertEqual(status, 200)
            self.assertEqual(unpin_res["pinned_versions"], [])

            # Remove only v1; v2 stays installed and cache is updated
            status, rem_res = self._request("/api/remove", method="POST", body={
                "project": "ExampleAI", "version": v1, "bar_root": str(bar_root), "engine": engine, "confirmations": [],
            })
            self.assertEqual(status, 200)
            self.assertTrue(rem_res["cache_updated"])
            parent = data / "engine" / engine / "AI" / "Skirmish" / "ExampleAI"
            self.assertFalse((parent / v1).exists())
            self.assertTrue((parent / v2).is_dir())
            cached = self.server.match_service.cached_content(bar_root, engine)
            self.assertEqual([(a["short_name"], a["version"]) for a in cached["ais"]], [("ExampleAI", v2), ("BARb", "stable")])

    def test_match_series_start_and_persistent_history_endpoint(self):
        self.assertEqual(self._request("/api/match/history", token=False)[0], 401)
        self.assertEqual(self._request("/api/match/history?unknown=1")[0], 400)
        self.assertEqual(self._request("/api/match/history?limit=0")[0], 400)

        bar_root, data, engine = self._setup_bar()
        scan_content_data = {
            "maps": [{"name": "Map", "width": 512, "height": 512}, {"name": "Map2", "width": 512, "height": 512}],
            "games": ["Game"],
            "ais": [{"short_name": "ExampleAI", "version": "1", "name": "Example AI",
                     "profiles": [{"key": "hard", "name": "Hard"}]}],
            "warnings": [],
        }
        with patch("app.studio_matches.headless.scan_content", return_value=scan_content_data):
            self._request("/api/match/scan", method="POST", body={"bar_root": str(bar_root), "engine": engine})
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if self._request("/api/match/status")[1]["state"] == "completed":
                    break
                time.sleep(0.01)

        with patch("app.studio_matches.headless.run_match", return_value=("Winner: side 1.", self.root / "m")):
            status, started = self._request("/api/match/start", method="POST", body={
                "bar_root": str(bar_root),
                "engine": engine,
                "game": "Game",
                "map_name": "Map",
                "players": [
                    {"short_name": "ExampleAI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
                    {"short_name": "ExampleAI", "version": "1", "profile": "hard", "faction": "Armada", "ally": 0},
                    {"short_name": "ExampleAI", "version": "1", "profile": "hard", "faction": "Cortex", "ally": 1},
                ],
                "minutes": 15,
                "skip_smoke": True,
                "series": {"games": 2, "swap_sides": True, "maps": ["Map", "Map2"]},
            })
            self.assertEqual(status, 200)
            self.assertEqual(started["operation"], "match")
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                snapshot = self._request("/api/match/status")[1]
                if snapshot["state"] not in ("running", "cancelling"):
                    break
                time.sleep(0.01)
        self.assertEqual(snapshot["state"], "completed")
        self.assertEqual(snapshot["series"]["side1_wins"], 1)
        self.assertEqual(snapshot["series"]["side2_wins"], 1)

        # Restart a new StudioServer pointing at the same root and verify persisted history
        server2 = StudioServer(
            ("127.0.0.1", 0),
            projects_root=self.projects,
            settings_path=self.settings,
            studio_root=self.studio,
        )
        self.addCleanup(server2.server_close)
        server2.match_service = MatchService(self.root, projects_root=self.projects)
        self.assertEqual(len(server2.match_service.history()), 1)

        status, hist = self._request("/api/match/history?project=ExampleAI&map=Map2")
        self.assertEqual(status, 200)
        self.assertEqual(len(hist["history"]), 1)
        self.assertEqual(hist["history"][0]["kind"], "series")

    def test_match_history_delete_endpoint(self):
        service = self.server.match_service
        first_id = "a" * 32
        second_id = "b" * 32
        service._append_history({
            "id": first_id, "kind": "match", "timestamp": "2026-12-17T01:00:00+00:00",
            "state": "completed", "engine": "engine", "game": "Game", "map": "Map", "maps": ["Map"],
            "minutes": 10, "skip_smoke": True, "outcome": "Winner: side 1.", "elapsed_seconds": 3.0,
            "summary": "Winner: side 1.", "run_dir": None, "players": [], "projects": [], "series": None,
        })
        service._append_history({
            "id": second_id, "kind": "match", "timestamp": "2026-12-17T02:00:00+00:00",
            "state": "completed", "engine": "engine", "game": "Game", "map": "Map", "maps": ["Map"],
            "minutes": 10, "skip_smoke": True, "outcome": "Draw.", "elapsed_seconds": 4.0,
            "summary": "Draw.", "run_dir": None, "players": [], "projects": [], "series": None,
        })
        endpoint = "/api/match/history/delete"
        self.assertEqual(self._request(endpoint, method="POST", body={"all": True}, token=False)[0], 401)
        for bad in ({"all": False}, {"id": "../escape"}, {"id": "missing"}, {"id": first_id, "all": True}):
            self.assertEqual(self._request(endpoint, method="POST", body=bad)[0], 400)

        self.assertEqual(self._request(endpoint, method="POST", body={"id": first_id})[:2], (200, {"removed": 1, "removed_artifacts": []}))
        self.assertEqual([item["id"] for item in service.history()], [second_id])

        self.assertEqual(self._request(endpoint, method="POST", body={"all": True})[:2], (200, {"removed": 1, "removed_artifacts": []}))
        self.assertEqual(service.history(), [])

    def test_project_design_ui_manage_and_state_payload(self):
        status, state_before = self._request("/api/state")
        self.assertEqual(status, 200)
        entry = next(p for p in state_before["projects"] if p["key"] == "ExampleAI")
        self.assertEqual(entry["design_ui"], "")

        status, res = self._request("/api/project/manage", method="POST", body={
            "project": "ExampleAI", "action": "set_design_ui", "design_ui": "zathras",
        })
        self.assertEqual(status, 200)
        self.assertEqual(res, {"project": "ExampleAI", "design_ui": "zathras"})

        status, state_after = self._request("/api/state")
        self.assertEqual(status, 200)
        entry = next(p for p in state_after["projects"] if p["key"] == "ExampleAI")
        self.assertEqual(entry["design_ui"], "zathras")

        status, bad = self._request("/api/project/manage", method="POST", body={
            "project": "ExampleAI", "action": "set_design_ui", "design_ui": "bad/value",
        })
        self.assertEqual(status, 400, bad)

        status, cleared = self._request("/api/project/manage", method="POST", body={
            "project": "ExampleAI", "action": "set_design_ui", "design_ui": "",
        })
        self.assertEqual(status, 200)
        self.assertEqual(cleared, {"project": "ExampleAI", "design_ui": ""})


if __name__ == "__main__":
    unittest.main()
