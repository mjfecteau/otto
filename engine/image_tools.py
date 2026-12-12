"""Image generation tool -- Otto's first image capability.

Backed by the frontier image models from Matthew's OpenAI project
(config image_models: default gpt-image-2.6-sunburst, variant
gpt-image-2.6-flare), through the same key and endpoint as the
frontier brain. Generated PNGs are saved into generated-images/
beside this file; the tool result carries the absolute path and the
model that produced it.

Registered as a dynamic tool from tools.init_capabilities, exactly
like the browser tools: if no frontier API key resolves, register()
reports unavailable and Otto simply offers no image tool.
"""
import base64
import os
import re
import time
import urllib.request

import brains
import model_registry

from runtime_paths import data_root
from file_io import atomic_write_bytes
_HERE = str(data_root())
OUT_DIR = os.path.join(_HERE, "generated-images")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

_CFG = {}


def _frontier_brain():
    frontier_cfg = ((_CFG.get("brains") or {}).get("frontier") or {})
    return brains.Brain("frontier", frontier_cfg)


def generate_image(args):
    """Handler for the generate_image tool. Always returns a dict."""
    args = args or {}
    prompt = (args.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "prompt is required"}
    models = model_registry.image_models(_CFG)
    model = models["variant"] if args.get("variant") else models["default"]
    payload = {"model": model, "prompt": prompt}
    if args.get("size"):
        payload["size"] = args["size"]
    brain = _frontier_brain()
    if not brain.enabled:
        return {"ok": False,
                "error": "frontier brain not configured (no API key)"}
    try:
        data = brain._post_json("/images/generations", payload)
    except brains.BrainError as e:
        return {"ok": False, "error": str(e), "model": model}
    first = ((data or {}).get("data") or [{}])[0]
    if first.get("b64_json"):
        try:
            raw = base64.b64decode(first["b64_json"])
        except Exception as e:
            return {"ok": False, "error": "bad b64 image data: %s" % e,
                    "model": model}
    elif first.get("url"):
        try:
            with urllib.request.urlopen(first["url"], timeout=120) as resp:
                raw = resp.read()
        except Exception as e:
            return {"ok": False, "error": "image download failed: %s" % e,
                    "model": model}
    else:
        return {"ok": False,
                "error": "unexpected image response shape: %s"
                         % sorted(first.keys()),
                "model": model}
    if raw[:8] != _PNG_MAGIC:
        return {"ok": False, "error": "response was not a PNG",
                "model": model}
    os.makedirs(OUT_DIR, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", prompt.lower()).strip("-")[:40] or "image"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(OUT_DIR, "img-%s-%s.png" % (stamp, slug))
    counter = 1
    while os.path.exists(path):
        counter += 1
        path = os.path.join(OUT_DIR, "img-%s-%s-%d.png" % (stamp, slug, counter))
    atomic_write_bytes(path, raw)
    return {"ok": True, "path": path, "model": model,
            "bytes": len(raw), "prompt": prompt}


def _definition():
    return {
        "type": "function",
        "function": {
            "name": "generate_image",
            "description": (
                "Generate an image with the frontier image model and save "
                "it as a PNG in the generated-images folder. Returns the "
                "saved file path and the model used. Set variant=true to "
                "use the alternate image model."),
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string",
                               "description": "what to draw"},
                    "variant": {"type": "boolean",
                                "description": "use the variant image "
                                               "model instead of the "
                                               "default"},
                    "size": {"type": "string",
                             "enum": ["1024x1024", "1024x1536", "1536x1024"],
                             "description": "optional image size"},
                },
                "required": ["prompt"],
            },
        },
    }


def register(cfg):
    """Register generate_image with tools.py if a frontier API key
    resolves. Returns a status string; absence is not an error."""
    global _CFG
    _CFG = cfg or {}
    frontier_cfg = ((_CFG.get("brains") or {}).get("frontier") or {})
    if not brains.load_api_key(frontier_cfg):
        return "unavailable: no frontier API key"
    import tools as toolmod
    toolmod.register_dynamic_tool(_definition(),
                                  lambda a: generate_image(a),
                                  approval=False)
    models = model_registry.image_models(_CFG)
    return ("registered (default %s, variant %s)"
            % (models["default"], models["variant"]))
