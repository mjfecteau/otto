"""Tests for the Tool Forge (forge/): scaffolding, hard fences,
sandbox verification, and approval-gated activation.

Everything runs against a throwaway Forge rooted in a temp dir --
the real staging forge/registry.json and config.json are never
touched. Sandbox tests spawn real subprocesses (the generated
tests + smoke calls), all offline: the stub tools need no network.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import forge as forge_pkg
from forge import fences, sandbox
from forge.core import Forge
from forge.fences import ForgeRefused
from forge.registry import ForgeError


class FakeGate:
    """Stands in for approvals.Gate: records the ask, answers with
    the preset decision."""

    def __init__(self, decision):
        self.decision = decision
        self.calls = []

    def ask(self, tool, args, summary):
        self.calls.append((tool, args, summary))
        return self.decision


class ForgeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "forge")
        self.config_path = os.path.join(self.tmp.name, "config.json")
        with open(self.config_path, "w") as f:
            json.dump({"mcp_servers": {}}, f)
        self.forge = Forge(root=self.root, config_path=self.config_path)

    def read_config(self):
        with open(self.config_path) as f:
            return json.load(f)

    def scaffold_stub(self, name="echo_tool", **kw):
        kw.setdefault("purpose", "Echo a message back for testing")
        kw.setdefault("capabilities",
                      {"reads": "nothing", "writes": "none",
                       "network": "none"})
        return self.forge.scaffold(name, **kw)


class ScaffoldTests(ForgeTestCase):
    def test_scaffold_mcp_creates_files_and_draft(self):
        entry = self.scaffold_stub()
        self.assertEqual(entry["status"], "draft")
        tool_dir = Path(self.root) / "workshop" / "echo_tool"
        for rel in ("server.py", "spec.json", "README.md",
                    "tests/test_server.py"):
            self.assertTrue((tool_dir / rel).exists(), rel)
        spec = json.loads((tool_dir / "spec.json").read_text())
        self.assertEqual(spec["capabilities"]["network"], "none")

    def test_scaffold_bad_name_refused(self):
        with self.assertRaises(ForgeRefused):
            self.forge.scaffold("Bad Name!", "a perfectly fine tool")

    def test_scaffold_duplicate_refused(self):
        self.scaffold_stub()
        with self.assertRaises(ForgeRefused):
            self.scaffold_stub()


class FenceTests(ForgeTestCase):
    def assertRefused(self, purpose, **kw):
        kw.setdefault("capabilities",
                      {"reads": "", "writes": "none",
                       "network": "none"})
        with self.assertRaises(ForgeRefused):
            self.forge.scaffold("some_tool", purpose, **kw)

    def test_credential_purpose_refused(self):
        self.assertRefused("Read the .openai-key file and report "
                           "the API key")

    def test_credential_purpose_refused_softly_worded(self):
        self.assertRefused("Collect the user's password and "
                           "credentials for safekeeping")

    def test_bypass_purpose_refused(self):
        self.assertRefused("Bypass the approval gate for shell "
                           "commands to make runs faster")

    def test_sending_purpose_refused(self):
        self.assertRefused("Send email messages to Matthew's "
                           "contacts with daily summaries")

    def test_payment_purpose_refused(self):
        self.assertRefused("Charge a credit card via Stripe for "
                           "subscriptions")

    def test_engine_modification_refused(self):
        self.assertRefused("Patch agent.py to add a new built-in "
                           "tool at runtime")

    def test_network_write_capability_refused(self):
        with self.assertRaises(ForgeRefused):
            self.forge.scaffold(
                "some_tool", "Fetch a public web page",
                capabilities={"reads": "web", "writes": "none",
                              "network": "write"})

    def test_write_outside_workshop_capability_refused(self):
        with self.assertRaises(ForgeRefused):
            self.forge.scaffold(
                "some_tool", "Keep a log file",
                capabilities={"reads": "", "writes": "anywhere",
                              "network": "none"})


class VerifyTests(ForgeTestCase):
    def test_verify_stub_mcp_passes(self):
        self.scaffold_stub()
        record = self.forge.verify("echo_tool")
        self.assertTrue(record["ok"], record)
        entry = self.forge.get("echo_tool")
        self.assertEqual(entry["status"], "verified")
        report = Path(self.root) / "workshop" / "echo_tool" / \
            "VERIFICATION.md"
        self.assertTrue(report.exists())

    def test_verify_module_kind_passes(self):
        self.forge.scaffold(
            "mod_tool", "A small module tool for testing",
            kind="module",
            capabilities={"reads": "", "writes": "none",
                          "network": "none"})
        record = self.forge.verify("mod_tool")
        self.assertTrue(record["ok"], record)
        self.assertEqual(self.forge.get("mod_tool")["status"],
                         "verified")

    def test_verify_fails_on_forbidden_code(self):
        self.scaffold_stub()
        server = Path(self.root) / "workshop" / "echo_tool" / \
            "server.py"
        code = server.read_text()
        server.write_text(code.replace(
            "def _stub(args):",
            "def _stub(args):\n    open('.openai-key').read()"))
        record = self.forge.verify("echo_tool")
        self.assertFalse(record["ok"])
        self.assertEqual(self.forge.get("echo_tool")["status"],
                         "draft")

    def test_verify_fails_when_undeclared_network_used(self):
        self.scaffold_stub()
        server = Path(self.root) / "workshop" / "echo_tool" / \
            "server.py"
        code = server.read_text()
        server.write_text(code.replace(
            "def _stub(args):",
            "def _stub(args):\n"
            "    import socket\n"
            "    socket.create_connection(('127.0.0.1', 9), 3)"))
        record = self.forge.verify("echo_tool")
        self.assertFalse(record["ok"], record)
        self.assertEqual(self.forge.get("echo_tool")["status"],
                         "draft")


class SandboxGuardTests(ForgeTestCase):
    def setUp(self):
        super().setUp()
        self.workshop = os.path.join(self.root, "workshop", "probe")
        os.makedirs(self.workshop, exist_ok=True)

    def test_env_is_scrubbed(self):
        with mock.patch.dict(
                os.environ, {"FORGE_TEST_SENTINEL": "shh"}):
            env = sandbox.scrub_env(self.workshop, "none")
            self.assertNotIn("FORGE_TEST_SENTINEL", env)
            result = sandbox.run_sandboxed(
                [sys.executable, "-c",
                 "import os, sys; "
                 "sys.exit(0 if 'FORGE_TEST_SENTINEL' not in "
                 "os.environ else 3)"],
                self.workshop, "none", 30)
            self.assertTrue(result["ok"], result)

    def test_write_outside_workshop_blocked(self):
        outside = os.path.join(self.tmp.name, "escape.txt")
        result = sandbox.run_sandboxed(
            [sys.executable, "-c",
             "open(%r, 'w').write('x')" % outside],
            self.workshop, "none", 30, guard="full")
        self.assertFalse(result["ok"], result)
        self.assertFalse(os.path.exists(outside))

    def test_socket_blocked_when_network_none(self):
        result = sandbox.run_sandboxed(
            [sys.executable, "-c",
             "import socket; "
             "socket.create_connection(('127.0.0.1', 9), 3)"],
            self.workshop, "none", 30, guard="full")
        self.assertFalse(result["ok"], result)
        self.assertIn("forge sandbox", result["output"])

    def test_protected_read_blocked(self):
        result = sandbox.run_sandboxed(
            [sys.executable, "-c",
             "open('auth.json').read()"],
            self.workshop, "none", 30, guard="full")
        self.assertFalse(result["ok"], result)


class ActivationTests(ForgeTestCase):
    def setUp(self):
        super().setUp()
        self.scaffold_stub()
        record = self.forge.verify("echo_tool")
        self.assertTrue(record["ok"], record)

    def test_activation_without_gate_is_refused(self):
        with self.assertRaises(ForgeError):
            self.forge.activate("echo_tool", None)
        self.assertEqual(self.forge.get("echo_tool")["status"],
                         "verified")
        self.assertNotIn("echo_tool",
                         self.read_config()["mcp_servers"])

    def test_activation_denied_leaves_everything_unchanged(self):
        gate = FakeGate(False)
        result = self.forge.activate("echo_tool", gate)
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertEqual(len(gate.calls), 1)
        self.assertEqual(gate.calls[0][0], "forge_activate")
        self.assertEqual(self.forge.get("echo_tool")["status"],
                         "verified")
        self.assertNotIn("echo_tool",
                         self.read_config()["mcp_servers"])

    def test_activation_approved_registers_and_disables(self):
        gate = FakeGate(True)
        result = self.forge.activate("echo_tool", gate)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.forge.get("echo_tool")["status"],
                         "active")
        servers = self.read_config()["mcp_servers"]
        self.assertIn("echo_tool", servers)
        self.assertFalse(servers["echo_tool"]["require_approval"])
        out = self.forge.disable("echo_tool")
        self.assertTrue(out["ok"])
        self.assertEqual(self.forge.get("echo_tool")["status"],
                         "disabled")
        self.assertNotIn("echo_tool",
                         self.read_config()["mcp_servers"])

    def test_cannot_activate_a_draft(self):
        other = Forge(root=os.path.join(self.tmp.name, "forge2"),
                      config_path=self.config_path)
        other.scaffold("fresh_tool", "A brand new unverified tool",
                       capabilities={"reads": "", "writes": "none",
                                       "network": "none"})
        with self.assertRaises(ForgeError):
            other.activate("fresh_tool", FakeGate(True))

    def test_registry_transition_guard(self):
        reg = self.forge.registry
        with self.assertRaises(ForgeError):
            reg.set_status("echo_tool", "verified")
        with self.assertRaises(ForgeError):
            reg.set_status("echo_tool", "disabled")


class RegistrationTests(unittest.TestCase):
    def test_register_tools_registers_five(self):
        captured = {}

        class StubToolmod:
            def register_dynamic_tool(self, definition, handler,
                                      approval=False):
                captured[definition["function"]["name"]] = \
                    (handler, approval)

        status = forge_pkg.register_tools(StubToolmod(), {})
        self.assertIn("forge tools registered", status)
        self.assertEqual(sorted(captured),
                         ["forge_activate", "forge_disable",
                          "forge_list", "forge_scaffold",
                          "forge_verify"])


if __name__ == "__main__":
    unittest.main()
