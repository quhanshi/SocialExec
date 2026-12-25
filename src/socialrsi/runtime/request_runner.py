"""Per-request persistence, shared-quota scheduling and paid-attempt accounting."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any, Callable


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    with pending.open("w", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    pending.replace(path)


@contextmanager
def run_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".replay.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("This replay directory is locked by another process") from exc
        yield


@dataclass(frozen=True)
class Reply:
    content: str = ""
    status: int | None = None
    request_id: str | None = None
    model: str | None = None
    usage: dict = field(default_factory=dict)
    error: str | None = None
    kind: str = "ok"
    retry_after: float | None = None
    finish_reason: str | None = None
    reasoning_content: str | None = field(default=None, repr=False)


def retry_after_seconds(headers: Any) -> float | None:
    milliseconds = headers.get("retry-after-ms")
    after = headers.get("retry-after")
    try:
        if milliseconds is not None:
            return max(0.0, float(milliseconds) / 1000)
        if after is not None:
            try:
                return max(0.0, float(after))
            except ValueError:
                return max(0.0, (parsedate_to_datetime(after) - datetime.now(timezone.utc)).total_seconds())
    except (OSError, OverflowError, ValueError, TypeError):
        pass
    return None


def response_kind(status: int, code: str, message: str = "") -> str:
    if status in (401, 402, 403) or code in {"insufficient_quota", "insufficient_balance", "invalid_api_key", "budget_exceeded"} or re.search(
        r"\binsufficient (?:balance|quota)\b", message, flags=re.I
    ):
        return "paused"
    if status == 429 or re.search(
        r"(?:rate[_ -]limit|(?:rpm|tpm|concurrency)[_ -]limit|too many requests)", f"{code} {message}", flags=re.I
    ):
        return "limit"
    return "retry" if status in (408, 409) or status >= 500 else "terminal"


class Gateway:
    """Use the same configured gateway and request parameters as Phase 14, with one SDK attempt."""

    def __init__(self, root: Path):
        from openai import AsyncOpenAI

        from socialrsi.env import load_credentials
        from socialrsi.runtime.transport import normalize_proxy_env as _normalize_proxy_env

        credentials = load_credentials(root)
        _normalize_proxy_env()
        self.client = AsyncOpenAI(api_key=credentials.api_key, base_url=credentials.base_url, max_retries=0, timeout=180)

    async def close(self):
        await self.client.close()

    async def __call__(self, payload: dict) -> Reply:
        import openai
        from socialrsi.env import wire_model
        from socialrsi.runtime.reasoning import response_reasoning

        try:
            wire = dict(payload)
            if "model" in wire:
                wire["model"] = wire_model(getattr(self.client, "base_url", ""), wire["model"])
            raw = await self.client.chat.completions.with_raw_response.create(**wire)
            value = raw.parse().model_dump()
        except openai.APIStatusError as exc:
            status = exc.status_code
            body = exc.body if isinstance(exc.body, dict) else {}
            error = body.get("error", body)
            code = str(error.get("code") or error.get("type") or "") if isinstance(error, dict) else ""
            message = str(error.get("message") or "") if isinstance(error, dict) else ""
            return Reply(
                status=status,
                request_id=exc.response.headers.get("x-request-id"),
                error=type(exc).__name__,
                kind=response_kind(status, code, message),
                retry_after=retry_after_seconds(exc.response.headers),
            )
        except (openai.APIConnectionError, openai.APITimeoutError, ValueError) as exc:
            return Reply(error=type(exc).__name__, kind="retry")
        choice = (value.get("choices") or [{}])[0]
        usage = value.get("usage") or {}
        return Reply(
            content=(choice.get("message") or {}).get("content") or "",
            status=raw.status_code,
            request_id=value.get("id") or raw.headers.get("x-request-id"),
            model=value.get("model"),
            usage={key: usage.get(key) for key in ("cost", "prompt_tokens", "completion_tokens", "total_tokens", "completion_tokens_details") if usage.get(key) is not None},
            finish_reason=choice.get("finish_reason"),
            reasoning_content=response_reasoning(value, api_key=getattr(self.client, "api_key", None)),
        )


class SharedQuota:
    """One logical queue for tested-model and judge aliases sharing the configured gateway."""

    def __init__(self, initial: int, maximum: int):
        if not 1 <= initial <= maximum:
            raise ValueError("Expected 1 <= initial concurrency <= maximum concurrency")
        self.target = initial
        self.maximum = maximum
        self.active = 0
        self.peak = 0
        self.cooldown = 0.0
        self.last_limit = -math.inf
        self.healthy = 0
        self.paused = False
        self.started = time.monotonic()
        self.timeline: list[dict] = []
        self.waiting: dict[object, tuple] = {}
        self.changed = asyncio.Condition()

    def log(self, event: str, **details):
        self.timeline.append({"t_s": round(time.monotonic() - self.started, 4), "event": event, "active": self.active, **details})

    async def acquire(self, key: str, priority: int) -> bool:
        token = object()
        async with self.changed:
            self.waiting[token] = (priority, fingerprint([1542, key]))
            try:
                while not self.paused:
                    remaining = self.cooldown - time.monotonic()
                    first = min(self.waiting, key=self.waiting.__getitem__)
                    if remaining <= 0 and self.active < self.target and token is first:
                        self.active += 1
                        self.peak = max(self.peak, self.active)
                        self.log("dispatch", key=key, target=self.target)
                        return True
                    if remaining > 0:
                        try:
                            await asyncio.wait_for(self.changed.wait(), timeout=remaining)
                        except TimeoutError:
                            pass
                    else:
                        await self.changed.wait()
                return False
            finally:
                del self.waiting[token]
                self.changed.notify_all()

    async def release(self, key: str, reply: Reply):
        async with self.changed:
            self.active -= 1
            now = time.monotonic()
            if reply.kind == "limit":
                delay = reply.retry_after if reply.retry_after is not None else 2.0
                coalesced = now < self.cooldown or now - self.last_limit < 2.5
                self.cooldown = max(self.cooldown, now + delay)
                self.healthy = 0
                prior = self.target
                if not coalesced:
                    self.last_limit = now
                    self.target = max(1, self.target // 2)
                self.log("rate_limit", key=key, status=reply.status, retry_after=delay, coalesced=coalesced, prior=prior, target=self.target)
            elif reply.kind == "paused":
                self.paused = True
                self.log("pool_paused", key=key, status=reply.status, error=reply.error)
            elif reply.kind == "ok" and now >= self.cooldown:
                self.healthy += 1
                if self.waiting and self.healthy >= 6 and self.target < self.maximum:
                    prior = self.target
                    self.target = min(self.maximum, self.target + 4)
                    self.healthy = 0
                    self.log("step_up", prior=prior, target=self.target)
            self.log("complete", key=key, status=reply.status, kind=reply.kind)
            self.changed.notify_all()


class Ledger:
    """Store the exact sent payload and every attempt, reserving cost before dispatch."""

    def __init__(self, directory: Path, *, limit: float | None, reserve: float, attempts: int):
        if reserve <= 0 or not math.isfinite(reserve) or (limit is not None and (limit < 0 or not math.isfinite(limit))):
            raise ValueError("Expected finite nonnegative cap and positive per-attempt reserve")
        self.directory = directory
        self.limit = limit
        self.reserve = reserve
        self.attempts = attempts
        self.records: dict[str, list[dict]] = {}
        self.active: dict[str, float] = {}
        self.successes: dict[str, dict] = {}
        for path in sorted(directory.glob("*/*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            self.records.setdefault(row["key"], []).append(row)
            if row["result"] is not None:
                self.successes[row["key"]] = row

    def spend_rows(self):
        seen = set()
        for key, records in self.records.items():
            for row in records:
                if self.active.get(key) is not None and row is records[-1] and row["kind"] == "pending":
                    continue
                request_id = row["request_id"]
                if request_id is not None and request_id in seen:
                    continue
                if request_id is not None:
                    seen.add(request_id)
                yield row

    def spend(self) -> float:
        return math.fsum(row["cost_usd"] for row in self.spend_rows())

    def begin(self, key: str, payload: dict, role: str, owners: list[str]) -> dict | None:
        if self.limit is not None and self.spend() + math.fsum(self.active.values()) + self.reserve > self.limit:
            return None
        records = self.records.setdefault(key, [])
        row = {
            "key": key, "attempt": len(records) + 1, "role": role, "owners": owners[:],
            "payload": payload, "payload_hash": fingerprint(payload), "started_at": time.time(),
            "kind": "pending", "request_id": None, "cost_usd": self.reserve,
            "cost_origin": "reserve_pending_or_interrupted", "result": None,
        }
        save_json(self.directory / key / f"{row['attempt']:03d}.json", row)
        records.append(row)
        self.active[key] = self.reserve
        return row

    def settle(self, row: dict, reply: Reply, parsed: Any, parse_error: str | None):
        seen_cost = reply.usage.get("cost")
        if isinstance(seen_cost, (int, float)) and math.isfinite(seen_cost) and seen_cost >= 0:
            cost, origin = float(seen_cost), "provider"
        elif reply.status in {400, 401, 402, 403, 404, 422, 429}:
            cost, origin = 0.0, "http_rejected_no_reported_charge"
        else:
            cost, origin = row["cost_usd"], "reserve_without_reported_charge"
        row.update(
            request_id=reply.request_id, kind="parse_error" if parse_error else reply.kind,
            status=reply.status, returned_model=reply.model, usage=reply.usage, content=reply.content,
            cost_usd=cost, cost_origin=origin, error=parse_error or reply.error, result=parsed,
            finish_reason=reply.finish_reason, finished_at=time.time(),
            reasoning_content=reply.reasoning_content,
        )
        save_json(self.directory / row["key"] / f"{row['attempt']:03d}.json", row)
        del self.active[row["key"]]
        if parsed is not None:
            self.successes[row["key"]] = row

    def summary(self) -> dict:
        rows = list(self.spend_rows())
        roles = sorted({row["role"] for row in rows})
        return {
            "cap_usd": self.limit, "inflight_reserve_usd": math.fsum(self.active.values()),
            "accounted_usd": self.spend(),
            "reported_usd": math.fsum(row["cost_usd"] for row in rows if row["cost_origin"] == "provider"),
            "unreported_count": sum(row["cost_origin"].startswith("reserve_") for row in rows),
            "attempts": sum(map(len, self.records.values())), "unique_billing_rows": len(rows),
            "by_role": {role: {"attempts": sum(row["role"] == role for row in rows), "accounted_usd": math.fsum(row["cost_usd"] for row in rows if row["role"] == role)} for role in roles},
        }


class RequestRunner:
    def __init__(self, gateway: Any, ledger: Ledger, quota: SharedQuota):
        self.gateway = gateway
        self.ledger = ledger
        self.quota = quota
        self.pending: dict[str, asyncio.Task] = {}
        self.owners: dict[str, list[str]] = {}

    async def request(self, logical_key: Any, payload: dict, parse: Callable, *, owner: str, role: str, priority: int):
        key = fingerprint([logical_key, payload])
        owners = self.owners.setdefault(key, [])
        if owner not in owners:
            owners.append(owner)
        if key in self.ledger.successes:
            return {"key": key, "value": self.ledger.successes[key]["result"]}
        if key not in self.pending:
            self.pending[key] = asyncio.create_task(self._request(key, payload, parse, role, priority, owners))
        return await self.pending[key]

    async def _request(self, key: str, payload: dict, parse: Callable, role: str, priority: int, owners: list[str]):
        attempts = len(self.ledger.records.get(key, []))
        # Authentication and local budget errors are resumable when the operator fixes the cause.
        consumed = sum(row["kind"] != "paused" for row in self.ledger.records.get(key, []))
        error = "attempt_limit"
        for attempt in range(consumed, self.ledger.attempts):
            if not await self.quota.acquire(key, priority):
                error = "pool_paused"
                break
            row = self.ledger.begin(key, payload, role, owners)
            if row is None:
                await self.quota.release(key, Reply(kind="budget"))
                error = "budget_limit"
                break
            reply = await self.gateway(payload)
            parsed = None
            parse_error = None
            if reply.kind == "ok":
                try:
                    if reply.finish_reason in {"length", "content_filter"}:
                        raise ValueError("Incomplete response")
                    parsed = parse(reply.content)
                except (ValueError, TypeError, KeyError) as exc:
                    parse_error = type(exc).__name__
            self.ledger.settle(row, reply, parsed, parse_error)
            await self.quota.release(key, reply)
            if parsed is not None:
                return {"key": key, "value": parsed}
            error = parse_error or reply.error or reply.kind
            if reply.kind in {"paused", "terminal"}:
                break
            if reply.kind != "limit" and attempt + 1 < self.ledger.attempts:
                self.quota.log("task_retry", key=key, attempt=attempts + attempt + 1, reason=error)
                await asyncio.sleep(min(2 ** attempt, 4))
        return {"key": key, "value": None, "error": error}
