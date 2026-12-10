"""Run-level tree capture for project-folder runs (Phase 6, items 3+4).

changes.py records what Otto's own file tools did. It cannot see
changes made by run_shell (sed, code generators, formatters...), which
is exactly where unreviewed edits hide. treecap closes that hole by
snapshotting the whole project tree at run start and diffing the tree
itself at run end:

    capture(root, state_dir)   hash manifest + content-addressed blob
                               store under state_dir (the run's state
                               dir, e.g. logs/runstate-<stamp>/)
    finalize(state_dir)        compare the tree now vs the snapshot;
                               write changes.json: per file {status,
                               unified diff, before/after hashes,
                               decision} -- however the change was made
    accept_change(state_dir, rel)   bookkeeping: Matthew keeps it
    reject_change(state_dir, rel)   restore the snapshot bytes for
                               that one file (hash-verified)
    rollback(state_dir)        restore the ENTIRE tree to the
                               run-start state; verified by comparing
                               the full-tree digest afterwards

Files over MAX_STORE_BYTES are hashed (so changes are detected) but
their content is not stored; they are reported as not revertable,
never silently treated as safe. The .otto-index/ cache directory is
excluded: it is derived data, regenerated on demand.
"""
import difflib
import hashlib
import json
import os

MAX_STORE_BYTES = 5_000_000
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv",
             ".mypy_cache", ".pytest_cache", ".otto-index"}
DIFF_LINE_CAP = 2000


# -------------------------------------------------------------- walking --

def _walk(root, extra_skip=()):
    """Yield (relpath, abspath) for every tracked file under root."""
    root = os.path.realpath(root)
    skips = [os.path.realpath(p) for p in extra_skip]
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            if d in SKIP_DIRS:
                continue
            if any(os.path.realpath(full) == s
                   or os.path.realpath(full).startswith(s + os.sep)
                   for s in skips):
                continue
            keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            yield os.path.relpath(full, root), full


def _hash_file(full):
    h = hashlib.sha256()
    with open(full, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def tree_digest(root, extra_skip=()):
    """One hash for the whole tracked tree: sorted 'relpath  sha256'
    lines, hashed. Two trees with the same digest have the same
    tracked files with the same bytes."""
    h = hashlib.sha256()
    for rel, full in _walk(root, extra_skip):
        try:
            fh = _hash_file(full)
        except OSError:
            continue
        h.update(rel.encode())
        h.update(b"\x00")
        h.update(fh.encode())
        h.update(b"\n")
    return h.hexdigest()


# -------------------------------------------------------------- capture --

def _state_paths(state_dir):
    return (os.path.join(state_dir, "snapshot.json"),
            os.path.join(state_dir, "blobs"),
            os.path.join(state_dir, "changes.json"))


def capture(root, state_dir):
    """Snapshot the tree at root into state_dir. Returns the snapshot
    summary {root, digest, files}."""
    root = os.path.realpath(os.path.expanduser(root))
    snap_path, blob_dir, _ = _state_paths(state_dir)
    os.makedirs(blob_dir, exist_ok=True)
    files = {}
    for rel, full in _walk(root, extra_skip=(state_dir,)):
        try:
            size = os.path.getsize(full)
            digest = _hash_file(full)
        except OSError:
            continue
        stored = False
        if size <= MAX_STORE_BYTES:
            blob = os.path.join(blob_dir, digest)
            if not os.path.exists(blob):
                with open(full, "rb") as f:
                    data = f.read()
                tmp = blob + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, blob)
            stored = True
        files[rel] = {"sha256": digest, "size": size, "stored": stored}
    snap = {"root": root, "digest": tree_digest(root, (state_dir,)),
            "files": files}
    tmp = snap_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1)
    os.replace(tmp, snap_path)
    return {"root": root, "digest": snap["digest"], "files": len(files)}


def _load_snapshot(state_dir):
    snap_path, _, _ = _state_paths(state_dir)
    with open(snap_path, encoding="utf-8") as f:
        return json.load(f)


