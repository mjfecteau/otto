from file_io import atomic_write_text, atomic_write_bytes
"""Tools Otto can use, plus the safety denylist and the approval tiers.

This is Matthew's machine and his agent: everything is allowed EXCEPT a
short hard denylist of destructive patterns, which is refused and
logged -- no approval can override the denylist.

Approval tiers (the brakes):
- SAFE tools run freely: run_shell (denylist-guarded), read_file,
  write_file (confined to the home directory), edit_file (confined to the
  home directory), list_dir, search_files, open_app.
- APPROVAL tools pause the run until Matthew approves in the GUI (or
  the request times out, which counts as a denial): send_message,
  delete_file, and any run_shell command that deletes files.
agent.py drives the pause via approvals.py; every request and its
outcome is written to the run log and to approvals/audit.jsonl.

Message channels are platform-real, never faked:
- macOS: email via Mail (AppleScript), iMessage via Messages (AppleScript).
- Windows: email via Outlook COM, only if Outlook is actually installed.
- Linux: no message channels on the MSI itself.
"""
import fnmatch
import json
import os
import re
import subprocess
import sys

import changes
import repoindex

HOME = os.path.realpath(os.path.expanduser("~"))
PLATFORM = sys.platform  # 'darwin' | 'win32' | 'linux'

# --- hard denylist -----------------------------------------------------------
# (regex, why) -- matched against shell commands before they run.
DENY_PATTERNS = [
    (r"\brm\s+[^|;&]*\s/(\s|$|\*)", "recursive/forced delete aimed at /"),
    (r"\brm\s+[^|;&]*\s~/?(\s|$|\*)", "delete aimed at the home directory itself"),
    (r"\bmkfs(\.\w+)?\b", "filesystem format (mkfs)"),
    (r"\bdd\b[^|;&]*\bof=/dev/", "dd writing to a device"),
    (r">\s*/dev/(sd|nvme|hd|vd)[a-z]", "redirect onto a block device"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "power control"),
    (r"\bwipefs\b|\bshred\s+[^|;&]*/dev/", "disk wiping"),
]

# Shell commands that delete specific files: not denied outright, but
# consequential -> they need Matthew's approval (see needs_approval).
DELETE_CMD_PATTERNS = [
    r"\brm\s+", r"\brmdir\b", r"\bunlink\b", r"\bdel\s+/", r"\bdel\s+[a-z]:",
    r"\berase\s+", r"\bRemove-Item\b", r"\bfind\b[^|;&]*-delete\b",
    r"\btrash\b", r"\bgio\s+trash\b",
]


def _denied(command):
    for pattern, why in DENY_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return why
    return None


def would_deny(name, args):
    """True if the hard denylist will refuse this call (approval moot)."""
    if name == "run_shell":
        cmd = (args or {}).get("command", "")
        return _denied(cmd) is not None or _shell_touches_sensitive(cmd)
    return False


# --- approval tiers ----------------------------------------------------------

APPROVAL_TOOLS = {"send_message", "delete_file", "browser_submit"}


_SENSITIVE_EXACT = {".openai-key", "auth.json", ".env", "id_rsa"}


_SENSITIVE_GLOBS = (".env.*", "*.key", "*.pem", "*secret*", "*credential*",
                    "id_rsa*")


REDACTION_MARKER = "[REDACTED-OPENAI-KEY]"


def _is_sensitive_path(path):
    """True if a path names a credential-class file (or lives in .ssh)."""
    if not path:
        return False
    parts = [p for p in str(path).replace("\\", "/").split("/")
             if p not in ("", ".")]
    if any(p == ".ssh" for p in parts):
        return True
    if not parts:
        return False
    base = parts[-1].lower()
    if base in _SENSITIVE_EXACT:
        return True
    return any(fnmatch.fnmatch(base, g) for g in _SENSITIVE_GLOBS)


def _sensitive_refusal(what):
    return {"ok": False, "refused": True,
            "error": "SENSITIVE_PATH: %s names a credential-class file; "
                     "reading credential files is refused by a hard rule "
                     "that no approval can override." % what}


