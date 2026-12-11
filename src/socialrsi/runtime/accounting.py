"""Authoritative request journal: reported charge, explicit estimate, or unknown."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
import os
from dataclasses import dataclass
import math
from pathlib import Path
import threading
import time
import tomllib
import uuid

from socialrsi.runtime.storage import append_jsonl_atomic, read_jsonl

ACTIVE_REQUEST = ContextVar("socialrsi_request_scope", default=None)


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
    return {"input_tokens": int(inp) if inp is not None else None,
            "output_tokens": int(out) if out is not None else None,
            "reasoning_tokens": int(amount((u.get("completion_tokens_details") or {}).get("reasoning_tokens", u.get("reasoning_tokens"))) or 0)}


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
    summary["requests"] += 1
    summary["successful_requests"] += int(bool(row.get("ok")))
    summary["rate_limits"] += int(row.get("status_code") == 429)
    summary["reasoning_tokens"] += row.get("usage", {}).get("reasoning_tokens") or 0
    summary["input_tokens"] += row.get("usage", {}).get("input_tokens") or 0
    summary["output_tokens"] += row.get("usage", {}).get("output_tokens") or 0
    if origin == "provider_reported":
        summary["provider_reported_usd"] += row["cost_usd"]
    elif origin == "configured_estimate":
        summary["estimated_usd"] += row["cost_usd"]
    elif origin == "rejected_no_reported_charge":
        summary["rejected_unreported"] += 1
    else:
        summary["unpriced_requests"] += 1
        summary["unpriced_successes"] += int(bool(row.get("ok")))
    summary["accounted_usd"] = summary["provider_reported_usd"] + summary["estimated_usd"]


def _empty():
    return dict(requests=0, successful_requests=0, rate_limits=0, reasoning_tokens=0,
                provider_reported_usd=0.0, estimated_usd=0.0,
                accounted_usd=0.0, unpriced_requests=0, unpriced_successes=0,
                rejected_unreported=0, input_tokens=0, output_tokens=0)


def usage_report(run_dir: Path) -> dict:
    path = run_dir / "requests.jsonl"
    if not path.exists():
        rows = list(read_jsonl(run_dir / "ci_usage.jsonl"))
        return {"mode": "legacy_unverified", "requests": len(rows),
                "legacy_logged_usd": sum(amount(r.get("cost_usd")) or 0 for r in rows),
                "provider_reported_usd": None, "estimated_usd": None,
                "accounted_usd": None, "unpriced_requests": None}
    total, roles, models = _empty(), defaultdict(_empty), defaultdict(_empty)
    for row in read_jsonl(path):
        for stats in (total, roles[row.get("role","unknown")], models[row.get("model","unknown")]):
            _accumulate(stats, row)
    return {"mode": "request_journal", **total, "by_role": dict(roles), "by_model": dict(models)}


@dataclass
class RequestScope:
    journal: "UsageJournal"
    record_key: str
    attempt: int
    evaluated_model: str
    attempt_id: str
    blocked_reason: str | None = None


class UsageJournal:
    def __init__(self, run_dir: Path, prices: dict, *, streaming=False):
        self.streaming = streaming
        self.observer = None
        self.admission = None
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
               request_id=None, alias=None, elapsed_s=None):
        cost, origin, tokens = price_call(model, usage, self.prices, status=status, success=success)
        row = dict(ts=time.time(), record_key=scope.record_key, attempt=scope.attempt,
                   model=model, alias=alias, role=role, evaluated_model=scope.evaluated_model,
                   attempt_id=scope.attempt_id, status_code=status, ok=success,
                   request_id=request_id, usage=tokens, cost_usd=cost, cost_origin=origin,
                   latency_s=elapsed_s)
        with self.lock:
            append_jsonl_atomic(self.path, row)
            _accumulate(self.total, row)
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
    if scope is not None and scope.journal.admission is not None:
        reason=scope.journal.admission()
        if reason:
            from socialrsi.runtime.billing import BudgetStop
            scope.blocked_reason=reason
            raise BudgetStop(reason)
