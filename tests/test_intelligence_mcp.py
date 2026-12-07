"""Exercise the MCP protocol against a real local subprocess and SQLite."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from intelligence.gpt_analysis import list_gpt_analyses
from intelligence.import_manual import import_manual
from intelligence.mcp_server import create_server, resolve_database


ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"get_analysis_dataset", "save_gpt_analysis", "get_gpt_analysis",
         "list_gpt_analyses"}


def unpack(response):
    if response.isError:
        raise AssertionError("MCP tool unexpectedly failed")
    if response.structuredContent is not None:
        return response.structuredContent
    return json.loads(response.content[0].text)


class MCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "app.db"
        now = datetime.now(timezone.utc)
        with closing(sqlite3.connect(self.db)) as conn:
            import_manual(conn, [{
                "product_id": "item-1", "name": "Fixture", "price": "120",
                "source_url": "https://example.invalid/path?token=fixture-secret",
                "evidence_id": "ev-1", "observed_at": now.isoformat(),
                "sales_period": "unknown", "sales": None,
            }], now=now, attested=True)

    async def test_stdio_roundtrip(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "intelligence.mcp_server", "--db", str(self.db)],
            cwd=str(ROOT),
            env={"SELEKT_LICENSE_SECRET": "", "PYTHONUTF8": "1"},
        )
        async with asyncio.timeout(40):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    self.assertEqual({tool.name for tool in tools.tools}, TOOLS)
                    packet = unpack(await session.call_tool("get_analysis_dataset", {
                        "analysis_type": "product_ranking",
                    }))
                    self.assertEqual(packet["schema_version"], 2)
                    self.assertEqual(packet["items"][0]["history"]["status"], "unavailable")
                    self.assertIsNone(packet["items"][0]["reviewed_profile"]["cost"])
                    self.assertEqual(packet["items"][0]["price"], "120")
                    self.assertIsNone(packet["items"][0]["monthly_sales"])
                    self.assertNotIn("fixture-secret", repr(packet))
                    result = {
                        "schema_version": 1, "summary": "Host model estimate",
                        "assumptions": ["Cost is unknown"], "risks": ["Sample only"],
                        "items": [{
                            "product_id": "item-1", "evidence_ids": ["ev-1"],
                            "rank": 1, "reason": "One observed product",
                            "recommendation": "Review", "calculations": [],
                        }],
                    }
                    args = {"request_id": "mcp-roundtrip",
                            "analysis_type": "product_ranking",
                            "dataset_fingerprint": packet["dataset_fingerprint"],
                            "result": result}
                    saved = unpack(await session.call_tool("save_gpt_analysis", args))
                    self.assertEqual(saved["origin"], "gpt_generated")
                    self.assertFalse(saved["arithmetic_verified"])
                    self.assertEqual(unpack(await session.call_tool(
                        "save_gpt_analysis", args)), saved)
                    readback = unpack(await session.call_tool("get_gpt_analysis", {
                        "analysis_id": saved["analysis_id"],
                    }))
                    self.assertEqual(readback, saved)
                    history = unpack(await session.call_tool("list_gpt_analyses", {}))
                    self.assertEqual(history["data"][0]["analysis_id"], saved["analysis_id"])
                    bad = dict(args, request_id="bad", dataset_fingerprint="a" * 64)
                    self.assertTrue((await session.call_tool("save_gpt_analysis", bad)).isError)
                    self.assertTrue((await session.call_tool("execute_sql", {})).isError)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(len(list_gpt_analyses(conn)["data"]), 1)
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM intelligence_snapshots").fetchone()[0], 1)

    async def test_expired_license_denies_tools(self):
        server = create_server(self.db, license_check=lambda: False)
        # FastMCP raises ToolError or wraps it in an MCP error on direct invocation.
        with self.assertRaisesRegex(Exception, "license_expired"):
            await server.call_tool("list_gpt_analyses", {})

    def test_missing_db_is_not_created(self):
        missing = self.db.with_name("missing.db")
        with self.assertRaisesRegex(ValueError, "database_missing"):
            resolve_database(missing)
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
