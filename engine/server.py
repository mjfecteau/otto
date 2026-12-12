#!/usr/bin/env python3
from file_io import atomic_write_text, atomic_write_bytes
from configuration import config_path
"""Web GUI for the personal agent. Stdlib only.

Binds to loopback by default; PA_HOST and PA_PRIVATE_HOSTS configure a private deployment. Two doors:

- Private (tailnet): the address above, reachable from the owner’s devices.
- Public: a Tailscale Funnel HTTPS address that proxies to this same
  server, so the agent can be reached from anywhere.

Both doors are guarded by a PASSWORD LOCK (added 2026-11-28): the
password is stored only as a salted scrypt hash in auth.json (0600),
sessions are random server-side tokens in an HttpOnly cookie, and
failed logins are throttled with a growing delay. The password is set
once via a /setup page that is served ONLY on the private path (Host
= tailnet IP / hostname / localhost); the public hostname gets 403
there, and /setup closes permanently once a password exists.

Runs agent.py as a subprocess (one at a time), streams its log lines to
the page by polling, and reads past runs from logs/.
"""
import base64
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import approvals
import brains
import model_choices
import voice_relay
import changes
import usage_meter
import location_context
import model_catalog
import pulse
import attachments as attachment_store

from runtime_paths import data_root
ROOT = str(data_root())
HOST = os.environ.get("PA_HOST", "127.0.0.1")
PORT = int(os.environ.get("PA_PORT", "8765"))
FRONTIER_ENV = "OPENAI_API_KEY"  # matches config.json frontier.api_key_env

# ------------------------------------------------------------- downloads --
# Public installers. The Tailscale Funnel door exposes these endpoints to
# the open internet, so the whitelist is exact filenames only: nothing
# else in downloads/ (packages, backups, BRAND.md) is reachable, ever.
DOWNLOADS_DIR = os.path.join(ROOT, "downloads")
DOWNLOAD_FILES = {
    "Otto-Windows.zip": "application/zip",
    "Otto-Mac.zip": "application/zip",
    "Otto-Android.apk": "application/vnd.android.package-archive",
}


def _display():
    """(agent name, machine label) from config.json, with sane defaults.
    Same code on every machine; the config says which machine this is."""
    name, label = "Otto", socket.gethostname()
    try:
        with open(str(config_path(ROOT)), encoding="utf-8") as f:
            cfg = json.load(f)
        name = cfg.get("agent_name") or name
        label = cfg.get("machine_label") or label
    except Exception:
        pass
    return name, label

# ---------------------------------------------------------------- auth ---

AUTH_FILE = os.path.join(ROOT, "auth.json")
SESSION_COOKIE = "pa_session"
SESSION_TTL = 7 * 24 * 3600  # ~7 days
# Hosts that count as "the private path" for the one-time /setup page.
# The public funnel hostname (edgexpert-ebd4.<tailnet>.ts.net) is
# deliberately NOT in this set.
PRIVATE_HOSTS = set(filter(None, os.environ.get("PA_PRIVATE_HOSTS", "").split(","))) | {"localhost",
                 "127.0.0.1", "::1"}

_sessions = {}            # token -> expiry (epoch seconds)
_sessions_lock = threading.Lock()
_login_fails = {}         # client key -> consecutive failure count
_login_lock = threading.Lock()


def _load_auth():
    """Return the stored password record, or None if no password is set."""
    try:
        with open(AUTH_FILE, encoding="utf-8") as f:
            rec = json.load(f)
        if rec.get("algo") == "scrypt" and rec.get("salt") and rec.get("hash"):
            return rec
    except (OSError, ValueError):
        pass
    return None


def password_is_set():
    return _load_auth() is not None


def _hash_password(password):
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt,
                        n=16384, r=8, p=1, dklen=32)
    return {"algo": "scrypt", "n": 16384, "r": 8, "p": 1,
            "salt": base64.b64encode(salt).decode(),
            "hash": base64.b64encode(dk).decode()}


def _verify_password(password):
    rec = _load_auth()
    if rec is None:
        return False
    salt = base64.b64decode(rec["salt"])
    dk = hashlib.scrypt(password.encode(), salt=salt,
                        n=rec["n"], r=rec["r"], p=rec["p"], dklen=32)
    return secrets.compare_digest(base64.b64encode(dk).decode(), rec["hash"])


def _set_password(password):
    atomic_write_text(AUTH_FILE, json.dumps(_hash_password(password)), mode=0o600)


def _new_session():
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        now = time.time()
        for t in [t for t, exp in _sessions.items() if exp < now]:
            del _sessions[t]
        _sessions[token] = now + SESSION_TTL
    return token


def _session_valid(token):
    if not token:
        return False
    with _sessions_lock:
        exp = _sessions.get(token)
        if exp is None:
            return False
        if exp < time.time():
            del _sessions[token]
            return False
        return True


def _drop_session(token):
    with _sessions_lock:
        _sessions.pop(token, None)


def _login_failed(key):
    """Record a failed login; return the delay to impose (seconds)."""
    with _login_lock:
        n = _login_fails.get(key, 0) + 1
        _login_fails[key] = n
    return min(2 ** n, 30)


def _login_succeeded(key):
    with _login_lock:
        _login_fails.pop(key, None)


