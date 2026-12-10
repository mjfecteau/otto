#!/usr/bin/env python3
"""Forge sandbox module runner (full guard mode).

Usage: python3 _modulerun.py <workshop_dir>

Imports the forged tool module (tool.py) and calls run({}) under
the sandbox guard, printing the result dict as JSON. Used by the
verifier as the module-kind smoke test.
"""
import importlib.util
import json
import os
import sys


def main():
    workshop = sys.argv[1]
    path = os.path.join(workshop, "tool.py")
    spec = importlib.util.spec_from_file_location("forged_tool", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.run({})
    print(json.dumps({"ok": bool(isinstance(out, dict)
                                 and out.get("ok")),
                      "result": out}))


if __name__ == "__main__":
    main()
