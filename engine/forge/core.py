"""The Tool Forge facade: one object tying registry, scaffold,
sandbox and activation together.

Forge(root, config_path):
- root        -- the forge home (registry.json + workshop/ live
                 here; defaults to this package's directory, which
                 sits inside Otto's home, so config_path defaults to
                 the sibling config.json).
- config_path -- Otto's config.json, written only by activation.
"""
import os

from . import activate as _activate
from . import sandbox, scaffold
from .registry import Registry

HERE = str(__import__('runtime_paths').data_root()/'forge')


class Forge:
    def __init__(self, root=None, config_path=None):
        self.root = root or HERE
        self.workshop_root = os.path.join(self.root, "workshop")
        self.registry = Registry(self.root)
        if config_path is None:
            config_path = os.path.join(
                os.path.dirname(os.path.abspath(self.root)),
                "config.json")
        self.config_path = config_path

    # -- build ------------------------------------------------------
    def scaffold(self, name, purpose, kind="mcp", capabilities=None,
                 tool_name=None):
        spec = scaffold.scaffold(self.workshop_root, name, purpose,
                                 kind=kind, capabilities=capabilities,
                                 tool_name=tool_name)
        entry = self.registry.add({
            "name": spec["name"], "purpose": spec["purpose"],
            "kind": spec["kind"], "capabilities": spec["capabilities"],
            "tool_name": spec["tool_name"], "entry": spec["entry"]})
        return entry

    # -- verify -----------------------------------------------------
    def verify(self, name):
        return sandbox.verify(self.registry, self.workshop_root, name)

    # -- activate / disable ------------------------------------------
    def activate(self, name, gate):
        return _activate.activate(self.registry, self.config_path,
                                  name, gate)

    def disable(self, name):
        return _activate.disable(self.registry, self.config_path, name)

    # -- inspect ------------------------------------------------------
    def get(self, name):
        return self.registry.get(name)

    def list(self):
        out = []
        for name in self.registry.names():
            entry = self.registry.get(name)
            out.append({k: entry.get(k) for k in
                        ("name", "purpose", "kind", "status",
                         "capabilities", "config_key")})
        return out