_PAGE_CSS = """
  :root { --bg:#ffffff; --line:#e7e7e9; --text:#111113; --sub:#5f5f64;
          --faint:#8e8e93; --ghost:#b9b9bf; --danger:#b3554d; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font-family:-apple-system, BlinkMacSystemFont, "Segoe UI", Inter,
                     Helvetica, Arial, sans-serif;
         -webkit-font-smoothing:antialiased; }
  .wrap { max-width:384px; margin:11vh auto 48px; padding:34px 32px 30px;
          background:#fff; border:1px solid var(--line); border-radius:20px;
          box-shadow:0 1px 2px rgba(0,0,0,.03), 0 16px 44px rgba(0,0,0,.06); }
  h1 { font-size:23px; font-weight:700; letter-spacing:-.01em; margin:0; }
  .sub { color:var(--faint); font-size:13px; margin-top:6px; }
  form { margin-top:26px; }
  label { display:block; font-size:13px; font-weight:500;
          color:var(--text); margin:18px 0 7px; }
  input { width:100%; padding:11px 13px; font-size:15px; color:var(--text);
          background:#fff; border:1px solid var(--line); border-radius:10px;
          outline:none; transition:border-color .15s ease, box-shadow .15s ease; }
  input:focus { border-color:#b9b9c0; box-shadow:0 0 0 3px rgba(0,0,0,.05); }
  button { margin-top:26px; width:100%; padding:12px; font-size:14.5px;
           font-weight:500; background:#111113; color:#fff; border:0;
           border-radius:999px; cursor:pointer; transition:background .15s ease; }
  button:hover { background:#2c2c2f; }
  .err { color:var(--danger); font-size:13px; margin-top:14px; min-height:18px; }
  .note { color:var(--sub); font-size:13px; line-height:1.55; margin-top:18px; }
  @media (max-width:480px) {
    .wrap { margin:6vh 16px 32px; padding:28px 22px 24px; }
  }
"""


