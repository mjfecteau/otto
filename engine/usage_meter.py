"""Frontier spend meter (Phase 4B).

Meters Otto's frontier (paid API) usage per run and estimates its USD
cost from a price table in config (spend.prices). Local-brain work is
never metered: brains.py only reports calls from frontier brains.

Design rules:
- Append-only JSONL log at usage/usage.jsonl beside this file. One
  record per frontier call (kind "tokens") and per generated image
  (kind "image"), stamped with the current run id when a run context
  is open (agent.py main calls begin_run/end_run_lines).
- Prices are ESTIMATES. The config table is the source of truth and
  is Matthew's to edit; DEFAULT_PRICES below only mirrors the shipped
  config values so metering still works on a config with no spend
  block. Basis for the estimates is documented in SPEND-STATUS.md.
- A daily budget (spend.daily_budget_usd, null = unset) only ever
  WARNS -- in the end-of-run summary lines and in the /api/spend
  summary. Nothing in this module can block, delay or fail a run:
  every public function swallows its own errors.
- Reasoning tokens are recorded for information but priced as part of
  output tokens (the Responses API already includes them there), so
  they are never double-charged. Cached input tokens are priced at
  the cached rate when the table has one.
"""
import json
import os
import threading
from datetime import datetime

from runtime_paths import data_root
_HERE = str(data_root())
DEFAULT_LOG_PATH = os.path.join(_HERE, "usage", "usage.jsonl")

# Editable ESTIMATES, mirrored in config.json spend.prices (which wins
# whenever present). Per-1M-token USD for text models; per-image USD
# for image models.
DEFAULT_PRICES = {
    "models": {
        "gpt-6.2-sol": {"input_per_1m": 2.0, "cached_input_per_1m": 0.2,
                        "output_per_1m": 12.0},
        "gpt-6.3-astra": {"input_per_1m": 5.0, "cached_input_per_1m": 0.5,
                          "output_per_1m": 20.0},
        "gpt-6.2-astra": {"input_per_1m": 5.0, "cached_input_per_1m": 0.5,
                          "output_per_1m": 20.0},
        "gpt-6.1-terra": {"input_per_1m": 0.4, "cached_input_per_1m": 0.04,
                          "output_per_1m": 1.6},
        "gpt-6.2-sol-healthcare": {"input_per_1m": 2.0,
                                   "cached_input_per_1m": 0.2,
                                   "output_per_1m": 12.0},
        "gpt-6.3-astra-healthcare": {"input_per_1m": 5.0,
                                     "cached_input_per_1m": 0.5,
                                     "output_per_1m": 20.0},
        "gpt-6.2-astra-healthcare": {"input_per_1m": 5.0,
                                     "cached_input_per_1m": 0.5,
                                     "output_per_1m": 20.0},
    },
    "images": {
        "gpt-image-2.6-sunburst": 0.07,
        "gpt-image-2.6-flare": 0.04,
    },
    "default_model": {"input_per_1m": 2.0, "cached_input_per_1m": 0.2,
                      "output_per_1m": 12.0},
    "default_image_usd": 0.07,
}

_LOCK = threading.Lock()
_STATE = {
    "prices": None,          # merged price table (defaults + config)
    "budget": None,          # daily budget USD or None when unset
    "warn_fraction": 0.8,
    "log_path": DEFAULT_LOG_PATH,
    "run_id": None,
    "run_records": [],       # records belonging to the current run
}


def _merged_prices(spend_block):
    prices = {
        "models": dict(DEFAULT_PRICES["models"]),
        "images": dict(DEFAULT_PRICES["images"]),
        "default_model": dict(DEFAULT_PRICES["default_model"]),
        "default_image_usd": DEFAULT_PRICES["default_image_usd"],
    }
    given = (spend_block or {}).get("prices") or {}
    for model, rates in (given.get("models") or {}).items():
        merged = dict(prices["models"].get(model, {}))
        merged.update(rates or {})
        prices["models"][model] = merged
    prices["images"].update(given.get("images") or {})
    if given.get("default_model"):
        prices["default_model"].update(given["default_model"])
    if given.get("default_image_usd") is not None:
        prices["default_image_usd"] = given["default_image_usd"]
    return prices


def configure(cfg):
    """Load the spend block from a full agent config. Safe to call
    repeatedly; never raises."""
    try:
        spend = (cfg or {}).get("spend") or {}
        with _LOCK:
            _STATE["prices"] = _merged_prices(spend)
            budget = spend.get("daily_budget_usd")
            _STATE["budget"] = float(budget) if budget is not None else None
            try:
                _STATE["warn_fraction"] = float(
                    spend.get("warn_at_fraction", 0.8))
            except (TypeError, ValueError):
                _STATE["warn_fraction"] = 0.8
    except Exception:
        pass


