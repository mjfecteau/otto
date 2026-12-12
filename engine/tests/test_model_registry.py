"""Unit tests for the frontier model registry and the image tool.

No network: Brain construction is exercised against a temp key file,
and the image handler against a stubbed _post_json returning a tiny
known PNG. Run: python3 -m unittest discover -s tests
"""
import base64
import copy
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import brains
import image_tools
import model_registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TINY_PNG_B64 = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4"
                "2mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def staging_cfg():
    with open(os.path.join(ROOT, "config.example.json")) as f:
        return json.load(f)


class RegistryConfigTests(unittest.TestCase):
    def test_staging_config_registers_the_full_project_set(self):
        models = {e["model"] for e in model_registry.entries(staging_cfg())}
        self.assertEqual(models, {
            "gpt-6.2-sol", "gpt-6.3-astra", "gpt-6.2-astra",
            "gpt-6.2-sol-healthcare", "gpt-6.3-astra-healthcare",
            "gpt-6.2-astra-healthcare", "gpt-6.1-terra", "gpt-live-1.1"})

    def test_roles(self):
        cfg = staging_cfg()
        self.assertEqual(model_registry.by_role(cfg, "everyday")["model"],
                         "gpt-6.2-sol")
        self.assertEqual(model_registry.by_role(cfg, "hard")["model"],
                         "gpt-6.3-astra")
        self.assertEqual(model_registry.by_role(cfg, "light")["model"],
                         "gpt-6.1-terra")
        specialists = [e["model"] for e in model_registry.entries(cfg)
                       if e["role"] == "specialist"]
        self.assertEqual(sorted(specialists),
                         ["gpt-6.2-astra", "gpt-6.2-astra-healthcare",
                          "gpt-6.2-sol-healthcare",
                          "gpt-6.3-astra-healthcare"])
        self.assertEqual(model_registry.by_role(cfg, "realtime-reserved")["model"],
                         "gpt-live-1.1")

    def test_find_by_id_and_model_name(self):
        cfg = staging_cfg()
        self.assertEqual(model_registry.find(cfg, "terra")["model"],
                         "gpt-6.1-terra")
        self.assertEqual(model_registry.find(cfg, "gpt-6.1-terra")["id"],
                         "terra")
        self.assertIsNone(model_registry.find(cfg, "no-such-model"))

    def test_image_models_from_config(self):
        self.assertEqual(model_registry.image_models(staging_cfg()),
                         {"default": "gpt-image-2.6-sunburst",
                          "variant": "gpt-image-2.6-flare"})


class MakeBrainTests(unittest.TestCase):
    def _cfg_with_temp_key(self):
        cfg = copy.deepcopy(staging_cfg())
        fd, path = tempfile.mkstemp()
        with os.fdopen(fd, "w") as f:
            f.write("test-key-not-real")
        self.addCleanup(os.unlink, path)
        fcfg = cfg["brains"]["frontier"]
        fcfg["api_key_env"] = "OTTO_TEST_KEY_THAT_IS_UNSET"
        fcfg["api_key_file"] = path
        return cfg

    def test_make_brain_swaps_model_and_clears_hard(self):
        brain = model_registry.make_brain(self._cfg_with_temp_key(), "terra")
        self.assertIsNotNone(brain)
        self.assertEqual(brain.model, "gpt-6.1-terra")
        self.assertIsNone(brain.model_hard)
        self.assertTrue(brain.enabled)
        self.assertEqual(brain.api_style, "responses")

    def test_make_brain_refuses_realtime_reserved(self):
        self.assertIsNone(model_registry.make_brain(
            self._cfg_with_temp_key(), "live"))

    def test_make_brain_unknown(self):
        self.assertIsNone(model_registry.make_brain(
            self._cfg_with_temp_key(), "nope"))


class PickBrainTerraTests(unittest.TestCase):
    def _brains(self):
        return {"local": SimpleNamespace(enabled=True),
                "frontier": SimpleNamespace(enabled=True)}

    def test_terra_light_off_keeps_local_default(self):
        import agent
        cfg = staging_cfg()
        cfg["routing"]["policy"] = "legacy"
        cfg["routing"]["terra_light"] = False
        name, _why = agent.pick_brain(cfg, self._brains(), "routine", None)
        self.assertEqual(name, "local")

    def test_terra_light_on_routes_routine_to_frontier(self):
        import agent
        cfg = staging_cfg()
        cfg["routing"]["policy"] = "legacy"
        cfg["routing"]["terra_light"] = True
        name, why = agent.pick_brain(cfg, self._brains(), "routine", None)
        self.assertEqual(name, "frontier")
        self.assertIn("terra", why)

    def test_terra_light_never_hijacks_private(self):
        import agent
        cfg = staging_cfg()
        cfg["routing"]["policy"] = "legacy"
        cfg["routing"]["terra_light"] = True
        name, _why = agent.pick_brain(cfg, self._brains(), "private", None)
        self.assertEqual(name, "local")


class ImageToolTests(unittest.TestCase):
    def setUp(self):
        self._orig_post = brains.Brain._post_json
        self.addCleanup(setattr, brains.Brain, "_post_json", self._orig_post)
        self._orig_cfg = image_tools._CFG
        self.seen = {}

        def fake_post(brain, endpoint, payload, cancel=None):
            self.seen["endpoint"] = endpoint
            self.seen["payload"] = payload
            return {"data": [{"b64_json": TINY_PNG_B64}]}

        brains.Brain._post_json = fake_post
        cfg = staging_cfg()
        cfg["brains"]["frontier"]["api_key_env"] = "OTTO_TEST_KEY_PRESENT"
        os.environ["OTTO_TEST_KEY_PRESENT"] = "test-key-not-real"
        image_tools._CFG = cfg

    def tearDown(self):
        brains.Brain._post_json = self._orig_post
        image_tools._CFG = self._orig_cfg
        os.environ.pop("OTTO_TEST_KEY_PRESENT", None)

    def test_generate_image_writes_png_and_reports_model(self):
        result = image_tools.generate_image({"prompt": "unit test red square"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["model"], "gpt-image-2.6-sunburst")
        self.assertEqual(self.seen["endpoint"], "/images/generations")
        self.assertEqual(self.seen["payload"]["model"], "gpt-image-2.6-sunburst")
        with open(result["path"], "rb") as f:
            self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
        os.unlink(result["path"])

    def test_variant_uses_flare(self):
        result = image_tools.generate_image(
            {"prompt": "unit test variant", "variant": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["model"], "gpt-image-2.6-flare")
        self.assertEqual(self.seen["payload"]["model"], "gpt-image-2.6-flare")
        os.unlink(result["path"])

    def test_prompt_required(self):
        result = image_tools.generate_image({"prompt": "  "})
        self.assertFalse(result["ok"])

    def test_register_with_key(self):
        os.environ["OPENAI_API_KEY"] = "test-key-not-real"
        try:
            status = image_tools.register(staging_cfg())
        finally:
            del os.environ["OPENAI_API_KEY"]
        self.assertIn("registered", status)
        names = [d["function"]["name"]
                 for d in __import__("tools").dynamic_defs()]
        self.assertIn("generate_image", names)


if __name__ == "__main__":
    unittest.main()
