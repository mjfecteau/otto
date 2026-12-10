from file_io import atomic_write_text, atomic_write_bytes
"""Approval brakes: the pause between Otto wanting to do something
consequential and it happening.

Flow (file-based, so the agent subprocess, the web server and the CLI
all share one mechanism):

1. agent.py calls Gate.request(tool, args, summary) -> writes
   approvals/req-<id>.json with status "pending" and logs the request.
2. The web server lists pending requests at GET /api/approvals; the GUI
   shows a plain card: what will happen, Approve / Deny.
3. The answer lands as approvals/resp-<id>.json (written by the server,
   or by agent.py itself when a person types approve/deny at a TTY).
4. Gate.wait() polls for the answer. Timeout == denial. The outcome is
   written back into the request file and appended to
   approvals/audit.jsonl -- every request, every outcome, on record.

The hard denylist in tools.py is NOT part of this: no approval can
override it, and denied-by-denylist calls never reach the gate.
"""
import json
import os
import time
import uuid
from datetime import datetime

from runtime_paths import data_root
ROOT = str(data_root())
DIR = os.path.join(ROOT, "approvals")
AUDIT = os.path.join(DIR, "audit.jsonl")


def _ensure():
    os.makedirs(DIR, exist_ok=True)


def _req_path(rid):
    return os.path.join(DIR, "req-%s.json" % rid)


def _resp_path(rid):
    return os.path.join(DIR, "resp-%s.json" % rid)


def _write_json(path, obj):
    atomic_write_text(path, json.dumps(obj))


def _audit(entry):
    _ensure()
    entry = dict(entry, at=datetime.now().isoformat(timespec="seconds"))
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def list_pending(max_age_secs=3600):
    """Pending requests for the server/GUI. Skips stale files."""
    _ensure()
    out = []
    now = time.time()
    try:
        names = os.listdir(DIR)
    except OSError:
        return out
    for name in names:
        if not (name.startswith("req-") and name.endswith(".json")):
            continue
        try:
            with open(os.path.join(DIR, name), encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if rec.get("status") != "pending":
            continue
        if now - rec.get("epoch", 0) > max_age_secs:
            continue
        out.append(rec)
    out.sort(key=lambda r: r.get("epoch", 0))
    return out


def answer(rid, decision, via="gui"):
    """Record Matthew's answer (called by the web server, or by the
    agent itself when he types at a terminal)."""
    if decision not in ("approve", "deny"):
        return {"ok": False, "error": "decision must be approve or deny"}
    if not os.path.exists(_req_path(rid)):
        return {"ok": False, "error": "no such approval request"}
    _write_json(_resp_path(rid),
                {"id": rid, "decision": decision,
                 "at": datetime.now().isoformat(timespec="seconds")})
    _audit({"event": "answered", "id": rid, "decision": decision,
            "via": via})
    return {"ok": True}


class Gate:
    """One agent run's approval gate."""

    def __init__(self, run_id, timeout_secs=180, log=None):
        _ensure()
        self.run_id = run_id
        self.timeout = timeout_secs
        self.log = log or (lambda line: None)
        self.n = 0

    def request(self, tool, args, summary):
        self.n += 1
        rid = "%s-%d-%s" % (self.run_id, self.n, uuid.uuid4().hex[:6])
        rec = {"id": rid, "run": self.run_id, "tool": tool,
               "args": args, "summary": summary, "status": "pending",
               "epoch": time.time(),
               "at": datetime.now().isoformat(timespec="seconds")}
        _write_json(_req_path(rid), rec)
        _audit({"event": "requested", "id": rid, "tool": tool,
                "summary": summary})
        self.log("APPROVAL NEEDED [%s]: %s" % (rid, summary))
        return rid

    def wait(self, rid):
        """Block until answered or the timeout passes. Returns
        'approve', 'deny' or 'timeout' (a timeout is a denial)."""
        deadline = time.time() + self.timeout
        decision = "timeout"
        while time.time() < deadline:
            try:
                with open(_resp_path(rid), encoding="utf-8") as f:
                    resp = json.load(f)
                if resp.get("decision") in ("approve", "deny"):
                    decision = resp["decision"]
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.4)
        # Finalise the request file + audit, clean up the response.
        try:
            with open(_req_path(rid), encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            rec = {"id": rid}
        rec["status"] = {"approve": "approved", "deny": "denied",
                         "timeout": "timed-out"}[decision]
        rec["decided_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json(_req_path(rid), rec)
        _audit({"event": "decided", "id": rid, "decision": decision})
        self.log("APPROVAL %s [%s]" % (rec["status"].upper(), rid))
        try:
            os.remove(_resp_path(rid))
        except OSError:
            pass
        return decision

    def ask(self, tool, args, summary):
        """Request + wait. True only if Matthew approved in time."""
        rid = self.request(tool, args, summary)
        return self.wait(rid) == "approve"