def _prices():
    if _STATE["prices"] is None:
        _STATE["prices"] = _merged_prices(None)
    return _STATE["prices"]


def set_log_path(path):
    """Point the usage log elsewhere (tests)."""
    with _LOCK:
        _STATE["log_path"] = path


def reset_state():
    """Forget configuration and run context (tests)."""
    with _LOCK:
        _STATE["prices"] = None
        _STATE["budget"] = None
        _STATE["warn_fraction"] = 0.8
        _STATE["log_path"] = DEFAULT_LOG_PATH
        _STATE["run_id"] = None
        _STATE["run_records"] = []


def begin_run(run_id, cfg=None):
    """Open a run context: later records are stamped with run_id and
    collected for the end-of-run summary."""
    if cfg is not None:
        configure(cfg)
    with _LOCK:
        _STATE["run_id"] = run_id
        _STATE["run_records"] = []


def _append(record):
    """Append one record to the JSONL log and the current run. The
    in-memory copy is kept even if the disk write fails."""
    with _LOCK:
        _STATE["run_records"].append(record)
        path = _STATE["log_path"]
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError:
        pass


def _normalize_usage(usage):
    """Responses-API and chat-completions usage shapes -> (input,
    output, cached, reasoning) token counts, or None when the
    response carried no usable usage block."""
    if not isinstance(usage, dict):
        return None
    inp = usage.get("input_tokens", usage.get("prompt_tokens"))
    out = usage.get("output_tokens", usage.get("completion_tokens"))
    if inp is None and out is None:
        return None
    idet = (usage.get("input_tokens_details")
            or usage.get("prompt_tokens_details") or {})
    odet = (usage.get("output_tokens_details")
            or usage.get("completion_tokens_details") or {})
    try:
        return (int(inp or 0), int(out or 0),
                int(idet.get("cached_tokens") or 0),
                int(odet.get("reasoning_tokens") or 0))
    except (TypeError, ValueError):
        return None


def _token_cost(model, inp, out, cached):
    rates = _prices()["models"].get(model) or _prices()["default_model"]
    in_rate = float(rates.get("input_per_1m") or 0.0)
    cached_rate = rates.get("cached_input_per_1m")
    cached_rate = in_rate if cached_rate is None else float(cached_rate)
    out_rate = float(rates.get("output_per_1m") or 0.0)
    fresh = max(0, inp - cached)
    return (fresh * in_rate + cached * cached_rate + out * out_rate) / 1e6


def record_frontier_call(model, usage):
    """Meter one frontier brain call. Returns the estimated USD cost
    added (0.0 when the response had no usage block). Never raises."""
    try:
        norm = _normalize_usage(usage)
        if norm is None:
            return 0.0
        inp, out, cached, reasoning = norm
        cost = _token_cost(model, inp, out, cached)
        now = datetime.now()
        _append({
            "ts": now.isoformat(timespec="seconds"),
            "date": now.strftime("%Y-%m-%d"),
            "run": _STATE["run_id"],
            "kind": "tokens",
            "brain": "frontier",
            "model": model,
            "input_tokens": inp,
            "output_tokens": out,
            "cached_tokens": cached,
            "reasoning_tokens": reasoning,
            "cost_usd": round(cost, 6),
        })
        return cost
    except Exception:
        return 0.0


def record_image(model, count=1):
    """Meter generated images at the per-image price. Returns the
    estimated USD cost added. Never raises."""
    try:
        prices = _prices()
        per = prices["images"].get(model)
        if per is None:
            per = prices["default_image_usd"]
        cost = float(per) * int(count)
        now = datetime.now()
        _append({
            "ts": now.isoformat(timespec="seconds"),
            "date": now.strftime("%Y-%m-%d"),
            "run": _STATE["run_id"],
            "kind": "image",
            "brain": "frontier",
            "model": model,
            "images": int(count),
            "cost_usd": round(cost, 6),
        })
        return cost
    except Exception:
        return 0.0