def _login_page(error=""):
    name, label = _display()
    err = ('<div class="err">%s</div>' % error) if error else \
          '<div class="err"></div>'
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s — sign in</title><link rel="icon" type="image/png" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAPHUlEQVR4nK06a5BcVZnfd+69/Z7poeeZyTCMSWkSpZYoBsUtIawrEkRRFOJSGKR2WSj/bLEqxoDo6uLWKtRSLqxFiYHFRykPBUtB9NcKIQlitnCpTSAblISYyXRPzyPTM9P33nM+f5zHPffR05O4p5Ke+zjnfO/nuTh+znoAICIAAAAEAAJAAEQAAEQgMm/lhOgmNRAAGAIhABEQEKDeBwGASFDWagLUEA0sIjCg0HolfxGQgADAtWfoawvFFLwVsFe0CwKMT0VERBKCMrEHAAkx+VZjT0BAiCh5Z1CV01lsvrCotp+n4CIlL2LTLaGpi8Rth4EESLHlFrpkERVdKAJIEAkhgEiIJLoIyDD2gIAQVj8yeY+A8lciHU1OLiYDS6pOYrhqkkaJlDyTExERBBECAgKSUUq5bGWSYiaEaH4jYyNFjdwytrbTpggMEABcIlL2YgglwLg+IiIRKaaBvCSwzGYFtbAtz6aBiBQBFrvkJJsdcjEiAgFhjK9ynZsWLqUUNVLo6Emk1goeqWubFxHS2v5ID/WCy2Ux1AjTgpAuDQiAKSrVrZsEdZojoTwdFYnAdqcWYlKwWnP1/8iBaY6YZQKl3kmtkBJI7NoNSxUr0hhn2I5GWlsYJdQNZcQAFMqcZKBgBAJjqMfYZMFxOwCNjSRfpUdO+9aID0QpZmd6UBMWDQhpmsAAKSmN2GbGBlB7KiSguC6m16DGhIjQcNbIJxYM08iiWR6JlMiGiBQpdybexlUqbiC6iLblKd9gBjPuMo0HSGea8FhqChEJ7f4REREZY3KpEEKQULRj5KClm7d9ls0d1ORJsRmQrg4pmrVpokntosMNSYwUCFLuhTHGOQcAxlgQBI7jFAoFz/MAgHPu+/7i0pLfbjuOUywWXdcVgoiEEoh2OwiIRFL7mbJ6QG0YyDDysxrjmBdCQAQScV5LF4kEqBkmEynSysAcFoZhq9UqFIuu67aXl88999yxsbWCc8n5XM7L5XKe57Vai8ePHz948FC9Xi+VSqVSiXNuuMY0U9BSQUHEELUiKMmTjfDY2W9KsNwkjBjXWrBMDRHl1kTUarUG+vvfdu7barXas889d+rUQqlUCoIgDAIhBAEwRM/zqtXeNWtGN23a+KaJiZmZmWd++auXX365Wq3mcrkwDDMcISlcDfaockVBmrtJAiiVE7KU29bhHx3HWWi1HOZs3XrRQH//wUOHDv/fER6GzHE454joMGZSSCIKwzAIgiAIent7L7zw3Vd88PKZ2dn77vvWiROTtf6aCEOVuiu5a5eLClf5hgiEVhEVHNeOTayQCNgEyN2kv3Y9d6Y5s2HDW7Zt2/bSSy/t3befh2EhXzCJFKWWg7bmkPOFUwuu62zffvUntl/z7Qd2P/LoYyNDQyRzSlOJEIh0hh2vTAAR145NQOdULIaB9qOO4zQa05dfftkFF2x58MGHjh//Y09vL8isM75csy+2BxA4DgOARqMxMTFx77/f87vf/c/OXbf39/czFV4VruYK7Nhs9gFggLh27QRg7DWaUirLm7uuOzVV37Hjuk0bN3z1n7/GGCsUi2EYGlwTNZd8ng6XBOC57uLiYnu5/fB/7l722zfccGOtr8/Yr9Ak2NkEWXmAdIwskWbHIohJvDRnXdet1+vXXvuJLVvO/+IdX87n84VCgYchWJzWRagCT5HkkiMIw0KhUOnp2X7tdeVSafcD9zeaTcYYEQkSYEKcTH5MzLYEQQhMkSiUdzJJAup4KP8KImRsZnb2Pe+58KqPXvn5nbeVKxXl+5XV6X+WAFSMtxmvfIs0bApDDgi1Wu1vrt2xYeOGO+64bXLqpOOqKsVoi7CrXIioQQAcWztBAAKIARKqDARU3RKTjhACEX/w/Ye/sOv2gwdf6a1UwihmKPuSgZWspE2VQBbzdFVusmvwHGdxebl/oLbn2f+6bsen9uzZ21ft5SE3MdguBkyQVmYggIQyLVmNKopBRw154ThOY3r6Cztv3fP83t+8eKDaV+VCuzOKQqORI8a0UmumzDRlMqjjLCJwzsvl0h/+8Po/feWr37znbtd1SBACOIBM1goImZUnmvKAiASRUCUioi7TAFFG34VW6/x3vP1d777g3vu+NTQ0GASBVTSp3NNEPc03LQEbrCpfkQECgQAFkAfh0ODgd3Y/1FpcvPmmG+vTDcdVmbJkKsMoe7T3Y6jds1EEQUIaoNEPxtipU6c+/embf/azp6anm67r2mkpqJQostXoOWLMQauMTRsNACNjaNKl4Ne/fvfNN91YrVYDHoL2MIQgjCQtD4FSniomxymTXgwJEHCp3V6/bt3bN29+9NHH+/qqPORxgcrVijuY5f71REzose3BueDVvuovnvllEARXfvhDc3NzzGEmlhEY648NBgpRYikBMQAAQobzc/OXXvr+148ePfLa73O5nJB9EuNuUPtlirA3NJimgc0eVXyB7FehDBQA6DhOq9X6+VNPf/xjV4VhaNQ7XkfHGM1AABBwIK5rAURkelOZcwohLtl60Z49z5utpOmrazmIOMlf0g+IhAAA1XMSBIKAQBqYACF1NYo2RIKLYqH41NPPvPWtm4aGhnzfT4elxC2T7EimbPIvAiAILqrV3nXr1h048N+FYiGLERmMIZMLEOgcXCXk2iMBgmpSSP4LACKRL+QP/u9BANi0ccPy8jIiWxEUsHSUtBFERD8IRkdHy+Xy60eP5XO51RCQ2A9NPSWdRESaskslTyBO5Lru9MxMo9HYuHFDu+136zcAy3xv6TeGYTA0NEhE8/PzjuOkC8gu6Ev8iAiA2/oQn2MGIvrt9uTk5Pj4uBC8OwGd8lBDAxeiUi7LslBb25mMVM9VY5y4RSSiubn5vr6q9HUrgiSXiLjaSHVLzHxlo0SMse69lzMdmeiFYcCQERDhyo3khInEUgA1GOLS0lI+l/M87/QNIAVwddPy+UJrsSW6T7TOB0j22OMcIWlV0818vtDXVw15d6VceXRlABEx5px1Vt/UVJ0h68qyLk4KADzPOzE5yTkfP/vswO/uFv7MIYQoFguDg4NHjrzmeRm958ToQoCUQKPRODF5YvPm89rtNmPdaT7jgYhBEIwMD/f09Bw8dKhQ6B52umMjG1X7971wydaLhViNWp75QMSlpaXzzvuLxnTjyJHX8rkcrQgRAZjMFtSvGVYCI4QoFotPPvnTzZs3j46O+r6/eh3KSIQ6zyQhEGBpcekDl77/179+brHVkuVlhFLWhoxkM8NyngAEGKWnQohKpbJ3//56vX7VR6+cnZ1VJZ+9aRwXc4F6HxIqBHciQPbwgjAcHh5655bzH3nksZ6eHlmvklAL5UUiAjJEQMaQmZzCTng1lYyFIb///m/ffNPf53K5SJHUUVccraSVE4A6Jkw4uAQNruvMNJvbr7n61VcPHzhwoFwuk2GBybox2UvOyIWkQ7UfcM5rtdrD3/0eEf3d395Qr9dd12qqqu6b5A7Zz2V1pEHG+zTm2oT8kPf09l6z/ep77vlmqVQSgsu38oBMd0a1KDQglq36UnDymRAAwBC5oM/dunPXrp0jI8Ptdls1/IDkuWM8iEe8MFqEaWXT7AIQnudOnjz5j7f8w759+/fte6Gnp0d2yTp5Ic1isg+6VXZvDIWEMGRwIc46q+/pXzzzxBM/fejB70xPNx3HiRVUqrcd7yUyFnG6Q6cMkbmu12zObL34oi1b3nnnnf8yODjASUjFXinsEMlUIiq/bdu1qwdJSRgEAwMDt9zymXKpdPdd//rG0aOe66LMltRkIhD6Xj9deQjBGFs41RoYGPj8rZ/dufO2MAwZY7HVIroxCoJyDhcMIixjOpDKAYmIEKBQKFz5kY/99fsuue32XceOvs4cR3eCVLcq/tvpn8z/yXXd1sJCqVT82p1fuevufzt06FClUuY8NBMi1LW8TMdOqrAlYorsSSKbFB+SEDyfy/u+/4HLrrjig9vuuusbU1NTQRBYNm3kGTfotOIgOI4z3WyOjo5++UtffOCB3c8++1ytVgsDHtVslodBY0Woe1WMgckL5AuIqWuiX6pqwTAMC4XC8vLyZds+NDIy8qMffr9arZ6cOgkIjpSGWdQh9ZTnUe22Pzc3976/uuSGT11/733/sX//CwMD/UEYQDymEqjDoZh3NvJgiCOj4zIMxviXOUg1DwnIcRgXojndvH7HJ6/ZfvUTTzz52OM/mZudK1fK+VyOMVm4xyQgaeOct9ttIcTExMTFF783DMLHf/wT3/fL5XIYBuqTAmu+Zi7Kr1gSn50AxgjoliJQ7PsIqQP1xvSakZHrd1x3zsQ5v3nhxef37j127I1222cMGWPyZNKYouOwSqUyPj7+5jev9zzvxRd/+8orr/b29iKiEEI7WyB9TBOHDvpcVPNSdrWG15ytDOs08mQy1DqO4/v+3Nz82Njai977l+vWrw8C/8QfJ6fq9ZmZ2aWlJcG563n5fK6np6dSKReLpbm5ucOHDx879obrusViUZ7zgdER+5ixU4NMI8AAcXhk7HSRTgyp077vLywseJ43PDy8Zs1IrVbL53MAILgIedhqLc7PzzebzZmZ2eXldi6Xy+dzlntRWqMgaf3DmMAzY8hpELAicUSSDADw/SAIfHlmDIDSHhCBMea6ruu6jDErLY+hbrgkT6sSSGfQgOjKvf78OouIJNKOw1y3mN7QeHRNW+xl8jILoYy0whx0Z9uN3tGynlWNM2dKRz3tOKyiPos+AH0IkQkuMznTjfXVIxHLFE6z77FiSWkfEtvxPHofMzt5FT1Z9YhHzayF1qeMiZ1dJTXqsDh22qViSiYSpIO/XGKf+CZ2U9jK+Ygk+9WIIE8xKKXPGgf1jYZMefR7V1m9hp151mv4lIm6fq3BIQDJVrM6PgKNkLB5oetRiA5yklDlltEqHSiEPHlBGQrUQ1XyERGYcwprI7Yi9jZgEyrVAQwRAZgPR1HL2yxhuh9omoJorEJOsBXM0mT5R3eOCJAhaC1D9cmDqkCjs5b4XqBfJR6q56RSRKWlIkZSRC1qzNJ8UR94qDfmczqw8HHNKTxxinakSE/RttGUlM2hjo09WGstjQfQpSCmdkg8tG3a8Ii0ndmuI+uzS4qhlYV2akWHCckvPU6/N9x1yUpFp1KS/484vRpUVj9sbP4EtPZKZN6zg+EAAAAASUVORK5CYII="><style>%s</style></head>
<body><div class="wrap">
<h1>%s</h1>
<div class="sub">%s</div>
<form method="post" action="/login">
<label for="pw">Password</label>
<input id="pw" name="password" type="password" autocomplete="current-password" autofocus>
%s
<button type="submit">Sign in</button>
</form>
</div></body></html>""" % (name, _PAGE_CSS, name, label, err)


def _setup_page(error=""):
    name, label = _display()
    err = ('<div class="err">%s</div>' % error) if error else \
          '<div class="err"></div>'
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s — set password</title><link rel="icon" type="image/png" href="data:image/png;base64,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"><style>%s</style></head>
<body><div class="wrap">
<h1>%s</h1>
<div class="sub">%s · one-time setup</div>
<form method="post" action="/setup">
<label for="pw">Choose a password</label>
<input id="pw" name="password" type="password" autocomplete="new-password" autofocus>
<label for="pw2">Repeat it</label>
<input id="pw2" name="confirm" type="password" autocomplete="new-password">
%s
<button type="submit">Set password</button>
</form>
<p class="note">This page exists only until a password is set, and only
on this private address (this machine itself, or Tailscale). Afterwards,
sign in with the password.</p>
</div></body></html>""" % (name, _PAGE_CSS, name, label, err)


