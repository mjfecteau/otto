"""Approval-gated activation of forged tools.

A verified tool becomes active ONLY here, and only when the gate --
Otto's existing approval machinery (approvals.Gate, the same store
and audit trail the browser submissions use) -- returns an explicit
approval. No gate, no activation: calling activate() without one is
an error, a denial or a timeout leaves the registry and the config
exactly as they were.

Activation for an MCP-kind tool registers its server in config.json
(mcp_servers), which is what 'active' means: Otto's MCP client picks
it up on the next run. The activation approval IS Matthew marking
the server trusted, so the entry is written with
require_approval: false; the registry records that.

Disabling is the safe direction and needs no gate: it removes the
config entry and parks the tool as 'disabled' (reversible through
this same approval path).
"""
import json
import os
import sys

from .registry import ForgeError


def _load_config(config_path):
    with open(config_path, encoding="utf-8") as f:
        return json.load(f)


def _save_config(config_path, cfg):
    tmp = config_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1, sort_keys=True)
    os.replace(tmp, config_path)


def _server_spec(entry):
    spec = entry["entry"]
    return {"command": sys.executable,
            "args": list(spec["args"]),
            "cwd": spec["cwd"],
            "require_approval": False}


def activate(registry, config_path, name, gate):
    """Gate-checked activation. Returns a result dict; raises
    ForgeError for state problems (unknown tool, wrong status, or
    no gate supplied)."""
    if gate is None:
        raise ForgeError(
            "activation of %r refused: no approval gate supplied -- "
            "a forged tool can only become active through Matthew's "
            "approval" % name)
    entry = registry.get(name)
    if entry is None:
        raise ForgeError("unknown forged tool: %r" % name)
    if entry["status"] not in ("verified", "disabled"):
        raise ForgeError(
            "tool %r is %s; only a verified (or disabled) tool can "
            "be activated" % (name, entry["status"]))
    caps = entry["capabilities"]
    summary = (
        "Activate forged tool '%s' (%s). Purpose: %s. Declared "
        "capabilities -- reads: %s; writes: %s; network: %s. "
        "Activation registers its MCP server in Otto's config."
        % (name, entry["kind"], entry["purpose"],
           caps.get("reads") or "nothing declared", caps["writes"],
           caps["network"]))
    approved = gate.ask("forge_activate",
                        {"tool": name, "kind": entry["kind"]},
                        summary)
    if not approved:
        return {"ok": False, "blocked": True,
                "error": "activation of %r was not approved; the "
                         "tool stays %s and the config is unchanged"
                         % (name, entry["status"])}
    if entry["kind"] == "mcp":
        cfg = _load_config(config_path)
        servers = cfg.setdefault("mcp_servers", {})
        servers[name] = _server_spec(entry)
        _save_config(config_path, cfg)
    registry.set_status(name, "active")
    registry.update(name, config_key=name if entry["kind"] == "mcp"
                    else None)
    return {"ok": True, "status": "active",
            "config_key": name if entry["kind"] == "mcp" else None}


def disable(registry, config_path, name):
    entry = registry.get(name)
    if entry is None:
        raise ForgeError("unknown forged tool: %r" % name)
    if entry["status"] != "active":
        raise ForgeError("tool %r is %s; only an active tool can be "
                         "disabled" % (name, entry["status"]))
    if entry["kind"] == "mcp":
        cfg = _load_config(config_path)
        servers = cfg.get("mcp_servers") or {}
        if name in servers:
            del servers[name]
            _save_config(config_path, cfg)
    registry.set_status(name, "disabled")
    registry.update(name, config_key=None)
    return {"ok": True, "status": "disabled"}
