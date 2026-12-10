"""Unit tests for the frontier spend meter (Phase 4B).

No network: frontier Brain calls run against a stubbed _post_json
returning canned Responses/chat payloads with known usage blocks, and
the meter writes to a temp JSONL log. Run:
    python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import brains
import usage_meter

KEY_ENV = "OTTO_SPEND_TEST_KEY"

FRONTIER_CFG = {
    "base_url": "http://127.0.0.1:9/v1",
    "model": "gpt-6.2-sol",
    "api_key_env": KEY_ENV,
    "api_style": "responses",
    "timeout_secs": 5,
}

LOCAL_CFG = {
    "base_url": "http://127.0.0.1:9/v1",
    "model": "mistral-small3.2:24b-instruct-2506-q4_K_M",
    "api_key": "ollama",
    "timeout_secs": 5,
}

RESPONSES_OK = {
    "output": [{"type": "message", "content": [
        {"type": "output_text", "text": "hello"}]}],
    "usage": {"input_tokens": 10000, "output_tokens": 2000,
              "input_tokens_details": {"cached_tokens": 1000},
              "output_tokens_details": {"reasoning_tokens": 500}},
}

CHAT_OK = {
    "choices": [{"message": {"role": "assistant", "content": "hello"}}],
    "usage": {"prompt_tokens": 4000, "completion_tokens": 1000},
}


def spend_cfg(budget=None, warn=0.8):
    return {"spend": {"daily_budget_usd": budget,
                      "warn_at_fraction": warn,
                      "prices": {"models": {}, "images": {}}}}


class SpendMeterTests(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = "test-key-not-real"
        self.tmp = tempfile.mkdtemp(prefix="otto-spend-")
        self.log_path = os.path.join(self.tmp, "usage.jsonl")
        usage_meter.reset_state()
        usage_meter.set_log_path(self.log_path)
        usage_meter.configure(spend_cfg())
        self._orig_post = brains.Brain._post_json

    def tearDown(self):
        brains.Brain._post_json = self._orig_post
        if self._env is None:
            os.environ.pop(KEY_ENV, None)
        else:
            os.environ[KEY_ENV] = self._env
        usage_meter.reset_state()

    def stub_post(self, payload):
        brains.Brain._post_json = lambda self, ep, body, cancel=None: payload

    def records(self):
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path) as f:
            return [json.loads(line) for line in f if line.strip()]

    # ------------------------------------------------ accounting --

    def test_responses_usage_captured_and_priced_as_sol(self):
        self.stub_post(RESPONSES_OK)
        usage_meter.begin_run("run-sol", spend_cfg())
        brain = brains.Brain("frontier", dict(FRONTIER_CFG))
        msg = brain.chat([{"role": "user", "content": "hi"}], [])
        self.assertEqual(msg["content"], "hello")
        recs = self.records()
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertEqual(rec["model"], "gpt-6.2-sol")
        self.assertEqual(rec["run"], "run-sol")
        self.assertEqual(rec["input_tokens"], 10000)
        self.assertEqual(rec["output_tokens"], 2000)
        self.assertEqual(rec["cached_tokens"], 1000)
        self.assertEqual(rec["reasoning_tokens"], 500)
        # (9000 fresh * 2.0 + 1000 cached * 0.2 + 2000 out * 12.0) / 1e6
        self.assertAlmostEqual(rec["cost_usd"], 0.0422, places=6)
        totals = usage_meter.run_totals()
        self.assertAlmostEqual(totals["cost_usd"], 0.0422, places=6)

    def test_terra_priced_at_terra_rates(self):
        self.stub_post(RESPONSES_OK)
        usage_meter.begin_run("run-terra", spend_cfg())
        cfg = dict(FRONTIER_CFG)
        cfg["model"] = "gpt-6.1-terra"
        brain = brains.Brain("frontier", cfg)
        brain.chat([{"role": "user", "content": "hi"}], [])
        rec = self.records()[0]
        self.assertEqual(rec["model"], "gpt-6.1-terra")
        # (9000 * 0.4 + 1000 * 0.04 + 2000 * 1.6) / 1e6
        self.assertAlmostEqual(rec["cost_usd"], 0.00684, places=6)

    def test_chat_shape_usage_normalized(self):
        self.stub_post(CHAT_OK)
        usage_meter.begin_run("run-chat", spend_cfg())
        cfg = dict(FRONTIER_CFG)
        cfg["api_style"] = "chat"
        brain = brains.Brain("frontier", cfg)
        brain.chat([{"role": "user", "content": "hi"}], [])
        rec = self.records()[0]
        self.assertEqual(rec["input_tokens"], 4000)
        self.assertEqual(rec["output_tokens"], 1000)
        # (4000 * 2.0 + 1000 * 12.0) / 1e6
        self.assertAlmostEqual(rec["cost_usd"], 0.02, places=6)

    def test_missing_usage_does_not_crash_or_record(self):
        payload = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": "no usage here"}]}]}
        self.stub_post(payload)
        usage_meter.begin_run("run-nousage", spend_cfg())
        brain = brains.Brain("frontier", dict(FRONTIER_CFG))
        msg = brain.chat([{"role": "user", "content": "hi"}], [])
        self.assertEqual(msg["content"], "no usage here")
        self.assertEqual(self.records(), [])
        self.assertEqual(usage_meter.end_run_lines(), [])

    def test_local_brain_never_metered(self):
        self.stub_post(CHAT_OK)
        usage_meter.begin_run("run-local", spend_cfg())
        brain = brains.Brain("local", dict(LOCAL_CFG))
        brain.chat([{"role": "user", "content": "hi"}], [])
        self.assertEqual(self.records(), [])
        self.assertEqual(usage_meter.run_totals()["cost_usd"], 0.0)
        self.assertEqual(usage_meter.end_run_lines(), [])

    # ---------------------------------------------------- images --

    def test_image_cost_added_to_run(self):
        usage_meter.begin_run("run-img", spend_cfg())
        added = usage_meter.record_image("gpt-image-2.6-sunburst")
        self.assertAlmostEqual(added, 0.07, places=6)
        added = usage_meter.record_image("gpt-image-2.6-flare")
        self.assertAlmostEqual(added, 0.04, places=6)
        totals = usage_meter.run_totals()
        self.assertEqual(totals["images"], 2)
        self.assertAlmostEqual(totals["cost_usd"], 0.11, places=6)
        lines = usage_meter.end_run_lines()
        self.assertEqual(len(lines), 1)
        self.assertIn("SPEND", lines[0])
        self.assertIn("image", lines[0])
        self.assertIn("$0.1100", lines[0])

    # ---------------------------------------------- daily totals --

    def test_daily_totals_accumulate_across_runs(self):
        self.stub_post(RESPONSES_OK)
        brain = brains.Brain("frontier", dict(FRONTIER_CFG))
        usage_meter.begin_run("run-a", spend_cfg())
        brain.chat([{"role": "user", "content": "hi"}], [])
        lines_a = usage_meter.end_run_lines()
        usage_meter.begin_run("run-b", spend_cfg())
        brain.chat([{"role": "user", "content": "hi"}], [])
        usage_meter.end_run_lines()
        self.assertAlmostEqual(usage_meter.today_total(), 0.0844, places=6)
        self.assertIn("today est. $0.0422", lines_a[0])
        summary = usage_meter.spend_summary(spend_cfg())
        self.assertAlmostEqual(summary["today_usd"], 0.0844, places=4)
        self.assertEqual(sorted(summary["runs_today"]), ["run-a", "run-b"])
        self.assertAlmostEqual(
            summary["by_model_today"]["gpt-6.2-sol"]["cost_usd"],
            0.0844, places=6)

    # ----------------------------------------------------- budget --

    def test_warn_and_budget_lines_fire_and_never_block(self):
        cfg = spend_cfg(budget=0.10, warn=0.8)
        usage_meter.begin_run("run-warn", cfg)
        usage_meter.record_image("gpt-image-2.6-sunburst")  # 0.07 < 0.08
        lines = usage_meter.end_run_lines()
        self.assertFalse(any("WARNING" in line for line in lines))
        usage_meter.begin_run("run-over", cfg)
        # Still returns a cost -- the budget warns, it never blocks.
        added = usage_meter.record_image("gpt-image-2.6-sunburst")
        self.assertAlmostEqual(added, 0.07, places=6)
        lines = usage_meter.end_run_lines()
        self.assertTrue(any("WARNING" in line and "passed the daily budget"
                            in line for line in lines))
        summary = usage_meter.spend_summary(cfg)
        self.assertTrue(summary["warn"])
        self.assertTrue(summary["over_budget"])

    def test_warn_fraction_line_before_budget(self):
        # Fresh log so today's total lands in the warn band only:
        # 0.18 of a 0.20 budget is above 80% but below the budget.
        usage_meter.set_log_path(self.log_path + ".2")
        usage_meter.begin_run("run-mid2", spend_cfg(budget=0.20, warn=0.8))
        usage_meter.record_image("gpt-image-2.6-sunburst")
        usage_meter.record_image("gpt-image-2.6-sunburst")
        usage_meter.record_image("gpt-image-2.6-flare")      # 0.18 of 0.20
        lines = usage_meter.end_run_lines()
        self.assertTrue(any("above 80%" in line for line in lines))
        self.assertFalse(any("passed the daily budget" in line
                             for line in lines))


if __name__ == "__main__":
    unittest.main()
