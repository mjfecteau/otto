"""Scaffolding: create a new forged tool in forge/workshop/<name>/.

Two kinds:
- 'mcp'    (primary): a standalone stdio MCP server (server.py).
           Activation registers it in Otto's config mcp_servers, so
           it rides the existing MCP client -- no engine surgery.
- 'module': a plain Python tool module (tool.py) following Otto's
           native tool interface (TOOL_DEF + run(args) -> dict).

Every scaffold carries: the code, generated tests, a spec.json (the
declaration the fences screened and the sandbox enforces) and a
README stating purpose + declared capabilities.
"""
import json
import os
import re

from . import fences, templates
from file_io import atomic_write_text

KINDS = ("mcp", "module")


def _purpose_text(purpose):
    return re.sub(r"\s+", " ", (purpose or "")).strip()


def _fill(text, name, tool_name, purpose):
    return (text
            .replace("__SERVER_NAME__", name)
            .replace("__TOOL_NAME__", tool_name)
            .replace("__PURPOSE_JSON__", json.dumps(_purpose_text(purpose)))
            .replace("__PURPOSE_TEXT__", _purpose_text(purpose)))


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic_write_text(path, content)


def scaffold(workshop_root, name, purpose, kind="mcp",
             capabilities=None, tool_name=None):
    """Create the scaffold. Returns the spec dict. Raises
    fences.ForgeRefused on any fence hit."""
    if kind not in KINDS:
        raise fences.ForgeRefused(["unknown tool kind: %r (allowed: %s)"
                                   % (kind, ", ".join(KINDS))])
    caps = fences.screen_spec(name, purpose, capabilities)
    tool_name = tool_name or name
    fences.validate_name(tool_name)
    tool_dir = os.path.join(workshop_root, name)
    if os.path.exists(tool_dir):
        raise fences.ForgeRefused(
            ["workshop folder already exists: " + tool_dir])

    spec = {"name": name, "purpose": _purpose_text(purpose),
            "kind": kind, "capabilities": caps,
            "tool_name": tool_name,
            "smoke": {"tool": tool_name, "args": {}}}

    _write(os.path.join(tool_dir, "tests", "__init__.py"), "")
    if kind == "mcp":
        _write(os.path.join(tool_dir, "server.py"),
               _fill(templates.MCP_SERVER, name, tool_name, purpose))
        _write(os.path.join(tool_dir, "tests", "test_server.py"),
               _fill(templates.MCP_TEST, name, tool_name, purpose))
        entry = {"command": "python3",
                 "args": [os.path.join(tool_dir, "server.py")],
                 "cwd": tool_dir}
    else:
        _write(os.path.join(tool_dir, "tool.py"),
               _fill(templates.MODULE_TOOL, name, tool_name, purpose))
        _write(os.path.join(tool_dir, "tests", "test_tool.py"),
               _fill(templates.MODULE_TEST, name, tool_name, purpose))
        entry = {"module": os.path.join(tool_dir, "tool.py")}

    _write(os.path.join(tool_dir, "spec.json"),
           json.dumps(spec, indent=1, sort_keys=True) + "\n")
    _write(os.path.join(tool_dir, "README.md"), _readme(spec))
    spec["entry"] = entry
    return spec


def _readme(spec):
    caps = spec["capabilities"]
    lines = [
        "# %s (forged tool)" % spec["name"],
        "",
        "Purpose: %s" % spec["purpose"],
        "",
        "Kind: %s" % spec["kind"],
        "",
        "Declared capabilities (fence-screened; the sandbox enforces "
        "them):",
        "- reads: %s" % (caps.get("reads") or "nothing declared"),
        "- writes: %s" % caps["writes"],
        "- network: %s" % caps["network"],
        "",
        "Status flow: draft -> verified (sandbox) -> active "
        "(Matthew's approval only) -> disabled (reversible).",
        "See VERIFICATION.md after a verification run.",
        "",
    ]
    return "\n".join(lines)