def _read_records():
    try:
        with open(_STATE["log_path"], encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    records = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def today_total():
    """Estimated frontier spend (USD) recorded today, across all
    runs and processes, read fresh from the log."""
    today = datetime.now().strftime("%Y-%m-%d")
    return sum(float(r.get("cost_usd") or 0.0)
               for r in _read_records() if r.get("date") == today)


def run_totals():
    """Aggregates for the current run context."""
    totals = {"cost_usd": 0.0, "calls": 0, "images": 0,
              "input_tokens": 0, "output_tokens": 0, "by_model": {}}
    with _LOCK:
        records = list(_STATE["run_records"])
    for r in records:
        cost = float(r.get("cost_usd") or 0.0)
        totals["cost_usd"] += cost
        entry = totals["by_model"].setdefault(
            r.get("model"), {"cost_usd": 0.0, "input_tokens": 0,
                             "output_tokens": 0, "images": 0, "calls": 0})
        entry["cost_usd"] += cost
        entry["calls"] += 1
        if r.get("kind") == "image":
            totals["images"] += int(r.get("images") or 0)
            entry["images"] += int(r.get("images") or 0)
        else:
            totals["calls"] += 1
            totals["input_tokens"] += int(r.get("input_tokens") or 0)
            totals["output_tokens"] += int(r.get("output_tokens") or 0)
            entry["input_tokens"] += int(r.get("input_tokens") or 0)
            entry["output_tokens"] += int(r.get("output_tokens") or 0)
    return totals


def _budget_lines(today):
    """Warning lines for a given today-total. Warnings only -- the
    budget never blocks anything."""
    budget = _STATE["budget"]
    if budget is None:
        return [], " (no daily budget set)"
    pct = int(round(100.0 * today / budget)) if budget > 0 else 0
    suffix = " of $%.2f daily budget (%d%%)" % (budget, pct)
    lines = []
    if today >= budget:
        lines.append(
            "SPEND WARNING: today's estimated frontier spend ($%.4f) has "
            "passed the daily budget ($%.2f). Warning only -- runs are "
            "never blocked by the budget." % (today, budget))
    elif today >= _STATE["warn_fraction"] * budget:
        lines.append(
            "SPEND WARNING: today's estimated frontier spend ($%.4f) is "
            "above %d%% of the daily budget ($%.2f)."
            % (today, int(round(100 * _STATE["warn_fraction"])), budget))
    return lines, suffix


def end_run_lines():
    """End-of-run summary lines for the run log / CLI / GUI feed.
    Empty when the run used no frontier calls and no images (a purely
    local run costs $0 and gets no line). Closes the run context.
    Never raises."""
    try:
        totals = run_totals()
        with _LOCK:
            run_id = _STATE["run_id"]
            _STATE["run_id"] = None
            _STATE["run_records"] = []
        if totals["calls"] == 0 and totals["images"] == 0:
            return []
        parts = []
        for model in sorted(totals["by_model"]):
            e = totals["by_model"][model]
            if e["images"] and not e["input_tokens"]:
                parts.append("%d image(s) %s $%.4f"
                             % (e["images"], model, e["cost_usd"]))
            else:
                seg = "%s %s in / %s out tok $%.4f" % (
                    model, format(e["input_tokens"], ","),
                    format(e["output_tokens"], ","), e["cost_usd"])
                if e["images"]:
                    seg += " + %d image(s)" % e["images"]
                parts.append(seg)
        today = today_total()
        warnings, suffix = _budget_lines(today)
        head = "SPEND run %s: " % run_id if run_id else "SPEND: "
        line = (head + "est. $%.4f frontier (%s) | today est. $%.4f%s"
                % (totals["cost_usd"], "; ".join(parts), today, suffix))
        return [line] + warnings
    except Exception:
        return []


def spend_summary(cfg=None):
    """Today's spend picture for the GUI endpoint (/api/spend):
    totals, budget state, per-model and per-run breakdowns. Per-run
    totals keyed by run stamp are what the GUI shows as per-chat
    spend (each chat is one run)."""
    if cfg is not None:
        configure(cfg)
    today = datetime.now().strftime("%Y-%m-%d")
    by_model = {}
    runs = {}
    total = 0.0
    for r in _read_records():
        if r.get("date") != today:
            continue
        cost = float(r.get("cost_usd") or 0.0)
        total += cost
        entry = by_model.setdefault(
            r.get("model"), {"cost_usd": 0.0, "input_tokens": 0,
                             "output_tokens": 0, "images": 0})
        entry["cost_usd"] = round(entry["cost_usd"] + cost, 6)
        entry["input_tokens"] += int(r.get("input_tokens") or 0)
        entry["output_tokens"] += int(r.get("output_tokens") or 0)
        entry["images"] += int(r.get("images") or 0)
        run_id = r.get("run")
        if run_id:
            runs[run_id] = round(runs.get(run_id, 0.0) + cost, 6)
    budget = _STATE["budget"]
    warn = bool(budget is not None
                and total >= _STATE["warn_fraction"] * budget)
    over = bool(budget is not None and total >= budget)
    return {
        "date": today,
        "today_usd": round(total, 4),
        "budget_usd": budget,
        "warn_at_fraction": _STATE["warn_fraction"],
        "warn": warn,
        "over_budget": over,
        "by_model_today": by_model,
        "runs_today": runs,
    }
