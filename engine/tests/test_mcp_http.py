"""Tests for the MCP streamable-HTTP transport (mcp_client.MCPHttpServer).

A mock MCP server runs in-process on 127.0.0.1 (http.server) — the
tests never touch the real network. The mock issues a session id at
initialize and refuses tools/list and tools/call without it, records
the user-agent it was spoken to with, and can answer in plain JSON or
SSE framing, delay a call (timeout test), or refuse everything with
an HTTP error.
"""
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import mcp_client

SESSION_ID = "mock-session-42"

TOOLS = [
    {"name": "echo", "description": "Echo back the given text.",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "brand_signal_score", "description": "A costly tool.",
     "inputSchema": {"type": "object",
                     "properties": {"url": {"type": "string"}},
                     "required": ["url"]}},
]


class MockState:
    def __init__(self):
        self.mode = "json"          # "json" or "sse"
        self.delay = 0.0            # seconds to delay tools/call
        self.user_agents = []       # every User-Agent seen
        self.session_headers = []   # Mcp-Session-Id per non-init call


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    @property
    def state(self):
        return self.server.mock_state

    def _send(self, code, body, ctype="application/json", headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _reply(self, payload, headers=None):
        if self.state.mode == "sse":
            body = "event: message\ndata: %s\n\n" % json.dumps(payload)
            self._send(200, body, "text/event-stream", headers)
        else:
            self._send(200, json.dumps(payload), "application/json",
                       headers)

    def do_DELETE(self):
        self._send(200, "")

    def do_POST(self):
        self.state.user_agents.append(self.headers.get("User-Agent", ""))
        if self.path.endswith("/forbidden"):
            self._send(403, "blocked by mock cloudflare",
                       "text/plain")
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            msg = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._send(400, "{}")
            return
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            self._reply(
                {"jsonrpc": "2.0", "id": mid,
                 "result": {"protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "serverInfo": {"name": "mock",
                                           "version": "1.0"}}},
                headers={"Mcp-Session-Id": SESSION_ID})
            return
        if mid is None:
            self._send(202, "")
            return
        sid = self.headers.get("Mcp-Session-Id")
        self.state.session_headers.append(sid)
        if sid != SESSION_ID:
            self._reply({"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32000,
                                   "message": "session id required"}})
            return
        if method == "tools/list":
            self._reply({"jsonrpc": "2.0", "id": mid,
                         "result": {"tools": TOOLS}})
        elif method == "tools/call":
            if self.state.delay:
                time.sleep(self.state.delay)
            params = msg.get("params") or {}
            args = params.get("arguments") or {}
            if params.get("name") == "echo":
                self._reply({"jsonrpc": "2.0", "id": mid,
                             "result": {"content": [
                                 {"type": "text",
                                  "text": str(args.get("text", ""))}],
                                        "isError": False}})
            else:
                self._reply({"jsonrpc": "2.0", "id": mid,
                             "error": {"code": -32602,
                                       "message": "unknown tool"}})
        else:
            self._reply({"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32601,
                                   "message": "unknown method"}})


class MockServerCase(unittest.TestCase):
    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        self.httpd.daemon_threads = True
        self.httpd.mock_state = MockState()
        self.state = self.httpd.mock_state
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d/mcp" % self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def registry(self, **spec_overrides):
        spec = {"url": self.url, "require_approval": False}
        spec.update(spec_overrides)
        return mcp_client.MCPRegistry({"mock": spec})


