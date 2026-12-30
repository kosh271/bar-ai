import io
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from app.studio_server import StudioServer
from app.telemetry_traces import (
    LiveSessionError,
    LiveTraceManager,
    TraceCatalog,
    TracePathError,
    analyze_series,
    load_trace,
    main as cli_main,
    parse_ndjson_lines,
)


def _sample_events() -> list[dict]:
    events = [
        {
            "v": 1, "seq": 1, "frame": 30, "ai": 0, "kind": "init",
            "profile": "survey", "faction": "arm", "map_size": [4096, 4096],
            "base": [500, 500], "expected_hostiles": [[3500, 3500]],
            "enemy_start_boxes": [[3000, 3000, 4000, 4000]],
            "models": {"factory": {}, "defense": {}, "air": {}},
        },
        {
            "v": 1, "seq": 2, "frame": 30, "ai": 0, "kind": "map_survey",
            "source": "BAR deposits", "deposits": [{"id": 0, "x": 600, "z": 600, "income": 2.0}],
            "clusters": [], "passages": [],
            "access": {"selected": "Bot", "preferred": "Bot"},
        },
        {
            "v": 1, "seq": 3, "frame": 120, "ai": 0, "kind": "decision",
            "decision_id": 1, "category": "defense", "actor_id": 12, "actor_key": "12@60",
            "pos": [500, 500], "outcome": "rejected", "summary": "defense rejected",
            "cascade": [{"name": "defend", "status": "rejected", "reason": "placement failed"}],
            "perceptrons": [
                {
                    "model": "defense.worth",
                    "feature_names": ["value", "exposure", "pressure", "coverage", "economy", "span"],
                    "candidates": [{"label": "site (500, 500)", "threshold": 0.4, "accepted": True, "trace": {"inputs": [0.5, 0.5, 0.2, 0.0, 0.5, 0.4], "layers": [], "score": 0.72}}],
                },
                {
                    "model": "defense.template",
                    "feature_names": ["ground", "air", "terrain", "economy", "coverage", "cost"],
                    "candidates": [{"label": "watchpost", "threshold": None, "accepted": False, "note": "placement failed", "trace": {"inputs": [0.8, 0.2, 0.7, 0.5, 0.5, 0.4], "layers": [], "score": 0.85}}],
                },
            ],
            "vetoes": ["watchpost: placement failed"],
        },
        {
            "v": 1, "seq": 4, "frame": 150, "ai": 0, "kind": "work_event",
            "event": "interrupted", "task": "Expansion(0)", "builder_id": 12, "builder_key": "12@60",
            "target_unit": None, "def_name": "armmex", "pos": [600, 600],
            "reason": "travel stalled", "elapsed_frames": 900, "decision_id": 1,
        },
        {
            "v": 1, "seq": 5, "frame": 180, "ai": 0, "kind": "decision",
            "decision_id": 2, "category": "tech", "actor_id": 12, "actor_key": "12@60",
            "pos": [520, 520], "outcome": "accepted", "summary": "builder 12: start_primary_t2",
            "cascade": [], "perceptrons": [], "vetoes": [],
        },
    ]
    # Add 16 seconds of snapshots with low_power=True and 1 constructor
    for i in range(16):
        frame = 210 + i * 30
        events.append({
            "v": 1, "seq": 10 + i, "frame": frame, "ai": 0, "kind": "snapshot",
            "economy": {
                "metal": 120.0, "energy": 10.0, "metal_income": 8.0, "energy_income": 40.0,
                "energy_usage": 80.0, "energy_capacity": 500.0, "metal_capacity": 500.0,
                "low_power": True, "needs_power": True, "workers_target": 2,
                "tower_limit": 0, "converter_limit": 0, "force_limit": 6,
            },
            "strategy": {"opening": "Done", "air_started": False},
            "units": [{"id": 12, "key": "12@60", "def": "armck", "x": 500, "z": 500, "ready": True, "role": "constructor"}],
            "work": ([{"builder_id": 12, "task": "Energy", "queued": False}] if i < 8 else []),
            "defense_pending": [], "defense_sites": [], "factory_exits": [],
            "cooldowns": {"retry_sites": [], "retry_spots": [], "resting": []},
            "threats": [], "sightings": [], "enemy_economy": [],
            "squads": [{"id": 1, "def": "armpw", "members": [], "mode": "kite"}],
        })
    return events


