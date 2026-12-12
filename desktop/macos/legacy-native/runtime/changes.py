"""Change capture for Otto's runs: what the file tools touched, with
before/after snapshots, so the GUI can show a review screen (the
"Changes" view) and undo a run's edits after the fact.

How it works: agent.py opens a capture session per run
(changes.begin(stamp)); tools.call_tool snapshots the target path
before write_file/delete_file run and records the change once they
succeed. Records live beside the run's other data:
logs/changes-<stamp>.json, in the same stamp namespace as
run-<stamp>.log and transcript-<stamp>.json.

Otto works live on the machine -- it applies changes as it goes -- so
this is review-after, not approve-before: the reviewed mark is pure
bookkeeping (Matthew has seen it), and revert restores the recorded
before-snapshot. Revert only ever touches paths in the run's own
recorded change set.

Honest scope: only Otto's own file tools are captured. Changes made
by raw shell commands (run_shell) bypass the file tools and are NOT
recorded here.

Snapshots are text-only and capped: files over MAX_SNAPSHOT bytes and
binary files are recorded as changed-but-not-revertable, with the
reason, and no content is stored for them.
"""
import difflib
import json
import os
import threading
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.realpath(os.path.expanduser("~"))
MAX_SNAPSHOT = 1_000_000          # bytes; bigger files are not snapshotted
DIFF_LINE_CAP = 1500              # diff lines sent to the page at most
FILE_TOOLS = ("write_file", "delete_file")

_lock = threading.Lock()
_session = {"stamp": None, "records": []}


def changes_path(stamp):
    return os.path.join(ROOT, "logs", "changes-%s.json" % stamp)


def valid_stamp(stamp):
    """Run stamps are YYYYMMDD-HHMMSS; anything else is not a run id
    (and must never become a file path)."""
    return (isinstance(stamp, str) and len(stamp) == 15
            and stamp[8] == "-" and stamp[:8].isdigit()
            and stamp[9:].isdigit())


def load_records(stamp):
    if not valid_stamp(stamp):
        return []
    try:
        with open(changes_path(stamp)) as f:
            data = json.load(f)
        recs = data.get("changes")
        return recs if isinstance(recs, list) else []
    except (OSError, ValueError):
        return []


def _save_records(stamp, records):
    path = changes_path(stamp)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"stamp": stamp, "changes": records}, f)
    os.replace(tmp, path)  # atomic: readers never see a half-written file


# ------------------------------------------------------------- capture --

def begin(stamp):
    """Open the capture session for a run (called by agent.py)."""
    with _lock:
        _session["stamp"] = stamp
        _session["records"] = load_records(stamp)


def active():
    return _session["stamp"] is not None


def snapshot(path):
    """Describe the state of one path, before or after a file tool."""
    full = os.path.realpath(os.path.expanduser(path))
    if not os.path.exists(full):
        return {"exists": False}
    if os.path.isdir(full):
        return {"exists": True, "dir": True, "text": None}
    try:
        size = os.path.getsize(full)
    except OSError:
        return {"exists": True, "dir": False, "text": None,
                "note": "could not read the file"}
    if size > MAX_SNAPSHOT:
        return {"exists": True, "dir": False, "text": None, "size": size,
                "note": "file is larger than 1 MB, so no snapshot was kept"}
    try:
        with open(full, "rb") as f:
            raw = f.read()
    except OSError:
        return {"exists": True, "dir": False, "text": None, "size": size,
                "note": "could not read the file"}
    if b"\x00" in raw:
        return {"exists": True, "dir": False, "text": None, "size": size,
                "note": "binary file, so no snapshot was kept"}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"exists": True, "dir": False, "text": None, "size": size,
                "note": "not UTF-8 text, so no snapshot was kept"}
    return {"exists": True, "dir": False, "text": text, "size": size}


def _revertable(kind, before):
    if kind == "created":
        return True, None            # undo = remove what Otto made
    if before.get("dir"):
        return True, None            # undo a deleted folder = recreate it
    if before.get("text") is not None:
        return True, None
    return False, before.get("note") or "no snapshot was kept"


def record(tool_name, args, result, before):
    """After a successful file tool: snapshot the after-state and store
    the change. Called from tools.call_tool; no-ops outside a session."""
    if not active():
        return
    path = result.get("path") or result.get("deleted") \
        or (args or {}).get("path") or ""
    if not path:
        return
    full = os.path.realpath(os.path.expanduser(path))
    after = snapshot(full)
    if not before.get("exists") and not after.get("exists"):
        return  # nothing actually changed on disk
    if not before.get("exists"):
        kind = "created"
    elif not after.get("exists"):
        kind = "deleted"
    else:
        kind = "modified"
        if before.get("text") is not None \
                and before.get("text") == after.get("text"):
            return  # rewritten with identical content: no real change
    revertable, note = _revertable(kind, before)
    rec = {
        "path": full,
        "kind": kind,
        "tool": tool_name,
        "at": datetime.now().strftime("%H:%M:%S"),
        "before": before,
        "after": after,
        "revertable": revertable,
        "revert_note": note,
        "reviewed": False,
        "reverted": False,
    }
    with _lock:
        rec["id"] = "c%d" % (len(_session["records"]) + 1)
        _session["records"].append(rec)
        _save_records(_session["stamp"], _session["records"])


