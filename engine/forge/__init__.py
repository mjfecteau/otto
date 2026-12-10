"""Otto's Tool Forge: Otto building tools for itself.

Otto can scaffold a new tool (primarily a standalone MCP server),
have it verified in a sandbox (fence scan + generated tests + a live
smoke call, with secrets scrubbed, writes confined to the tool's
workshop folder, and network only as declared), and -- only with
Matthew's approval at the existing approval gate -- activate it.
Forged tools can never touch credentials, payments, message
sending, the approval machinery, or Otto's own engine, safety,
config or memory files; those fences are in forge/fences.py and no
approval overrides them.

Entry point for the engine: register_tools(), called from agent.py
immediately after init_capabilities.
"""
from .core import Forge
from .tools import register_tools

__all__ = ["Forge", "register_tools"]
