"""The forge registry: forge/registry.json, the ledger of every tool
Otto has built for itself.

Status flow (enforced here, nowhere else):

    draft --verify pass--> verified --approval + activate--> active
    draft <--verify fail-- verified        active --disable--> disabled
    disabled --approval + activate--> active

'verified' can only be set by the sandbox verifier. 'active' can only
be set by the approval-gated activation path. Nothing else in the
forge moves a status, and illegal transitions raise.
"""
import json
import os
from datetime import datetime

ALLOWED = {
    "draft": {"verified"},
    "verified": {"active", "draft"},
    "active": {"disabled"},
    "disabled": {"active"},
}


class ForgeError(Exception):
    pass


def _now():
    return datetime.now().isoformat(timespec="seconds")


class Registry:
    def __init__(self, root):
        self.root = root
        self.path = os.path.join(root, "registry.json")

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {"version": 1, "tools": {}}
        data.setdefault("version", 1)
        data.setdefault("tools", {})
        return data

    def save(self, data):
        os.makedirs(self.root, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)

    def get(self, name):
        entry = self.load()["tools"].get(name)
        return dict(entry) if entry else None

    def names(self):
        return sorted(self.load()["tools"].keys())

    def add(self, entry):
        data = self.load()
        name = entry["name"]
        if name in data["tools"]:
            raise ForgeError("tool %r already exists in the registry"
                             % name)
        entry = dict(entry, status="draft", created_at=_now(),
                     updated_at=_now(), verification=None,
                     config_key=None)
        data["tools"][name] = entry
        self.save(data)
        return dict(entry)

    def update(self, name, **fields):
        data = self.load()
        entry = data["tools"].get(name)
        if entry is None:
            raise ForgeError("unknown forged tool: %r" % name)
        entry.update(fields)
        entry["updated_at"] = _now()
        data["tools"][name] = entry
        self.save(data)
        return dict(entry)

    def set_status(self, name, new_status):
        data = self.load()
        entry = data["tools"].get(name)
        if entry is None:
            raise ForgeError("unknown forged tool: %r" % name)
        current = entry["status"]
        if new_status not in ALLOWED.get(current, set()):
            raise ForgeError(
                "illegal status transition for %r: %s -> %s"
                % (name, current, new_status))
        entry["status"] = new_status
        entry["updated_at"] = _now()
        data["tools"][name] = entry
        self.save(data)
        return dict(entry)