# -------------------------------------------------------------- review --

def _diff_for(rec):
    """(diff lines, added, deleted) -- (None, 0, 0) when either side
    has no text snapshot to diff."""
    before, after = rec.get("before") or {}, rec.get("after") or {}
    if before.get("dir") or after.get("dir"):
        return None, 0, 0
    btext = before.get("text") if before.get("exists") else ""
    atext = after.get("text") if after.get("exists") else ""
    if btext is None or atext is None:
        return None, 0, 0
    diff = list(difflib.unified_diff(
        btext.splitlines(), atext.splitlines(),
        fromfile="before", tofile="after", lineterm="", n=3))
    added = sum(1 for ln in diff
                if ln.startswith("+") and not ln.startswith("+++"))
    deleted = sum(1 for ln in diff
                  if ln.startswith("-") and not ln.startswith("---"))
    return diff, added, deleted


def describe(rec):
    """The page-facing view of one change record (no raw snapshots)."""
    diff, added, deleted = _diff_for(rec)
    truncated = False
    if diff is not None and len(diff) > DIFF_LINE_CAP:
        diff = diff[:DIFF_LINE_CAP]
        truncated = True
    return {
        "id": rec.get("id", ""),
        "path": rec.get("path", ""),
        "name": os.path.basename(rec.get("path", "")),
        "kind": rec.get("kind", ""),
        "tool": rec.get("tool", ""),
        "at": rec.get("at", ""),
        "added": added,
        "deleted": deleted,
        "diff": diff,
        "diff_truncated": truncated,
        "revertable": bool(rec.get("revertable")),
        "revert_note": rec.get("revert_note"),
        "reviewed": bool(rec.get("reviewed")),
        "reverted": bool(rec.get("reverted")),
    }


def run_changes(stamp):
    return [describe(r) for r in load_records(stamp)]


# -------------------------------------------------------------- revert --

def _within_home(path):
    full = os.path.realpath(path)
    return full.startswith(HOME + os.sep)


def _apply_revert(rec):
    """Restore one record's before-state. Returns (ok, error)."""
    path = rec["path"]
    if not _within_home(path):
        return False, "refused: path is outside the home directory"
    before = rec.get("before") or {}
    try:
        if rec["kind"] == "created":
            if os.path.isdir(path):
                os.rmdir(path)
            elif os.path.exists(path):
                os.remove(path)
            return True, None
        # modified or deleted: put the before-state back
        if before.get("dir"):
            os.makedirs(path, exist_ok=True)
            return True, None
        text = before.get("text")
        if text is None:
            return False, "no snapshot to restore"
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return True, None
    except OSError as e:
        return False, str(e)


def revert_one(stamp, cid):
    if not valid_stamp(stamp):
        return {"ok": False, "error": "bad run id"}
    with _lock:
        records = load_records(stamp)
        rec = next((r for r in records if r.get("id") == cid), None)
        if rec is None:
            return {"ok": False, "error": "no such change"}
        if rec.get("reverted"):
            return {"ok": False, "error": "already reverted"}
        if not rec.get("revertable"):
            return {"ok": False,
                    "error": rec.get("revert_note") or "not revertable"}
        ok, err = _apply_revert(rec)
        if not ok:
            return {"ok": False, "error": err}
        rec["reverted"] = True
        _save_records(stamp, records)
    return {"ok": True, "change": describe(rec)}


def revert_all(stamp):
    """Undo every revertable, not-yet-reverted change of a run,
    newest first (so stacked edits unwind in reverse)."""
    if not valid_stamp(stamp):
        return {"ok": False, "error": "bad run id"}
    done, failed = [], []
    with _lock:
        records = load_records(stamp)
        for rec in reversed(records):
            if rec.get("reverted") or not rec.get("revertable"):
                continue
            ok, err = _apply_revert(rec)
            if ok:
                rec["reverted"] = True
                done.append(rec["id"])
            else:
                failed.append({"id": rec.get("id"), "error": err})
        _save_records(stamp, records)
    return {"ok": True, "reverted": done, "failed": failed}


def set_reviewed(stamp, cid, value):
    """Mark one change (cid) -- or all of them (cid None) -- reviewed.
    Bookkeeping only: the change is already applied either way."""
    if not valid_stamp(stamp):
        return {"ok": False, "error": "bad run id"}
    with _lock:
        records = load_records(stamp)
        hit = False
        for rec in records:
            if cid is None or rec.get("id") == cid:
                rec["reviewed"] = bool(value)
                hit = True
        if not hit:
            return {"ok": False, "error": "no such change"}
        _save_records(stamp, records)
    return {"ok": True}