_SHELL_TOKEN_SPLIT = re.compile(r"[\s;|&<>()$`'\"{}]+")


def _shell_touches_sensitive(command):
    """Conservative, path-focused screen: True if any token in the
    command references a credential-class path. Bare words that are not
    path-like (no slash, no dot, not ~-led) only trip the exact-name
    set, so ordinary prose arguments are unaffected."""
    for token in _SHELL_TOKEN_SPLIT.split(command or ""):
        if not token:
            continue
        base = token.replace("\\", "/").rstrip("/").split("/")[-1].lower()
        if base in _SENSITIVE_EXACT:
            return True
        path_like = ("/" in token) or ("." in token) \
            or token.startswith("~")
        if path_like and _is_sensitive_path(token):
            return True
    return False



def needs_approval(name, args):
    """True if this call must pause for Matthew's approval first."""
    args = args or {}
    if name in APPROVAL_TOOLS:
        return True
    if DYNAMIC_APPROVAL.get(name):
        return True
    if name == "run_shell":
        cmd = args.get("command", "")
        return any(re.search(p, cmd, re.IGNORECASE)
                   for p in DELETE_CMD_PATTERNS)
    return False


def describe_action(name, args):
    """One plain sentence for the approval card: what exactly will happen."""
    args = args or {}
    if name == "send_message":
        ch = args.get("channel", "?")
        label = {"email": "email", "imessage": "iMessage"}.get(ch, ch)
        s = "Send %s to %s" % (label, args.get("to", "?"))
        if args.get("subject"):
            s += ' — subject "%s"' % str(args["subject"])[:80]
        body = str(args.get("body", ""))
        s += '. Message: "%s"' % (body[:140] + ("…" if len(body) > 140 else ""))
        return s
    if name == "delete_file":
        return "Delete %s" % args.get("path", "?")
    if name == "run_shell":
        cmd = str(args.get("command", ""))
        return "Run a shell command that deletes files: %s" % (
            cmd[:180] + ("…" if len(cmd) > 180 else ""))
    if name == "browser_submit":
        return "Submit in the browser: %s" % (
            args.get("description") or args.get("selector")
            or args.get("text") or "submit the current form")
    if "__" in name:
        server, _, tool = name.partition("__")
        return "Run MCP tool '%s' from server '%s' with arguments %s" % (
            tool, server, json.dumps(args)[:140])
    return "%s %s" % (name, json.dumps(args)[:160])


# --- message channels --------------------------------------------------------

def _outlook_available():
    if PLATFORM != "win32":
        return False
    try:
        import winreg
        winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                       r"SOFTWARE\Microsoft\Windows\CurrentVersion"
                       r"\App Paths\OUTLOOK.EXE")
        return True
    except Exception:
        return False


def message_channels():
    """channel -> (available, note). Honest per platform, checked live."""
    if PLATFORM == "darwin":
        return {
            "email": (True, "sent through the Mail app (AppleScript)"),
            "imessage": (True, "sent through the Messages app (AppleScript)"),
        }
    if PLATFORM == "win32":
        ok = _outlook_available()
        return {
            "email": (ok, "sent through Outlook (COM)" if ok else
                      "not available on this machine: Outlook is not "
                      "installed, and the default mail client cannot be "
                      "driven to send automatically"),
            "imessage": (False, "not available on Windows"),
        }
    return {
        "email": (False, "not available on this machine (Linux/MSI: Otto "
                         "sends messages from Matthew's Mac or Windows "
                         "laptop instead)"),
        "imessage": (False, "not available on this machine (Linux/MSI)"),
    }


def _run_osascript(script, argv):
    p = subprocess.run(["osascript", "-"] + [str(a) for a in argv],
                       input=script, capture_output=True, text=True,
                       timeout=60)
    if p.returncode != 0:
        return {"ok": False, "error": "AppleScript failed: %s"
                % (p.stderr or p.stdout)[:400]}
    return {"ok": True}