def _blob_text(state_dir, digest):
    _, blob_dir, _ = _state_paths(state_dir)
    try:
        with open(os.path.join(blob_dir, digest), "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _disk_text(full):
    try:
        with open(full, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


# ----------------------------------------------------------------- diff --

def compute_changes(state_dir):
    """Compare the snapshot against the tree as it is now. Returns the
    list of change records (not yet written to changes.json)."""
    snap = _load_snapshot(state_dir)
    root = snap["root"]
    before = snap["files"]
    now = {}
    for rel, full in _walk(root, extra_skip=(state_dir,)):
        try:
            now[rel] = _hash_file(full)
        except OSError:
            continue
    changes = []
    for rel in sorted(set(before) | set(now)):
        b = before.get(rel)
        a_hash = now.get(rel)
        if b is None:
            status = "created"
        elif a_hash is None:
            status = "deleted"
        elif a_hash != b["sha256"]:
            status = "modified"
        else:
            continue
        diff = None
        note = None
        btext = _blob_text(state_dir, b["sha256"]) if b else ""
        if status == "created":
            atext = _disk_text(os.path.join(root, rel))
            btext = ""
        elif status == "deleted":
            atext = ""
        else:
            atext = _disk_text(os.path.join(root, rel))
        if btext is not None and atext is not None:
            lines = list(difflib.unified_diff(
                btext.splitlines(), atext.splitlines(),
                fromfile="a/" + rel, tofile="b/" + rel,
                lineterm="", n=3))
            if len(lines) > DIFF_LINE_CAP:
                lines = lines[:DIFF_LINE_CAP]
                note = "diff truncated at %d lines" % DIFF_LINE_CAP
            diff = "\n".join(lines)
        else:
            note = "binary or unstored content; no text diff"
        revertable = True
        if status != "created" and b is not None and not b["stored"]:
            revertable = False
            note = (note + "; " if note else "") + \
                "before-content not stored (file over %d bytes); " \
                "cannot be reverted" % MAX_STORE_BYTES
        changes.append({
            "file": rel,
            "status": status,
            "diff": diff,
            "before_hash": b["sha256"] if b else None,
            "after_hash": a_hash,
            "decision": "pending",
            "revertable": revertable,
            "note": note,
        })
    return changes


def finalize(state_dir):
    """Compute changes and write changes.json in the state dir.
    Returns the change list."""
    snap = _load_snapshot(state_dir)
    changes = compute_changes(state_dir)
    _, _, changes_path = _state_paths(state_dir)
    data = {"root": snap["root"], "snapshot_digest": snap["digest"],
            "changes": changes}
    tmp = changes_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, changes_path)
    return changes


def _load_changes(state_dir):
    _, _, changes_path = _state_paths(state_dir)
    try:
        with open(changes_path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        finalize(state_dir)
        with open(changes_path, encoding="utf-8") as f:
            return json.load(f)


def _save_changes(state_dir, data):
    _, _, changes_path = _state_paths(state_dir)
    tmp = changes_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, changes_path)


# ------------------------------------------------------- accept / reject --

def _restore_one(state_dir, root, change):
    """Put one file back to its snapshot state. (ok, error)."""
    rel = change["file"]
    full = os.path.join(root, rel)
    if change["status"] == "created":
        try:
            if os.path.exists(full):
                os.remove(full)
            return True, None
        except OSError as e:
            return False, str(e)
    snap = _load_snapshot(state_dir)
    info = snap["files"].get(rel)
    if info is None or not info["stored"]:
        return False, "before-content not stored; cannot restore"
    _, blob_dir, _ = _state_paths(state_dir)
    try:
        with open(os.path.join(blob_dir, info["sha256"]), "rb") as f:
            data = f.read()
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
    except OSError as e:
        return False, str(e)
    if _hash_file(full) != info["sha256"]:
        return False, "restored bytes failed hash verification"
    return True, None


def _decide(state_dir, rel, decision):
    data = _load_changes(state_dir)
    change = next((c for c in data["changes"] if c["file"] == rel), None)
    if change is None:
        return {"ok": False, "error": "no such change: " + rel}
    if decision == "rejected":
        if not change["revertable"]:
            return {"ok": False,
                    "error": change.get("note") or "not revertable"}
        ok, err = _restore_one(state_dir, data["root"], change)
        if not ok:
            return {"ok": False, "error": err}
    change["decision"] = decision
    _save_changes(state_dir, data)
    return {"ok": True, "file": rel, "decision": decision}


def accept_change(state_dir, rel):
    """Mark one change accepted (kept). Bookkeeping only."""
    return _decide(state_dir, rel, "accepted")


def reject_change(state_dir, rel):
    """Reject one change: restore its snapshot bytes (or remove a
    created file), verified by hash."""
    return _decide(state_dir, rel, "rejected")


# -------------------------------------------------------------- rollback --

def rollback(state_dir):
    """Restore the ENTIRE tree to the snapshot state: created files
    removed, deleted files restored, modified files reverted.
    Verified by a full-tree digest comparison at the end."""
    snap = _load_snapshot(state_dir)
    root = snap["root"]
    changes = compute_changes(state_dir)
    restored, removed, failed = [], [], []
    for change in changes:
        if not change["revertable"]:
            failed.append({"file": change["file"],
                           "error": change.get("note")
                           or "not revertable"})
            continue
        ok, err = _restore_one(state_dir, root, change)
        if ok:
            (removed if change["status"] == "created"
             else restored).append(change["file"])
        else:
            failed.append({"file": change["file"], "error": err})
    digest_now = tree_digest(root, (state_dir,))
    return {
        "ok": not failed and digest_now == snap["digest"],
        "restored": restored,
        "removed": removed,
        "failed": failed,
        "digest_before": snap["digest"],
        "digest_after": digest_now,
        "digest_match": digest_now == snap["digest"],
    }


# ------------------------------------------------------------------ CLI --

if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "capture" and len(sys.argv) == 4:
        print(json.dumps(capture(sys.argv[2], sys.argv[3])))
    elif cmd == "finalize" and len(sys.argv) == 3:
        print(json.dumps(finalize(sys.argv[2]), indent=1))
    elif cmd == "accept" and len(sys.argv) == 4:
        print(json.dumps(accept_change(sys.argv[2], sys.argv[3])))
    elif cmd == "reject" and len(sys.argv) == 4:
        print(json.dumps(reject_change(sys.argv[2], sys.argv[3])))
    elif cmd == "rollback" and len(sys.argv) == 3:
        print(json.dumps(rollback(sys.argv[2]), indent=1))
    elif cmd == "digest" and len(sys.argv) == 3:
        print(tree_digest(sys.argv[2]))
    else:
        print("usage: treecap.py capture <root> <state_dir> | "
              "finalize|rollback <state_dir> | "
              "accept|reject <state_dir> <relpath> | digest <root>")
        sys.exit(2)
