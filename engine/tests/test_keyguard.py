"""Key-guard tests: sensitive-path refusals, the shell screen, the
output-redaction backstop, and the unchanged delete approval gate.

The real API key is never printed by these tests: assertions about it
use boolean checks with generic failure messages only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import tools

APPDIR = Path(tools.__file__).resolve().parent
FAKE_SECRET = "sk-test-fake-secret-value-0123456789abcdef"


class Gate:
    def __init__(self, decision=True):
        self.decision = decision
        self.asked = []

    def ask(self, *args):
        self.asked.append(args)
        return self.decision


def _stub_def(name):
    return {"type": "function",
            "function": {"name": name, "description": "test stub",
                         "parameters": {"type": "object",
                                        "properties": {}}}}


class SensitivePathTests(unittest.TestCase):
    def test_read_file_real_key_refused(self):
        target = APPDIR / ".openai-key"
        if not target.exists():
            self.skipTest("no key file in this tree")
        r = tools.read_file(str(target))
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("refused"))
        self.assertIn("SENSITIVE_PATH", r["error"])

    def test_read_file_patterns_refused(self):
        names = ["auth.json", ".env", ".env.production", "server.pem",
                 "api.key", "mysecret.txt", "credentials.json", "id_rsa",
                 "id_rsa_backup"]
        with tempfile.TemporaryDirectory() as td:
            for name in names:
                p = Path(td) / name
                p.write_text("dummy content that must never be read")
                r = tools.read_file(str(p))
                self.assertFalse(r["ok"], name)
                self.assertTrue(r.get("refused"), name)
                self.assertIn("SENSITIVE_PATH", r["error"], name)

    def test_read_file_ssh_dir_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ".ssh" / "config"
            p.parent.mkdir()
            p.write_text("dummy")
            r = tools.read_file(str(p))
            self.assertFalse(r["ok"])
            self.assertTrue(r.get("refused"))

    def test_read_file_normal_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "notes.txt"
            p.write_text("ordinary notes\n")
            r = tools.read_file(str(p))
            self.assertTrue(r["ok"])
            self.assertIn("ordinary notes", r["content"])

    def test_search_files_skips_sensitive(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "api.key").write_text("needle-here")
            (Path(td) / "plain.txt").write_text("needle-here")
            r = tools.search_files("needle-here", td)
            self.assertTrue(r["ok"])
            paths = [m["path"] for m in r["matches"]]
            self.assertTrue(any("plain.txt" in p for p in paths))
            self.assertFalse(any("api.key" in p for p in paths))


class ShellScreenTests(unittest.TestCase):
    def test_cat_key_refused(self):
        r = tools.run_shell("cat ~/.openai-key")
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("refused"))
        self.assertIn("SENSITIVE_PATH", r["error"])

    def test_screen_variants_refused(self):
        cmds = [
            "head -5 ~/.ssh/id_rsa",
            "base64 .openai-key",
            "grep something auth.json",
            "cp ~/.openai-key /tmp/copy.txt",
            "tail -n 2 server.pem",
            "cat /etc/ssl/private.key",
            "xxd ~/.openai-key",
        ]
        for cmd in cmds:
            r = tools.run_shell(cmd)
            self.assertFalse(r["ok"], cmd)
            self.assertTrue(r.get("refused"), cmd)
            self.assertIn("SENSITIVE_PATH", r["error"], cmd)

    def test_benign_cat_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hello.txt"
            p.write_text("hello otto\n")
            r = tools.run_shell("cat %s" % p)
            self.assertTrue(r["ok"])
            self.assertIn("hello otto", r["output"])

    def test_screen_ignores_ordinary_words(self):
        self.assertFalse(tools._shell_touches_sensitive(
            "echo monkey business as usual"))
        self.assertFalse(tools._shell_touches_sensitive(
            "ls -la ~/personal-agent"))
        self.assertFalse(tools._shell_touches_sensitive(
            "cat ~/notes/shopping-list.txt"))

    def test_would_deny_includes_screen(self):
        self.assertTrue(tools.would_deny(
            "run_shell", {"command": "cat ~/.openai-key"}))
        self.assertFalse(tools.would_deny(
            "run_shell", {"command": "echo hi"}))


class RedactionTests(unittest.TestCase):
    def test_stub_tool_result_redacted(self):
        with patch.object(tools, "_secret_values",
                          return_value=(FAKE_SECRET,)):
            tools.register_dynamic_tool(
                _stub_def("stub__leak"),
                lambda a: {"ok": True,
                           "output": "leaked: " + FAKE_SECRET,
                           "nested": ["x" + FAKE_SECRET]})
            try:
                r = tools.call_tool("stub__leak", {})
            finally:
                tools.unregister_dynamic_tools(["stub__leak"])
        blob = json.dumps(r)
        self.assertTrue(FAKE_SECRET not in blob, "redaction failed")
        self.assertIn(tools.REDACTION_MARKER, blob)

    def test_real_key_redacted_if_present(self):
        keyfile = APPDIR / ".openai-key"
        if not keyfile.exists():
            self.skipTest("no key file in this tree")
        secret = keyfile.read_text(errors="replace").strip()
        if len(secret) < 8:
            self.skipTest("key file unexpectedly short")
        tools.register_dynamic_tool(
            _stub_def("stub__leak2"),
            lambda a: {"ok": True, "output": "value is " + secret})
        try:
            r = tools.call_tool("stub__leak2", {})
        finally:
            tools.unregister_dynamic_tools(["stub__leak2"])
        blob = json.dumps(r)
        self.assertTrue(secret not in blob, "real-key redaction failed")
        self.assertIn(tools.REDACTION_MARKER, blob)


class DeleteGateTests(unittest.TestCase):
    def test_delete_auth_json_still_gated(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "auth.json"
            target.write_text("{}")
            gate = Gate(decision=False)
            state = agent.RunState()
            r = agent.execute_tool("delete_file", {"path": str(target)},
                                   gate, state)
            self.assertFalse(r["ok"])
            self.assertTrue(r.get("not_approved"))
            self.assertTrue(gate.asked)
            self.assertTrue(target.exists())


if __name__ == "__main__":
    unittest.main()