def _send_mac_email(to, subject, body):
    script = """
on run argv
  set theTo to item 1 of argv
  set theSubject to item 2 of argv
  set theBody to item 3 of argv
  tell application "Mail"
    set msg to make new outgoing message with properties {subject:theSubject, content:theBody, visible:false}
    tell msg to make new to recipient at end of to recipients with properties {address:theTo}
    send msg
  end tell
end run
"""
    r = _run_osascript(script, [to, subject or "", body])
    if r.get("ok"):
        return {"ok": True, "channel": "email", "via": "Mail app", "to": to}
    return r


def _send_mac_imessage(to, body):
    script = """
on run argv
  set theTo to item 1 of argv
  set theBody to item 2 of argv
  tell application "Messages"
    set svc to first service whose service type = iMessage
    set bud to buddy theTo of svc
    send theBody to bud
  end tell
end run
"""
    r = _run_osascript(script, [to, body])
    if r.get("ok"):
        return {"ok": True, "channel": "imessage", "via": "Messages app",
                "to": to}
    return r


def _send_windows_email(to, subject, body):
    ps = (
        "$ErrorActionPreference='Stop';"
        "try { $o = New-Object -ComObject Outlook.Application } "
        "catch { Write-Output 'NO_OUTLOOK'; exit 3 };"
        "$m = $o.CreateItem(0);"
        "$m.To = $env:OTTO_MAIL_TO; $m.Subject = $env:OTTO_MAIL_SUBJ;"
        "$m.Body = $env:OTTO_MAIL_BODY; $m.Send(); Write-Output 'SENT'"
    )
    env = dict(os.environ, OTTO_MAIL_TO=to, OTTO_MAIL_SUBJ=subject or "",
               OTTO_MAIL_BODY=body)
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=90, env=env)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    out = (p.stdout or "") + (p.stderr or "")
    if "SENT" in out:
        return {"ok": True, "channel": "email", "via": "Outlook", "to": to}
    if "NO_OUTLOOK" in out:
        return {"ok": False, "error":
                "email channel not available: Outlook is not installed "
                "on this machine"}
    return {"ok": False, "error": "Outlook send failed: %s" % out[:400]}


def _confine_home(path):
    """Resolve path and verify it lies inside HOME (or is HOME)."""
    full = os.path.realpath(os.path.expanduser(path))
    inside = full == HOME or full.startswith(HOME + os.sep)
    return full, inside


def _truncate_shell_output(out, limit=8000):
    """Keep head and tail of long shell output so tracebacks are preserved."""
    if len(out) <= limit:
        return out
    head = limit // 2 - 200
    tail = limit - head - 60
    omitted = len(out) - head - tail
    return out[:head] + ("\n... [truncated %d chars] ...\n" % omitted) + out[-tail:]


