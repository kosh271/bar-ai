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

    def test_catalog_delete_trace_and_delete_traces_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio_matches = root / "studio-matches"
            local_traces = root / "local-traces"
            saved_traces = root / "telemetry-traces"
            active_run = studio_matches / "match-active"
            old_run = studio_matches / "match-old"
            for d in (active_run, old_run, local_traces, saved_traces):
                d.mkdir(parents=True)

            active_file = active_run / "zathras-ai0.jsonl"
            old_file = old_run / "zathras-ai0.jsonl"
            local_z = local_traces / "zathras-ai1-100-pid1.jsonl"
            local_o = local_traces / "otherai-ai0-200-pid2.jsonl"
            saved_z = saved_traces / "zathras-ai2-300-pid3.jsonl"
            non_trace = local_traces / "notes.jsonl"
            outside = root / "outside.jsonl"

            for f in (active_file, old_file, local_z, local_o, saved_z, non_trace, outside):
                f.write_text(json.dumps(_sample_events()[0]) + "\n", encoding="utf-8")

            catalog = TraceCatalog(
                root,
                roots={
                    "studio-matches": studio_matches,
                    "local-traces": local_traces,
                    "telemetry-traces": saved_traces,
                },
            )

            # Path safety and guard checks
            with self.assertRaises(TracePathError):
                catalog.delete_trace("local-traces/../outside.jsonl")
            with self.assertRaises(TracePathError):
                catalog.delete_trace("unknown/zathras-ai0.jsonl")
            with self.assertRaises(TracePathError):
                catalog.delete_trace("local-traces/notes.jsonl")
            with self.assertRaises(FileNotFoundError):
                catalog.delete_trace("local-traces/zathras-ai99.jsonl")
            with self.assertRaises(TracePathError):
                catalog.delete_trace("studio-matches/match-active/zathras-ai0.jsonl", protected_dirs={active_run})

            # Single delete succeeds
            single = catalog.delete_trace("studio-matches/match-old/zathras-ai0.jsonl")
            self.assertEqual(single["removed_count"], 1)
            self.assertEqual(single["failed"], [])
            self.assertFalse(old_file.exists())

            # Scoped bulk delete removes Zathras traces across roots, protects active match, leaves otherai & non_trace
            scoped = catalog.delete_traces(prefixes={"zathras"}, protected_dirs={active_run})
            self.assertEqual(set(scoped["removed"]), {
                "local-traces/zathras-ai1-100-pid1.jsonl",
                "telemetry-traces/zathras-ai2-300-pid3.jsonl",
            })
            self.assertEqual(len(scoped["failed"]), 1)
            self.assertEqual(scoped["failed"][0]["id"], "studio-matches/match-active/zathras-ai0.jsonl")
            self.assertTrue(active_file.exists())
            self.assertTrue(local_o.exists())
            self.assertTrue(non_trace.exists())

            # Unscoped delete on specific root removes remaining trace file
            rest = catalog.delete_traces(roots={"local-traces"})
            self.assertEqual(rest["removed"], ["local-traces/otherai-ai0-200-pid2.jsonl"])
            self.assertFalse(local_o.exists())
            self.assertTrue(non_trace.exists())

    def test_http_telemetry_trace_delete_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio_root_dir = root / "studio"
            studio_root_dir.mkdir()
            (studio_root_dir / "index.html").write_text("ok", encoding="utf-8")
            projects_dir = root / "projects"
            projects_dir.mkdir()
            for pname in ("Zathras", "OtherAI"):
                pdir = projects_dir / pname
                pdir.mkdir()
                (pdir / "project.json").write_text(
                    json.dumps({"name": pname, "short_name": pname, "default_profile": "default"}),
                    encoding="utf-8",
                )
            local_dir = root / "local-traces"
            saved_dir = root / "telemetry-traces"
            local_dir.mkdir()
            saved_dir.mkdir()
            f_z1 = local_dir / "zathras-ai0-100-pid1.jsonl"
            f_z2 = saved_dir / "zathras-ai1-200-pid2.jsonl"
            f_o1 = local_dir / "otherai-ai0-300-pid3.jsonl"
            for f in (f_z1, f_z2, f_o1):
                f.write_text(json.dumps(_sample_events()[0]) + "\n", encoding="utf-8")

            server = StudioServer(
                ("127.0.0.1", 0),
                projects_root=projects_dir,
                settings_path=root / "settings.json",
                studio_root=studio_root_dir,
                telemetry_trace_roots={"local-traces": local_dir, "telemetry-traces": saved_dir},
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

            self.assertEqual(req("/api/telemetry/trace/delete", method="POST", body={"all": True}, token=False)[0], 401)
            self.assertEqual(req("/api/telemetry/trace/delete", method="POST", body={})[0], 400)
            self.assertEqual(req("/api/telemetry/trace/delete", method="POST", body={"id": "local-traces/../escape.jsonl"})[0], 400)
            self.assertEqual(req("/api/telemetry/trace/delete", method="POST", body={"id": "local-traces/zathras-ai99.jsonl"})[0], 404)
            self.assertEqual(req("/api/telemetry/trace/delete", method="POST", body={"all": True, "project": 123})[0], 400)

            # Single delete
            st, res_one = req("/api/telemetry/trace/delete", method="POST", body={"id": "local-traces/zathras-ai0-100-pid1.jsonl"})
            self.assertEqual(st, 200)
            self.assertEqual(res_one["removed_count"], 1)
            self.assertFalse(f_z1.exists())

            # Scoped clear all removes only Zathras across remaining roots
            st, res_scoped = req("/api/telemetry/trace/delete", method="POST", body={"all": True, "project": "Zathras"})
            self.assertEqual(st, 200)
            self.assertEqual(res_scoped["removed"], ["telemetry-traces/zathras-ai1-200-pid2.jsonl"])
            self.assertFalse(f_z2.exists())
            self.assertTrue(f_o1.exists())

            # Full clear all removes remaining trace
            st, res_all = req("/api/telemetry/trace/delete", method="POST", body={"all": True})
            self.assertEqual(st, 200)
            self.assertEqual(res_all["removed"], ["local-traces/otherai-ai0-300-pid3.jsonl"])
            self.assertEqual(req("/api/telemetry/traces")[1]["traces"], [])

    def test_detect_new_process_anomalies(self):
        events = [
            {
                "v": 1, "seq": 1, "frame": 1, "ai": 0, "kind": "init",
                "ai_name": "Zathras", "profile": "zathras", "faction": "leg",
                "map_size": [3072, 2048], "base": [3024, 168],
                "expected_hostiles": [[200, 1900]],
                "enemy_start_boxes": [[0, 1400, 800, 2048]], "models": {},
            },
            # Factory facing North (2) into edge/corner instead of South (0)
            {
                "v": 1, "seq": 2, "frame": 990, "ai": 0, "kind": "order",
                "unit_id": 1, "def_name": "legcom", "order_type": "build",
                "task": "Factory", "target_def": "leglab", "pos": [2960, 400], "facing": 2,
            },
            # Undefended solar far from base in warzone
            {
                "v": 1, "seq": 3, "frame": 4470, "ai": 0, "kind": "order",
                "unit_id": 2, "def_name": "legck", "order_type": "build",
                "task": "Energy", "target_def": "legadvsol", "pos": [2048, 640], "facing": 0,
            },
            # Rapid attack<->move turret-range dancing by combat unit 4046
            {"v": 1, "seq": 4, "frame": 7730, "ai": 0, "kind": "order", "unit_id": 4046, "def_name": "legcen", "order_type": "attack", "task": "attack", "target_unit": 5411},
            {"v": 1, "seq": 5, "frame": 7740, "ai": 0, "kind": "order", "unit_id": 4046, "def_name": "legcen", "order_type": "move", "task": "move", "pos": [569, 1756]},
            {"v": 1, "seq": 6, "frame": 7750, "ai": 0, "kind": "order", "unit_id": 4046, "def_name": "legcen", "order_type": "attack", "task": "attack", "target_unit": 5411},
            {"v": 1, "seq": 7, "frame": 7760, "ai": 0, "kind": "order", "unit_id": 4046, "def_name": "legcen", "order_type": "move", "task": "move", "pos": [638, 1707]},
            {"v": 1, "seq": 8, "frame": 7770, "ai": 0, "kind": "order", "unit_id": 4046, "def_name": "legcen", "order_type": "attack", "task": "attack", "target_unit": 5411},
        ]
        # Snapshot at 7740 with damaged Phobos near static LLT, outer mex undefended for >=90s
        seq = 10
        for f in range(7740, 11100, 300):
            units = [
                {"id": 1, "key": "1@-1", "def": "legcom", "x": 3024, "z": 168, "ready": True, "role": "commander", "hp": 2000, "max_hp": 3000, "cost_metal": 0},
                {"id": 500, "key": "500@100", "def": "legmex", "x": 1976, "z": 1352, "ready": True, "role": "extractor", "hp": 500, "max_hp": 500, "cost_metal": 50},
                {"id": 4046, "key": "4046@6000", "def": "legcen", "x": 450, "z": 1450, "ready": True, "role": "combat", "hp": 300, "max_hp": 840, "cost_metal": 140},
            ]
            if f == 7740:
                for k in range(16):
                    units.append({"id": 900 + k, "key": f"{900+k}@1", "def": "legcen", "x": 1000, "z": 1000, "ready": True, "role": "combat", "hp": 840, "max_hp": 840, "cost_metal": 140})
            events.append({
                "v": 1, "seq": seq, "frame": f, "ai": 0, "kind": "snapshot",
                "economy": {"metal": 100.0, "energy": 500.0, "metal_income": 8.0, "energy_income": 100.0, "energy_usage": 50.0, "energy_capacity": 1000.0, "metal_capacity": 1000.0, "low_power": False, "needs_power": False, "workers_target": 1, "tower_limit": 0, "converter_limit": 0, "force_limit": 1},
                "strategy": {"opening": "Expand", "air_started": False},
                "units": units, "work": [], "defense_pending": [], "defense_sites": [], "factory_exits": [],
                "cooldowns": {"retry_sites": [], "retry_spots": [], "resting": []},
                "threats": [{"id": 5411, "def": "corllt", "x": 380, "z": 1420, "range": 435, "dps": 80, "stationary": True}],
                "sightings": [], "enemy_economy": [], "squads": [],
            })
            seq += 1

        parsed = parse_ndjson_lines([json.dumps(e) for e in events])
        diag = parsed["diagnostics"]
        kinds = {a["kind"] for a in diag["anomalies"]}
        self.assertIn("factory_bad_facing", kinds)
        self.assertIn("warzone_eco_placement", kinds)
        self.assertIn("turret_range_dance", kinds)
        self.assertIn("commander_frozen", kinds)
        self.assertIn("low_reclaim", kinds)
        self.assertIn("undefended_outer_mex", kinds)
        self.assertIn("unrepaired_high_value", kinds)
        cp = diag["combat_and_process"]
        self.assertEqual(cp["warzone_eco_builds"], 1)
        self.assertEqual(cp["turret_dance_units"], 1)
        self.assertGreaterEqual(cp["command_freeze_seconds"], 60)


