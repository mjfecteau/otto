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
import json
import os
import urllib.error
import urllib.request


class BrainError(Exception):
    pass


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
            os.path.dirname(os.path.abspath(__file__)), rel)
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return ""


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
        env = cfg.get("api_key_env")
        if env:
            # Key comes from the environment, or from the key file
            # named in config (api_key_file) when the env var is unset.
            self.api_key = load_api_key(cfg)
            self.enabled = bool(self.api_key)
        else:
            self.api_key = cfg.get("api_key", "")
            self.enabled = True

    def chat(self, messages, tools):
        """One round-trip. Returns the assistant message dict."""
        if self.api_style == "responses":
            return self._chat_responses(messages, tools)
        payload = {"model": self.model, "messages": messages, "temperature": 0.2}
        # Thinking models (e.g. Qwen3) spend tokens on reasoning before
        # emitting a tool call; without an explicit budget Ollama's small
        # default cap truncates the turn mid-thought and no tool call
        # ever arrives. Config sets max_tokens per brain.
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + (self.api_key or "none"),
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            raise BrainError(
                "%s: HTTP %s: %s" % (self.name, e.code, e.read().decode()[:300])
            )
        except Exception as e:  # connection refused, timeout, bad JSON...
            raise BrainError("%s: %s" % (self.name, e))
        try:
            return data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise BrainError(
                "%s: unexpected response shape: %s"
                % (self.name, json.dumps(data)[:300])
            )

    # ------------------------------------------------ Responses API --
    # The frontier models only accept function tools on /v1/responses,
    # so translate: Otto's chat-format history -> Responses input
    # items, and the Responses output -> a chat-style assistant
    # message. Only used when config sets api_style="responses".

    def _chat_responses(self, messages, tools):
        # No temperature: the reasoning models reject it on /responses.
        payload = {
            "model": self.model,
            "input": _responses_input(messages),
        }
        if self.max_tokens:
            payload["max_output_tokens"] = self.max_tokens
        if self.reasoning_effort:
            payload["reasoning"] = {"effort": self.reasoning_effort}
        if tools:
            payload["tools"] = [_responses_tool(t) for t in tools]
        req = urllib.request.Request(
            self.base_url + "/responses",
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + (self.api_key or "none"),
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            raise BrainError(
                "%s: HTTP %s: %s" % (self.name, e.code, e.read().decode()[:300])
            )
        except Exception as e:
            raise BrainError("%s: %s" % (self.name, e))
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
                        "arguments": item.get("arguments") or "{}",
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
            items.append({"role": role, "content": m.get("content") or ""})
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
