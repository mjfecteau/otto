#!/usr/bin/env python3
from file_io import atomic_write_text, atomic_write_bytes
from configuration import config_path
"""Pulse -- Otto's proactive layer: website watchers, standing tasks,
and the "while you were away" briefing.

Three parts, one store (pulse.json in this folder, per machine):

1. WEBSITE WATCHERS. pulse.py's scheduler fetches each watched URL
   when it falls due, records up/down + HTTP status, hashes the
   readable text and flags a change when the text moves, keeping a
   short diff excerpt. No brain is involved in checking.

2. STANDING TASKS. A queue Matthew adds to from the GUI. The
   scheduler works it ONE task at a time through the normal agent
   loop (agent.py as a subprocess; frontier brain when a key is
   configured, else local -- the GUI's "Auto"). All the usual brakes
   apply unchanged: the denylist still refuses outright, and an
   approval-gated action in a background run is NEVER auto-approved.
   Pulse answers the gate with a denial (via="pulse-background" in
   the audit), the run notes the skip and carries on, and the task
   is marked "needs-approval" so Matthew sees exactly what is
   waiting on him in the briefing.

   Quiet hours: no standing task runs 21:30-09:00 Africa/Bangui
   unless the task is marked "anytime". Watchers keep checking
   silently overnight; their news waits in the morning briefing.

3. THE PANEL. server.py imports this module for the store helpers
   and serves /api/pulse; the page renders the briefing, the
   watchers and the queue. "Unseen" flags drive both the briefing
   and the sidebar badge; Mark seen clears them.

Run modes:
    python3 pulse.py            the scheduler loop (start_pulse.sh)
    python3 pulse.py --seed     create pulse.json with the seed sites
    python3 pulse.py --check-now  run every watcher once, print results
"""
import difflib
import hashlib
import html as htmlmod
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import approvals
import brains

from runtime_paths import data_root
ROOT = str(data_root())
STORE_FILE = os.path.join(ROOT, "pulse.json")
LOCK_FILE = os.path.join(ROOT, "pulse.json.lock")
PID_FILE = os.path.join(ROOT, "pulse.pid")
LOG_DIR = os.path.join(ROOT, "logs")

# Africa/Bangui is UTC+1 year-round (no DST); prefer the real zone.
BANGUI = timezone(timedelta(hours=1))
try:
    from zoneinfo import ZoneInfo
    BANGUI = ZoneInfo("Africa/Bangui")
except Exception:
    pass

QUIET_FROM = 21 * 60 + 30   # 21:30
QUIET_TO = 9 * 60           # 09:00
DEFAULT_INTERVAL = 60
MIN_INTERVAL = 15
FETCH_TIMEOUT = 20
MAX_BODY = 2_000_000        # bytes fetched per check
MAX_TEXT = 100_000          # chars of page text kept for diffing
DIFF_LINES = 40
TICK_SECS = 30
TASK_TIMEOUT = 1800         # a standing task gets at most 30 minutes
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 OttoPulse/1.0")

SEED_SITES = [
    ("https://storiesbymary.com", "storiesbymary.com"),
    ("https://five-star-landscaping.com", "five-star-landscaping.com"),
    ("https://banguibiker.com", "banguibiker.com"),
    ("https://faxmemaybe.com", "faxmemaybe.com"),
    ("https://calvincutsbangui.com", "calvincutsbangui.com"),
    ("https://stsminigun.com", "stsminigun.com"),
]


