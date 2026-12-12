"""Tools Otto can use, plus the safety denylist and the approval tiers.

This is Matthew's machine and his agent: everything is allowed EXCEPT a
short hard denylist of destructive patterns, which is refused and
logged -- no approval can override the denylist.

Approval tiers (the brakes):
- SAFE tools run freely: run_shell (denylist-guarded), read_file,
  write_file (confined to the home directory), list_dir, open_app.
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
import json
import os
import re
import subprocess
import sys

import changes
from file_io import atomic_write_text
from legacy_completion import directory_listing
from task_recovery import edit_file, remember_read
changes.FILE_TOOLS = tuple(dict.fromkeys(changes.FILE_TOOLS + ("edit_file",)))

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
        return _denied((args or {}).get("command", "")) is not None
    return False


# --- approval tiers ----------------------------------------------------------

APPROVAL_TOOLS = {"send_message", "delete_file"}


def needs_approval(name, args):
    """True if this call must pause for Matthew's approval first."""
    args = args or {}
    if name in APPROVAL_TOOLS:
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


# --- tool implementations ----------------------------------------------------
def run_shell(command, timeout=120):
    why = _denied(command)
    if why:
        return {"ok": False, "refused": True, "error": "DENYLIST: " + why}
    try:
        p = subprocess.run(
            command, shell=True, capture_output=True, text=True, timeout=timeout
        )
        out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
        return {"ok": p.returncode == 0, "exit": p.returncode, "output": out[:8000]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timed out after %ss" % timeout}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def read_file(path):
    try:
        full = os.path.realpath(os.path.expanduser(path))
        with open(full, encoding="utf-8", newline="") as f:
            content = f.read(20000)
            truncated = bool(f.read(1))
        remember_read(full, content, truncated)
        return {"ok":True,"path":full,"content":content,"size_bytes":os.path.getsize(full),"truncated":truncated}
    except Exception as e:
        return {"ok":False,"error":str(e)}


def write_file(path, content):
    # Writes are confined to the home directory.
    full = os.path.realpath(os.path.expanduser(path))
    if full != HOME and not full.startswith(HOME + os.sep):
        return {
            "ok": False,
            "refused": True,
            "error": "DENYLIST: write outside home directory: " + full,
        }
    try:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        written = atomic_write_text(full, content)
        return {"ok": True, "path": full, "bytes": written}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def delete_file(path):
    """Delete one file (or empty folder) inside the home directory.
    Approval-tier: agent.py pauses for Matthew before this runs."""
    full = os.path.realpath(os.path.expanduser(path))
    if full == HOME or not full.startswith(HOME + os.sep):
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
    return directory_listing(path)


def open_app(name):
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
        return {"ok": True, "opened": name}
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
    "edit_file": lambda a: edit_file(a["path"], a["old_text"], a["new_text"], a.get("expected_count", 1)),
    "run_shell": lambda a: run_shell(a["command"], a.get("timeout", 120)),
    "read_file": lambda a: read_file(a["path"]),
    "write_file": lambda a: write_file(a["path"], a["content"]),
    "delete_file": lambda a: delete_file(a["path"]),
    "list_dir": lambda a: list_dir(a.get("path", ".")),
    "open_app": lambda a: open_app(a["name"]),
    "send_message": lambda a: send_message(a["channel"], a["to"], a["body"],
                                           a.get("subject")),
}


def call_tool(name, args):
    """Execute one tool call; always returns a JSON-serialisable dict.
    Successful write_file/delete_file calls are recorded for the
    Changes review screen while a capture session is open (agent.py
    opens one per run); see changes.py. Capture never breaks a tool."""
    fn = DISPATCH.get(name)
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
    {"type":"function","function":{"name":"edit_file","description":"Replace exact literal text in an existing UTF-8 file after read_file. Uses atomic writes and verifies saved bytes. Prefer this to shell commands for edits. expected_count defaults to one; ambiguous or stale edits are refused.","parameters":{"type":"object","properties":{"path":{"type":"string"},"old_text":{"type":"string"},"new_text":{"type":"string"},"expected_count":{"type":"integer","default":1}},"required":["path","old_text","new_text"]}}},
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
            "description": "Read a text file and return its contents.",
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
            "name": "write_file",
            "description": "Write text to a file (inside the home directory only), creating folders as needed.",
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
            "name": "open_app",
            "description": "Open an application on this machine by name (e.g. 'Mail', 'notepad').",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    _send_message_def(),
]