# --- tool implementations ----------------------------------------------------
def run_shell(command, timeout=120):
    if _shell_touches_sensitive(command):
        return _sensitive_refusal("this shell command")
    why = _denied(command)
    if why:
        return {"ok": False, "refused": True, "error": "DENYLIST: " + why}
    try:
        p = subprocess.run(
            command, shell=True, capture_output=True, text=True, timeout=timeout
        )
        out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
        return {"ok": p.returncode == 0, "exit": p.returncode,
                "output": _truncate_shell_output(out)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timed out after %ss" % timeout}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _file_read_problem(path, limit=10_000_000):
    """Reject unavailable cloud data and non-files before any content read."""
    import stat
    info=os.stat(path)
    if not stat.S_ISREG(info.st_mode):return 'not a regular file; refusing a potentially blocking special-file read'
    if getattr(info,'st_flags',0) & 0x40000000:return 'cloud placeholder is not available locally; download it in Finder before asking Otto to read it'
    if info.st_size>limit:return 'file exceeds the bounded text-read limit; choose a smaller source or a document reader'
    return None


def read_file(path, start_line=None, end_line=None):
    """Read a text file (optionally a 1-based inclusive line range)."""
    try:
        full = os.path.realpath(os.path.expanduser(path))
        if _is_sensitive_path(full):
            return _sensitive_refusal("read_file target")
        if os.path.isdir(full):
            return {"ok": False, "error": "path is a directory; use list_dir"}
        problem=_file_read_problem(full)
        if problem:return {"ok":False,"error":problem}
        with open(full, "rb") as f:
            raw = f.read(10_000_001)
        if raw.startswith(b"%PDF-") or b"\x00" in raw[:8192]:
            return {
                "ok": False,
                "error": "binary or PDF file (%d bytes); read_file is text-only "
                         "(use run_shell with pdftotext/file/python instead)" % len(raw),
            }
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        total_lines = len(lines)
        if start_line is not None or end_line is not None:
            s = max(1, int(start_line or 1))
            e = min(total_lines, int(end_line or total_lines)) if total_lines else 0
            selected = "".join(lines[s - 1:e]) if e >= s else ""
            truncated = len(selected) > 20000
            return {
                "ok": True,
                "path": full,
                "start_line": s,
                "end_line": e,
                "total_lines": total_lines,
                "truncated": truncated,
                "content": selected[:20000] + ("\n... [read_file truncated; request a smaller line range] ..." if truncated else ""),
            }
        truncated = len(text) > 20000
        return {
            "ok": True,
            "path": full,
            "total_lines": total_lines,
            "truncated": truncated,
            "content": text[:20000] + ("\n... [read_file truncated; request a smaller line range] ..." if truncated else ""),
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def write_file(path, content):
    """Write text to a file confined to HOME, creating parent dirs as needed."""
    full, inside = _confine_home(path)
    if not inside:
        return {
            "ok": False,
            "refused": True,
            "error": "DENYLIST: write outside home directory: " + full,
        }
    try:
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        atomic_write_text(full, content)
        return {"ok": True, "path": full, "bytes": len(content.encode("utf-8"))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def edit_file(path, old_text, new_text, replace_all=False):
    """Surgically replace old_text with new_text inside an existing file in HOME."""
    full, inside = _confine_home(path)
    if not inside:
        return {
            "ok": False,
            "refused": True,
            "error": "DENYLIST: edit outside home directory: " + full,
        }
    if not old_text:
        return {"ok": False, "error": "old_text must be non-empty"}
    if not os.path.exists(full):
        return {"ok": False, "error": "file not found: " + full}
    if os.path.isdir(full):
        return {"ok": False, "error": "path is a directory: " + full}
    try:
        problem=_file_read_problem(full)
        if problem:return {"ok":False,"error":problem}
        with open(full, "rb") as f:
            raw = f.read(10_000_001)
        if b"\x00" in raw[:8192]:
            return {"ok": False, "error": "cannot edit binary file: " + full}
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"ok": False, "error": "file is not valid UTF-8 text: " + full}
    except Exception as e:
        return {"ok": False, "error": str(e)}

    count = text.count(old_text)
    if count == 0:
        return {
            "ok": False,
            "error": "old_text not found in %s; call read_file first to "
                     "inspect exact text" % full,
        }
    if count > 1 and not replace_all:
        return {
            "ok": False,
            "error": "old_text matched %d times in %s; include more surrounding "
                     "context or set replace_all=True" % (count, full),
        }
    if old_text == new_text:
        return {"ok": False, "error": "new_text is identical to old_text"}
    updated = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
    replaced = count if replace_all else 1
    try:
        atomic_write_text(full, updated)
        return {"ok": True, "path": full, "replacements": replaced,
                "bytes": len(updated.encode("utf-8"))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


_SKIP_SEARCH_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv",
                     ".mypy_cache", ".pytest_cache"}


def search_files(pattern, path=".", glob=None, max_results=50):
    """Read-only grep across a file or directory tree."""
    if not pattern:
        return {"ok": False, "error": "pattern must be non-empty"}
    try:
        limit = max(1, min(int(max_results or 50), 200))
    except (TypeError, ValueError):
        limit = 50
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return {"ok": False, "error": "invalid regex pattern: %s" % e}

    root = os.path.realpath(os.path.expanduser(path or "."))
    if not os.path.exists(root):
        return {"ok": False, "error": "path not found: " + root}

    if _is_sensitive_path(root):
        return _sensitive_refusal("search_files target")
    matches = []
    truncated = False
    skipped_unavailable = 0

    def _scan_file(fpath, rel_label):
        nonlocal truncated, skipped_unavailable
        if _is_sensitive_path(fpath):
            return
        try:
            if _file_read_problem(fpath,2_000_000):
                skipped_unavailable += 1
                return
            if os.path.getsize(fpath) > 2_000_000:
                return
            with open(fpath, "rb") as f:
                raw = f.read(2_000_001)
        except OSError:
            skipped_unavailable += 1
            return
        if b"\x00" in raw[:4096]:
            return
        text = raw.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                matches.append({"path": rel_label, "line": lineno,
                                "text": line[:300]})
                if len(matches) >= limit:
                    truncated = True
                    return

    if os.path.isfile(root):
        _scan_file(root, root)
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_SEARCH_DIRS)
            for fname in sorted(filenames):
                if glob and not fnmatch.fnmatch(fname, glob):
                    continue
                fpath = os.path.join(dirpath, fname)
                rel = os.path.relpath(fpath, root)
                _scan_file(fpath, rel)
                if truncated:
                    break
            if truncated:
                break

    return {"ok": True, "path": root, "count": len(matches),
            "truncated": truncated, "matches": matches, "skipped_unavailable": skipped_unavailable, "coverage": "Only available regular text files within the size limit were searched."}


def repo_search(query, path=".", max_results=5):
    """Semantic search over a project folder's embedding index
    (repoindex.py). Refreshes the index incrementally first -- only
    changed files are re-embedded -- then returns ranked file +
    line-range references with snippets."""
    if not query:
        return {"ok": False, "error": "query must be non-empty"}
    root = os.path.realpath(os.path.expanduser(path or "."))
    if _is_sensitive_path(root):
        return _sensitive_refusal("repo_search target")
    if not os.path.isdir(root):
        return {"ok": False, "error": "path is not a directory: " + root}
    try:
        limit = max(1, min(int(max_results or 5), 20))
    except (TypeError, ValueError):
        limit = 5
    try:
        stats = repoindex.refresh(root)
        found = repoindex.search(root, query, k=limit)
    except Exception as e:
        return {"ok": False, "error": "repo_search failed: %s" % e}
    if not found.get("ok"):
        return found
    found["index"] = {"files": stats["files"], "chunks": stats["chunks"],
                      "reembedded": stats["embedded_files"]}
    return found



def delete_file(path):
    """Delete one file (or empty folder) inside the home directory.
    Approval-tier: agent.py pauses for Matthew before this runs."""
    full, inside = _confine_home(path)
    if not inside or full == HOME:
        return {"ok": False, "refused": True,
                "error": "refused: delete target outside home or the home "
                         "directory itself: " + full}
    try:
        if os.path.isdir(full):
            os.rmdir(full)  # empty folders only, on purpose
        else:
            os.remove(full)
        return {"ok": True, "deleted": full}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def list_dir(path="."):
    try:
        full = os.path.expanduser(path)
        entries = sorted(os.listdir(full))
        return {"ok": True, "path": full, "entries": entries[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def open_url(url):
    """Request the default visible browser; never claim the page rendered."""
    from urllib.parse import urlsplit
    try:
        parts=urlsplit(url)
        if parts.scheme.lower() not in ('http','https') or not parts.hostname or parts.username or parts.password or any(ord(c)<33 for c in url):
            return {'ok':False,'refused':True,'error':'Use an explicit http/https URL without embedded credentials or control characters.'}
        if PLATFORM=='darwin':command=['open',url]
        elif PLATFORM=='win32':command=['rundll32.exe','url.dll,FileProtocolHandler',url]
        else:return {'ok':False,'error':'Visible browser launching is not implemented on this platform.'}
        p=subprocess.run(command,capture_output=True,text=True,timeout=30)
        if p.returncode:return {'ok':False,'error':'The operating system rejected the browser launch request.'}
        return {'ok':True,'launch_requested':True,'url':url,'verified':'OS accepted launch request only; page rendering, sign-in, and visible content were not verified.'}
    except (OSError,ValueError,subprocess.TimeoutExpired):return {'ok':False,'error':'Could not request the visible browser.'}


def open_app(name):
    if name.strip().casefold() in {'adobe','microsoft','google'}:
        return {'ok':False,'ambiguous':True,'error':'That is a publisher, not a specific application. Ask which application Matthew means; do not guess or retry the same name.'}
    try:
        if PLATFORM == "darwin":
            p = subprocess.run(["open", "-a", name], capture_output=True,
                               text=True, timeout=30)
        elif PLATFORM == "win32":
            p = subprocess.run(["cmd", "/c", "start", "", name],
                               capture_output=True, text=True, timeout=30)
        else:
            return {"ok": False, "error":
                    "open_app is not available on this machine (Linux)"}
        if p.returncode != 0:
            return {"ok": False, "error": "could not open %s: %s"
                    % (name, (p.stderr or p.stdout)[:300])}
        return {"ok": True, "opened": name, 'verified':'OS accepted launch request only; app window and content were not verified.'}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def send_message(channel, to, body, subject=None):
    """Send a message. Approval-tier: agent.py pauses for Matthew
    before this runs; by the time it is called, the send is approved."""
    channels = message_channels()
    if channel not in channels:
        return {"ok": False, "error": "unknown channel: %s (have: %s)"
                % (channel, ", ".join(sorted(channels)))}
    available, note = channels[channel]
    if not available:
        return {"ok": False, "error": "channel '%s' %s" % (channel, note)}
    if PLATFORM == "darwin" and channel == "email":
        return _send_mac_email(to, subject, body)
    if PLATFORM == "darwin" and channel == "imessage":
        return _send_mac_imessage(to, body)
    if PLATFORM == "win32" and channel == "email":
        return _send_windows_email(to, subject, body)
    return {"ok": False, "error": "channel '%s' %s" % (channel, note)}


DISPATCH = {
    "run_shell": lambda a: run_shell(a["command"], a.get("timeout", 120)),
    "read_file": lambda a: read_file(a["path"], a.get("start_line"),
                                     a.get("end_line")),
    "write_file": lambda a: write_file(a["path"], a["content"]),
    "edit_file": lambda a: edit_file(a["path"], a["old_text"], a["new_text"],
                                     bool(a.get("replace_all", False))),
    "delete_file": lambda a: delete_file(a["path"]),
    "list_dir": lambda a: list_dir(a.get("path", ".")),
    "search_files": lambda a: search_files(a["pattern"], a.get("path", "."),
                                           a.get("glob"),
                                           a.get("max_results", 50)),
    "repo_search": lambda a: repo_search(a["query"], a.get("path", "."), a.get("max_results", 5)),
    "open_app": lambda a: open_app(a["name"]),
    "open_url": lambda a: open_url(a['url']),
    "send_message": lambda a: send_message(a["channel"], a["to"], a["body"],
                                           a.get("subject")),
}


def _call_tool_impl(name, args):
    """Execute one tool call; always returns a JSON-serialisable dict.
    Successful write_file/edit_file/delete_file calls are recorded for the
    Changes review screen while a capture session is open (agent.py
    opens one per run); see changes.py. Capture never breaks a tool."""
    fn = DISPATCH.get(name) or DYNAMIC_DISPATCH.get(name)
    if fn is None:
        return {"ok": False, "error": "unknown tool: " + name}
    before = None
    if name in changes.FILE_TOOLS and changes.active():
        try:
            before = changes.snapshot((args or {}).get("path", ""))
        except Exception:
            before = None
    try:
        result = fn(args or {})
    except KeyError as e:
        return {"ok": False, "error": "missing argument: %s" % e}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if before is not None and isinstance(result, dict) and result.get("ok"):
        try:
            changes.record(name, args or {}, result, before)
        except Exception:
            pass
    return result


# --- dynamic tools: MCP servers + browser (registered at startup) ------------
# Capabilities that are not compiled into DISPATCH: tools discovered from
# MCP servers (mcp_client.py) and the Playwright browser tools
# (browser_tools.py). They register OpenAI-format defs + dispatch handlers
# here at startup (see init_capabilities), so the loop, the argument
# validator and the approval gate treat them exactly like native tools.

DYNAMIC_DISPATCH = {}   # name -> handler(args) -> result dict
DYNAMIC_DEFS = []       # OpenAI-format tool definitions
DYNAMIC_APPROVAL = {}   # name -> True if the call must pause at the gate

_MCP_REGISTRY = None


def register_dynamic_tool(definition, handler, approval=False):
    """Register one dynamic tool. Re-registering a name replaces it."""
    name = definition["function"]["name"]
    DYNAMIC_DISPATCH[name] = handler
    DYNAMIC_APPROVAL[name] = bool(approval)
    DYNAMIC_DEFS[:] = [d for d in DYNAMIC_DEFS
                        if d["function"]["name"] != name]
    DYNAMIC_DEFS.append(definition)


def unregister_dynamic_tools(names):
    for name in names:
        DYNAMIC_DISPATCH.pop(name, None)
        DYNAMIC_APPROVAL.pop(name, None)
    DYNAMIC_DEFS[:] = [d for d in DYNAMIC_DEFS
                        if d["function"]["name"] not in names]


def dynamic_defs():
    return list(DYNAMIC_DEFS)


def init_capabilities(cfg, log=None):
    """Start the optional capability providers and register their tools:
    MCP servers from cfg["mcp_servers"], and the browser tools if
    Playwright is importable. Idempotent; a provider that fails is
    reported in the returned status and simply offers no tools — Otto
    itself never breaks because a capability is missing."""
    global _MCP_REGISTRY
    log = log or (lambda line: None)
    status = {"mcp": {}, "browser": None}
    import file_tasks
    file_tasks.register()
    import public_web
    public_web.register()
    if _MCP_REGISTRY is not None:
        _MCP_REGISTRY.stop_all()
        unregister_dynamic_tools(
            [d["function"]["name"] for d in DYNAMIC_DEFS
             if "__" in d["function"]["name"]])
        _MCP_REGISTRY = None
    try:
        import mcp_client
        registry = mcp_client.build_registry(cfg)
        if registry.servers:
            status["mcp"] = registry.start_cached(os.path.join(str(__import__("runtime_paths").data_root()), ".mcp-tool-cache.json")) if cfg.get("mcp_lazy_start") else registry.start_all()
            approvals = registry.approval_map()
            for definition in registry.tool_defs():
                name = definition["function"]["name"]
                register_dynamic_tool(
                    definition,
                    lambda a, _n=name: registry.dispatch(_n, a),
                    approval=approvals.get(name, True))
            _MCP_REGISTRY = registry
            for server, info in sorted(status["mcp"].items()):
                log("MCP server '%s': %s (%d tools)%s"
                    % (server, "on demand" if info.get("lazy") else "up" if info["ok"] else "FAILED",
                       info["tools"],
                       (" — " + info["error"]) if info["error"] else ""))
    except Exception as e:
        status["mcp"] = {"error": str(e)}
        log("MCP init failed: %s" % e)
    try:
        import browser_tools
        status["browser"] = browser_tools.register()
        log("Browser tools: %s" % status["browser"])
    except Exception as e:
        status["browser"] = "unavailable: %s" % e
        log("Browser tools unavailable: %s" % e)
    if sys.platform == "darwin":
        try:
            import vision
            vision.register()
            status["screenshot"] = "registered"
        except Exception:
            status["screenshot"] = "unavailable"
    try:
        import image_tools
        status["image"] = image_tools.register(cfg)
    except Exception as error:
        status["image"] = "unavailable: " + str(error)
    from urllib.parse import urlsplit
    local_url = (cfg.get("brains", {}).get("local", {}).get("base_url") or "http://localhost:11434/v1").rstrip("/")
    repoindex.OLLAMA_URL = local_url[:-3] if local_url.endswith("/v1") else local_url
    return status


# --- OpenAI-format tool definitions ------------------------------------------
def _send_message_def():
    channels = message_channels()
    avail = [c for c, (ok, _n) in sorted(channels.items()) if ok]
    notes = "; ".join("%s: %s" % (c, n) for c, (_o, n)
                      in sorted(channels.items()))
    desc = ("Send a message from this machine. This PAUSES for Matthew's "
            "approval in the interface before anything is sent. Channels "
            "on this machine: %s. Usable now: %s."
            % (notes, ", ".join(avail) if avail else "none"))
    return {
        "type": "function",
        "function": {
            "name": "send_message",
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": {
                    "channel": {"type": "string",
                                "enum": sorted(channels.keys())},
                    "to": {"type": "string",
                           "description": "email address, or phone/handle "
                                          "for iMessage"},
                    "subject": {"type": "string",
                                "description": "email subject (email only)"},
                    "body": {"type": "string"},
                },
                "required": ["channel", "to", "body"],
            },
        },
    }


TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command on this machine and return its output. Commands that delete files pause for Matthew's approval first; a hard denylist refuses truly destructive commands outright.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout": {"type": "integer", "default": 120},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file and return its contents. Optionally pass 1-based start_line and end_line for large files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file (inside the home directory only), creating folders as needed. For existing files, prefer edit_file or read_file first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Surgically replace an exact string in an existing text file (inside the home directory only). Read the file first so old_text matches verbatim.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                    "replace_all": {"type": "boolean", "default": False},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "Delete one file (or an empty folder) inside the home directory. This PAUSES for Matthew's approval in the interface before anything is deleted.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List the entries of a directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Read-only regex search across files in a path (skips binaries, .git, __pycache__, venvs). Use before read_file/edit_file to locate code or text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "default": "."},
                    "glob": {"type": "string"},
                    "max_results": {"type": "integer", "default": 50},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Request an installed application by exact name (e.g. 'Mail' for email). Success means the OS accepted the request, not that its window or account content was verified. Ask which product when only a publisher such as Adobe is given.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {'type':'function','function':{'name':'open_url','description':"Request a website in the user's default VISIBLE browser. Use this for 'open/show this website', not browser_open (isolated background research). Use an explicit user-supplied or grounded URL; ask what 'it' means if unresolved. Success verifies only the launch request, not page rendering or account sign-in.",'parameters':{'type':'object','properties':{'url':{'type':'string'}},'required':['url']}}},
    _send_message_def(),
]