# -------------------------------------------------------------- agent ----

def frontier_enabled():
    """Frontier counts as configured when the API key is available:
    the OPENAI_API_KEY environment variable, or the key file named in
    config (frontier.api_key_file, default .openai-key)."""
    if os.environ.get(FRONTIER_ENV):
        return True
    try:
        with open(str(config_path(ROOT)), encoding="utf-8") as f:
            fcfg = json.load(f).get("brains", {}).get("frontier", {})
    except Exception:
        return False
    return bool(brains.load_api_key(fcfg))


def machine_stats():
    try:
        load = list(os.getloadavg())
    except (AttributeError, OSError):  # Windows has no getloadavg
        load = None
    stats = {"load": load, "gpu": None}
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=utilization.gpu,memory.used,temperature.gpu",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=6,
        ).stdout.strip()
        if out:
            stats["gpu"] = out
    except Exception:
        pass
    return stats


from run_pool import RunPool, valid_tag

class RunManager(RunPool):
    def __init__(self):
        super().__init__(ROOT, attachment_store.public_files, frontier_enabled)


RUNS = RunManager()


def history(limit=None,trash=False):
    import chat_history
    return chat_history.history(ROOT,attachment_store.public_files,_load_projects()['assign'],limit,trash=trash)


# ---------------------------------------------------------- projects ----
# Project folders organise the task history (Codex-style). The store is
# a small JSON file in the agent dir, per machine:
#   {"projects": [{"id", "name", "created"}], "assign": {stamp: id}}
# Deleting a folder only unfiles its tasks; tasks are never deleted.

