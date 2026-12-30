"""Tests for the T=0:00 Map Bench module and /api/map-bench/* HTTP routes."""

from __future__ import annotations

import json
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app import map_bench, projects
from app.studio_matches import MatchService
from app.studio_server import StudioServer

TEST_DIR = Path(__file__).resolve().parent


class MapBenchUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data_root = self.root / "data"
        self.project = self.root / "projects" / "Zathras"
        self.project.mkdir(parents=True)

    def test_map_slug_is_safe_and_collision_resistant(self) -> None:
        a = map_bench.map_slug("Digsite 2.0")
        b = map_bench.map_slug("Digsite-2.0")
        self.assertRegex(a, r"^[a-z0-9-]+$")
        self.assertNotEqual(a, b)
        self.assertEqual(map_bench.map_slug("../evil/path"), map_bench.map_slug("../evil/path"))
        self.assertNotIn("..", map_bench.map_slug("../evil/path"))
        with self.assertRaises(map_bench.MapBenchError):
            map_bench.map_slug("   ")

    def test_encode_rgb_png_and_render_heightmap_png(self) -> None:
        png = map_bench.encode_rgb_png(2, 2, bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0]))
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (2, 2))

        values = bytes([0, 64, 128, 255])
        hpng = map_bench.render_heightmap_png(2, 2, values, -100.0, 300.0)
        self.assertTrue(hpng.startswith(b"\x89PNG\r\n\x1a\n"))

        dw, dh, out = map_bench.downsample_height_u16(4, 4, [i * 4000 for i in range(16)], max_dim=2)
        self.assertEqual((dw, dh), (2, 2))
        self.assertEqual(len(out), 4)

    def test_annotations_save_load_validate_and_list(self) -> None:
        empty = map_bench.load_annotations(self.project, "Digsite 2.0")
        self.assertEqual(empty["annotations"]["manual_chokepoints"], [])
        self.assertIn("projects/Zathras/map-annotations/", empty["relpath"])

        saved = map_bench.save_annotations(self.project, "Digsite 2.0", {
            "last_survey_algo_version": "v2",
            "last_survey_dll_sha256": "abc123",
            "zathras_reviews": [{
                "key": "bot:4840:3496",
                "x": 4840, "z": 3496, "width": 288, "domain": "bot",
                "anchors": [[4840, 3352], [4840, 3640]],
                "status": "bad",
                "notes": "Wide open to the south",
            }],
            "manual_chokepoints": [{
                "id": "m-1",
                "anchors": [[1000, 2000], [1400, 2000]],
                "domains": ["hover", "bot", "vehicle", "bot"],
                "notes": "Hold ramp with LLT",
            }, {
                "id": "m-2",
                "anchors": [[2000, 2000], [2200, 2000]],
                "domain": "vehicle",
                "notes": "Legacy single domain",
            }],
        })
        self.assertEqual(saved["annotations"]["manual_chokepoints"][0]["x"], 1200.0)
        self.assertEqual(saved["annotations"]["manual_chokepoints"][0]["width"], 400.0)
        self.assertEqual(saved["annotations"]["manual_chokepoints"][0]["domains"], ["bot", "vehicle", "hover"])
        self.assertEqual(saved["annotations"]["manual_chokepoints"][0]["domain"], "bot")
        self.assertEqual(saved["annotations"]["manual_chokepoints"][1]["domains"], ["vehicle"])
        self.assertEqual(saved["annotations"]["manual_chokepoints"][1]["domain"], "vehicle")

        loaded = map_bench.load_annotations(self.project, "Digsite 2.0")
        self.assertEqual(loaded["annotations"]["zathras_reviews"][0]["status"], "bad")

        listed = map_bench.list_annotated_maps(self.project)
        self.assertEqual(listed["Digsite 2.0"]["bad_count"], 1)
        self.assertEqual(listed["Digsite 2.0"]["manual_count"], 2)

        with self.assertRaises(map_bench.MapBenchError):
            map_bench.save_annotations(self.project, "Digsite 2.0", {
                "manual_chokepoints": [{"id": "m-empty", "anchors": [[0, 0], [10, 10]], "domains": []}],
            })
        with self.assertRaises(map_bench.MapBenchError):
            map_bench.save_annotations(self.project, "Digsite 2.0", {
                "manual_chokepoints": [{"id": "m-bad", "anchors": [[0, 0], [10, 10]], "domains": ["orbital"]}],
            })
        with self.assertRaises(map_bench.MapBenchError):
            map_bench.save_annotations(self.project, "Digsite 2.0", {
                "manual_chokepoints": [{"id": "bad/id", "anchors": [[0, 0], [10, 10]]}],
            })
        with self.assertRaises(map_bench.MapBenchError):
            map_bench.save_annotations(self.project, "Digsite 2.0", {
                "zathras_reviews": [{"key": "k", "status": "maybe"}],
            })

    def test_cached_survey_staleness_detection(self) -> None:
        m_dir = map_bench.map_cache_dir(self.data_root, "Digsite 2.0")
        m_dir.mkdir(parents=True)
        (m_dir / "survey.json").write_text(json.dumps({
            "map_name": "Digsite 2.0",
            "dll_sha256": "aaa111",
            "algo_version": "legacy-v1",
            "init": {},
            "map_survey": {},
        }), encoding="utf-8")

        fresh = map_bench.load_cached_survey(self.data_root, "Digsite 2.0", "aaa111")
        self.assertFalse(fresh["stale"])
        stale = map_bench.load_cached_survey(self.data_root, "Digsite 2.0", "bbb222")
        self.assertTrue(stale["stale"])

    def test_t0_start_options_valid_for_build_script(self) -> None:
        from app import headless

        p0 = headless.Player(short_name="Zathras", version="1", profile="zathras", faction="Armada", ally=0)
        p1 = headless.Player(short_name="NullAI", version="0.1", profile="", faction="Cortex", ally=1)
        script = headless.build_script(
            "Digsite 2.0",
            "Beyond All Reason",
            [p0, p1],
            minutes=1,
            record_demo=False,
            start_options=map_bench._T0_START_OPTIONS,
        )
        self.assertIn("StartPosType=2;", script)
        self.assertIn("GameStartDelay=0;", script)


class MapBenchHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=TEST_DIR)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        stock = self.root / "stock"
        (stock / "config" / "hard").mkdir(parents=True)
        (stock / "script" / "hard").mkdir(parents=True)
        (stock / "config" / "hard" / "settings.json").write_text("{}", encoding="utf-8")
        (stock / "script" / "hard" / "init.as").write_text("init", encoding="utf-8")
        (stock / "script" / "hard" / "main.as").write_text("main", encoding="utf-8")
        self.projects = self.root / "projects"
        projects.create_project(self.projects, "Zathras", stock)
        self.settings = self.root / "data" / "settings.json"
        self.settings.parent.mkdir(parents=True)
        self.studio = self.root / "studio"
        self.studio.mkdir()
        (self.studio / "index.html").write_text("ok", encoding="utf-8")
        self.server = StudioServer(
            ("127.0.0.1", 0),
            projects_root=self.projects,
            settings_path=self.settings,
            studio_root=self.studio,
        )
        self.server.match_service = MatchService(self.root, projects_root=self.projects)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def _close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _request(self, path: str, *, method: str = "GET", body: dict | None = None, token: bool = True):
        headers = {"X-Workshop-Token": self.server.session_token} if token else {}
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urllib.request.urlopen(req)
        except urllib.error.HTTPError as err:
            resp = err
        return resp.status, resp.read(), resp.headers.get("Content-Type", "")

    def test_map_bench_routes(self) -> None:
        # Token enforced
        status, _, _ = self._request("/api/map-bench/maps?project=Zathras", token=False)
        self.assertEqual(status, 401)

        # Maps endpoint works before BAR is configured
        status, raw, _ = self._request("/api/map-bench/maps?project=Zathras")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["bar_configured"])

        # Annotations roundtrip
        status, raw, _ = self._request("/api/map-bench/annotations", method="POST", body={
            "project": "Zathras",
            "map_name": "Digsite 2.0",
            "annotations": {
                "manual_chokepoints": [{"id": "m-1", "anchors": [[100, 200], [300, 200]], "domain": "bot", "notes": "Ramp"}],
                "zathras_reviews": [],
            },
        })
        self.assertEqual(status, 200)
        saved = json.loads(raw)
        self.assertEqual(saved["annotations"]["manual_chokepoints"][0]["x"], 200.0)

        status, raw, _ = self._request("/api/map-bench/annotations?project=Zathras&map=Digsite%202.0")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["annotations"]["manual_chokepoints"]), 1)

        # Maps endpoint now lists annotated map
        status, raw, _ = self._request("/api/map-bench/maps?project=Zathras")
        self.assertEqual(status, 200)
        maps = json.loads(raw)["maps"]
        self.assertEqual(maps[0]["name"], "Digsite 2.0")
        self.assertEqual(maps[0]["manual_count"], 1)

        # Missing image returns 404; cached image returns 200 PNG
        status, _, _ = self._request("/api/map-bench/image?map=Digsite%202.0&kind=minimap")
        self.assertEqual(status, 404)
        img_path = map_bench.map_cache_dir(self.settings.parent, "Digsite 2.0") / "minimap.png"
        img_path.parent.mkdir(parents=True, exist_ok=True)
        img_bytes = map_bench.encode_rgb_png(1, 1, bytes([10, 20, 30]))
        img_path.write_bytes(img_bytes)
        status, body, ctype = self._request("/api/map-bench/image?map=Digsite%202.0&kind=minimap")
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "image/png")
        self.assertEqual(body, img_bytes)

        # Survey POST delegates cleanly when configured
        self.settings.write_text(json.dumps({"bar_root": str(self.root / "bar"), "engine": "eng1"}), encoding="utf-8")
        fake = {"survey": {"map_name": "Digsite 2.0", "algo_version": "v1"}, "stale": False, "current_dll_sha256": "abc"}
        with patch.object(self.server.match_service, "cached_content", return_value={"games": ["BAR"]}), \
             patch("app.studio_server.map_bench.generate_t0_survey", return_value=fake):
            status, raw, _ = self._request("/api/map-bench/survey", method="POST", body={
                "project": "Zathras", "profile": "zathras", "map_name": "Digsite 2.0",
            })
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["survey"]["algo_version"], "v1")


if __name__ == "__main__":
    unittest.main()
