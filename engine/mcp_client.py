"""Minimal MCP (Model Context Protocol) client for Otto — stdlib only.

Otto's loop already works by calling tools. This module connects Otto to
MCP servers (stdio and streamable-HTTP transports) and offers their
tools to the loop next to
the native ones, namespaced as ``<server>__<tool>``.

Design rules, mirroring the rest of Otto:
- No third-party dependencies: the client speaks JSON-RPC 2.0 over the
  server's stdin/stdout, which is all the MCP stdio transport is.
- A server that fails to start, or dies mid-run, is an ordinary tool
  error the loop can recover from — never a crashed run. One automatic
  respawn is attempted per call failure; if that fails, the error is
  returned and later calls may try again.
- Secrets placed in a server's ``env`` config are never logged and are
  redacted out of any error text that could contain them.
- Approval: whether a server's tools pause at Matthew's approval gate
  is a per-server config choice (``require_approval``, default True —
  an MCP server is third-party code and its tools are consequential
  until Matthew decides otherwise for that server).

Config (config.json):

    "mcp_servers": {
      "files": {"command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem",
                         "/some/dir"],
                "env": {}, "require_approval": false},
      "somehost": {"url": "https://mcp.example.com",
                   "require_approval": false,
                   "tool_require_approval": {"costly_tool": true}}
    }

A server spec with a ``url`` instead of a ``command`` is a remote
server, spoken to over the streamable-HTTP transport; namespacing,
the error contract and approval semantics are unchanged.
``tool_require_approval`` overrides the server-wide approval default
for individual tools (a remote server whose one costly tool must
stay gated while its read-only tools run free, say).
"""
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request

PROTOCOL_VERSION = "2024-11-05"
CLIENT_INFO = {"name": "otto", "version": "1.0"}
START_TIMEOUT = 60
CALL_TIMEOUT = 120
HTTP_PROTOCOL_VERSION = "2025-03-26"
# Remote MCP hosts are often Cloudflare-fronted, and Cloudflare
# refuses the stdlib client default user-agent signature outright
# (Error 1010), so remote servers are spoken to as a browser
# unless a spec overrides ``user_agent``.
DEFAULT_HTTP_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


class MCPError(Exception):
    pass


def _redact(text, secrets):
    out = str(text)
    for value in secrets:
        if value and len(value) >= 4:
            out = out.replace(value, "***")
    return out


