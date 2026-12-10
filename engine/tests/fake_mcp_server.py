#!/usr/bin/env python3
"""A tiny fake MCP server (stdio, newline-delimited JSON-RPC) for tests.

Tools:
- echo {text}      -> returns the text
- add {a, b}       -> returns the sum as text
- boom {}          -> returns an isError result
- leak {}          -> returns an error containing the FAKE_MCP_SECRET env
                      value (to prove the client redacts it)
- die {}           -> exits the process immediately (mid-run death)

Usage: python3 fake_mcp_server.py
"""
import json
import os
import sys

TOOLS = [
    {"name": "echo", "description": "Echo back the given text.",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "add", "description": "Add two numbers.",
     "inputSchema": {"type": "object",
                     "properties": {"a": {"type": "number"},
                                    "b": {"type": "number"}},
                     "required": ["a", "b"]}},
    {"name": "boom", "description": "Always reports an error.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "leak", "description": "Error text contains a secret.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "die", "description": "Kill the server process.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def result(mid, payload):
    return {"jsonrpc": "2.0", "id": mid, "result": payload}


def text_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}],
            "isError": is_error}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            out = result(mid, {"protocolVersion": "2024-11-05",
                               "capabilities": {},
                               "serverInfo": {"name": "fake", "version": "0"}})
        elif method == "tools/list":
            out = result(mid, {"tools": TOOLS})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "echo":
                out = result(mid, text_result(str(args.get("text", ""))))
            elif name == "add":
                out = result(mid, text_result(str(args.get("a", 0)
                                                  + args.get("b", 0))))
            elif name == "boom":
                out = result(mid, text_result("it broke", is_error=True))
            elif name == "leak":
                out = {"jsonrpc": "2.0", "id": mid,
                       "error": {"code": -32000,
                                 "message": "token is %s"
                                            % os.environ.get(
                                                "FAKE_MCP_SECRET", "")}}
            elif name == "die":
                sys.stdout.flush()
                os._exit(3)
            else:
                out = {"jsonrpc": "2.0", "id": mid,
                       "error": {"code": -32602,
                                 "message": "unknown tool %s" % name}}
        elif mid is None:
            continue  # notification: nothing to answer
        else:
            out = {"jsonrpc": "2.0", "id": mid,
                   "error": {"code": -32601,
                             "message": "unknown method %s" % method}}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
