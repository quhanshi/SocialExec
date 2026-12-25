"""Authoritative request journal: reported charge, explicit estimate, or unknown."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
import os
from dataclasses import dataclass, field
import math
from pathlib import Path
import threading
import time
import tomllib
import uuid

from socialrsi.runtime.storage import append_jsonl_atomic, read_jsonl
from socialrsi.runtime.billing import BudgetStop
from socialrsi.runtime.reasoning import ReasoningCoverage

ACTIVE_REQUEST = ContextVar("socialrsi_request_scope", default=None)


class RequestWriteError(BudgetStop):
    """A request was sent but we cannot confirm its journal entry."""
    reason = "request_journal_write_failed"


def amount(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return n if math.isfinite(n) and n >= 0 else None


def load_prices(root: Path) -> dict:
    path = root / "llm.toml"
    if not path.exists():
        return {}
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeError):
        raise ValueError("Invalid llm.toml pricing configuration") from None
    prices = {}
    tables = config.get("pricing", {})
    if not isinstance(tables, dict):
        raise ValueError("Expected pricing tables in llm.toml")
    for model, row in tables.items():
        if not isinstance(row, dict):
            raise ValueError("Expected [pricing.\"model-id\"] tables")
        a = amount(row.get("input_usd_per_million"))
        b = amount(row.get("output_usd_per_million"))
        if a is None or b is None:
            raise ValueError(f"Pricing for {model!r} requires two finite nonnegative USD rates")
        prices[model] = (a, b)
    return prices


def normalize_usage(usage):
    u = usage if isinstance(usage, dict) else {}
    inp = amount(u.get("prompt_tokens", u.get("input_tokens")))
    out = amount(u.get("completion_tokens", u.get("output_tokens")))
    total = amount(u.get("total_tokens"))
    if inp is not None and total is not None:
        out = max(out or 0, total-inp)
    result = {"input_tokens": int(inp) if inp is not None else None,
              "output_tokens": int(out) if out is not None else None,
              "reasoning_tokens": int(amount((u.get("completion_tokens_details") or {}).get("reasoning_tokens", u.get("reasoning_tokens"))) or 0)}
    # Cache hits are a subset of billed inputs. Record explicit zeros and
    # preserve missing data when a gateway does not forward cache statistics.
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    cached = amount(details.get("cached_tokens")) if isinstance(details, dict) else None
    if cached is None:
        cached = amount(u.get("prompt_cache_hit_tokens", u.get("cached_input_tokens")))
    if inp is not None and cached is not None and cached.is_integer() and cached <= inp:
        result["cached_input_tokens"] = int(cached)
    return result


def price_call(model, usage, prices, *, status=None, success=True):
    usage = usage if isinstance(usage, dict) else {}
    tokens = normalize_usage(usage)
    charge = amount(usage.get("cost"))
    if charge is not None:
        return charge, "provider_reported", tokens
    rates = prices.get(model)
    if rates is not None and tokens["input_tokens"] is not None and tokens["output_tokens"] is not None:
        return (tokens["input_tokens"] * rates[0] + tokens["output_tokens"] * rates[1]) / 1e6, "configured_estimate", tokens
    if not success and status in {400,401,402,403,404,405,422,429}:
        return None, "rejected_no_reported_charge", tokens
    return None, "unknown", tokens


def _accumulate(summary, row):
    origin = row.get("cost_origin", "unknown")
    ok = bool(row.get("ok"))
    status = row.get("status_code")
    accepted = isinstance(status, int) and 200 <= status < 300
    usage = row.get("usage") or {}
    missing = usage.get("input_tokens") is None or usage.get("output_tokens") is None
    summary["requests"] += 1
    summary["successful_requests"] += int(ok)
    summary["failed_requests"] += int(not ok)
    summary["rate_limits"] += int(status == 429)
    # A stream can fail after HTTP acceptance. The two groups overlap.
    summary["unknown_usage"] += int(missing)
    summary["failed_unknown_usage"] += int(missing and not ok)
    summary["accepted_unknown_usage"] += int(missing and accepted)
    summary["accepted_failed_unknown_usage"] += int(missing and accepted and not ok)
    for key in ("reasoning_tokens", "input_tokens", "output_tokens"):
        summary[key] += usage.get(key) or 0
    cached, total = usage.get("cached_input_tokens"), usage.get("input_tokens")
    if cached is not None and total is not None and 0 <= cached <= total:
        summary["cache_reported_requests"] += 1
        summary["cache_reported_input_tokens"] += total
        summary["cached_input_tokens"] = (summary["cached_input_tokens"] or 0) + cached
        summary["uncached_input_tokens"] = summary["cache_reported_input_tokens"] - summary["cached_input_tokens"]
    latency = amount(row.get("latency_s"))
    summary["missing_latency"] += int(latency is None)
    summary["sum_request_latency_s"] += latency or 0.0
    if origin == "provider_reported":
        summary["provider_reported_usd"] += row["cost_usd"]
    elif origin == "configured_estimate":
        summary["estimated_usd"] += row["cost_usd"]
    elif origin == "rejected_no_reported_charge":
        summary["rejected_unreported"] += 1
    else:
        summary["unpriced_requests"] += 1
        summary["unpriced_successes"] += int(ok)
    summary["accounted_usd"] = summary["provider_reported_usd"] + summary["estimated_usd"]
    # Keep the known subtotal, but never present it as a complete price.
    summary["cost_usd"] = (None if summary["unpriced_requests"] or summary["rejected_unreported"]
                           else summary["accounted_usd"])


def _empty():
    return dict(requests=0, successful_requests=0, failed_requests=0, rate_limits=0, reasoning_tokens=0,
                cached_input_tokens=None, uncached_input_tokens=None, cache_reported_requests=0, cache_reported_input_tokens=0,
                unknown_usage=0, failed_unknown_usage=0, accepted_unknown_usage=0, accepted_failed_unknown_usage=0,
                missing_latency=0, sum_request_latency_s=0.0, cost_usd=None,
                provider_reported_usd=0.0, estimated_usd=0.0,
                accounted_usd=0.0, unpriced_requests=0, unpriced_successes=0,
                rejected_unreported=0, input_tokens=0, output_tokens=0)


def usage_report(run_dir: Path, *, arm_by_key: dict[str, str] | None = None,
                 include_records: bool = False) -> dict:
    """All transport attempts, including retries and unfinished episodes.

    Token and latency sums include reported values only. HTTP 2xx acceptance
    and logical failure can coincide. Cost includes configured estimates and
    is null if any attempt lacks a price. Account drawdown is separate.
    """
    path = run_dir / "requests.jsonl"
    if not path.exists():
        rows = list(read_jsonl(run_dir / "ci_usage.jsonl"))
        return {**dict.fromkeys(_empty()), "mode": "legacy_unverified", "requests": len(rows),
                "legacy_logged_usd": sum(amount(r.get("cost_usd")) or 0 for r in rows)}
    total, roles, models = _empty(), defaultdict(_empty), defaultdict(_empty)
    arms = {arm: _empty() for arm in dict.fromkeys((arm_by_key or {}).values())}
    records = defaultdict(_empty)
    if include_records:
        records.update({key: _empty() for key in (arm_by_key or {})})
    coverage = ReasoningCoverage()
    for row in read_jsonl(path):
        coverage.add(row.get("reasoning_content"), (row.get("usage") or {}).get("reasoning_tokens"))
        for stats in (total, roles[row.get("role","unknown")], models[row.get("model","unknown")]):
            _accumulate(stats, row)
        if include_records:
            _accumulate(records[str(row.get("record_key") or "")], row)
        if arm_by_key is not None:
            arm = arm_by_key.get(row.get("record_key"), "unknown")
            if arm not in arms:
                arms[arm] = _empty()
            _accumulate(arms[arm], row)
    result = {"mode": "request_journal", **total, **coverage.counts(), "by_role": dict(roles), "by_model": dict(models)}
    if arm_by_key is not None:
        result["by_arm"] = arms
    if include_records:
        result["by_record"] = dict(records)
    return result


@dataclass
class RequestScope:
    journal: "UsageJournal"
    record_key: str
    attempt: int
    evaluated_model: str
    attempt_id: str
    blocked_reason: str | None = None
    attempt_usage: dict = field(default_factory=_empty)
    decision: tuple[int, int] | None = None


class UsageJournal:
    def __init__(self, run_dir: Path, prices: dict, *, streaming=False):
        self.streaming = streaming
        self.observer = None
        self.admission = None
        self.write_failed = False
        self.run_dir, self.prices = run_dir, prices
        self.path = run_dir / "requests.jsonl"
        self.lock = threading.RLock()
        self.total = _empty()
        for row in read_jsonl(self.path):
            _accumulate(self.total, row)
        self.path.touch(exist_ok=True)

    @contextmanager
    def scope(self, *, record_key, attempt, evaluated_model):
        token = ACTIVE_REQUEST.set(RequestScope(self, record_key, attempt, evaluated_model, uuid.uuid4().hex))
        try:
            yield
        finally:
            ACTIVE_REQUEST.reset(token)

    def snapshot(self):
        with self.lock:
            return dict(self.total)

    def record(self, scope, *, model, role, usage=None, status=None, success=True,
               request_id=None, alias=None, elapsed_s=None, reasoning_content=None):
        cost, origin, tokens = price_call(model, usage, self.prices, status=status, success=success)
        row = dict(ts=time.time(), record_key=scope.record_key, attempt=scope.attempt,
                   model=model, alias=alias, role=role, evaluated_model=scope.evaluated_model,
                   attempt_id=scope.attempt_id, status_code=status, ok=success,
                   request_id=request_id, usage=tokens, cost_usd=cost, cost_origin=origin,
                   latency_s=elapsed_s)
        if scope.decision is not None:
            row["turn_idx"], row["round_no"] = scope.decision
        with self.lock:
            # Count a received response even when fsync fails. Progress ahead
            # of requests.jsonl blocks a later restart with an understated bill.
            _accumulate(self.total, row)
            _accumulate(scope.attempt_usage, row)
            try:
                # Diagnostics belong to this physical request only. Observers receive metadata.
                append_jsonl_atomic(self.path, {**row, "reasoning_content": reasoning_content})
            except (OSError, TypeError, ValueError) as exc:
                self.write_failed = True
                scope.blocked_reason = RequestWriteError.reason
                raise RequestWriteError(RequestWriteError.reason) from exc
        self.emit(scope, "request_record", row=row)
        return row

    def emit(self, scope, event, **fields):
        observer = self.observer
        if observer is not None:
            try:
                observer(scope.record_key, event, **fields)
            except Exception:
                pass


def record_request(**kwargs):
    scope = ACTIVE_REQUEST.get()
    if scope is None:
        return None
    return scope.journal.record(scope, **kwargs)


def reprice_legacy(run_dir: Path, prices: dict, aliases: dict | None = None) -> dict:
    """Re-estimate old CI rows from token usage. Never infer prices from old cost_usd."""
    aliases = aliases or {}
    rows = list(read_jsonl(Path(run_dir) / "ci_usage.jsonl"))
    total = _empty()
    models = defaultdict(_empty)
    missing = set()
    for row in rows:
        alias = str(row.get("model") or "unknown")
        model = aliases.get(alias, alias)
        tokens = normalize_usage(row.get("usage"))
        cost, origin, _ = price_call(model, tokens, prices)
        if origin == "unknown":
            missing.add(model)
        priced = dict(cost_usd=cost, cost_origin=origin, usage=tokens, ok=True)
        _accumulate(total, priced)
        _accumulate(models[model], priced)
    return {"mode": "legacy_reestimate_not_invoice", **total,
            "legacy_logged_usd": sum(amount(r.get("cost_usd")) or 0 for r in rows),
            "missing_price_or_usage_models": sorted(missing),
            "aliases": aliases, "by_model": dict(models)}


def streaming_enabled():
    scope = ACTIVE_REQUEST.get()
    return bool(scope is not None and scope.journal.streaming)


def pulse(event, **fields):
    scope = ACTIVE_REQUEST.get()
    if scope is not None:
        scope.journal.emit(scope, event, **fields)


@contextmanager
def decision_scope(turn_idx: int, round_no: int):
    """Associate every physical retry with the focal decision, including repairs."""
    scope = ACTIVE_REQUEST.get()
    if scope is None:
        yield
        return
    previous = scope.decision
    scope.decision = turn_idx, round_no
    pulse("decision_start", turn_idx=turn_idx, round_no=round_no)
    try:
        yield
    finally:
        scope.decision = previous
        pulse("decision_end")


@contextmanager
def activity(kind):
    pulse("activity_start", kind=kind)
    try:
        yield
    finally:
        pulse("activity_end", kind=kind)


def diagnostic_error(exc):
    stderr = getattr(exc, "stderr", None)
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", "replace")
    return (f"{type(exc).__name__}: {exc}" + (f"; stderr: {stderr}" if stderr else ""))[:3000]


def guard_paid_request():
    scope=ACTIVE_REQUEST.get()
    if scope is None:
        return
    journal = scope.journal
    reason = journal.admission() if journal.admission else None
    if journal.write_failed:
        reason = RequestWriteError.reason
    if reason:
        scope.blocked_reason = reason
        raise BudgetStop(reason)
