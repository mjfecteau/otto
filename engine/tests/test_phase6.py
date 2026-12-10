"""Phase 6 engine tests: repoindex (item 2), treecap (items 3+4),
checkpoints (item 5). Same style as test_reliability.py: the real
loop and real tools, scripted brains, temp dirs inside the agent home
(the file tools are confined to HOME)."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import repoindex
import treecap


def call(name, args, cid=None):
    return {"id": cid, "type": "function",
            "function": {"name": name,
                         "arguments": args if isinstance(args, str)
                         else json.dumps(args)}}


def message(*calls, text=None):
    return {"role": "assistant", "content": text,
            "tool_calls": list(calls)} if calls else \
        {"role": "assistant", "content": text or "Done."}


def assert_protocol(messages):
    pending = []
    seen = set()
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            assert not pending, pending
            for tc in m["tool_calls"]:
                assert tc["id"] and tc["id"] not in seen, tc
                seen.add(tc["id"])
                pending.append(tc["id"])
        elif m["role"] == "tool":
            assert m["tool_call_id"] in pending, (m, pending)
            pending.remove(m["tool_call_id"])
            json.loads(m["content"])
        else:
            assert not pending, (m, pending)
    assert not pending, pending


class ScriptBrain:
    def __init__(self, responses=(), name="local", enabled=True):
        self.responses = list(responses)
        self.name = name
        self.model = name + "-model"
        self.model_hard = "hard-model"
        self.enabled = enabled
        self.calls = []

    def chat(self, messages, defs, cancel=None):
        assert_protocol(messages)
        self.calls.append((copy.deepcopy(messages), defs))
        response = self.responses.pop(0) if self.responses \
            else message(text="Done.")
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


class Gate:
    def __init__(self, decision=True):
        self.decision = decision
        self.asked = []

    def ask(self, *args):
        self.asked.append(args)
        return self.decision


class Log:
    def __init__(self):
        self.lines = []

    def log(self, s):
        self.lines.append(s)


def stable_embed(texts):
    """Deterministic stand-in for Ollama embeddings: bag-of-tokens
    hashed into 32 dims, so texts sharing vocabulary score higher."""
    vecs = []
    for t in texts:
        v = [0.0] * 32
        for tok in repoindex._tokens(t):
            v[zlib.crc32(tok.encode()) % 32] += 1.0
        vecs.append(v)
    return vecs


class CountingEmbed:
    def __init__(self):
        self.texts = []

    def __call__(self, texts):
        self.texts.extend(texts)
        return stable_embed(texts)


class RepoIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="otto-p6-", dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_chunking_line_ranges(self):
        text = "\n".join("line %d" % i for i in range(1, 75))
        chunks = repoindex.chunk_text(text)
        self.assertEqual(chunks[0][0], 1)
        self.assertEqual(chunks[-1][1], 74)
        covered = []
        for start, end, _ in chunks:
            covered.extend(range(start, end + 1))
        self.assertEqual(covered, list(range(1, 75)))

    def test_refresh_embeds_only_changed(self):
        self._write("a.py", "alpha approval gate\n")
        self._write("b.py", "beta weather paris\n")
        emb = CountingEmbed()
        stats = repoindex.refresh(str(self.root), embed_fn=emb)
        self.assertEqual(sorted(stats["embedded_files"]), ["a.py", "b.py"])
        first_count = len(emb.texts)
        self.assertGreater(first_count, 0)

        stats = repoindex.refresh(str(self.root), embed_fn=emb)
        self.assertEqual(stats["embedded_files"], [])
        self.assertEqual(len(emb.texts), first_count)

        self._write("a.py", "alpha approval gate CHANGED\n")
        stats = repoindex.refresh(str(self.root), embed_fn=emb)
        self.assertEqual(stats["embedded_files"], ["a.py"])
        new_texts = emb.texts[first_count:]
        self.assertTrue(any("CHANGED" in t for t in new_texts))
        self.assertFalse(any("beta" in t for t in new_texts))

        os.remove(self.root / "b.py")
        stats = repoindex.refresh(str(self.root), embed_fn=emb)
        self.assertEqual(stats["removed_files"], ["b.py"])
        self.assertEqual(stats["files"], 1)

    def test_search_ranks_relevant_first(self):
        self._write("gate.py",
                    "APPROVAL_TOOLS includes browser_submit; "
                    "needs_approval pauses at the approval gate\n")
        self._write("sky.py",
                    "the weather in paris is sunny and warm today\n")
        repoindex.refresh(str(self.root), embed_fn=stable_embed)
        found = repoindex.search(
            str(self.root),
            "where is the approval gate enforced for browser submissions",
            k=2, embed_fn=stable_embed)
        self.assertTrue(found["ok"])
        self.assertEqual(found["results"][0]["path"], "gate.py")
        self.assertEqual(found["results"][0]["start_line"], 1)

    def test_search_without_index_errors(self):
        found = repoindex.search(str(self.root), "anything",
                                 embed_fn=stable_embed)
        self.assertFalse(found["ok"])


class TreecapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="otto-p6-", dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)
        self.proj = self.root / "proj"
        self.proj.mkdir()
        self.state = str(self.root / "state")

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        (self.proj / "a.txt").write_text("apple red\n", encoding="utf-8")
        (self.proj / "b.txt").write_text("sky blue\n", encoding="utf-8")
        return treecap.capture(str(self.proj), self.state)

    def test_diff_detects_changes_however_made(self):
        self._seed()
        # Direct writes: exactly what a shell sed would do -- no file
        # tool, no changes.py session involved anywhere.
        (self.proj / "b.txt").write_text("sky azure\n", encoding="utf-8")
        (self.proj / "c.txt").write_text("new file\n", encoding="utf-8")
        os.remove(self.proj / "a.txt")
        changes = treecap.finalize(self.state)
        by_file = {c["file"]: c for c in changes}
        self.assertEqual(set(by_file), {"a.txt", "b.txt", "c.txt"})
        self.assertEqual(by_file["a.txt"]["status"], "deleted")
        self.assertEqual(by_file["b.txt"]["status"], "modified")
        self.assertEqual(by_file["c.txt"]["status"], "created")
        self.assertIn("-sky blue", by_file["b.txt"]["diff"])
        self.assertIn("+sky azure", by_file["b.txt"]["diff"])
        on_disk = json.loads(
            (Path(self.state) / "changes.json").read_text())
        self.assertEqual(len(on_disk["changes"]), 3)

    def test_reject_restores_bytes_and_accept_keeps(self):
        self._seed()
        before_b = (self.proj / "b.txt").read_bytes()
        (self.proj / "b.txt").write_text("sky azure\n", encoding="utf-8")
        (self.proj / "a.txt").write_text("apple crimson\n",
                                         encoding="utf-8")
        treecap.finalize(self.state)
        out = treecap.reject_change(self.state, "b.txt")
        self.assertTrue(out["ok"], out)
        self.assertEqual((self.proj / "b.txt").read_bytes(), before_b)
        out = treecap.accept_change(self.state, "a.txt")
        self.assertTrue(out["ok"], out)
        self.assertEqual((self.proj / "a.txt").read_text(),
                         "apple crimson\n")
        data = json.loads((Path(self.state) / "changes.json").read_text())
        decisions = {c["file"]: c["decision"] for c in data["changes"]}
        self.assertEqual(decisions, {"a.txt": "accepted",
                                     "b.txt": "rejected"})

    def test_rollback_restores_whole_tree_digest(self):
        info = self._seed()
        digest0 = treecap.tree_digest(str(self.proj))
        self.assertEqual(info["digest"], digest0)
        (self.proj / "a.txt").write_text("changed\n", encoding="utf-8")
        (self.proj / "c.txt").write_text("created\n", encoding="utf-8")
        os.remove(self.proj / "b.txt")
        report = treecap.rollback(self.state)
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["digest_match"])
        self.assertEqual(treecap.tree_digest(str(self.proj)), digest0)
        self.assertEqual((self.proj / "a.txt").read_text(), "apple red\n")
        self.assertEqual((self.proj / "b.txt").read_text(), "sky blue\n")
        self.assertFalse((self.proj / "c.txt").exists())

    def test_oversize_file_detected_but_not_revertable(self):
        with patch.object(treecap, "MAX_STORE_BYTES", 4):
            (self.proj / "big.txt").write_bytes(b"0123456789")
            treecap.capture(str(self.proj), self.state)
            (self.proj / "big.txt").write_bytes(b"9876543210")
            changes = treecap.finalize(self.state)
            big = [c for c in changes if c["file"] == "big.txt"]
            self.assertEqual(len(big), 1)
            self.assertFalse(big[0]["revertable"])
            out = treecap.reject_change(self.state, "big.txt")
            self.assertFalse(out["ok"])


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="otto-p6-", dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)
        self.root_patch = patch.object(agent, "ROOT", str(self.root))
        self.root_patch.start()
        self.gate = Gate()
        self.log = Log()
        self.args = SimpleNamespace(tag="routine", model=None, brain=None)
        self.exec_count = []
        real_execute = agent.execute_tool

        def counting(name, cargs, gate, state=None):
            self.exec_count.append(name)
            return real_execute(name, cargs, gate, state)

        self.exec_patch = patch.object(agent, "execute_tool", counting)
        self.exec_patch.start()

    def tearDown(self):
        self.exec_patch.stop()
        self.root_patch.stop()
        self.tmp.cleanup()

    def _run(self, brain, messages, state, cap, start_step=1):
        bstate = {"brain": brain, "name": "local", "escalated": False,
                  "timeout_noted": False}
        fb = ScriptBrain([], "frontier", False)

        def on_step(step, msgs, st, bs):
            agent.save_checkpoint("20261207-000000", step, msgs, st,
                                  bs["name"], bs.get("escalated"))

        return agent.run_loop(messages, state, bstate,
                              {"local": brain, "frontier": fb},
                              self.args, self.gate, self.log, cap, True, 1,
                              on_step=on_step, start_step=start_step)

    def test_state_roundtrip(self):
        state = agent.RunState()
        state.plan = [{"step": "x", "status": "pending"}]
        state.read_files = {"/a"}
        state.pending_writes = {"/b"}
        state.pending_actions = {("write_file", "/c"): "write_file /c"}
        state.failures = {"sig": ("boom", 2)}
        state.refused_calls = {"sig2": "run_shell"}
        back = agent._state_from_json(agent._state_to_json(state))
        self.assertEqual(back.plan, state.plan)
        self.assertEqual(back.read_files, {"/a"})
        self.assertEqual(back.pending_writes, {"/b"})
        self.assertEqual(back.pending_actions, state.pending_actions)
        self.assertEqual(back.failures, {"sig": ("boom", 2)})
        self.assertEqual(back.refused_calls, {"sig2": "run_shell"})

    def test_kill_and_resume_without_reexecution(self):
        proj = self.root / "proj"
        proj.mkdir()
        f = {n: str(proj / ("step%d.txt" % n)) for n in (1, 2, 3, 4)}
        content = {1: "alpha", 2: "alpha beta", 3: "alpha beta gamma",
                   4: "alpha beta gamma delta"}
        brain1 = ScriptBrain([
            message(call("write_file", {"path": f[1],
                                        "content": content[1]})),
            message(call("write_file", {"path": f[2],
                                        "content": content[2]})),
        ])
        messages = [{"role": "system", "content": "test"},
                    {"role": "user", "content": "write four files"}]
        # "Kill" after step 2: the step cap ends the process here; the
        # checkpoint written at step 2 is the resume point.
        self._run(brain1, messages, agent.RunState(), cap=2)
        self.assertEqual(self.exec_count, ["write_file", "write_file"])
        ckpt = agent.load_checkpoint("20261207-000000")
        self.assertEqual(ckpt["step"], 2)
        self.assertEqual(len(ckpt["messages"]), 6)  # sys,user,2x(asst+tool)

        brain2 = ScriptBrain([
            message(call("write_file", {"path": f[3],
                                        "content": content[3]})),
            message(call("write_file", {"path": f[4],
                                        "content": content[4]})),
            message(call("read_file", {"path": f[1]}),
                    call("read_file", {"path": f[2]}),
                    call("read_file", {"path": f[3]}),
                    call("read_file", {"path": f[4]})),
            message(text="All four files written and verified."),
        ])
        state2 = agent._state_from_json(ckpt["state"])
        final = self._run(brain2, list(ckpt["messages"]), state2, cap=10,
                          start_step=ckpt["step"] + 1)
        self.assertEqual(final, "All four files written and verified.")
        # Steps 1-2 were NOT re-executed: exactly two more writes and
        # the four read-backs happened in the resumed run.
        self.assertEqual(self.exec_count,
                         ["write_file"] * 4 + ["read_file"] * 4)
        for n in (1, 2, 3, 4):
            self.assertEqual(Path(f[n]).read_text(), content[n])


if __name__ == "__main__":
    unittest.main()
