"""Brain clients. Both brains speak the OpenAI chat-completions format,
so the agent loop never cares which brain it is talking to.

LOCAL    = Ollama on this box (http://localhost:11434/v1). No key needed.
FRONTIER = any OpenAI-compatible endpoint, spoken to via the
           Responses API (the GPT-6.2 models refuse function tools
           with reasoning on /v1/chat/completions). Needs an API key: the
           environment variable named in config (default OPENAI_API_KEY),
           or the key file named in config (api_key_file, default
           .openai-key in this folder, mode 600). Ships DISABLED: with
           no key available, the agent runs local-only and the frontier
           brain is never contacted.
"""
import trust_store
trust_store.configure()

import http.client
import json
import os
import re
import socket
import threading
from urllib.parse import urlsplit
import attachments as attachment_store
import usage_meter


class BrainError(Exception):
    pass


class BrainCancelled(BrainError):
    pass


class CancelToken:
    """Thread-safe cancellation handle that closes the active HTTP socket so
    an abandoned local Ollama generation aborts immediately on escalation."""

    def __init__(self):
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._conn = None

    @property
    def cancelled(self):
        return self._event.is_set()

    def attach(self, conn):
        with self._lock:
            if self._event.is_set():
                self._close_conn(conn)
                raise BrainCancelled("cancelled")
            self._conn = conn

    def detach(self):
        with self._lock:
            self._conn = None

    def wait(self, secs):
        return self._event.wait(secs)

    def cancel(self):
        with self._lock:
            self._event.set()
            conn = self._conn
            self._conn = None
        if conn is not None:
            self._close_conn(conn)

    @staticmethod
    def _close_conn(conn):
        try:
            sock = getattr(conn, "sock", None)
            if sock is None:
                fp = getattr(conn, "fp", None)
                raw = getattr(fp, "raw", None)
                sock = getattr(raw, "_sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            conn.close()
        except Exception:
            pass


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_thinking(text):
    """Remove <think>...</think> blocks emitted by local reasoning models."""
    if not text:
        return text
    cleaned = _THINK_RE.sub("", text)
    cleaned = re.sub(r"<think>.*$", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    return cleaned


def load_api_key(cfg):
    """Resolve a brain's API key: the environment variable named in
    config (api_key_env) wins; if it is unset or empty, fall back to
    the key file named in config (api_key_file, relative to this
    folder). Returns "" when no key is available. The key itself is
    never logged or printed anywhere."""
    env = cfg.get("api_key_env")
    if env:
        key = os.environ.get(env, "")
        if key:
            return key
    rel = cfg.get("api_key_file")
    if rel:
        path = rel if os.path.isabs(rel) else os.path.join(
            str(__import__("runtime_paths").data_root()), rel)
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return ""


_TRANSIENT_HTTP = {429, 500, 502, 503, 504}


def _post_json_once(url, body_bytes, headers, timeout, cancel=None, connect_timeout=None):
    parts = urlsplit(url)
    host = parts.hostname
    port = parts.port
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(host, port, timeout=min(timeout,connect_timeout) if connect_timeout is not None else timeout)
    if cancel is not None:
        cancel.attach(conn)
    try:
        # Recheck after connect: cancellation may have happened before a socket existed.
        conn.connect()
        if connect_timeout is not None and conn.sock is not None:conn.sock.settimeout(timeout)
        if cancel is not None:
            cancel.attach(conn)
        conn.request("POST", path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        if cancel is not None:
            # HTTP/1.0 / Connection: close transfers ownership to HTTPResponse.
            cancel.attach(resp)
        raw = resp.read()
        if cancel is not None and cancel.cancelled:
            raise BrainCancelled('cancelled')
        status = resp.status
        return status, raw.decode("utf-8", errors="replace")
    except Exception as e:
        # Closing a response during read can also race http.client internals.
        if cancel is not None and cancel.cancelled:
            raise BrainCancelled("cancelled") from e
        raise
    finally:
        if cancel is not None:
            cancel.detach()
        try:
            conn.close()
        except Exception:
            pass


def local_location(cfg):
    """Use a declared location; a loopback URL can be an SSH cloud proxy."""
    label = cfg.get('location_label')
    return label.strip()[:120] if isinstance(label, str) and label.strip() else 'Configured Ollama endpoint (location unverified)'

def work_location():
    import platform
    return {'Darwin': 'This Mac', 'Windows': 'This Windows PC', 'Linux': 'This Linux machine'}.get(platform.system(), 'Engine host')

def backend_status(cfg):
    local = cfg.get('brains', {}).get('local', {})
    boundary = local.get('data_boundary')
    return {'work_location': work_location(), 'inference_location': local_location(local),
            'data_boundary': boundary.strip()[:500] if isinstance(boundary, str) and boundary.strip() else
            'Unverified. The configured endpoint may forward data to another machine or a rented host. Local mode does not imply on-device or offline inference.'}

class Brain:
    def __init__(self, name, cfg):
        self.name = name
        self.base_url = cfg["base_url"].rstrip("/")
        self.model = cfg["model"]
        self.model_hard = cfg.get("model_hard") or None
        self.reasoning_effort = cfg.get("reasoning_effort") or None
        self.api_style = cfg.get("api_style", "chat")
        self.timeout = cfg.get("timeout_secs", 300)
        self.max_tokens = cfg.get("max_tokens")
        self.chat_max_tokens = cfg.get("chat_max_tokens")
        self.connect_timeout = cfg.get("connect_timeout_secs")
        if self.connect_timeout is not None and (isinstance(self.connect_timeout,bool) or not isinstance(self.connect_timeout,(int,float)) or self.connect_timeout<=0):raise ValueError("connect_timeout_secs must be positive")
        if self.chat_max_tokens is not None and (isinstance(self.chat_max_tokens,bool) or not isinstance(self.chat_max_tokens,int) or self.chat_max_tokens<=0):raise ValueError("chat_max_tokens must be a positive integer")
        self.location = local_location(cfg) if name=="local" else "Frontier"
        self.last_location = self.location
        self._route_reported = False
        temperature=cfg.get('temperature',.2)
        if isinstance(temperature,bool) or not isinstance(temperature,(float,int)) or not 0<=temperature<=2:
            raise ValueError('temperature must be a number between 0 and 2')
        self.temperature=temperature
        self.is_frontier = bool(cfg.get("api_key_env"))
        self.max_retries = int(cfg.get("max_retries", 2))
        self.local_fallback = cfg.get("fallback") if name == "local" else None
        self._fallback_brain = None
        self.route_logger = None
        self.last_route = "primary"
        self.local_vision = cfg.get("vision") or {}
        env = cfg.get("api_key_env")
        if env:
            # Key comes from the environment, or from the key file
            # named in config (api_key_file) when the env var is unset.
            self.api_key = load_api_key(cfg)
            self.enabled = bool(self.api_key)
        else:
            self.api_key = cfg.get("api_key", "")
            self.enabled = True

    def _post_json(self, endpoint, payload, cancel=None):
        url = self.base_url + endpoint
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + (self.api_key or "none"),
        }
        last_err = None
        for attempt in range(self.max_retries + 1):
            if cancel is not None and cancel.cancelled:
                raise BrainCancelled("%s: cancelled" % self.name)
            try:
                options={'cancel':cancel}
                if self.connect_timeout is not None:options['connect_timeout']=self.connect_timeout
                status, text = _post_json_once(url,body_bytes,headers,self.timeout,**options)
            except BrainCancelled:
                raise
            except (OSError, http.client.HTTPException) as e:
                if cancel is not None and cancel.cancelled:
                    raise BrainCancelled("%s: cancelled" % self.name)
                last_err = BrainError("%s: %s" % (self.name, e))
                if isinstance(e,ConnectionRefusedError):raise last_err
                if attempt < self.max_retries:
                    if cancel is not None and cancel.wait(0.8 * (attempt + 1)):
                        raise BrainCancelled("%s: cancelled" % self.name)
                    elif cancel is None:
                        threading.Event().wait(0.8 * (attempt + 1))
                    continue
                raise last_err

            if 200 <= status < 300:
                if cancel is not None and cancel.cancelled:
                    raise BrainCancelled('%s: cancelled' % self.name)
                try:
                    return json.loads(text)
                except ValueError as e:
                    if cancel is not None and cancel.cancelled:
                        raise BrainCancelled('%s: cancelled' % self.name) from e
                    raise BrainError("%s: invalid JSON response: %s" % (self.name, e))

            safe_text = text.replace(self.api_key, "[redacted]") if self.api_key else text
            safe_text = re.sub(r"(?:sk-|AIza)[A-Za-z0-9_.*-]{6,}", "[redacted]", safe_text)
            err = BrainError("%s: HTTP %s: %s" % (self.name, status, safe_text[:300]))
            if status in _TRANSIENT_HTTP and attempt < self.max_retries:
                last_err = err
                if cancel is not None and cancel.wait(0.8 * (attempt + 1)):
                    raise BrainCancelled("%s: cancelled" % self.name)
                elif cancel is None:
                    threading.Event().wait(0.8 * (attempt + 1))
                continue
            raise err
        raise last_err or BrainError("%s: request failed" % self.name)

    def chat(self, messages, tools, cancel=None):
        """Use the configured private primary, then its private local fallback."""
        if cancel is not None and cancel.cancelled:raise BrainCancelled(self.name+': cancelled')
        if self.name != "local" and any(m.get("local_only") for m in messages):
            raise BrainError("Local-only context cannot be sent to a frontier provider.")
        try:
            messages = attachment_store.messages_for_brain(messages, self.name, self.api_style, self.local_vision)
        except (ValueError, OSError) as error:
            raise BrainError("Attachment preparation failed: %s" % error) from None
        if self._fallback_brain is not None:
            return self._fallback_brain.chat(messages, tools, cancel=cancel)
        try:
            if self.name=='local' and self.route_logger and not self._route_reported:
                self.route_logger('LOCAL REQUEST: '+self.location+' (configured primary).');self._route_reported=True
            return self._chat_current(messages, tools, cancel=cancel)
        except BrainCancelled:
            raise
        except BrainError as error:
            if not isinstance(self.local_fallback, dict):
                raise
            if cancel is not None and cancel.cancelled:
                raise BrainCancelled("local: cancelled")
            status = re.search(r"HTTP (\d{3})", str(error))
            if status and int(status.group(1)) not in _TRANSIENT_HTTP:
                raise
            # Never carry a provider key into a local bridge request.
            fallback = dict(self.local_fallback)
            fallback.pop("fallback", None)
            fallback.pop("api_key_env", None)
            fallback.pop("api_key_file", None)
            fallback["api_key"] = ""
            bridge = Brain("local", fallback)
            bridge.route_logger = self.route_logger
            if self.route_logger:
                self.route_logger('LOCAL FALLBACK: preferred local endpoint unavailable; using '+bridge.location+' (no frontier provider).')
            result = bridge.chat(messages, tools, cancel=cancel)
            self._fallback_brain = bridge
            self.last_route = 'this_mac' if bridge.location=='This Mac' else 'msi_bridge' if bridge.location=='MSI bridge' else 'private_fallback'
            self.last_location=bridge.location
            return result

    def _chat_current(self, messages, tools, cancel=None):
        """One round-trip. Returns the normalized assistant message dict."""
        if self.api_style == "responses":
            return self._chat_responses(messages, tools, cancel=cancel)
        payload = {
            "model": self.model,
            "messages": _chat_messages(messages),
            "temperature": self.temperature,
        }
        # Thinking models (e.g. Qwen3) spend tokens on reasoning before
        # emitting a tool call; without an explicit budget Ollama's small
        # default cap truncates the turn mid-thought and no tool call
        # ever arrives. Config sets max_tokens per brain.
        limit=self.chat_max_tokens if not tools and self.chat_max_tokens else self.max_tokens
        if limit:
            payload["max_tokens"] = limit
        if self.reasoning_effort and self.model.startswith(("gpt-5", "gpt-6", "o3")):
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        data = self._post_json("/chat/completions", payload, cancel=cancel)
        self._meter(data)
        try:
            raw_msg = data["choices"][0]["message"]
            if not isinstance(raw_msg, dict):
                raise TypeError("message must be an object")
        except (KeyError, IndexError, TypeError):
            raise BrainError(
                "%s: unexpected response shape: %s"
                % (self.name, json.dumps(data)[:300])
            )
        msg = {
            "role": raw_msg.get("role") or "assistant",
            "content": strip_thinking(raw_msg.get("content")) if raw_msg.get("content") else None,
        }
        if raw_msg.get("tool_calls"):
            msg["tool_calls"] = raw_msg["tool_calls"]
        return msg

    def _meter(self, data):
        """Feed a frontier response's usage block to the spend meter
        (usage_meter.py). Local-brain calls are never metered, and
        metering must never break a brain call: failures are swallowed
        here and again inside the meter."""
        if not self.is_frontier:
            return
        try:
            usage_meter.record_frontier_call(
                self.model, (data or {}).get("usage"))
        except Exception:
            pass


    # ------------------------------------------------ Responses API --
    # The frontier models only accept function tools on /v1/responses,
    # so translate: Otto's chat-format history -> Responses input
    # items, and the Responses output -> a chat-style assistant
    # message. Only used when config sets api_style="responses".

    def _chat_responses(self, messages, tools, cancel=None):
        # No temperature: the reasoning models reject it on /responses.
        payload = {
            "model": self.model,
            "input": _responses_input(messages),
        }
        limit=self.chat_max_tokens if not tools and self.chat_max_tokens else self.max_tokens
        if limit:
            payload["max_output_tokens"] = limit
        if self.reasoning_effort and self.model.startswith(("gpt-5", "gpt-6", "o3")):
            payload["reasoning"] = {"effort": self.reasoning_effort}
        if tools:
            payload["tools"] = [_responses_tool(t) for t in tools]
        data = self._post_json("/responses", payload, cancel=cancel)
        self._meter(data)
        text_parts = []
        calls = []
        for item in data.get("output") or []:
            if item.get("type") == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "output_text":
                        text_parts.append(part.get("text", ""))
            elif item.get("type") == "function_call":
                calls.append({
                    "id": item.get("call_id") or item.get("id", ""),
                    "type": "function",
                    "function": {
                        "name": item.get("name", ""),
                        "arguments": item.get("arguments"),
                    },
                })
        if not calls and not text_parts:
            if data.get("output_text"):
                text_parts.append(data["output_text"])
            else:
                raise BrainError(
                    "%s: unexpected responses shape: %s"
                    % (self.name, json.dumps(data)[:300])
                )
        msg = {"role": "assistant",
               "content": "".join(text_parts) if text_parts else None}
        if calls:
            msg["tool_calls"] = calls
        return msg


def _chat_messages(messages):
    """Ensure every message sent to /v1/chat/completions has valid content."""
    out = []
    for m in messages:
        copied = dict(m)
        if copied.get("role") == "assistant" and copied.get("content") is None and not copied.get("tool_calls"):
            copied["content"] = ""
        out.append(copied)
    return out


def _responses_input(messages):
    """Chat-format history -> Responses API input items."""
    items = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": m.get("tool_call_id", ""),
                "output": m.get("content") or "",
            })
        elif role == "assistant" and m.get("tool_calls"):
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            for tc in m["tool_calls"]:
                fn = tc.get("function", {})
                items.append({
                    "type": "function_call",
                    "call_id": tc.get("id", ""),
                    "name": fn.get("name", ""),
                    "arguments": fn.get("arguments") or "{}",
                })
        else:
            content = m.get("content") or ""
            if isinstance(content, list):
                converted = []
                for part in content:
                    if part.get("type") == "text":
                        converted.append({"type": "input_text", "text": part.get("text", "")})
                    elif part.get("type") == "image_url":
                        converted.append({"type": "input_image", "image_url": part["image_url"]["url"]})
                    elif part.get("type") == "file":
                        converted.append(dict(part["file"], type="input_file"))
                content = converted
            items.append({"role": role, "content": content})
    return items


def _responses_tool(tool):
    """Chat-style tool def -> Responses tool def (flatter shape)."""
    fn = tool.get("function", {})
    return {
        "type": "function",
        "name": fn.get("name", ""),
        "description": fn.get("description", ""),
        "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
    }