class HttpTransportTests(MockServerCase):
    def test_json_discovery_session_and_call(self):
        registry = self.registry()
        try:
            status = registry.start_all()
            self.assertTrue(status["mock"]["ok"], status)
            self.assertEqual(status["mock"]["tools"], 2)
            server = registry.servers["mock"]
            # The session id issued at initialize was captured...
            self.assertEqual(server.session_id, SESSION_ID)
            self.assertEqual(server.server_info.get("name"), "mock")
            # ...and presented on later calls (the mock refuses
            # tools/list and tools/call without it, so discovery and
            # this dispatch already prove it; assert it directly too).
            self.assertTrue(self.state.session_headers)
            self.assertTrue(all(s == SESSION_ID
                                for s in self.state.session_headers))
            out = registry.dispatch("mock__echo", {"text": "over http"})
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["content"], "over http")
        finally:
            registry.stop_all()

    def test_sse_framed_responses(self):
        self.state.mode = "sse"
        registry = self.registry()
        try:
            status = registry.start_all()
            self.assertTrue(status["mock"]["ok"], status)
            out = registry.dispatch("mock__echo", {"text": "via sse"})
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["content"], "via sse")
        finally:
            registry.stop_all()

    def test_default_user_agent_is_a_browser(self):
        registry = self.registry()
        try:
            registry.start_all()
            self.assertTrue(self.state.user_agents)
            for ua in self.state.user_agents:
                self.assertNotIn("Python-urllib", ua)
                self.assertIn("Mozilla", ua)
        finally:
            registry.stop_all()

    def test_user_agent_override(self):
        registry = self.registry(user_agent="OttoTest/9.9")
        try:
            registry.start_all()
            self.assertTrue(self.state.user_agents)
            self.assertTrue(all(ua == "OttoTest/9.9"
                                for ua in self.state.user_agents))
        finally:
            registry.stop_all()

    def test_timeout_is_recoverable_and_later_call_recovers(self):
        registry = self.registry(timeout=0.5)
        try:
            status = registry.start_all()
            self.assertTrue(status["mock"]["ok"], status)
            self.state.delay = 3.0
            out = registry.dispatch("mock__echo", {"text": "too slow"})
            self.assertFalse(out["ok"])
            self.assertIn("mock", out["error"])
            self.state.delay = 0.0
            out = registry.dispatch("mock__echo", {"text": "recovered"})
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["content"], "recovered")
        finally:
            registry.stop_all()

    def test_http_error_status_is_a_recoverable_tool_error(self):
        registry = mcp_client.MCPRegistry(
            {"mock": {"url": self.url + "/forbidden",
                      "require_approval": False}})
        try:
            status = registry.start_all()
            self.assertFalse(status["mock"]["ok"])
            self.assertIn("HTTP 403", status["mock"]["error"])
            self.assertEqual(registry.tool_defs(), [])
            out = registry.dispatch("mock__echo", {"text": "x"})
            self.assertFalse(out["ok"])
        finally:
            registry.stop_all()


class DeadRemoteServerTests(MockServerCase):
    def test_dead_server_fails_clean_and_run_continues(self):
        registry = mcp_client.MCPRegistry({
            "dead": {"url": "http://127.0.0.1:1/never",
                     "require_approval": False},
            "mock": {"url": self.url, "require_approval": False},
        })
        try:
            status = registry.start_all()
            self.assertFalse(status["dead"]["ok"])
            self.assertTrue(status["mock"]["ok"], status)
            out = registry.dispatch("dead__anything", {})
            self.assertFalse(out["ok"])
            self.assertIn("unavailable", out["error"])
            # The healthy server is unaffected by its dead neighbour.
            out = registry.dispatch("mock__echo", {"text": "still here"})
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["content"], "still here")
        finally:
            registry.stop_all()


class HttpApprovalMapTests(unittest.TestCase):
    def test_per_tool_override_on_remote_server(self):
        registry = mcp_client.MCPRegistry({
            "pitchkitchen": {
                "url": "http://127.0.0.1:1/unused",
                "require_approval": False,
                "tool_require_approval": {"brand_signal_score": True}}})
        server = registry.servers["pitchkitchen"]
        server.tools = [
            {"name": n, "description": "", "inputSchema": {}}
            for n in ("brand_signal_score", "mmf_template", "the_line",
                      "pitchkitchen_mmf")]
        amap = registry.approval_map()
        self.assertTrue(amap["pitchkitchen__brand_signal_score"])
        self.assertFalse(amap["pitchkitchen__mmf_template"])
        self.assertFalse(amap["pitchkitchen__the_line"])
        self.assertFalse(amap["pitchkitchen__pitchkitchen_mmf"])

    def test_remote_server_defaults_to_gated(self):
        registry = mcp_client.MCPRegistry(
            {"remote": {"url": "http://127.0.0.1:1/unused"}})
        server = registry.servers["remote"]
        server.tools = [{"name": "anything", "description": "",
                         "inputSchema": {}}]
        self.assertTrue(registry.approval_map()["remote__anything"])


class SseParserTests(unittest.TestCase):
    def test_parse_sse_events(self):
        raw = (": heartbeat\n\n"
               "event: message\n"
               "data: {\"jsonrpc\": \"2.0\", \"id\": 1, "
               "\"result\": {\"ok\": true}}\n\n"
               "event: message\n"
               "data: {\"jsonrpc\": \"2.0\", \"method\": \"ping\"}\n\n")
        msgs = mcp_client._parse_sse(raw)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["result"], {"ok": True})
        self.assertEqual(msgs[1]["method"], "ping")


if __name__ == "__main__":
    unittest.main()
