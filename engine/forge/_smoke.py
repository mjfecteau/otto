#!/usr/bin/env python3
"""Forge sandbox smoke client (driver).

Usage: python3 _smoke.py <workshop_dir>

Reads spec.json in the workshop, spawns the MCP server with the
sandbox guard in 'full' mode, then performs initialize, tools/list
and the spec's smoke tools/call. Prints one JSON summary line:
{"ok": bool, "tools": [...], "call_text": "...", "error": ...}.
Exit code 0 iff ok. Runs with the scrubbed sandbox environment; the
server inherits it (plus the guard in full mode).
"""
import json
import os
import subprocess
import sys


def main():
    workshop = sys.argv[1]
    with open(os.path.join(workshop, "spec.json"), encoding="utf-8") as f:
        spec = json.load(f)
    smoke = spec.get("smoke") or {}
    tool = smoke.get("tool")
    args = smoke.get("args") or {}
    env = dict(os.environ)
    env["FORGE_SANDBOX_GUARD"] = "full"
    proc = subprocess.Popen(
        [sys.executable, os.path.join(workshop, "server.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, cwd=workshop, env=env)
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "forge-smoke",
                                   "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list",
         "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": tool, "arguments": args}},
    ]
    blob = "".join(json.dumps(m) + "\n" for m in messages)
    try:
        out, err = proc.communicate(blob, timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        print(json.dumps({"ok": False,
                          "error": "server timed out in smoke test"}))
        return 1
    by_id = {}
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("id") is not None:
            by_id[msg["id"]] = msg
    summary = {"ok": False, "tools": [], "call_text": "",
               "error": None}
    if 2 in by_id and "result" in by_id[2]:
        summary["tools"] = [t.get("name") for t in
                            by_id[2]["result"].get("tools") or []]
    if 3 not in by_id:
        summary["error"] = ("no reply to the smoke tools/call; "
                            "server stderr tail: "
                            + (err or "")[-400:])
        print(json.dumps(summary))
        return 1
    result = by_id[3].get("result") or {}
    text = "".join(b.get("text", "")
                   for b in result.get("content") or []
                   if isinstance(b, dict))
    summary["call_text"] = text
    if result.get("isError"):
        summary["error"] = "smoke call returned isError: " + text[:400]
        print(json.dumps(summary))
        return 1
    if tool not in summary["tools"]:
        summary["error"] = ("smoke tool %r not in tools/list: %r"
                            % (tool, summary["tools"]))
        print(json.dumps(summary))
        return 1
    if not text.strip():
        summary["error"] = "smoke call returned empty text"
        print(json.dumps(summary))
        return 1
    summary["ok"] = True
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
