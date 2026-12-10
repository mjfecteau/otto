"""Otto-facing forge tools: forge_list, forge_scaffold, forge_verify,
forge_activate, forge_disable.

Registered as dynamic tools (tools.register_dynamic_tool) by
register_tools(), called from agent.py right after
init_capabilities. forge_activate is registered WITHOUT the loop's
pre-gate on purpose: the handler itself runs Otto's approval Gate
(approvals.Gate) before anything is activated, so activation is
impossible without an approval no matter who calls the handler --
the gate is inside the forge, not just in front of it.
"""
import os

from .core import Forge
from .fences import ForgeRefused
from .registry import ForgeError

_FORGE = None
_CFG = {}
_LOG = None


def _forge():
    global _FORGE
    if _FORGE is None:
        _FORGE = Forge()
    return _FORGE


def _guard(fn):
    try:
        return fn()
    except (ForgeRefused, ForgeError) as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": "forge error: %s" % e}


def forge_list(args):
    def go():
        tools = _forge().list()
        registered = {t['name'] for t in tools}
        workshop = os.path.realpath(_forge().workshop_root)
        imported = []
        for name, spec in (_CFG.get('mcp_servers') or {}).items():
            if not isinstance(spec, dict) or name in registered: continue
            paths = [spec.get('cwd', '')] + [a for a in spec.get('args', []) if isinstance(a,str)]
            if any(path and os.path.realpath(os.path.expanduser(path)).startswith(workshop + os.sep) for path in paths):
                imported.append(name)
        output = "\n".join("%s [%s, %s] %s" % (t["name"],t["kind"],t["status"],t["purpose"]) for t in tools)
        if not tools: output = "This Mac's Forge registry has no entries."
        if imported: output += "\nConfigured workshop tools imported from the update (not new Mac Forge creations): " + ", ".join(sorted(imported))
        return {"ok": True, "tools": tools,"configured_workshop_tools":sorted(imported),"output":output}
    return _guard(go)


def forge_scaffold(args):
    def go():
        caps = {"reads": args.get("reads", ""),
                "writes": args.get("writes", "none"),
                "network": args.get("network", "none")}
        entry = _forge().scaffold(
            args["name"], args["purpose"],
            kind=args.get("kind", "mcp"), capabilities=caps,
            tool_name=args.get("tool_name"))
        return {"ok": True, "tool": entry["name"],
                "status": entry["status"],
                "output": "Scaffolded forged tool '%s' (draft) in "
                          "forge/workshop/%s/. Implement the tool in "
                          "its marked section, then forge_verify."
                          % (entry["name"], entry["name"])}
    return _guard(go)


def forge_verify(args):
    def go():
        record = _forge().verify(args["name"])
        entry = _forge().get(args["name"])
        return {"ok": record["ok"], "status": entry["status"],
                "checks": record["checks"],
                "output": "Verification %s for '%s' (status: %s). "
                          "See forge/workshop/%s/VERIFICATION.md."
                          % ("PASSED" if record["ok"] else "FAILED",
                             args["name"], entry["status"],
                             args["name"])}
    return _guard(go)


def forge_activate(args):
    def go():
        import approvals
        timeout = 180
        try:
            timeout = int(_CFG.get("approval_timeout_secs", 180))
        except (TypeError, ValueError):
            pass
        gate = approvals.Gate(run_id="forge", timeout_secs=timeout,
                              log=_LOG or (lambda line: None))
        result = _forge().activate(args["name"], gate)
        if result.get("ok"):
            result["output"] = (
                "Forged tool '%s' is ACTIVE (approved at the gate). "
                "Its MCP server is registered in config.json and "
                "will be offered on the next run." % args["name"])
        return result
    return _guard(go)


def forge_disable(args):
    def go():
        result = _forge().disable(args["name"])
        result["output"] = ("Forged tool '%s' is disabled and its "
                            "server removed from config.json."
                            % args["name"])
        return result
    return _guard(go)


def _def(name, description, properties, required):
    return {"type": "function",
            "function": {"name": name, "description": description,
                         "parameters": {"type": "object",
                                        "properties": properties,
                                        "required": required}}}


TOOL_DEFS = [
    _def("forge_list",
         "List the tools Otto has forged for itself, with their "
         "status (draft / verified / active / disabled).",
         {}, []),
    _def("forge_scaffold",
         "Scaffold a NEW tool for yourself in the Tool Forge "
         "(forge/workshop/<name>/). kind 'mcp' (default) builds a "
         "standalone MCP server; 'module' builds a plain Python "
         "tool module. Capabilities are fenced: network is 'none' "
         "or 'read-only', writes are 'none' or 'workshop'. Tools "
         "for credentials, payments, sending messages, bypassing "
         "approvals, or modifying Otto itself are refused outright. "
         "The scaffold is a draft until forge_verify passes.",
         {"name": {"type": "string"},
          "purpose": {"type": "string"},
          "kind": {"type": "string", "enum": ["mcp", "module"]},
          "reads": {"type": "string"},
          "writes": {"type": "string",
                     "enum": ["none", "workshop"]},
          "network": {"type": "string",
                      "enum": ["none", "read-only"]},
          "tool_name": {"type": "string"}},
         ["name", "purpose"]),
    _def("forge_verify",
         "Run the forge sandbox verification for a drafted tool: "
         "fence scan, its generated tests, and a live smoke call, "
         "all sandboxed (writes confined to its workshop folder, "
         "secrets scrubbed, network only as declared). Passing "
         "moves the tool to 'verified'.",
         {"name": {"type": "string"}}, ["name"]),
    _def("forge_activate",
         "Activate a VERIFIED forged tool. This pauses at "
         "Matthew's approval gate -- activation is impossible "
         "without his approval. On approval, an MCP tool's server "
         "is registered in config.json and offered on later runs.",
         {"name": {"type": "string"}}, ["name"]),
    _def("forge_disable",
         "Disable an active forged tool: removes its server from "
         "config.json and parks it as 'disabled' (reversible via "
         "forge_activate, which needs approval again).",
         {"name": {"type": "string"}}, ["name"]),
]

HANDLERS = {"forge_list": forge_list,
            "forge_scaffold": forge_scaffold,
            "forge_verify": forge_verify,
            "forge_activate": forge_activate,
            "forge_disable": forge_disable}


def register_tools(toolmod, cfg, log=None):
    """Register the forge tools as dynamic tools. Returns a status
    string for the run log."""
    global _CFG, _LOG
    _CFG = cfg or {}
    _LOG = log
    for definition in TOOL_DEFS:
        name = definition["function"]["name"]
        toolmod.register_dynamic_tool(definition, HANDLERS[name],
                                      approval=False)
    return "forge tools registered: %s" % ", ".join(HANDLERS)
