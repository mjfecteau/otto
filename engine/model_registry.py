"""Frontier model registry.

Otto's frontier brain used to know exactly two models: config
brains.frontier.model (everyday) and .model_hard. Matthew's OpenAI
project allows more, so the full set now lives in config as the
top-level frontier_models block -- a list of entries:

    {"id": "sol",   "model": "gpt-6.2-sol",   "role": "everyday",
     "notes": "..."}
    {"id": "astra", "model": "gpt-6.3-astra", "role": "hard", ...}
    {"id": "terra", "model": "gpt-6.1-terra", "role": "light", ...}
    {"id": "sol-healthcare",   "model": "gpt-6.2-sol-healthcare",
     "role": "specialist", ...}
    {"id": "astra-healthcare", "model": "gpt-6.3-astra-healthcare",
     "role": "specialist", ...}
    {"id": "live",  "model": "gpt-live-1.1",  "role": "realtime-reserved",
     ...}

Roles: everyday = default frontier work; hard = the escalation tier;
light = fast/cheap tier (Auto routing may use it for routine tasks
only when config routing.terra_light is on, which is gated on the
harness scenarios in benchmarks/live_frontier.py); specialist =
selectable on request; realtime-reserved = registered but not usable
through the text APIs (gpt-live-1.1 refuses both /responses and
/chat/completions -- see model_inventory.py output, 2026-12-07).

Image models live in config image_models: {"default": ..., "variant":
...}; see image_tools.py.

Nothing in this module talks to the network by itself: make_brain()
just builds a brains.Brain from the frontier config with the model
swapped in.
"""
import copy

import brains

# Fallback used only if config has no brains.frontier_models block, so
# the registry never comes up empty on an older config.
DEFAULT_ENTRIES = [
    {"id": "sol", "model": "gpt-6.2-sol", "role": "everyday",
     "notes": "Default frontier brain (config brains.frontier.model)."},
    {"id": "astra", "model": "gpt-6.3-astra", "role": "hard",
     "notes": "Hard-task tier (config brains.frontier.model_hard)."},
    {"id": "astra-6.2", "model": "gpt-6.2-astra", "role": "specialist",
     "notes": "Previous hard-task tier; selectable on request."},
]

DEFAULT_IMAGE_MODELS = {"default": "gpt-image-2.6-sunburst",
                        "variant": "gpt-image-2.6-flare"}


def entries(cfg):
    """All registered frontier text models, as a list of dicts.

    The block lives at config top level (frontier_models), NOT inside
    brains: agent.py builds a Brain for every key in cfg["brains"],
    so a list in there would crash startup. A legacy brains-level
    block is still honoured as a fallback."""
    ents = (cfg or {}).get("frontier_models")
    if not ents:
        ents = ((cfg or {}).get("brains") or {}).get("frontier_models")
    if not ents:
        return [dict(e) for e in DEFAULT_ENTRIES]
    return [dict(e) for e in ents]


def find(cfg, key):
    """Look up an entry by registry id ('terra') or model name
    ('gpt-6.1-terra'). Returns None when unknown."""
    if not key:
        return None
    for entry in entries(cfg):
        if entry.get("id") == key or entry.get("model") == key:
            return entry
    return None


def by_role(cfg, role):
    """First entry with the given role, or None."""
    for entry in entries(cfg):
        if entry.get("role") == role:
            return entry
    return None


def make_brain(cfg, key):
    """Build a frontier brains.Brain running the registered model
    named by key (registry id or model name). Returns None when the
    model is unknown or the entry is not text-usable (realtime-reserved
    models refuse the text APIs). The returned brain shares the
    frontier config (endpoint, key resolution, reasoning effort,
    timeouts); only the model differs, and model_hard is cleared so a
    later hard-tag swap cannot silently change it."""
    entry = find(cfg, key)
    if entry is None or entry.get("role") == "realtime-reserved":
        return None
    frontier_cfg = ((cfg or {}).get("brains") or {}).get("frontier")
    if not frontier_cfg:
        return None
    cloned = copy.deepcopy(frontier_cfg)
    cloned["model"] = entry["model"]
    cloned["model_hard"] = None
    return brains.Brain("frontier", cloned)


def image_models(cfg):
    """{'default': model, 'variant': model} for image generation."""
    models = dict(DEFAULT_IMAGE_MODELS)
    configured = (cfg or {}).get("image_models") or {}
    for key in ("default", "variant"):
        if configured.get(key):
            models[key] = configured[key]
    return models