PROJECTS_FILE = os.path.join(ROOT, "projects.json")
PROJECT_NAME_MAX = 60
_projects_lock = threading.Lock()


def _load_projects():
    try:
        with open(PROJECTS_FILE, encoding="utf-8") as f:
            store = json.load(f)
        if not isinstance(store, dict):
            raise ValueError("bad store")
        projects = store.get("projects") or []
        assign = store.get("assign") or {}
        if not isinstance(projects, list) or not isinstance(assign, dict):
            raise ValueError("bad store")
        return {"projects": projects, "assign": assign}
    except (OSError, ValueError):
        return {"projects": [], "assign": {}}


def _save_projects(store):
    atomic_write_text(PROJECTS_FILE, json.dumps(store))


def _clean_project_name(raw):
    name = str(raw or "").strip()
    if not name:
        return None
    return name if len(name)<=PROJECT_NAME_MAX else None


def projects_create(name,description="",chat_stamp=None):
    name = _clean_project_name(name)
    if not name:
        return {"ok":False,"error":"Use a project name between 1 and 60 characters."}
    description=str(description or "").strip()
    if len(description)>500:return {"ok":False,"error":"Keep the description within 500 characters."}
    with _projects_lock:
        store = _load_projects()
        origin=None
        if chat_stamp:
            import chat_history
            record=chat_history.parent_record(ROOT,chat_stamp)
            if not record:return {"ok":False,"error":"That chat is unavailable. No project was created."}
            origin=record['info']['origin_id']
        if any(p.get("name", "").casefold()==name.casefold() for p in store["projects"]):return {"ok":False,"error":"A project with that name already exists."}
        proj = {"id": "p" + secrets.token_hex(6), "name": name,
                "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),"description":description}
        store["projects"].append(proj)
        if origin:store['assign'][origin]=proj['id']
        _save_projects(store)
    return {"ok": True, "project": proj}


def projects_rename(pid, name,description=None):
    name = _clean_project_name(name)
    if not name:
        return {"ok":False,"error":"Use a project name between 1 and 60 characters."}
    if description is not None and len(str(description).strip())>500:return {"ok":False,"error":"Keep the description within 500 characters."}
    with _projects_lock:
        store = _load_projects()
        if any(p.get("id")!=pid and p.get("name", "").casefold()==name.casefold() for p in store["projects"]):return {"ok":False,"error":"A project with that name already exists."}
        for proj in store["projects"]:
            if proj.get("id") == pid:
                proj["name"] = name
                if description is not None:proj["description"]=str(description).strip()
                _save_projects(store)
                return {"ok": True, "project": proj}
    return {"ok": False, "error": "no such project"}


def projects_delete(pid):
    with _projects_lock:
        store = _load_projects()
        kept = [p for p in store["projects"] if p.get("id") != pid]
        if len(kept) == len(store["projects"]):
            return {"ok": False, "error": "no such project"}
        store["projects"] = kept
        store["assign"] = {s: p for s, p in store["assign"].items()
                           if p != pid}
        _save_projects(store)
    return {"ok": True}


def history_move(stamp, pid):
    stamp = str(stamp or "")
    if not stamp:
        return {"ok": False, "error": "no task given"}
    with _projects_lock:
        store = _load_projects()
        if pid is None:
            store["assign"].pop(stamp, None)
        elif any(p.get("id") == pid for p in store["projects"]):
            store["assign"][stamp] = pid
        else:
            return {"ok": False, "error": "no such project"}
        _save_projects(store)
    return {"ok": True}


# ------------------------------------------------------------ avatar -----
# One profile picture per machine, stored as avatar.<ext> in the agent
# dir. The format is sniffed from magic bytes; the file name and the
# client's claimed type are never trusted.

AVATAR_MAX = 2_500_000  # ~2.5 MB upload cap
AVATAR_TYPES = {"png": "image/png", "jpg": "image/jpeg",
                "gif": "image/gif", "webp": "image/webp"}


def _sniff_image(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _avatar_file():
    """(path, ext) of the stored profile picture, or (None, None)."""
    for ext in AVATAR_TYPES:
        path = os.path.join(ROOT, "avatar." + ext)
        if os.path.isfile(path):
            return path, ext
    return None, None


def _store_avatar(data):
    ext = _sniff_image(data)
    if ext is None:
        return {"ok": False,
                "error": "that file is not a PNG, JPEG, GIF or WebP image"}
    atomic_write_bytes(os.path.join(ROOT, "avatar." + ext), data)
    for old in AVATAR_TYPES:
        if old == ext:
            continue
        try:
            os.remove(os.path.join(ROOT, "avatar." + old))
        except OSError:
            pass
    return {"ok": True, "ext": ext}


# -------------------------------------------------------------- http -----

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep the console quiet
        pass

    # -- helpers --------------------------------------------------------

    def _send(self, code, body, ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location, headers=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()

    def _host_name(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return host.split(":")[0].strip("[]")

    def _is_private(self):
        return self._host_name() in PRIVATE_HOSTS

    def _is_secure(self):
        # Funnel/Serve terminate TLS and proxy in plain HTTP; the public
        # hostname (.ts.net) or an explicit forwarded proto means HTTPS.
        if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
            return True
        return self._host_name().endswith(".ts.net")

    def _client_key(self):
        xff = self.headers.get("X-Forwarded-For") or ""
        if xff:
            return xff.split(",")[0].strip()
        return self.client_address[0]

    def _cookie_token(self):
        raw = self.headers.get("Cookie") or ""
        try:
            jar = SimpleCookie(raw)
            if SESSION_COOKIE in jar:
                return jar[SESSION_COOKIE].value
        except Exception:
            pass
        return None

    def _authed(self):
        return password_is_set() and _session_valid(self._cookie_token())

    def _session_cookie(self, token):
        parts = ["%s=%s" % (SESSION_COOKIE, token), "Path=/", "HttpOnly",
                 "SameSite=Lax", "Max-Age=%d" % SESSION_TTL]
        if self._is_secure():
            parts.append("Secure")
        return ("Set-Cookie", "; ".join(parts))

    def _clear_cookie(self):
        parts = ["%s=" % SESSION_COOKIE, "Path=/", "HttpOnly",
                 "SameSite=Lax", "Max-Age=0"]
        if self._is_secure():
            parts.append("Secure")
        return ("Set-Cookie", "; ".join(parts))

    def _form(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        ctype = (self.headers.get("Content-Type") or "")
        if "application/json" in ctype:
            try:
                return json.loads(raw or b"{}")
            except ValueError:
                return {}
        parsed = parse_qs(raw.decode("utf-8", "replace"))
        return {k: v[0] for k, v in parsed.items()}

    # -- auth routes ------------------------------------------------------

    def _do_login(self):
        form = self._form()
        key = self._client_key()
        if password_is_set() and _verify_password(form.get("password") or ""):
            _login_succeeded(key)
            token = _new_session()
            self._redirect("/", headers=[self._session_cookie(token)])
            return
        delay = _login_failed(key)
        time.sleep(delay)  # growing throttle: brute force stays impractical
        self._send(401, _login_page("That password doesn't match."),
                   "text/html; charset=utf-8")

    def _do_setup(self):
        if password_is_set():
            self._send(404, {"error": "not found"})
            return
        if not self._is_private():
            self._send(403, "Setup is only available on the private "
                            "(Tailscale) address.", "text/plain; charset=utf-8")
            return
        form = self._form()
        pw = form.get("password") or ""
        if len(pw) < 8:
            self._send(400, _setup_page("Use at least 8 characters."),
                       "text/html; charset=utf-8")
            return
        if pw != (form.get("confirm") or ""):
            self._send(400, _setup_page("The two passwords don't match."),
                       "text/html; charset=utf-8")
            return
        _set_password(pw)
        self._redirect("/login")

    def _do_logout(self):
        _drop_session(self._cookie_token())
        self._redirect("/login", headers=[self._clear_cookie()])

    def _do_download(self, path):
        # Public on purpose: these are the installers the website links
        # to. No session, but also no directory: the name must match the
        # whitelist byte-for-byte, so other files, subpaths and ".."
        # traversal all land on the same plain 404.
        name = path[len("/download/"):]
        ctype = DOWNLOAD_FILES.get(name)
        if ctype is None:
            self._send(404, {"error": "not found"})
            return
        try:
            f = open(os.path.join(DOWNLOADS_DIR, name), "rb")
        except OSError:
            self._send(404, {"error": "not found"})
            return
        with f:
            size = os.fstat(f.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition",
                             'attachment; filename="%s"' % name)
            self.end_headers()
            while True:
                chunk = f.read(262144)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break

    # -- main routes ------------------------------------------------------

    def do_GET(self):
        if urlsplit(self.path).path == '/api/desktop/health':
            self._send(200, {'application':'Otto','desktop_version':'1.2.0','build':'native-candidate-20261210'})
            return
        path = urlsplit(self.path).path
        if path == "/login":
            if self._authed():
                self._redirect("/")
            else:
                self._send(200, _login_page(), "text/html; charset=utf-8")
            return
        if path == "/setup":
            if password_is_set():
                self._send(404, {"error": "not found"})
            elif not self._is_private():
                self._send(403, "Setup is only available on the private "
                                "(Tailscale) address.",
                           "text/plain; charset=utf-8")
            else:
                self._send(200, _setup_page(), "text/html; charset=utf-8")
            return
        if path == "/logout":
            self._do_logout()
            return
        if path.startswith("/download/"):
            self._do_download(path)
            return
        # Everything below requires a set password + valid session.
        if not password_is_set():
            # First run: private visitors go set a password; the public
            # side only ever sees the login page.
            if self._is_private() and not path.startswith("/api/"):
                self._redirect("/setup")
            elif path.startswith("/api/"):
                self._send(401, {"error": "login required"})
            else:
                self._redirect("/login")
            return
        if not self._authed():
            if path.startswith("/api/"):
                self._send(401, {"error": "login required"})
            else:
                self._redirect("/login")
            return
        if path == "/" or path.startswith("/index"):
            try:
                with open(str(__import__("runtime_paths").asset_path("index.html")), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, {"error": "index.html missing"})
        elif path.startswith('/api/artifacts/'):
            try:
                import artifacts
                f,receipt=artifacts.resolve_artifact(path.removeprefix('/api/artifacts/'))
                self._send(200,f.read_bytes(),'application/pdf' if receipt.get('name')=='document.pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' if receipt.get('name')=='paper.docx' else 'application/vnd.openxmlformats-officedocument.presentationml.presentation',[('Content-Disposition','attachment; filename="'+receipt.get('name','presentation.pptx')+'"'),('Cache-Control','private, no-store'),('X-Content-Type-Options','nosniff')])
            except Exception:self._send(404,{'error':'No verified artifact available'})
        elif path == "/api/voice/status":
            self._send(200, voice_relay.status(ROOT))
        elif path == "/voice.js":
            with open(str(__import__("runtime_paths").asset_path("voice.js")), "rb") as stream:
                self._send(200, stream.read(), "application/javascript; charset=utf-8")
        elif path.startswith("/api/status"):
            with open(str(config_path(ROOT)), encoding="utf-8") as f:
                cfg = json.load(f)
            name, label = _display()
            self._send(200, {
                **brains.backend_status(cfg),
                "agent_name": name,
                "machine_label": label,
                "frontier_enabled": frontier_enabled(),
                "default_model": cfg["brains"]["local"]["model"],
                "local_model_options": model_choices.local_choices(cfg),
                "running": RUNS.running(),
                "run_info": RUNS.info if RUNS.running() else None,
                "active_runs": RUNS.summaries(),
                "machine": machine_stats(),
                "has_avatar": _avatar_file()[0] is not None,
                "pulse_unseen": pulse.unseen_count(),
            })
        elif path.startswith("/api/projects"):
            self._send(200, _load_projects())
        elif path.startswith("/api/avatar"):
            apath, ext = _avatar_file()
            if apath is None:
                self._send(404, {"error": "no profile picture set"})
            else:
                try:
                    with open(apath, "rb") as f:
                        self._send(200, f.read(), AVATAR_TYPES[ext])
                except OSError:
                    self._send(404, {"error": "no profile picture set"})
        elif path.startswith("/api/approvals"):
            pending = [{
                "id": r["id"], "tool": r["tool"],
                "summary": r["summary"], "at": r["at"], "run": r.get("run"),
            } for r in approvals.list_pending()]
            self._send(200, {"pending": pending})
        elif path.startswith("/api/run/poll"):
            since = 0
            if "since=" in self.path:
                try:
                    since = int(self.path.split("since=", 1)[1].split("&")[0])
                except ValueError:
                    since = 0
            run_id=parse_qs(urlsplit(self.path).query).get("id",[None])[0]
            self._send(200, RUNS.poll(since,run_id))
        elif path.startswith("/api/changes"):
            stamp = parse_qs(urlsplit(self.path).query).get(
                "stamp", [""])[0]
            if not changes.valid_stamp(stamp):
                self._send(400, {"error": "bad run id"})
            else:
                self._send(200, {"stamp": stamp,
                                 "changes": changes.run_changes(stamp)})
        elif path == "/api/history/trash":
            self._send(200,history(trash=True))
        elif path.startswith("/api/history"):
            self._send(200, history())
        elif path == "/api/models":
            self._send(200, model_catalog.catalog(refresh=parse_qs(urlsplit(self.path).query).get("refresh")==["1"]))
        elif path == "/api/location":
            self._send(200, location_context.load(ROOT))
        elif path.startswith("/api/spend"):
            with open(str(config_path(ROOT)), encoding="utf-8") as file:
                spend_cfg = json.load(file)
            self._send(200, usage_meter.spend_summary(spend_cfg))
        elif path.startswith("/api/pulse"):
            self._send(200, pulse.panel_data())
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/login":
            self._do_login()
            return
        if path == "/setup":
            self._do_setup()
            return
        if path == "/logout":
            self._do_logout()
            return
        if not self._authed():
            self._send(401, {"error": "login required"})
            return
        if path == "/api/voice/turn":
            origin = self.headers.get("Origin")
            if not origin or urlsplit(origin).scheme not in ("http", "https") or urlsplit(origin).netloc != self.headers.get("Host"):
                self._send(403, {"ok": False, "error": "Send voice from Otto's own window."}); return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= voice_relay.MAX_BODY:
                    self.close_connection = True
                    self._send(413, {"ok": False, "error": "Recording exceeds the limit."}); return
                body = json.loads(self.rfile.read(size))
            except (ValueError, TypeError):
                self._send(400, {"ok": False, "error": "Invalid recording."}); return
            result = voice_relay.turn(ROOT, body)
            self._send(200 if result.get("ok") else 400, result); return
        if path == "/api/attachments":
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                self._send(403, {"ok": False, "error": "Upload from Otto's own window."})
                return
            try:
                raw_length = self.headers.get("Content-Length")
                if raw_length is None:
                    raise ValueError("The file size is missing.")
                length = int(raw_length)
                if length < 0 or length > attachment_store.MAX_FILE:
                    self.close_connection = True
                    self._send(413, {"ok": False, "error": "Each file must be 20 MB or smaller."})
                    return
                name = parse_qs(urlsplit(self.path).query).get("name", ["attachment"])[0]
                info = attachment_store.store_stream(self.rfile, length, name)
                self._send(200, {"ok": True, "attachment": info})
            except (ValueError, OSError):
                self._send(400, {"ok": False, "error": "Could not attach the file. Try again."})
            return
        if path == "/api/avatar":
            # Raw image bytes, not JSON -- read before the JSON parse.
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                self._send(400, {"ok": False, "error": "empty upload"})
            elif length > AVATAR_MAX:
                self._send(413, {"ok": False,
                                 "error": "image too large (max ~2.5 MB)"})
            else:
                res = _store_avatar(self.rfile.read(length))
                self._send(200 if res.get("ok") else 400, res)
            return
        if path in {"/api/history/delete","/api/history/restore"}:
            origin=self.headers.get("Origin")
            if origin and urlsplit(origin).netloc!=self.headers.get("Host"):
                self._send(403,{"ok":False,"error":"Use Otto’s own window to manage chats."});return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        if path == "/api/models/test":
            origin=self.headers.get("Origin")
            if origin and urlsplit(origin).netloc!=self.headers.get("Host"):
                self._send(403,{"ok":False,"error":"Test models from Otto’s own window."});return
            result=model_catalog.probe(body.get("selection")) if isinstance(body,dict) else {"ok":False,"error":"Invalid model selection."}
            self._send(200 if result.get("ok") else 400,result)
        elif path == "/api/location":
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                self._send(403, {"ok":False,"error":"Change location from Otto’s own window."})
                return
            try:
                if not isinstance(body, dict): raise ValueError("Invalid location request.")
                self._send(200, location_context.save(ROOT, body))
            except (ValueError,OSError) as error:
                self._send(400, {"ok":False,"error":str(error) if isinstance(error,ValueError) else "Could not save location."})
        elif path.startswith("/api/approvals/answer"):
            res = approvals.answer(str(body.get("id") or ""),
                                   str(body.get("decision") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/history/delete":
            res=RUNS.delete_chat(body.get("stamp")) if body.get("confirmed") is True else {"ok":False,"error":"Confirm moving this chat to Trash first."}
            self._send(200 if res.get("ok") else 409,res)
        elif path == "/api/history/restore":
            res=RUNS.restore_chat(body.get("stamp"));self._send(200 if res.get("ok") else 409,res)
        elif path == "/api/projects":
            res = projects_create(body.get("name"),body.get("description", ""),body.get('chat_stamp'))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/projects/rename":
            res = projects_rename(str(body.get("id") or ""),
                                  body.get("name"),body.get("description"))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/projects/delete":
            res = projects_delete(str(body.get("id") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/history/move":
            pid = body.get("project")
            res = history_move(body.get("stamp"),
                               None if pid is None else str(pid))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/changes/revert":
            res = changes.revert_one(str(body.get("stamp") or ""),
                                     str(body.get("id") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/changes/revert-all":
            res = changes.revert_all(str(body.get("stamp") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/changes/review":
            cid = body.get("id")
            res = changes.set_reviewed(
                str(body.get("stamp") or ""),
                None if cid is None else str(cid),
                bool(body.get("reviewed")))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/pulse/watchers":
            res = pulse.watcher_add(body.get("url"), body.get("label"),
                                    body.get("interval_min"))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/pulse/watchers/remove":
            res = pulse.watcher_remove(str(body.get("id") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/pulse/tasks":
            res = pulse.task_add(body.get("title"),
                                 body.get("instruction"),
                                 body.get("anytime"))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/pulse/tasks/cancel":
            res = pulse.task_cancel(str(body.get("id") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/pulse/tasks/remove":
            res = pulse.task_remove(str(body.get("id") or ""))
            self._send(200 if res.get("ok") else 400, res)
        elif path == "/api/pulse/seen":
            self._send(200, pulse.mark_seen())
        elif path.startswith("/api/run/stop"):
            self._send(200, RUNS.stop(body.get("id")))
        elif path.startswith("/api/run"):
            task = (body.get("task") or "").strip()
            brain = body.get("brain") or "auto"
            tag = body.get("tag")
            model = body.get('model')
            if tag == "private" and brain != "local":
                # Private pin wins over a frontier/Auto selection:
                # run local and drop any frontier model override.
                brain = "local"; model = None
            with open(str(config_path(ROOT)), encoding="utf-8") as f:cfg=json.load(f)
            if not task:
                self._send(400, {"ok": False, "error": "empty task"})
            elif brain not in ("auto", "local", "frontier"):
                self._send(400, {"ok": False, "error": "bad brain choice"})
            elif not valid_tag(tag):
                self._send(400, {"ok": False, "error": "bad tag choice"})
            elif not model_choices.valid_override(cfg,brain,model):
                self._send(400,{'ok':False,'error':'Choose a configured Local or Frontier model, or return to the default brain.'})
            else:
                project_id=body.get('project_id') if not body.get('parent_id') else None
                if project_id:
                    with _projects_lock:
                        store=_load_projects()
                        if not any(p.get('id')==project_id for p in store['projects']):
                            self._send(409,{'ok':False,'error':'That project is no longer available. Choose another project.'});return
                        def assign_created(info):
                            store['assign'][info['origin_id']]=project_id
                            _save_projects(store);info['project_id']=project_id
                        res=RUNS.start(task,brain,model,body.get('attachments'),on_created=assign_created,local_source=body.get("local_source"),tag=tag)
                else:
                    options={}
                    if body.get('parent_id'):options['parent_id']=body['parent_id']
                    if body.get('local_source') in ('msi','mac'):options['local_source']=body['local_source']
                    options['tag']=tag
                    res=RUNS.start(task,brain,model,body.get('attachments'),**options)
                self._send(200 if res.get("ok") else 409, res)
        else:
            self._send(404, {"error": "not found"})


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        print("Cannot bind %s:%d -- %s" % (HOST, PORT, e))
        print("Is the GUI already running? Or is Tailscale down?")
        sys.exit(1)
    _name, _label = _display()
    print("%s GUI on http://%s:%d (%s; password lock %s)"
          % (_name, HOST, PORT, _label,
             "set" if password_is_set() else "NOT set"))
    server.serve_forever()
