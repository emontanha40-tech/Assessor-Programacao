import json
import tempfile
import unittest
from pathlib import Path

from assessor import finops, mcp_server


class TestMcpServer(unittest.TestCase):
    def test_initialize(self):
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(r["result"]["serverInfo"]["name"], "connect-mcp-hub")

    def test_tools_list(self):
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        nomes = {t["name"] for t in r["result"]["tools"]}
        self.assertIn("finops_relatorio", nomes)

    def test_call_e_erros(self):
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "git_status", "arguments": {"projeto": "../x"}}})
        self.assertTrue(r["result"]["isError"])
        self.assertEqual(mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "x"})["error"]["code"], -32601)
        self.assertEqual(mcp_server.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "rm"}})["error"]["code"], -32602)
        self.assertIsNone(mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(mcp_server.handle({"foo": 1})["error"]["code"], -32600)

    def test_finops_alerta(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text(json.dumps({"2026-01-01": {"total": 100, "por_tier": {"claude": 90, "flash": 10}, "chamadas": 5}}))
            r = finops.relatorio(p)
            self.assertEqual(r["pct_por_tier"]["claude"], 90.0)
            self.assertTrue(r["alertas"])