_SECRET_CACHE = {"mtime": None, "values": ()}


def _secret_values():
    """The literal secret strings that must never appear in a tool
    result: the API key held in .openai-key beside this module (the
    same file brains.load_api_key reads). Loaded lazily, refreshed
    when the file changes, never logged."""
    path = os.path.join(str(__import__("runtime_paths").data_root()),
                        ".openai-key")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return ()
    if _SECRET_CACHE["mtime"] != mtime:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                value = f.read().strip()
        except OSError:
            value = ""
        _SECRET_CACHE["mtime"] = mtime
        _SECRET_CACHE["values"] = (value,) if len(value) >= 8 else ()
    return _SECRET_CACHE["values"]


def _redact_secrets(obj):
    values = _secret_values()
    if not values:
        return obj
    if isinstance(obj, str):
        for v in values:
            if v in obj:
                obj = obj.replace(v, REDACTION_MARKER)
        return obj
    if isinstance(obj, dict):
        return {k: _redact_secrets(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_redact_secrets(v) for v in obj]
    return obj


def call_tool(name, args):
    """Execute one tool call; the result is secret-redacted before it
    goes anywhere (brain, run log, transcript)."""
    return _redact_secrets(_call_tool_impl(name, args))


TOOL_DEFS.append({'type': 'function', 'function': {'name': 'repo_search', 'description': "Semantic (embedding) search over a whole project folder: answers 'where is X handled?' across the codebase. Maintains an incremental index in the project's .otto-index/ and returns ranked file + line-range references with snippets. Use for locating behaviour in a codebase; use search_files for exact text/regex matches.", 'parameters': {'type': 'object', 'properties': {'query': {'type': 'string', 'description': 'natural-language description of the behaviour or code to find'}, 'path': {'type': 'string', 'default': '.', 'description': 'project folder to search'}, 'max_results': {'type': 'integer', 'default': 5}}, 'required': ['query']}}})