def _stamp_now():
    """Store timestamps in the app's usual local format."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_stamp(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def bangui_now():
    return datetime.now(BANGUI)


def in_quiet_hours(moment=None):
    t = moment or bangui_now()
    mins = t.hour * 60 + t.minute
    return mins >= QUIET_FROM or mins < QUIET_TO


def slog(line):
    print("%s  %s" % (datetime.now().strftime("%H:%M:%S"), line),
          flush=True)


# ---------------------------------------------------------------- store --

def _lock_acquire():
    f = open(LOCK_FILE, "a+", encoding="utf-8")
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _lock_release(f):
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_UN)
    except Exception:
        pass
    f.close()


def _empty_store():
    return {"watchers": [], "tasks": []}


def _seed_store():
    store = _empty_store()
    for url, label in SEED_SITES:
        store["watchers"].append(_new_watcher(url, label, DEFAULT_INTERVAL))
    return store


def _new_watcher(url, label, interval_min):
    return {
        "id": "w" + secrets.token_hex(6),
        "url": url, "label": label,
        "interval_min": interval_min,
        "created": _stamp_now(),
        "last_checked": None, "last_status": None, "last_http": None,
        "last_hash": None, "last_text": "",
        "last_changed": None, "last_excerpt": "",
        "last_event": None, "last_error": None,
        "unseen": False,
    }


def load_store():
    try:
        with open(STORE_FILE, encoding="utf-8") as f:
            store = json.load(f)
        if not isinstance(store, dict):
            raise ValueError("bad store")
        if not isinstance(store.get("watchers"), list):
            store["watchers"] = []
        if not isinstance(store.get("tasks"), list):
            store["tasks"] = []
        return store
    except (OSError, ValueError):
        return None


def _save_store(store):
    atomic_write_text(STORE_FILE, json.dumps(store, indent=1))


def ensure_store():
    """Create pulse.json (seeded with Matthew's sites) if missing."""
    lock = _lock_acquire()
    try:
        store = load_store()
        if store is None:
            store = _seed_store()
            _save_store(store)
        return store
    finally:
        _lock_release(lock)


def update_store(fn):
    """Load -> mutate -> save, under the store lock. fn(store) may
    return a value, which is passed back."""
    lock = _lock_acquire()
    try:
        store = load_store()
        if store is None:
            store = _seed_store()
        result = fn(store)
        _save_store(store)
        return result
    finally:
        _lock_release(lock)


def read_store():
    store = load_store()
    return store if store is not None else _empty_store()


# ------------------------------------------------------------- watchers --

def _clean_url(raw):
    url = str(raw or "").strip()
    if not url:
        return None
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    parts = re.match(r"^(https?://)([^/?#\s]+)(.*)$", url, re.IGNORECASE)
    if not parts or "." not in parts.group(2):
        return None
    return url


def watcher_add(url, label, interval_min):
    url = _clean_url(url)
    if not url:
        return {"ok": False, "error": "that does not look like a web address"}
    try:
        interval = int(interval_min)
    except (TypeError, ValueError):
        interval = DEFAULT_INTERVAL
    interval = max(MIN_INTERVAL, interval)
    label = str(label or "").strip()[:80]
    if not label:
        m = re.match(r"^https?://([^/?#]+)", url)
        label = m.group(1) if m else url
    w = _new_watcher(url, label, interval)

    def fn(store):
        store["watchers"].append(w)
    update_store(fn)
    return {"ok": True, "watcher": _watcher_public(w)}


def watcher_remove(wid):
    def fn(store):
        kept = [w for w in store["watchers"] if w.get("id") != wid]
        if len(kept) == len(store["watchers"]):
            return {"ok": False, "error": "no such watcher"}
        store["watchers"] = kept
        return {"ok": True}
    return update_store(fn)


def _watcher_public(w):
    return {k: w.get(k) for k in (
        "id", "url", "label", "interval_min", "created", "last_checked",
        "last_status", "last_http", "last_changed", "last_excerpt",
        "last_event", "last_error", "unseen")}


def extract_text(raw, content_type):
    """Readable text lines from an HTML page: scripts/styles dropped,
    tags stripped, entities unescaped, whitespace normalised."""
    charset = "utf-8"
    m = re.search(r"charset=([\w.\-]+)", content_type or "")
    if m:
        charset = m.group(1)
    try:
        text = raw.decode(charset, errors="replace")
    except (LookupError, ValueError):
        text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style|noscript|template)[^>]*>.*?</\1>",
                  " ", text)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    lines = []
    chunks = re.split(r"(?i)<br\s*/?>|</p\s*>|</div\s*>|</li\s*>|"
                      r"</h[1-6]\s*>|</tr\s*>|</section\s*>|</article\s*>|"
                      r"</title\s*>|</td\s*>|</blockquote\s*>",
                      text)
    for chunk in chunks:
        clean = re.sub(r"<[^>]+>", " ", chunk)
        clean = htmlmod.unescape(clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        if clean:
            lines.append(clean)
    return lines


def fetch_page(url):
    """(http_status_or_None, lines_or_None, error_or_None)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            status = resp.getcode()
            raw = resp.read(MAX_BODY)
            ctype = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        # An HTTP error status is still an answer: the site is down
        # for practical purposes, but say which status it gave.
        try:
            e.read(MAX_BODY)
        except Exception:
            pass
        return e.code, None, "HTTP %d" % e.code
    except Exception as e:
        return None, None, str(e)[:200]
    return status, extract_text(raw, ctype), None


def check_watcher(w):
    """Fetch one watcher and fold the result into its record (done
    outside the store lock; the caller persists). Returns the event
    text if something noteworthy happened, else None."""
    now = _stamp_now()
    prev_status = w.get("last_status")
    prev_hash = w.get("last_hash")
    prev_text = w.get("last_text") or ""
    status, lines, error = fetch_page(w.get("url", ""))
    w["last_checked"] = now
    event = None
    if lines is None:
        w["last_status"] = "down"
        w["last_http"] = status
        w["last_error"] = error or "fetch failed"
        if prev_status != "down":
            event = "Site is down (%s)" % (error or "no answer")
    else:
        text = "\n".join(lines)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        w["last_status"] = "up"
        w["last_http"] = status
        w["last_error"] = None
        if prev_status == "down":
            event = "Site is back up"
        if prev_hash is not None and digest != prev_hash:
            diff = list(difflib.unified_diff(
                prev_text.split("\n"), lines,
                fromfile="before", tofile="after", lineterm="", n=1))
            w["last_excerpt"] = "\n".join(diff[:DIFF_LINES])
            w["last_changed"] = now
            event = "Page changed"
        w["last_hash"] = digest
        w["last_text"] = text[:MAX_TEXT]
    if event:
        w["last_event"] = event
        w["unseen"] = True
    return event


def watcher_due(w, moment=None):
    last = _parse_stamp(w.get("last_checked"))
    if last is None:
        return True
    interval = max(MIN_INTERVAL, int(w.get("interval_min") or
                                     DEFAULT_INTERVAL))
    return (moment or datetime.now()) >= last + timedelta(minutes=interval)


def run_due_watchers():
    """Check every due watcher; returns [(label, event), ...]."""
    store = read_store()
    due = [w["id"] for w in store["watchers"] if watcher_due(w)]
    events = []
    for wid in due:
        store = read_store()
        w = next((x for x in store["watchers"] if x["id"] == wid), None)
        if w is None:
            continue
        event = check_watcher(w)  # network outside the lock

        def fn(store, w=w):
            for i, x in enumerate(store["watchers"]):
                if x["id"] == w["id"]:
                    store["watchers"][i] = w
        update_store(fn)
        if event:
            events.append((w.get("label"), event))
    return events


# ---------------------------------------------------------------- tasks --

def task_add(title, instruction, anytime):
    title = str(title or "").strip()[:120]
    instruction = str(instruction or "").strip()
    if not instruction:
        return {"ok": False, "error": "the task needs an instruction"}
    if not title:
        title = instruction.replace("\n", " ")[:80]
    t = {
        "id": "t" + secrets.token_hex(6),
        "title": title, "instruction": instruction,
        "anytime": bool(anytime),
        "status": "queued",
        "created": _stamp_now(), "updated": _stamp_now(),
        "run_stamp": None, "note": None, "unseen": False,
    }

    def fn(store):
        store["tasks"].append(t)
    update_store(fn)
    return {"ok": True, "task": _task_public(t)}


def _task_public(t):
    return {k: t.get(k) for k in (
        "id", "title", "instruction", "anytime", "status", "created",
        "updated", "run_stamp", "note", "unseen")}


def task_cancel(tid):
    def fn(store):
        for t in store["tasks"]:
            if t.get("id") == tid:
                if t.get("status") != "queued":
                    return {"ok": False,
                            "error": "only a queued task can be cancelled"}
                t["status"] = "cancelled"
                t["updated"] = _stamp_now()
                return {"ok": True}
        return {"ok": False, "error": "no such task"}
    return update_store(fn)


def task_remove(tid):
    def fn(store):
        for t in store["tasks"]:
            if t.get("id") == tid and t.get("status") == "running":
                return {"ok": False,
                        "error": "that task is running — let it finish"}
        kept = [t for t in store["tasks"] if t.get("id") != tid]
        if len(kept) == len(store["tasks"]):
            return {"ok": False, "error": "no such task"}
        store["tasks"] = kept
        return {"ok": True}
    return update_store(fn)


def _task_set(tid, **fields):
    def fn(store):
        for t in store["tasks"]:
            if t.get("id") == tid:
                t.update(fields)
                t["updated"] = _stamp_now()
    update_store(fn)


# -------------------------------------------------------------- briefing --

def briefing_items(store=None):
    store = store if store is not None else read_store()
    items = []
    for w in store["watchers"]:
        if w.get("unseen"):
            items.append({
                "kind": "watcher", "id": w["id"],
                "label": w.get("label"), "url": w.get("url"),
                "text": w.get("last_event") or "Changed",
                "at": w.get("last_changed") or w.get("last_checked"),
                "status": w.get("last_status"),
            })
    for t in store["tasks"]:
        if t.get("unseen"):
            items.append({
                "kind": "task", "id": t["id"],
                "label": t.get("title"),
                "text": _task_brief_text(t),
                "at": t.get("updated"),
                "status": t.get("status"),
            })
    items.sort(key=lambda i: i.get("at") or "", reverse=True)
    return items


def _task_brief_text(t):
    status = t.get("status")
    if status == "done":
        return "Task finished"
    if status == "needs-approval":
        return "Task is waiting on your approval: %s" % (t.get("note") or "")
    if status == "failed":
        return "Task failed: %s" % (t.get("note") or "")
    return "Task %s" % status


def unseen_count():
    try:
        return len(briefing_items())
    except Exception:
        return 0


def mark_seen():
    def fn(store):
        for w in store["watchers"]:
            w["unseen"] = False
        for t in store["tasks"]:
            t["unseen"] = False
    update_store(fn)
    return {"ok": True}


def panel_data():
    store = read_store()
    items = briefing_items(store)
    return {
        "watchers": [_watcher_public(w) for w in store["watchers"]],
        "tasks": [_task_public(t) for t in store["tasks"]],
        "briefing": {"count": len(items), "items": items},
        "quiet_hours": in_quiet_hours(),
        "bangui_time": bangui_now().strftime("%H:%M"),
    }


# ------------------------------------------------------- task execution --

def frontier_configured():
    """Same rule as the GUI: env key, or the key file in config."""
    if os.environ.get("OPENAI_API_KEY"):
        return True
    try:
        with open(str(config_path(ROOT)), encoding="utf-8") as f:
            fcfg = json.load(f).get("brains", {}).get("frontier", {})
        return bool(brains.load_api_key(fcfg))
    except Exception:
        return False


def _run_log_names():
    try:
        return {n for n in os.listdir(LOG_DIR)
                if n.startswith("run-") and n.endswith(".log")}
    except OSError:
        return set()


def _discover_stamp(before, instruction, proc, timeout=25):
    """Find the agent run's stamp: the new run-*.log whose TASK line
    matches this task's instruction. None if it never appears."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for name in _run_log_names() - before:
            stamp = name[len("run-"):-len(".log")]
            try:
                with open(os.path.join(LOG_DIR, name), encoding="utf-8") as f:
                    head = f.read(4000)
            except OSError:
                continue
            for line in head.splitlines():
                if " TASK: " in line:
                    logged = line.split(" TASK: ", 1)[1]
                    if logged[:100] == instruction.replace("\n", " ")[:100]:
                        return stamp
                    break
        time.sleep(0.5)
    return None


def _blocked_from_log(stamp):
    """Summaries of approval-gated actions in a run that were NOT
    approved (denied or timed out), read back from the run log."""
    if not stamp:
        return []
    path = os.path.join(LOG_DIR, "run-%s.log" % stamp)
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    needed = {}   # rid -> summary
    decided = {}  # rid -> status word
    for line in lines:
        m = re.search(r"APPROVAL NEEDED \[([^\]]+)\]: (.*)$", line)
        if m:
            needed[m.group(1)] = m.group(2)
            continue
        m = re.search(r"APPROVAL (APPROVED|DENIED|TIMED-OUT) \[([^\]]+)\]",
                      line)
        if m:
            decided[m.group(2)] = m.group(1)
    return [summary for rid, summary in needed.items()
            if decided.get(rid) != "APPROVED"]


def run_task(task):
    """Run one standing task through the normal agent loop. Pulse
    answers this run's approval requests with a denial (never an
    approval) so the queue never blocks; the task is then marked
    needs-approval with what was held back."""
    tid = task["id"]
    _task_set(tid, status="running", note=None)
    slog("task %s starting: %s" % (tid, task["title"][:80]))
    cmd = __import__('runtime_paths').worker_command('agent')
    if frontier_configured():
        cmd += ["--brain", "frontier"]
    cmd.append(task["instruction"])
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    os.makedirs(LOG_DIR, exist_ok=True)
    before = _run_log_names()
    seen_reqs = {r["id"] for r in approvals.list_pending()}
    log_path = os.path.join(LOG_DIR, "pulse-task-%s.log" % tid)
    stamp = None
    timed_out = False
    with open(log_path, "a", encoding="utf-8") as logf:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env,
                                stdin=subprocess.DEVNULL,
                                stdout=logf, stderr=subprocess.STDOUT)
        deadline = time.time() + TASK_TIMEOUT
        while proc.poll() is None:
            if stamp is None:
                stamp = _discover_stamp(before, task["instruction"],
                                        proc, timeout=3)
            if stamp:
                # Hold this run's gated actions: deny (never approve)
                # and remember them for the task's note.
                for rec in approvals.list_pending():
                    if rec["id"] in seen_reqs:
                        continue
                    seen_reqs.add(rec["id"])
                    if rec.get("run") == stamp:
                        approvals.answer(rec["id"], "deny",
                                         via="pulse-background")
                        slog("task %s: held for approval (denied in "
                             "background): %s"
                             % (tid, rec.get("summary", "")[:120]))
            if time.time() > deadline:
                timed_out = True
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            time.sleep(1)
        rc = proc.wait()
    if stamp is None:
        stamp = _discover_stamp(before, task["instruction"],
                                proc, timeout=5)
    blocked = _blocked_from_log(stamp)
    if timed_out:
        _task_set(tid, status="failed", run_stamp=stamp, unseen=True,
                  note="ran over %d minutes and was stopped"
                       % (TASK_TIMEOUT // 60))
        slog("task %s FAILED (timeout)" % tid)
    elif rc != 0:
        _task_set(tid, status="failed", run_stamp=stamp, unseen=True,
                  note="the run ended with an error (see its log)")
        slog("task %s FAILED (rc=%s)" % (tid, rc))
    elif blocked:
        _task_set(tid, status="needs-approval", run_stamp=stamp,
                  unseen=True, note="; ".join(blocked)[:400])
        slog("task %s NEEDS-APPROVAL: %s" % (tid, blocked))
    else:
        _task_set(tid, status="done", run_stamp=stamp, unseen=True,
                  note=None)
        slog("task %s done (run %s)" % (tid, stamp))


def next_task():
    """Oldest queued task that may run now (quiet-hours aware)."""
    quiet = in_quiet_hours()
    for t in read_store()["tasks"]:
        if t.get("status") != "queued":
            continue
        if quiet and not t.get("anytime"):
            continue
        return t
    return None


# -------------------------------------------------------------- scheduler --

def scheduler_loop():
    ensure_store()

    def fn(store):
        for t in store["tasks"]:
            if t.get("status") == "running":
                t["status"] = "failed"
                t["note"] = "interrupted — the scheduler restarted"
                t["updated"] = _stamp_now()
                t["unseen"] = True
    update_store(fn)
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    slog("pulse scheduler up (pid %d); quiet hours 21:30-09:00 "
         "Africa/Bangui" % os.getpid())
    try:
        while True:
            try:
                for label, event in run_due_watchers():
                    slog("watcher %s: %s" % (label, event))
                task = next_task()
                if task:
                    run_task(task)
            except Exception as e:
                slog("tick error: %s" % e)
            time.sleep(TICK_SECS)
    finally:
        try:
            os.remove(PID_FILE)
        except OSError:
            pass


def main():
    if "--seed" in sys.argv:
        store = ensure_store()
        print("pulse.json ready: %d watchers, %d tasks"
              % (len(store["watchers"]), len(store["tasks"])))
        return 0
    if "--check-now" in sys.argv:
        ensure_store()
        store = read_store()
        for w in store["watchers"]:
            fresh = dict(w)
            event = check_watcher(fresh)

            def fn(store, fresh=fresh):
                for i, x in enumerate(store["watchers"]):
                    if x["id"] == fresh["id"]:
                        store["watchers"][i] = fresh
            update_store(fn)
            print("%-28s %-5s http=%s %s"
                  % (fresh.get("label"), fresh.get("last_status"),
                     fresh.get("last_http"),
                     event or fresh.get("last_error") or ""))
        return 0
    scheduler_loop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