class TelemetryTraceTests(unittest.TestCase):
    def test_parse_diagnostics_anomalies_and_series_cli(self):
        lines = [json.dumps(ev) for ev in _sample_events()]
        lines.append('{"v":1,"broken_partial_line":')  # truncated tail should be ignored
        parsed = parse_ndjson_lines(lines)
        diag = parsed["diagnostics"]
        self.assertEqual(diag["builder"]["builder_seconds"], 16)
        self.assertEqual(diag["builder"]["busy_seconds"], 8)
        self.assertEqual(diag["builder"]["uptime_pct"], 50.0)
        self.assertEqual(diag["builder"]["interrupted"], 1)
        self.assertEqual(diag["defense"]["placement_vetoes"], 1)
        self.assertEqual(diag["economy"]["low_power_seconds"], 16)
        self.assertEqual(diag["squads"]["mode_counts"], {"kite": 16})
        kinds = {item["kind"] for item in diag["anomalies"]}
        self.assertIn("work_interrupted", kinds)
        self.assertIn("defense_blocked", kinds)
        self.assertIn("low_power_stall", kinds)
        self.assertIn("milestone", kinds)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_dir = root / "titan-0"
            game_dir.mkdir()
            (game_dir / "telemetry-ai0.jsonl").write_text("\n".join(json.dumps(e) for e in _sample_events()), encoding="utf-8")
            (game_dir / "result.json").write_text(json.dumps({"scenario": "titan", "side": 0, "result": "win"}), encoding="utf-8")
            series = analyze_series(root)
            self.assertEqual(series["games_count"], 1)
            self.assertEqual(series["outcomes"], {"win": 1})
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_main([str(root)])
            self.assertEqual(code, 0)
            self.assertIn("Series:", buf.getvalue())
            self.assertIn("builder_uptime=50.0%", buf.getvalue())

    def test_catalog_discovery_and_path_traversal_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            traces = root / "traces"
            traces.mkdir()
            outside = root / "secret.jsonl"
            outside.write_text("{}\n", encoding="utf-8")
            good = traces / "sub" / "telemetry-ai0.jsonl"
            good.parent.mkdir()
            good.write_text(json.dumps(_sample_events()[0]) + "\n", encoding="utf-8")

            catalog = TraceCatalog(root, roots={"telemetry-traces": traces})
            listed = catalog.list_traces()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["id"], "telemetry-traces/sub/telemetry-ai0.jsonl")
            self.assertEqual(catalog.resolve(listed[0]["id"]), good.resolve())

            for bad in ("", "telemetry-traces/../secret.jsonl", "other/telemetry-ai0.jsonl", "telemetry-traces/sub/not_jsonl.txt"):
                with self.assertRaises(TracePathError):
                    catalog.resolve(bad)

    def test_catalog_discovers_generic_ai_traces_and_project_scoping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio_run = root / "data" / "studio-matches" / "matches" / "match-abc123"
            studio_run.mkdir(parents=True)
            telemetry_file = studio_run / "telemetry-ai0.jsonl"
            telemetry_file.write_text(json.dumps(_sample_events()[0]) + "\n", encoding="utf-8")
            custom_file = studio_run / "custombot-ai0.jsonl"
            custom_events = [
                {
                    "v": 1, "seq": 1, "frame": 1, "ai": 0, "kind": "init",
                    "ai_name": "CustomBot", "profile": "default", "faction": "arm",
                    "map_size": [4096, 4096], "base": [500, 500],
                    "expected_hostiles": [[3500, 3500]],
                    "enemy_start_boxes": [[3000, 3000, 4096, 4096]],
                    "models": {},
                },
                {
                    "v": 1, "seq": 2, "frame": 1, "ai": 0, "kind": "map_survey",
                    "source": "CustomBot terrain", "deposits": [{"id": 0, "x": 600, "z": 600, "income": 2.0}],
                    "clusters": [], "passages": [],
                    "access": {"selected": "Bot", "preferred": "Bot", "wet_start": False},
                },
                {
                    "v": 1, "seq": 3, "frame": 30, "ai": 0, "kind": "decision",
                    "decision_id": 1, "category": "opening", "actor_id": 1, "actor_key": "1@0",
                    "pos": [500, 500], "outcome": "accepted", "summary": "Opening initialized",
                    "cascade": [{"name": "factory_choice", "status": "accepted", "reason": "Bot"}],
                    "perceptrons": [], "vetoes": [], "test_fixture": None,
                },
                {
                    "v": 1, "seq": 4, "frame": 30, "ai": 0, "kind": "snapshot",
                    "economy": {
                        "metal": 1000.0, "energy": 1000.0, "metal_income": 6.0, "energy_income": 25.0,
                        "energy_usage": 10.0, "energy_capacity": 1000.0, "metal_capacity": 1000.0,
                        "low_power": False, "needs_power": False, "workers_target": 2,
                        "tower_limit": 0, "converter_limit": 0, "force_limit": 4,
                    },
                    "strategy": {"opening": "Opening", "air_started": False},
                    "units": [{"id": 2, "key": "2@15", "def": "armck", "x": 520, "z": 520, "ready": True, "role": "constructor"}],
                    "work": [{"builder_id": 2, "task": "Mex", "queued": False}],
                    "defense_pending": [], "defense_sites": [], "factory_exits": [],
                    "cooldowns": {"retry_sites": [], "retry_spots": [], "resting": []},
                    "threats": [], "sightings": [], "enemy_economy": [],
                    "squads": [{"id": 1, "def": "armpw", "members": [], "mode": "march"}],
                },
            ]
            custom_file.write_text("\n".join(json.dumps(e) for e in custom_events) + "\n", encoding="utf-8")
            other_file = studio_run / "otherbot-ai1.jsonl"
            other_file.write_text(json.dumps({**custom_events[0], "ai_name": "OtherBot"}) + "\n", encoding="utf-8")
            (studio_run / "other.jsonl").write_text("{}\n", encoding="utf-8")
            (studio_run / "result.json").write_text(
                json.dumps({
                    "map": "Tangerine_Remake 1.0",
                    "result": "Winner: side 2.\nMatch reported 313 diagnostics:\n[t=00:00:03] Error: example",
                }),
                encoding="utf-8",
            )

            with patch("app.telemetry_traces.default_local_traces_dir", return_value=root / "local-traces"):
                catalog = TraceCatalog(root)
                all_listed = catalog.list_traces()
                scoped = catalog.list_traces(prefixes={"custombot"})

            self.assertEqual(len(all_listed), 3)
            self.assertEqual(len(scoped), 1)
            self.assertEqual(scoped[0]["id"], "studio-matches/match-abc123/custombot-ai0.jsonl")
            self.assertEqual(scoped[0]["ai_name"], "CustomBot")
            self.assertEqual(scoped[0]["match"]["map"], "Tangerine_Remake 1.0")
            self.assertEqual(scoped[0]["match"]["result"], "Winner: side 2.")
            parsed = load_trace(catalog.resolve(scoped[0]["id"]))
            self.assertEqual(parsed["init"]["ai_name"], "CustomBot")
            self.assertEqual(parsed["diagnostics"]["builder"]["uptime_pct"], 100.0)
            self.assertEqual(parsed["diagnostics"]["squads"]["mode_counts"], {"march": 1})

    def test_live_trace_manager_connect_poll_save_and_server_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace_root = root / "telemetry-traces"
            trace_root.mkdir()
            live_dir = root / "live"
            live_dir.mkdir()
            (trace_root / "telemetry-ai0.jsonl").write_text(
                "\n".join(json.dumps(e) for e in _sample_events()) + "\n",
                encoding="utf-8",
            )
            (trace_root / "zathras-ai0.jsonl").write_text(
                json.dumps({**_sample_events()[0], "ai_name": "Zathras"}) + "\n",
                encoding="utf-8",
            )
            (trace_root / "otherai-ai0.jsonl").write_text(
                json.dumps({**_sample_events()[0], "ai_name": "OtherAI"}) + "\n",
                encoding="utf-8",
            )

            # Start a loopback mock telemetry live server
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen(2)
            port = listener.getsockname()[1]
            self.addCleanup(listener.close)

            def serve_mock():
                while True:
                    try:
                        conn, _ = listener.accept()
                    except OSError:
                        break
                    with conn:
                        try:
                            for ev in _sample_events()[:3]:
                                conn.sendall((json.dumps(ev) + "\n").encode("utf-8"))
                            time.sleep(0.2)
                        except OSError:
                            pass

            threading.Thread(target=serve_mock, daemon=True).start()
            (live_dir / "ai-1234-0.json").write_text(
                json.dumps({"pid": 1234, "ai_id": 0, "port": port, "profile": "survey", "started_unix_ms": 1}),
                encoding="utf-8",
            )
            (live_dir / "ai-5678-1.json").write_text(
                json.dumps({"pid": 5678, "ai_id": 1, "ai": "Zathras", "port": port, "profile": "Zathras/zathras", "started_unix_ms": 2}),
                encoding="utf-8",
            )
            (live_dir / "ai-9012-2.json").write_text(
                json.dumps({"pid": 9012, "ai_id": 2, "ai": "OtherAI", "port": port, "profile": "OtherAI/default", "started_unix_ms": 3}),
                encoding="utf-8",
            )

            # Direct LiveTraceManager checks
            mgr = LiveTraceManager(live_dir=live_dir)
            with self.assertRaises(LiveSessionError):
                mgr.connect(0)
            with self.assertRaises(LiveSessionError):
                mgr.connect("1234")  # type: ignore[arg-type]

            # Server HTTP checks
            projects = root / "projects"
            projects.mkdir()
            for pname, pshort in (("Zathras", "Zathras"), ("OtherAI", "OtherAI")):
                pdir = projects / pname
                pdir.mkdir()
                (pdir / "project.json").write_text(
                    json.dumps({"name": pname, "short_name": pshort, "default_profile": "default"}),
                    encoding="utf-8",
                )
            studio = root / "studio"
            studio.mkdir()
            (studio / "index.html").write_text("ok", encoding="utf-8")
            server = StudioServer(
                ("127.0.0.1", 0),
                projects_root=projects,
                settings_path=root / "settings.json",
                studio_root=studio,
                telemetry_trace_roots={"telemetry-traces": trace_root},
                telemetry_live_dir=live_dir,
            )
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            self.addCleanup(lambda: (server.shutdown(), server.server_close(), t.join(timeout=2)))
            base = f"http://127.0.0.1:{server.server_port}"

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def req(path, *, method="GET", body=None, token=True):
                headers = {"X-Workshop-Token": server.session_token} if token else {}
                data = None if body is None else json.dumps(body).encode("utf-8")
                r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
                try:
                    resp = opener.open(r)
                except urllib.error.HTTPError as err:
                    resp = err
                body_text = resp.read().decode("utf-8")
                parsed = json.loads(body_text) if resp.headers.get_content_type() == "application/json" else body_text
                return resp.status, parsed

            self.assertEqual(req("/api/telemetry/traces", token=False)[0], 401)
            status, listed = req("/api/telemetry/traces")
            self.assertEqual(status, 200)
            self.assertEqual(len(listed["traces"]), 3)

            status, scoped_traces = req("/api/telemetry/traces?project=Zathras")
            self.assertEqual(status, 200)
            self.assertEqual([t["filename"] for t in scoped_traces["traces"]], ["zathras-ai0.jsonl"])
            self.assertEqual(req("/api/telemetry/traces?project=../escape")[0], 400)

            self.assertEqual(req("/api/telemetry/trace/load?id=telemetry-traces/../secret.jsonl")[0], 400)
            status, loaded = req("/api/telemetry/trace/load?id=" + urllib.parse.quote("telemetry-traces/telemetry-ai0.jsonl"))
            self.assertEqual(status, 200)
            self.assertEqual(loaded["trace"]["init"]["faction"], "arm")

            status, inst = req("/api/telemetry/live/instances")
            self.assertEqual(status, 200)
            self.assertEqual(len(inst["instances"]), 3)
            self.assertEqual(inst["instances"][0]["port"], port)
            self.assertTrue(isinstance(inst.get("live_dir"), str) and inst["live_dir"])
            self.assertEqual(inst.get("all_online_count"), 3)

            status, scoped_inst = req("/api/telemetry/live/instances?project=Zathras")
            self.assertEqual(status, 200)
            self.assertEqual(len(scoped_inst["instances"]), 1)
            self.assertEqual(scoped_inst["instances"][0]["ai"], "Zathras")
            self.assertTrue(isinstance(scoped_inst.get("live_dir"), str) and scoped_inst["live_dir"])
            self.assertEqual(scoped_inst.get("all_online_count"), 3)
            self.assertEqual(req("/api/telemetry/live/instances?project=../escape")[0], 400)

            self.assertEqual(req("/api/telemetry/live/connect", method="POST", body={"port": 99999})[0], 400)
            status, conn_res = req("/api/telemetry/live/connect", method="POST", body={"port": port})
            self.assertEqual(status, 200)
            sid = conn_res["session_id"]

            events = []
            for _ in range(15):
                status, polled = req(f"/api/telemetry/live/poll?session={urllib.parse.quote(sid)}&since={len(events)}")
                self.assertEqual(status, 200)
                events.extend(polled["events"])
                if len(events) >= 3:
                    break
                time.sleep(0.05)
            self.assertGreaterEqual(len(events), 3)

            status, saved = req("/api/telemetry/live/save", method="POST", body={"session_id": sid})
            self.assertEqual(status, 200)
            self.assertTrue((trace_root / saved["filename"]).is_file())

            status, disc = req("/api/telemetry/live/disconnect", method="POST", body={"session_id": sid})
            self.assertEqual(status, 200)
            self.assertTrue(disc["ok"])

    def test_list_instances_prunes_stale_descriptors_and_handles_errors_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            live_dir = Path(tmp) / "live"
            live_dir.mkdir()

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            live_port = listener.getsockname()[1]
            self.addCleanup(listener.close)

            def accept_loop():
                while True:
                    try:
                        conn, _ = listener.accept()
                    except OSError:
                        break
                    conn.close()

            threading.Thread(target=accept_loop, daemon=True).start()

            dead_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            dead_sock.bind(("127.0.0.1", 0))
            dead_port = dead_sock.getsockname()[1]
            dead_sock.close()

            live_file = live_dir / "ai-100-0.json"
            dead_file = live_dir / "ai-200-0.json"
            live_file.write_text(
                json.dumps({"pid": 100, "ai_id": 0, "ai": "Zathras", "port": live_port, "started_unix_ms": 20}),
                encoding="utf-8",
            )
            dead_file.write_text(
                json.dumps({"pid": 200, "ai_id": 0, "ai": "Zathras", "port": dead_port, "started_unix_ms": 10}),
                encoding="utf-8",
            )

            mgr = LiveTraceManager(live_dir=live_dir)
            found = mgr.list_instances()
            self.assertEqual([item["file"] for item in found], ["ai-100-0.json"])
            self.assertTrue(found[0]["reachable"])
            self.assertTrue(live_file.exists())
            self.assertFalse(dead_file.exists())

            # PermissionError on unlink should not crash and descriptor must still be omitted
            dead_file.write_text(
                json.dumps({"pid": 201, "ai_id": 0, "ai": "Zathras", "port": dead_port, "started_unix_ms": 15}),
                encoding="utf-8",
            )
            with patch("pathlib.Path.unlink", side_effect=PermissionError("locked")):
                found_after_err = mgr.list_instances()
            self.assertEqual([item["file"] for item in found_after_err], ["ai-100-0.json"])
            self.assertTrue(dead_file.exists())

            # Symlinked descriptor must never be unlinked or returned
            sym_file = live_dir / "ai-300-0.json"
            sym_file.write_text(
                json.dumps({"pid": 300, "ai_id": 0, "ai": "Zathras", "port": live_port, "started_unix_ms": 30}),
                encoding="utf-8",
            )
            orig_is_symlink = Path.is_symlink

            def fake_is_symlink(self_path: Path) -> bool:
                if self_path.name == "ai-300-0.json":
                    return True
                return orig_is_symlink(self_path)

            with patch.object(Path, "is_symlink", fake_is_symlink):
                found_with_sym = mgr.list_instances()
            self.assertEqual([item["file"] for item in found_with_sym], ["ai-100-0.json"])
            self.assertTrue(sym_file.exists())

    def test_live_session_ttl_pruning_and_close_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            live_dir = Path(tmp) / "live"
            live_dir.mkdir()

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen(2)
            port = listener.getsockname()[1]
            self.addCleanup(listener.close)

            def serve_once():
                conn, _ = listener.accept()
                conn.sendall((json.dumps(_sample_events()[0]) + "\n").encode("utf-8"))
                conn.close()

            threading.Thread(target=serve_once, daemon=True).start()
            mgr = LiveTraceManager(live_dir=live_dir, stale_session_ttl=0.2)
            sid = mgr.connect(port)["session_id"]

            # Wait for reader thread to observe EOF and mark disconnected
            disconnected = False
            for _ in range(40):
                polled = mgr.poll(sid, 0)
                if not polled["connected"]:
                    disconnected = True
                    break
                time.sleep(0.05)
            self.assertTrue(disconnected)

            # Still retained immediately after disconnect (within TTL) so users can inspect/save
            self.assertIn(sid, mgr._sessions)
            self.assertEqual(len(mgr.poll(sid, 0)["events"]), 1)

            # After TTL expires without activity, pruning removes the session
            time.sleep(0.25)
            with self.assertRaises(LiveSessionError):
                mgr.poll(sid, 0)
            self.assertNotIn(sid, mgr._sessions)

            # close_all() removes and closes active sessions
            hold_event = threading.Event()
            self.addCleanup(hold_event.set)

            def serve_hold():
                try:
                    conn, _ = listener.accept()
                    with conn:
                        hold_event.wait(timeout=5)
                except OSError:
                    pass

            threading.Thread(target=serve_hold, daemon=True).start()
            active_sid = mgr.connect(port)["session_id"]
            self.assertIn(active_sid, mgr._sessions)
            mgr.close_all()
            self.assertEqual(len(mgr._sessions), 0)

