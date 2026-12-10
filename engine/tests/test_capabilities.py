"""Tests for the capability phase: MCP client (Phase 1) and browser
tools (Phase 2). MCP tests use tests/fake_mcp_server.py — a real stdio
MCP server — so discovery, routing and recovery are exercised end to
end without any third-party runtime. Browser gate tests use a fake
session; one real-Chromium test runs only when Playwright is
importable (it is skipped on the MSI, where Playwright is absent)."""
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent))

import agent
import browser_tools
import mcp_client
import tools
from test_reliability import Gate, Log, ScriptBrain, call, message

FAKE_SERVER = str(HERE.parent / "fake_mcp_server.py")
SECRET = "hunter2-do-not-print"


def fake_spec(**overrides):
    spec = {"command": sys.executable, "args": [FAKE_SERVER],
            "env": {"FAKE_MCP_SECRET": SECRET}}
    spec.update(overrides)
    return spec


class MCPRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = mcp_client.MCPRegistry({"fake": fake_spec()})
        self.status = self.registry.start_all()

    def tearDown(self):
        self.registry.stop_all()

    def test_discovery_and_namespacing(self):
        self.assertTrue(self.status["fake"]["ok"], self.status)
        self.assertEqual(self.status["fake"]["tools"], 5)
        names = [d["function"]["name"] for d in self.registry.tool_defs()]
        for expected in ("fake__echo", "fake__add", "fake__boom",
                         "fake__leak", "fake__die"):
            self.assertIn(expected, names)
        echo_def = next(d for d in self.registry.tool_defs()
                        if d["function"]["name"] == "fake__echo")
        self.assertIn("[MCP server 'fake']", echo_def["function"]["description"])
        self.assertEqual(echo_def["function"]["parameters"]["required"],
                         ["text"])

    def test_routing(self):
        out = self.registry.dispatch("fake__echo", {"text": "hello otto"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["content"], "hello otto")
        out = self.registry.dispatch("fake__add", {"a": 2, "b": 3})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["content"], "5")
        out = self.registry.dispatch("nosuch__echo", {"text": "x"})
        self.assertFalse(out["ok"])

    def test_tool_error_is_a_recoverable_dict(self):
        out = self.registry.dispatch("fake__boom", {})
        self.assertFalse(out["ok"])
        self.assertIn("it broke", out["error"])
        # The registry and server are unharmed afterwards.
        out = self.registry.dispatch("fake__echo", {"text": "still here"})
        self.assertTrue(out["ok"], out)

    def test_mid_run_death_recovers_on_next_call(self):
        out = self.registry.dispatch("fake__die", {})
        self.assertFalse(out["ok"])  # surfaced as an error, never a crash
        out = self.registry.dispatch("fake__echo", {"text": "back again"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["content"], "back again")

    def test_secret_is_redacted_from_errors(self):
        out = self.registry.dispatch("fake__leak", {})
        self.assertFalse(out["ok"])
        self.assertNotIn(SECRET, json.dumps(out))
        self.assertIn("***", out["error"])

    def test_approval_map_defaults_and_override(self):
        # Default: an MCP server's tools pause at the gate.
        self.assertTrue(all(self.registry.approval_map().values()))
        trusted = mcp_client.MCPRegistry(
            {"fake": fake_spec(require_approval=False)})
        try:
            trusted.start_all()
            self.assertFalse(any(trusted.approval_map().values()))
        finally:
            trusted.stop_all()


class MCPStartFailureTests(unittest.TestCase):
    def test_unstartable_server_offers_no_tools_and_errors_cleanly(self):
        registry = mcp_client.MCPRegistry(
            {"ghost": {"command": "/nonexistent/mcp-binary", "args": []}})
        try:
            status = registry.start_all()
            self.assertFalse(status["ghost"]["ok"])
            self.assertEqual(registry.tool_defs(), [])
            out = registry.dispatch("ghost__anything", {})
            self.assertFalse(out["ok"])
            self.assertIn("unavailable", out["error"])
        finally:
            registry.stop_all()


class MCPToolsIntegrationTests(unittest.TestCase):
    """The registry wired into tools.py + agent.py, as at startup."""

    def tearDown(self):
        tools.init_capabilities({})

    def test_registration_defs_names_and_dispatch(self):
        tools.init_capabilities({"mcp_servers": {"fake": fake_spec()}},
                                log=lambda line: None)
        self.assertIn("fake__echo", tools.DYNAMIC_DISPATCH)
        self.assertIn("fake__echo", agent.current_valid_names())
        defs = {d["function"]["name"] for d in agent.current_tool_defs()}
        self.assertIn("fake__echo", defs)
        out = tools.call_tool("fake__echo", {"text": "via otto"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["content"], "via otto")

    def test_gate_applies_by_default_and_opens_when_trusted(self):
        state = agent.RunState()
        tools.init_capabilities({"mcp_servers": {"fake": fake_spec()}},
                                log=lambda line: None)
        self.assertTrue(tools.needs_approval("fake__echo", {"text": "x"}))
        denied = agent.execute_tool("fake__echo", {"text": "x"},
                                    Gate(decision=False), state)
        self.assertTrue(denied.get("not_approved"), denied)
        allowed = agent.execute_tool("fake__echo", {"text": "x"},
                                     Gate(decision=True), state)
        self.assertTrue(allowed["ok"], allowed)

        tools.init_capabilities(
            {"mcp_servers": {"fake": fake_spec(require_approval=False)}},
            log=lambda line: None)
        self.assertFalse(tools.needs_approval("fake__echo", {"text": "x"}))
        free = agent.execute_tool("fake__echo", {"text": "x"},
                                  Gate(decision=False), state)
        self.assertTrue(free["ok"], free)  # gate never consulted

    def test_loop_offers_and_routes_mcp_tools(self):
        tools.init_capabilities(
            {"mcp_servers": {"fake": fake_spec(require_approval=False)}},
            log=lambda line: None)
        local = ScriptBrain([
            message(call("fake__echo", {"text": "through the loop"})),
            message(text="Echoed."),
        ])
        frontier = ScriptBrain((), "frontier", enabled=False)
        bstate = dict(brain=local, name="local", escalated=False,
                      timeout_noted=False)
        messages = [{"role": "system", "content": "Test."},
                    {"role": "user", "content": "Echo something."}]
        from types import SimpleNamespace
        args = SimpleNamespace(tag="routine", model=None, brain=None)
        final = agent.run_loop(messages, agent.RunState(), bstate,
                               dict(local=local, frontier=frontier),
                               args, Gate(), Log(), 5, True, 1)
        self.assertEqual(final, "Echoed.")
        offered = {d["function"]["name"]
                   for d in local.calls[0][1]}
        self.assertIn("fake__echo", offered)
        tool_results = [m for m in messages if m.get("role") == "tool"]
        self.assertIn("through the loop", tool_results[0]["content"])


class BrowserClassifyTests(unittest.TestCase):
    def test_submit_classification(self):
        cases = [
            # (tag, type, text, has_form, expected)
            ("input", "submit", "Send Report", True, True),
            ("input", "image", "", True, True),
            ("button", "", "Go", True, True),      # untyped button in a form
            ("button", "submit", "Go", False, True),
            ("button", "button", "Plain button", True, False),
            ("button", "button", "Delete", False, True),   # label wins
            ("a", "", "Read more", False, False),
            ("a", "", "Delete account", False, True),
            ("input", "button", "Send", False, True),
            ("input", "text", "", True, False),
        ]
        for tag, kind, text, form, expected in cases:
            self.assertEqual(
                browser_tools.classify_submit(tag, kind, text, form),
                expected, (tag, kind, text, form))


class FakeSession:
    """Stands in for BrowserSession: records what the tools asked for."""

    def __init__(self):
        self.calls = []

    def open(self, url):
        self.calls.append(("open", url))
        return {"ok": True, "url": url, "title": "Fake"}

    def read(self):
        self.calls.append(("read",))
        return {"ok": True, "url": "fake://", "title": "Fake",
                "content": "fake page text"}

    def click(self, selector=None, text=None):
        self.calls.append(("click", selector, text))
        return {"ok": True, "url": "fake://", "title": "Fake"}

    def type_text(self, selector=None, text=None, value=None):
        self.calls.append(("type", selector, value))
        return {"ok": True, "filled": selector}

    def submit(self, selector=None, text=None, description=None):
        self.calls.append(("submit", selector, text, description))
        return {"ok": True, "submitted": description or "form",
                "url": "fake://done", "title": "Done"}

    def screenshot(self):
        self.calls.append(("screenshot",))
        return {"ok": True, "path": "/tmp/fake.png", "url": "fake://"}

    def close(self):
        self.calls.append(("close",))
        return {"ok": True, "closed": True}


BROWSER_NAMES = ["browser_open", "browser_read", "browser_click",
                 "browser_type", "browser_submit", "browser_screenshot",
                 "browser_close"]


class BrowserGateTests(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()
        browser_tools.set_session_for_tests(self.session)
        # register() probes for the playwright package and its browser
        # binary; stub both so the gate wiring is tested where
        # Playwright is not installed.
        stub = types.ModuleType("playwright")
        sync_api = types.ModuleType("playwright.sync_api")

        class _Chromium:
            executable_path = os.path.abspath(__file__)  # an existing path

        class _Playwright:
            chromium = _Chromium()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        sync_api.sync_playwright = lambda: _Playwright()
        stub.sync_api = sync_api
        self._old_pw = sys.modules.get("playwright")
        self._old_sync = sys.modules.get("playwright.sync_api")
        sys.modules["playwright"] = stub
        sys.modules["playwright.sync_api"] = sync_api
        self.status = browser_tools.register()

    def tearDown(self):
        tools.unregister_dynamic_tools(BROWSER_NAMES)
        for key, old in (("playwright", self._old_pw),
                         ("playwright.sync_api", self._old_sync)):
            if old is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = old

    def test_registered_and_routed(self):
        self.assertIn("registered", self.status)
        for name in BROWSER_NAMES:
            self.assertIn(name, tools.DYNAMIC_DISPATCH)
            self.assertIn(name, agent.current_valid_names())
        out = tools.call_tool("browser_open", {"url": "https://example.com"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.session.calls[0], ("open", "https://example.com"))

    def test_submit_is_gated_click_and_type_are_free(self):
        self.assertTrue(tools.needs_approval("browser_submit", {}))
        self.assertFalse(tools.needs_approval("browser_click", {}))
        self.assertFalse(tools.needs_approval("browser_type", {}))
        self.assertFalse(tools.needs_approval("browser_open", {}))

    def test_submit_denied_without_approval(self):
        state = agent.RunState()
        out = agent.execute_tool(
            "browser_submit", {"description": "send the report"},
            Gate(decision=False), state)
        self.assertTrue(out.get("not_approved"), out)
        self.assertEqual([c for c in self.session.calls
                          if c[0] == "submit"], [])

    def test_submit_denied_in_background_mode(self):
        # Background (Pulse) runs answer the gate with a denial, which is
        # exactly a Gate that says no: the submission must not happen.
        state = agent.RunState()
        out = agent.execute_tool(
            "browser_submit", {"description": "send the report"},
            Gate(decision=False), state)
        self.assertFalse(out["ok"])
        self.assertEqual(self.session.calls, [])

    def test_submit_runs_after_approval(self):
        state = agent.RunState()
        out = agent.execute_tool(
            "browser_submit", {"description": "send the report"},
            Gate(decision=True), state)
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.session.calls,
                         [("submit", None, None, "send the report")])


# The real-browser test needs the library AND its Chromium binary;
# the two are separate downloads (the MSI has the library only).
HAVE_BROWSER = browser_tools.browser_executable() is not None


@unittest.skipUnless(HAVE_BROWSER, "no chromium binary for playwright here")
class BrowserRealTests(unittest.TestCase):
    """Drive the real headless Chromium against the fixture page."""

    def setUp(self):
        browser_tools.set_session_for_tests(browser_tools.BrowserSession())
        self.session = browser_tools._SESSION
        self.url = (HERE.parent / "fixtures" / "browser_fixture.html"
                    ).as_uri()

    def tearDown(self):
        self.session.close()

    def test_fixture_flow_and_submit_refusal(self):
        out = self.session.open(self.url)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["title"], "Otto Browser Fixture")
        out = self.session.read()
        self.assertIn("something real to read", out["content"])
        out = self.session.type_text(selector="#officer",
                                     value="Jane Dushime")
        self.assertTrue(out["ok"], out)
        # A plain (non-submit) button is a free click.
        out = self.session.click(selector="#plain")
        self.assertTrue(out["ok"], out)
        # The submit control is refused through the free click tool.
        out = self.session.click(selector="#send")
        self.assertFalse(out["ok"])
        self.assertIn("SUBMIT_GATED", out["error"])
        # Through the (gate-approved) submit tool, it goes through.
        out = self.session.submit(selector="#send",
                                  description="send the report")
        self.assertTrue(out["ok"], out)
        out = self.session.read()
        self.assertIn("SUBMITTED officer=Jane Dushime", out["content"])
        out = self.session.screenshot()
        self.assertTrue(out["ok"], out)
        self.assertTrue(os.path.exists(out["path"]))


if __name__ == "__main__":
    unittest.main()
