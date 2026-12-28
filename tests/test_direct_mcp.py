"""Tests for standalone app.direct_mcp server."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import direct_mcp, installation, native_runtime

HAS_MCP = importlib.util.find_spec("mcp") is not None


@unittest.skipUnless(HAS_MCP, "mcp package not installed")
class DirectMcpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name) / "repo"
        self.repo.mkdir()
        (self.repo / "data").mkdir()
        (self.repo / "projects").mkdir()

        self.bar = Path(self._tmp.name) / "bar"
        self.engine = "2026.09.03"
        stock = self.bar / "data" / "engine" / self.engine / "AI" / "Skirmish" / "BARb" / "stable"
        stock.mkdir(parents=True)
        (stock / "SkirmishAI.dll").write_bytes(b"stock-dll")
        (stock / "AIInfo.lua").write_text(
            "return {\n"
            "  { key = 'shortName', value = 'BARb' },\n"
            "  { key = 'version', value = 'stable' },\n"
            "  { key = 'name', value = 'BARbarian' },\n"
            "}\n",
            encoding="utf-8",
        )
        (stock / "AIOptions.lua").write_text(
            "local options = {\n"
            "  { key = 'profile', def = 'hard', items = {} },\n"
            "  { key = 'game_config', def = '' },\n"
            "}\nreturn options\n",
            encoding="utf-8",
        )
        (self.repo / "data" / "settings.json").write_text(
            json.dumps({"bar_root": str(self.bar), "engine": self.engine}),
            encoding="utf-8",
        )

        self.proj = self.repo / "projects" / "TestAI"
        self.proj.mkdir()
        (self.proj / "project.json").write_text(
            json.dumps({"short_name": "TestAI", "name": "Test AI", "default_profile": "main"}),
            encoding="utf-8",
        )
        for key, name in (("main", "Main"), ("alt", "Alt")):
            pdir = self.proj / "profiles" / key
            (pdir / "config").mkdir(parents=True)
            (pdir / "script").mkdir(parents=True)
            (pdir / "profile.json").write_text(json.dumps({"name": name}), encoding="utf-8")
            (pdir / "config" / "ai.json").write_text(
                f'{{\n  "profile_name": "{name}",\n  "val": 1,\n}}\n',
                encoding="utf-8",
            )
            (pdir / "script" / "init.as").write_text("// init\n", encoding="utf-8")
            (pdir / "script" / "main.as").write_text("// main\n", encoding="utf-8")

        self.mcp = direct_mcp.create_server(self.repo)

    async def _call(self, tool_name: str, **kwargs):
        return await self.mcp.call_tool(tool_name, kwargs)

    @staticmethod
    def _data(res):
        if isinstance(res, tuple) and len(res) == 2 and isinstance(res[1], dict):
            return res[1]
        if hasattr(res, "structuredContent") and res.structuredContent is not None:
            return res.structuredContent
        return json.loads(res[0].text)

    async def test_registers_expected_tools_and_manages_profiles_and_champions(self):
        tools = {t.name for t in await self.mcp.list_tools()}
        for required in (
            "list_projects",
            "read_profile_file",
            "save_profile_file",
            "sync_profile_file",
            "build_and_install_rust_ai",
            "get_install_status",
            "pin_champion",
            "unpin_champion",
            "list_pinned_champions",
            "start_test_match",
            "start_experiment",
            "prune_match_history",
            "audit_match",
            "summarize_replays",
        ):
            self.assertIn(required, tools)

        listed = self._data(await self._call("list_projects"))
        self.assertEqual([p["key"] for p in listed["projects"]], ["TestAI"])

        read_main = self._data(await self._call("read_profile_file", project="TestAI", profile="main", path="config/ai.json"))
        new_text = read_main["text"].replace('"val": 1', '"val": 9')
        saved = self._data(await self._call(
            "save_profile_file",
            project="TestAI", profile="main", path="config/ai.json",
            sha256=read_main["sha256"], text=new_text,
        ))
        self.assertNotEqual(saved["sha256"], read_main["sha256"])

        synced = self._data(await self._call("sync_profile_file", project="TestAI", source_profile="main", path="config/ai.json"))
        self.assertEqual(synced["updated"], ["alt"])
        alt_text = (self.proj / "profiles" / "alt" / "config" / "ai.json").read_text(encoding="utf-8")
        self.assertIn('"profile_name": "Alt"', alt_text)
        self.assertIn('"val": 9', alt_text)

        # Install a native DLL, pin it, verify list & unpin
        with patch("app.native_runtime.validate_dll"):
            with tempfile.TemporaryDirectory() as tmp:
                dll = Path(tmp) / "SkirmishAI.dll"
                dll.write_bytes(b"champ-dll")
                bundle = native_runtime.create_bundle(
                    Path(tmp) / "b", engine=self.engine, recipe=native_runtime.RUST_WINDOWS_X64, dll=dll,
                )
                native_runtime.set_runtime(self.proj, bundle.path)
                expected_ver = f"1-{bundle.dll_sha256[:16]}"
            installation.install(self.proj, self.bar / "data", self.engine, lambda _m: True)
            pinned = self._data(await self._call("pin_champion", project="TestAI"))
            self.assertEqual(pinned["pinned"], expected_ver)
            self.assertEqual(self._data(await self._call("list_pinned_champions", project="TestAI"))["pinned_versions"], [expected_ver])
            status = self._data(await self._call("get_install_status", project="TestAI"))
            self.assertEqual(status["status"], "up_to_date")
            self.assertEqual(status["pinned_versions"], [expected_ver])
            unpinned = self._data(await self._call("unpin_champion", project="TestAI", version=expected_ver))
            self.assertEqual(unpinned["pinned_versions"], [])

    async def test_audit_match_and_prune_match_history(self):
        matches = self.repo / "data" / "studio-matches" / "matches"
        run = matches / "match-dmcp-test"
        run.mkdir(parents=True)
        (run / "result.json").write_text(json.dumps({
            "map": "Map A", "outcome": "side1", "winning_sides": [0],
            "players": [{"short_name": "TestAI", "version": "1", "profile": "main", "faction": "Armada", "ally": 0}],
            "telemetry": {"end_frame": 1800, "teams": [{"team": 0, "side": 1, "ai": "TestAI", "stats": {"metal_produced": 500}}]},
        }), encoding="utf-8")
        (run / "infolog.txt").write_text("[f=0001800] Game over\n", encoding="utf-8")

        audited = self._data(await self._call("audit_match", run_id="match-dmcp-test"))
        self.assertEqual(audited["run_id"], "match-dmcp-test")

        pruned = self._data(await self._call("prune_match_history", max_keep=0))
        self.assertEqual(pruned["remaining_match_dirs"], 0)


if __name__ == "__main__":
    unittest.main()