class MCPServer:
    """One MCP server subprocess and its JSON-RPC conversation."""

    def __init__(self, name, spec):
        self.name = name
        self.spec = spec or {}
        self.command = self.spec.get("command", "")
        self.args = [str(a) for a in self.spec.get("args", [])]
        self.env = {str(k): str(v)
                    for k, v in (self.spec.get("env") or {}).items()}
        self.require_approval = bool(self.spec.get("require_approval", True))
        self.start_timeout = float(self.spec.get("start_timeout",
                                                 START_TIMEOUT))
        self.proc = None
        self.tools = []            # raw MCP tool dicts from tools/list
        self.error = None          # last start/call error (redacted)
        self._next_id = 0
        self._pending = {}         # id -> (event, box)
        self._lock = threading.Lock()
        self._stderr_tail = []
        self._reader = None
        self._stderr_thread = None

    # -- process plumbing ----------------------------------------------------
    def _secrets(self):
        return list(self.env.values())

    def _spawn(self):
        env = dict(os.environ)
        env.update(self.env)
        try:
            self.proc = subprocess.Popen(
                [self.command] + self.args,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, bufsize=1,
                cwd=self.spec.get("cwd") or None, env=env)
        except OSError as e:
            raise MCPError("could not start server '%s' (%s): %s"
                           % (self.name, self.command,
                              _redact(e, self._secrets())))
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._stderr_thread = threading.Thread(target=self._drain_stderr,
                                               daemon=True)
        self._stderr_thread.start()

    def _drain_stderr(self):
        try:
            for line in self.proc.stderr:
                self._stderr_tail.append(line.rstrip())
                del self._stderr_tail[:-20]
        except Exception:
            pass

    def _read_loop(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                mid = msg.get("id")
                if mid is not None and ("result" in msg or "error" in msg):
                    with self._lock:
                        slot = self._pending.pop(mid, None)
                    if slot is not None:
                        event, box = slot
                        box["msg"] = msg
                        event.set()
                # Server->client requests/notifications are not needed by
                # Otto's client subset and are ignored by design.
        except Exception:
            pass
        finally:
            # Process exited: fail everything still waiting.
            with self._lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for event, box in pending:
                box["msg"] = {"error": {"message": "server exited"}}
                event.set()

    def _request(self, method, params=None, timeout=CALL_TIMEOUT):
        if self.proc is None or self.proc.poll() is not None:
            raise MCPError("server '%s' is not running" % self.name)
        with self._lock:
            self._next_id += 1
            mid = self._next_id
            event = threading.Event()
            box = {}
            self._pending[mid] = (event, box)
        payload = {"jsonrpc": "2.0", "id": mid, "method": method,
                   "params": params or {}}
        try:
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            with self._lock:
                self._pending.pop(mid, None)
            raise MCPError("server '%s' write failed: %s"
                           % (self.name, _redact(e, self._secrets())))
        if not event.wait(timeout):
            with self._lock:
                self._pending.pop(mid, None)
            raise MCPError("server '%s' did not answer %s within %ss"
                           % (self.name, method, timeout))
        msg = box.get("msg") or {}
        if "error" in msg:
            err = msg["error"] or {}
            raise MCPError("server '%s' error on %s: %s"
                           % (self.name, method,
                              _redact(err.get("message", err),
                                      self._secrets())))
        return msg.get("result") or {}

    def _notify(self, method, params=None):
        if self.proc is None or self.proc.poll() is not None:
            return
        try:
            self.proc.stdin.write(json.dumps(
                {"jsonrpc": "2.0", "method": method,
                 "params": params or {}}) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    # -- lifecycle -------------------------------------------------------------
    def start(self):
        """Spawn + handshake + tools/list. Raises MCPError on failure."""
        self.stop()
        self._spawn()
        try:
            self._request("initialize", {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            }, timeout=self.start_timeout)
            self._notify("notifications/initialized")
            result = self._request("tools/list", {},
                                   timeout=self.start_timeout)
        except MCPError:
            self.stop()
            raise
        self.tools = result.get("tools") or []
        self.error = None
        return self.tools

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def approval_for(self, tool_name):
        """Whether one tool must pause at the approval gate: the
        server-wide ``require_approval`` default, overridable per
        tool via the spec's ``tool_require_approval`` map."""
        overrides = self.spec.get("tool_require_approval") or {}
        if tool_name in overrides:
            return bool(overrides[tool_name])
        return self.require_approval

    # -- tool calls --------------------------------------------------------------
    def call_tool(self, tool_name, args):
        """Run one tools/call; returns Otto's result dict. One respawn
        attempt if the server turns out to be dead."""
        last_error = None
        for attempt in (1, 2):
            try:
                if not self.alive():
                    self.start()
                result = self._request("tools/call", {
                    "name": tool_name, "arguments": args or {}})
                return _convert_result(result)
            except MCPError as e:
                last_error = e
                self.error = str(e)
                if attempt == 1:
                    # Dead or wedged server: one clean respawn, then the
                    # error (if any) goes back to the loop as a tool error.
                    self.stop()
                    continue
        return {"ok": False,
                "error": "MCP server '%s' call failed: %s"
                         % (self.name, last_error)}


def _parse_sse(raw):
    """Parse a text/event-stream body into its JSON message dicts.

    Events are separated by blank lines; an event's payload rides on
    its ``data:`` lines. Non-JSON events (heartbeats, comments) are
    skipped, as are server notifications Otto has no use for — the
    caller picks the message that answers its request id.
    """
    messages = []
    data_lines = []

    def flush():
        if data_lines:
            try:
                messages.append(json.loads("\n".join(data_lines)))
            except ValueError:
                pass
            del data_lines[:]

    for line in raw.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
        elif not line.strip():
            flush()
    flush()
    return messages


class MCPHttpServer:
    """One remote MCP server over the streamable-HTTP transport.

    Same public surface as MCPServer (start / stop / alive /
    call_tool / approval_for, plus .tools, .error, .require_approval)
    so the registry and the loop cannot tell the transports apart.
    A remote server that is down, slow or misbehaving surfaces as an
    ordinary tool error, exactly like a dead stdio server: one
    re-handshake is attempted per call failure, then the error goes
    back to the loop.

    Config:

        "somehost": {"url": "https://mcp.example.com",
                     "require_approval": false,
                     "tool_require_approval": {"costly_tool": true},
                     "headers": {"Authorization": "Bearer ..."},
                     "user_agent": "...", "timeout": 30}

    ``headers`` values are treated as secrets: never logged, and
    redacted out of any error text. Remote servers are spoken to with
    a browser user-agent by default (see DEFAULT_HTTP_USER_AGENT).
    The session id a server issues at initialize is presented on
    every later request, as the transport requires.
    """

    def __init__(self, name, spec):
        self.name = name
        self.spec = spec or {}
        self.url = str(self.spec.get("url", ""))
        self.headers = {str(k): str(v)
                        for k, v in (self.spec.get("headers") or {}).items()}
        self.require_approval = bool(self.spec.get("require_approval", True))
        self.start_timeout = float(self.spec.get("start_timeout",
                                                 START_TIMEOUT))
        self.call_timeout = float(self.spec.get("timeout", CALL_TIMEOUT))
        self.user_agent = str(self.spec.get("user_agent")
                              or DEFAULT_HTTP_USER_AGENT)
        self.protocol_version = str(self.spec.get("protocol_version")
                                    or HTTP_PROTOCOL_VERSION)
        self.tools = []            # raw MCP tool dicts from tools/list
        self.error = None          # last start/call error (redacted)
        self.session_id = None
        self.server_info = {}
        self._next_id = 0
        self._started = False
        self._lock = threading.Lock()

    # -- plumbing --------------------------------------------------------------
    def _secrets(self):
        return list(self.headers.values())

    def approval_for(self, tool_name):
        """Whether one tool must pause at the approval gate: the
        server-wide ``require_approval`` default, overridable per
        tool via the spec's ``tool_require_approval`` map."""
        overrides = self.spec.get("tool_require_approval") or {}
        if tool_name in overrides:
            return bool(overrides[tool_name])
        return self.require_approval

    def _post(self, payload, timeout, expect_reply=True):
        """POST one JSON-RPC message; return the answering message
        dict (or None for an accepted notification). MCPError on any
        transport or HTTP failure."""
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        req.add_header("User-Agent", self.user_agent)
        for key, value in self.headers.items():
            req.add_header(key, value)
        if self.session_id:
            req.add_header("Mcp-Session-Id", self.session_id)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "")
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = ""
            raise MCPError("server '%s' HTTP %s on %s: %s"
                           % (self.name, e.code,
                              payload.get("method", "?"),
                              _redact(detail or str(e.reason),
                                      self._secrets())))
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise MCPError("server '%s' unreachable on %s: %s"
                           % (self.name, payload.get("method", "?"),
                              _redact(e, self._secrets())))
        if not expect_reply:
            return None
        return self._parse_reply(raw, ctype, payload.get("id"))

    def _parse_reply(self, raw, ctype, want_id):
        if "text/event-stream" in ctype:
            messages = _parse_sse(raw)
        else:
            try:
                messages = [json.loads(raw)] if raw.strip() else []
            except ValueError:
                raise MCPError("server '%s' sent a non-JSON reply"
                               % self.name)
        for msg in messages:
            if (isinstance(msg, dict) and msg.get("id") == want_id
                    and ("result" in msg or "error" in msg)):
                return msg
        # A server may answer with one response-shaped message whose
        # id does not match (stateless servers do this); take the
        # last such message rather than failing the call.
        for msg in reversed(messages):
            if isinstance(msg, dict) and ("result" in msg
                                          or "error" in msg):
                return msg
        raise MCPError("server '%s' reply held no answer for id %s"
                       % (self.name, want_id))

    def _request(self, method, params=None, timeout=None):
        with self._lock:
            self._next_id += 1
            mid = self._next_id
        payload = {"jsonrpc": "2.0", "id": mid, "method": method,
                   "params": params or {}}
        msg = self._post(payload, timeout or self.call_timeout)
        if msg is None:
            raise MCPError("server '%s' answered %s with no reply"
                           % (self.name, method))
        if "error" in msg:
            err = msg["error"] or {}
            raise MCPError("server '%s' error on %s: %s"
                           % (self.name, method,
                              _redact(err.get("message", err),
                                      self._secrets())))
        return msg.get("result") or {}

    def _notify(self, method, params=None):
        # Best effort, mirroring the stdio client: a refused
        # notification must not mask the real conversation.
        payload = {"jsonrpc": "2.0", "method": method,
                   "params": params or {}}
        try:
            self._post(payload, self.start_timeout, expect_reply=False)
        except MCPError:
            pass

    # -- lifecycle ---------------------------------------------------------------
    def start(self):
        """Handshake + tools/list. Raises MCPError on failure."""
        self.stop()
        try:
            result = self._request("initialize", {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            }, timeout=self.start_timeout)
            self.server_info = result.get("serverInfo") or {}
            self._notify("notifications/initialized")
            listed = self._request("tools/list", {},
                                   timeout=self.start_timeout)
        except MCPError:
            self._started = False
            raise
        self.tools = listed.get("tools") or []
        self.error = None
        self._started = True
        return self.tools

    def stop(self):
        # Best-effort session termination (the transport's HTTP
        # DELETE); a server that ignores it loses nothing.
        if self.session_id:
            try:
                req = urllib.request.Request(self.url, method="DELETE")
                req.add_header("User-Agent", self.user_agent)
                req.add_header("Mcp-Session-Id", self.session_id)
                for key, value in self.headers.items():
                    req.add_header(key, value)
                urllib.request.urlopen(req, timeout=5).read()
            except Exception:
                pass
        self.session_id = None
        self._started = False

    def alive(self):
        return self._started

    # -- tool calls ----------------------------------------------------------------
    def call_tool(self, tool_name, args):
        """Run one tools/call; returns Otto's result dict. One
        re-handshake attempt if the session turns out to be dead."""
        last_error = None
        for attempt in (1, 2):
            try:
                if not self.alive():
                    self.start()
                result = self._request("tools/call", {
                    "name": tool_name, "arguments": args or {}})
                return _convert_result(result)
            except MCPError as e:
                last_error = e
                self.error = str(e)
                if attempt == 1:
                    self.stop()
                    continue
        return {"ok": False,
                "error": "MCP server '%s' call failed: %s"
                         % (self.name, last_error)}


def _convert_result(result):
    """MCP tools/call result -> Otto's {ok, ...} dict."""
    parts = []
    for block in result.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append(block.get("text", ""))
        elif kind == "image":
            parts.append("[image content: %s, %d chars of base64 data]"
                         % (block.get("mimeType", "image"),
                            len(block.get("data") or "")))
        elif kind == "resource":
            res = block.get("resource") or {}
            if res.get("text"):
                parts.append(res["text"])
            else:
                parts.append("[resource: %s]" % res.get("uri", "?"))
        else:
            parts.append("[%s content]" % kind)
    out = {"ok": not result.get("isError", False),
           "content": "\n".join(parts)}
    if result.get("isError"):
        out["error"] = out["content"] or "MCP tool reported an error"
    return out


class MCPRegistry:
    """All configured MCP servers, their discovered tools, and routing."""

    def __init__(self, servers_cfg):
        self.servers = {}
        for name, spec in sorted((servers_cfg or {}).items()):
            if not isinstance(spec, dict):
                continue
            if spec.get("url"):
                self.servers[name] = MCPHttpServer(name, spec)
            elif spec.get("command"):
                self.servers[name] = MCPServer(name, spec)
        self.status = {}   # name -> {"ok": bool, "tools": int, "error": ...}

    def start_all(self):
        # Independent servers start in bounded parallel batches. A cold package
        # download must not serialize all eighteen connections on every task.
        from concurrent.futures import ThreadPoolExecutor
        def start(item):
            name, server = item
            try:
                definitions = server.start()
                return name, {"ok":True,"tools":len(definitions),"error":None}
            except Exception as error:
                server.error = str(error)
                return name, {"ok":False,"tools":0,"error":str(error)}
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.status = dict(pool.map(start, self.servers.items()))
        return self.status

    def start_cached(self, cache_path, refresh=False):
        """Reuse public tool schemas; start only the server a tool call needs.
        A cache hit is availability metadata, never a claim of a live connection.
        Approval maps are always recomputed from the current configuration.
        """
        import hashlib, time
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        path = Path(cache_path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached = data.get('servers', {}) if isinstance(data,dict) and data.get('version') == 1 else {}
            if not isinstance(cached,dict):cached={}
        except (OSError,ValueError,TypeError): cached = {}
        now = time.time(); entries = {}; cold = []
        def signature(server):
            spec = {k:v for k,v in server.spec.items() if k not in ('require_approval','tool_require_approval')}
            return hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest()
        for name,server in self.servers.items():
            previous = cached.get(name, {})
            if not isinstance(previous,dict):previous={}
            definitions = previous.get('tools')
            stamp=previous.get('discovered_at',0)
            if not isinstance(stamp,(float,int)):stamp=0
            if not refresh and previous.get('signature') == signature(server) and 0 <= now-stamp < 86400 and isinstance(definitions,list) and all(isinstance(tool,dict) and isinstance(tool.get('name'),str) for tool in definitions):
                server.tools = definitions; entries[name] = previous
                self.status[name] = {'ok':True,'tools':len(definitions),'error':None,'lazy':True}
            else: cold.append((name,server))
        def discover(item):
            name,server = item
            try:
                definitions = server.start()
                # Store schemas only; configuration, headers, sessions and keys
                # are never written to this cache.
                schemas = [{k:v for k,v in tool.items() if k in ('name','description','inputSchema')} for tool in definitions]
                secrets = list(getattr(server,'env',{}).values()) + list(getattr(server,'headers',{}).values())
                schemas = json.loads(_redact(json.dumps(schemas),secrets))
                return name, {'ok':True,'tools':len(definitions),'error':None,'lazy':False}, {'signature':signature(server),'discovered_at':time.time(),'tools':schemas}
            except Exception as error:
                server.error = str(error)
                return name, {'ok':False,'tools':0,'error':str(error),'lazy':False}, None
        if cold:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for name,status,entry in pool.map(discover,cold):
                    self.status[name]=status
                    if entry is not None:entries[name]=entry
            try:
                path.parent.mkdir(parents=True,exist_ok=True)
                import uuid
                temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
                fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'w', encoding="utf-8") as stream:json.dump({'version':1,'servers':entries},stream)
                os.replace(temporary,path)
            except OSError:pass # discovery still works when cache storage fails
        return self.status

    def stop_all(self):
        for server in self.servers.values():
            server.stop()

    # -- Otto integration ------------------------------------------------------
    def tool_defs(self):
        """OpenAI-format defs for every discovered tool, namespaced."""
        defs = []
        for name, server in self.servers.items():
            for tool in server.tools:
                schema = tool.get("inputSchema") or {"type": "object"}
                if schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}
                defs.append({
                    "type": "function",
                    "function": {
                        "name": "%s__%s" % (name, tool.get("name", "")),
                        "description": "[MCP server '%s'] %s"
                                       % (name, tool.get("description", "")),
                        "parameters": schema,
                    },
                })
        return defs

    def approval_map(self):
        """namespaced tool name -> True if it must pause at the gate."""
        out = {}
        for name, server in self.servers.items():
            for tool in server.tools:
                out["%s__%s" % (name, tool.get("name", ""))] = \
                    server.approval_for(tool.get("name", ""))
        return out

    def dispatch(self, namespaced_name, args):
        server_name, _, tool_name = namespaced_name.partition("__")
        server = self.servers.get(server_name)
        if server is None or not tool_name:
            return {"ok": False,
                    "error": "unknown MCP tool: " + namespaced_name}
        if not any(t.get("name") == tool_name for t in server.tools):
            # Server known but tool not discovered (or server failed to
            # start): still try the call — call_tool respawns and the
            # server itself will answer honestly.
            if not server.alive() and server.error:
                return {"ok": False,
                        "error": "MCP server '%s' unavailable: %s"
                                   % (server_name, server.error)}
        return server.call_tool(tool_name, args or {})


def build_registry(cfg):
    """Construct (but do not start) the registry from a loaded config."""
    return MCPRegistry((cfg or {}).get("mcp_servers") or {})


if __name__ == "__main__":  # manual smoke: list what the config offers
    here = str(__import__("runtime_paths").data_root())
    with open(os.path.join(here, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    registry = build_registry(cfg)
    status = registry.start_all()
    for name, info in sorted(status.items()):
        print("%s: ok=%s tools=%s error=%s"
              % (name, info["ok"], info["tools"], info["error"]))
    for definition in registry.tool_defs():
        print(" -", definition["function"]["name"])
    registry.stop_all()
    sys.exit(0)
