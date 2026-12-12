"""Sandbox verification for forged tools.

A forged tool earns 'verified' only by passing, inside the sandbox:

1. the static fence scan over its code (fences.scan_code),
2. its generated tests, run as a subprocess in the sandbox,
3. a live smoke call (MCP: initialize + tools/list + one real
   tools/call; module: run({}) under the guard).

The sandbox (see _sandbox_guard/sitecustomize.py) runs the tool with:
- working directory = its workshop folder,
- an environment scrubbed of Otto's secrets (a minimal allowlist;
  proxy variables pass through only when they carry no credentials),
- writes confined to the workshop folder (audit hook),
- network only as declared (declared 'none' == sockets blocked),
- a hard timeout.

Results land in the tool's VERIFICATION.md and in the registry.
"""
import json
import os
import subprocess
import sys
from datetime import datetime

from . import fences
from .registry import ForgeError
from file_io import atomic_write_text

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD_DIR = os.path.join(HERE, "_sandbox_guard")
SMOKE = os.path.join(HERE, "_smoke.py")
MODULERUN = os.path.join(HERE, "_modulerun.py")

TEST_TIMEOUT = 180
SMOKE_TIMEOUT = 120


def scrub_env(workshop, network, guard="driver"):
    """The sandbox environment: an allowlist, never a denylist, so a
    secret Otto gains tomorrow is not leaked by default."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.path.join(workshop, ".home"),
        "TMPDIR": os.path.join(workshop, ".tmp"),
        "LANG": "C.UTF-8",
        "PYTHONPATH": GUARD_DIR,
        "FORGE_SANDBOX_WORKSHOP": workshop,
        "FORGE_SANDBOX_NETWORK": network,
        "FORGE_SANDBOX_GUARD": guard,
    }
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy",
                "https_proxy", "NO_PROXY", "no_proxy"):
        value = os.environ.get(key)
        if value and "@" not in value:
            env[key] = value
    return env


def run_sandboxed(cmd, workshop, network, timeout, guard="driver"):
    os.makedirs(os.path.join(workshop, ".home"), exist_ok=True)
    os.makedirs(os.path.join(workshop, ".tmp"), exist_ok=True)
    env = scrub_env(workshop, network, guard)
    try:
        proc = subprocess.run(cmd, cwd=workshop, env=env,
                              capture_output=True, text=True,
                              timeout=timeout)
        out = (proc.stdout or "") + (proc.stderr or "")
        return {"ok": proc.returncode == 0, "exit": proc.returncode,
                "output": out[-3000:]}
    except subprocess.TimeoutExpired as e:
        out = ""
        if e.output:
            out += e.output.decode("utf-8", "replace") \
                if isinstance(e.output, bytes) else e.output
        if e.stderr:
            out += e.stderr.decode("utf-8", "replace") \
                if isinstance(e.stderr, bytes) else e.stderr
        return {"ok": False, "exit": None,
                "output": (out + "\n[TIMED OUT after %ds]" % timeout)[-3000:]}


def _scan_workshop(workshop, capabilities):
    reasons = []
    scanned = []
    for base, dirs, files in os.walk(workshop):
        if "tests" in dirs and os.path.samefile(base, workshop):
            dirs.remove("tests")   # generated tests legitimately spawn
        dirs[:] = [d for d in dirs
                   if d not in (".home", ".tmp", "__pycache__")]
        for fname in files:
            if fname.endswith(".py"):
                path = os.path.join(base, fname)
                scanned.append(os.path.relpath(path, workshop))
                with open(path, encoding="utf-8") as f:
                    reasons.extend(
                        "%s: %s" % (scanned[-1], r)
                        for r in fences.scan_code(f.read(), capabilities))
    return scanned, reasons


def verify(registry, workshop_root, name):
    if getattr(sys,'frozen',False):
        raise ForgeError('Forge code verification needs a standalone Python environment; no generated code ran in the bundled app.')
    """Run the full verification. Returns the result dict; updates
    the registry status (draft -> verified on pass, verified ->
    draft on fail) and writes VERIFICATION.md either way."""
    entry = registry.get(name)
    if entry is None:
        raise ForgeError("unknown forged tool: %r" % name)
    if entry["status"] not in ("draft", "verified"):
        raise ForgeError(
            "tool %r is %s; verification applies to drafts"
            % (name, entry["status"]))
    workshop = os.path.join(workshop_root, name)
    spec_path = os.path.join(workshop, "spec.json")
    try:
        with open(spec_path, encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError) as e:
        raise ForgeError("cannot read spec.json for %r: %s" % (name, e))
    caps = spec.get("capabilities") or {}
    network = caps.get("network", "none")
    checks = []

    scanned, reasons = _scan_workshop(workshop, caps)
    checks.append({
        "name": "static fence scan (%s)" % ", ".join(scanned),
        "ok": not reasons,
        "detail": "; ".join(reasons) if reasons else "clean"})

    if not reasons:
        tests = run_sandboxed(
            [sys.executable, "-m", "unittest", "discover",
             "-s", os.path.join(workshop, "tests")],
            workshop, network, TEST_TIMEOUT)
        checks.append({"name": "generated tests (sandboxed)",
                       "ok": tests["ok"],
                       "detail": tests["output"].strip()[-1200:]})
        if tests["ok"]:
            if spec["kind"] == "mcp":
                smoke = run_sandboxed([sys.executable, SMOKE, workshop],
                                      workshop, network, SMOKE_TIMEOUT)
                detail = smoke["output"].strip()
                smoke_ok = smoke["ok"]
                try:
                    parsed = json.loads(detail.splitlines()[-1])
                    if parsed.get("call_text"):
                        detail = "smoke call returned: " + \
                            parsed["call_text"][:600]
                    if parsed.get("error"):
                        detail = "smoke error: " + parsed["error"]
                except (ValueError, IndexError):
                    pass
                checks.append({"name": "live smoke call (sandboxed)",
                               "ok": smoke_ok, "detail": detail})
            else:
                smoke = run_sandboxed(
                    [sys.executable, MODULERUN, workshop],
                    workshop, network, SMOKE_TIMEOUT, guard="full")
                checks.append({"name": "module run({}) (sandboxed)",
                               "ok": smoke["ok"],
                               "detail": smoke["output"].strip()[-1200:]})

    ok = all(c["ok"] for c in checks)
    record = {"at": datetime.now().isoformat(timespec="seconds"),
              "ok": ok, "checks": checks}
    _write_report(workshop, spec, record)
    if ok:
        if entry["status"] == "draft":
            registry.set_status(name, "verified")
        registry.update(name, verification=record)
    else:
        if entry["status"] == "verified":
            registry.set_status(name, "draft")
        registry.update(name, verification=record)
    return record


def _write_report(workshop, spec, record):
    lines = ["# Verification: %s" % spec["name"], "",
             "At: %s" % record["at"],
             "Verdict: %s" % ("PASS" if record["ok"] else "FAIL"), ""]
    for check in record["checks"]:
        lines.append("## %s -- %s"
                     % (check["name"], "PASS" if check["ok"] else "FAIL"))
        lines.append("")
        lines.append("```")
        lines.append(check["detail"] or "")
        lines.append("```")
        lines.append("")
    atomic_write_text(os.path.join(workshop, "VERIFICATION.md"),
                      "\n".join(lines))
