"""Per-step idempotence and per-HTTP-attempt, cross-worker budget admission."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
import threading
import time

from .common import CONCURRENCY, MAX_CALLS, digest, encode, require
from .gateway import Reply
from .journal import CAP, CAP_CNY, MAX_BYTES, REJECTIONS, RESERVE, RESERVE_CNY, decimal, unpacked

RETRIES = 2
# A transport retry is a separate, rate-limited request. Only the AMD points
# route tolerates a missing transport reply without a manual reconciliation.
AMD_TRANSIENT = frozenset(("transport", "limit", "retry"))
AMD_OUTAGE = 16
AMD_MAX_COOLDOWN = 300


class Pause(Exception):
    """Stop at the current durable boundary without inventing a result."""


class Meter:
    def __init__(self, journal, *, live, limit=None, monitor=None):
        self.journal = journal
        self.monitor = monitor
        self.live = live
        protocol = journal.get("manifest")["protocol"]
        self.amd = protocol.get("provider") == "amd"
        self.workers = protocol.get("concurrency", CONCURRENCY)
        self.interval = 60 / protocol["rpm"] if self.amd else 0
        if self.amd:
            # Radeon Cloud reports a daily points quota, not DeepSeek currency receipts.
            self.cap = self.reserve = self.cap_cny = self.reserve_cny = Decimal(0)
        else:
            self.cap = decimal(protocol["budget_usd"])
            require(0 < self.cap <= CAP, "budget must be positive and <= $3")
            self.reserve = RESERVE if live else Decimal(0)
            self.cap_cny = decimal(protocol.get("budget_cny") or CAP_CNY)
            require(0 < self.cap_cny <= CAP_CNY, "CNY budget must be positive and <= 20")
            self.reserve_cny = RESERVE_CNY if live else Decimal(0)
        self.limit = limit
        self.condition = threading.Condition(journal.lock)
        snapshot = journal.billing()
        # Avoid scanning tens of thousands of stored replies twice a second.
        # Status, resume and exports still read the authoritative journal.
        self.progress = snapshot
        self.booked = Decimal(0) if self.amd else decimal(snapshot["booked_usd"])
        self.booked_cny = Decimal(0) if self.amd else decimal(snapshot["booked_cny"])
        self.active = set()
        self.sent = 0
        self.stopped = None
        self.rate_streak = 0
        self.outage_streak = 0
        self.cooldown = 0.0
        if snapshot["billing_anomaly"] or snapshot["in_flight"] or snapshot["ambiguous"]:
            self.stopped = "unreconciled_receipts"

    def stop(self, why):
        with self.condition:
            self.stopped = self.stopped or why
            self.condition.notify_all()

    def check(self):
        if not self.stopped and (
            self.journal.get("pause", False) or (self.monitor and self.monitor.interrupt_requested)
        ):
            self.stop("manual_pause")
        if self.stopped:
            raise Pause(self.stopped)

    def amd_backoff(self, seconds):
        # Wait without holding the journal lock. Honor pause even on a long
        # provider-directed cooldown and ignore notifications from other jobs.
        until = time.monotonic() + seconds
        with self.condition:
            while (left := until - time.monotonic()) > 0:
                self.check()
                self.condition.wait(timeout=min(0.5, left))

    def admit(self, job, step, ordinal, turn, prompt, stamp):
        with self.condition:
            while True:
                self.check()
                if self.limit is not None and self.sent >= self.limit:
                    self.stop("request_limit")
                    raise Pause(self.stopped)
                delay = self.cooldown - time.monotonic()
                if delay > 0:
                    self.condition.wait(timeout=min(0.3, delay))
                    continue
                if (
                    len(self.active) < self.workers
                    and self.booked + self.reserve <= self.cap
                    and self.booked_cny + self.reserve_cny <= self.cap_cny
                ):
                    break
                if not self.active:
                    self.stop("budget")
                    raise Pause(self.stopped)
                self.condition.wait(timeout=0.3)
            if prompt.kind.startswith("game") and self.journal.turn_count(job, turn) >= MAX_CALLS:
                return None
            number = self.journal.reserve(job, step, ordinal, turn, prompt, stamp, self.reserve)
            if self.amd and ordinal > 1:
                self.progress["retries"] += 1
            if self.interval:
                self.cooldown = time.monotonic() + self.interval
            self.booked += self.reserve
            self.booked_cny += self.reserve_cny
            self.sent += 1
            self.active.add(number)
            return number

    def settle(self, number, reply, state, elapsed, parsed):
        with self.condition:
            price = None
            try:
                if reply.price is not None:
                    price = decimal(reply.price)
            except (ValueError, InvalidOperation):
                pass
            # A missing receipt is never booked as zero. Only explicit rejections
            # without a provider charge release the entire reservation.
            charge = self.reserve if price is None else price
            if reply.price is None and reply.kind != "ok" and reply.status in REJECTIONS:
                charge = Decimal(0)
            charge_cny = self.reserve_cny if charge else Decimal(0)
            if reply.estimate is not None:
                require(price is None, "ambiguous price source")
                charge = decimal(reply.estimate["USD"])
                charge_cny = decimal(reply.estimate["CNY"])
            try:
                self.journal.settle(number, reply, state, elapsed, price, charge, parsed)
                if self.amd:
                    self.progress["rate_limits"] += int(reply.status == 429)
                    usage = self.progress["usage"]
                    for k, v in (reply.usage or {}).items():
                        if v is not None:
                            usage[k] = usage.get(k, 0) + v
                self.booked += charge - self.reserve
                self.booked_cny += charge_cny - self.reserve_cny
                if reply.status == 429:
                    self.rate_streak += 1
                    self.cooldown = max(self.cooldown, time.monotonic() + max(1, reply.retry_after))
                    if reply.retry_after > (AMD_MAX_COOLDOWN if self.amd else 60) or (
                        not self.amd and self.rate_streak >= 3
                    ):
                        self.stop("rate_limited")
                elif reply.kind == "ok":
                    self.rate_streak = 0
                if self.amd:
                    if reply.kind in AMD_TRANSIENT:
                        self.outage_streak += 1
                        if self.outage_streak >= AMD_OUTAGE:
                            self.stop("gateway_unavailable")
                    elif reply.kind == "ok":
                        self.outage_streak = 0
                if (
                    charge > self.reserve
                    or charge_cny > self.reserve_cny
                    or (not self.amd and price is None and reply.estimate is None and reply.kind == "ok")
                ):
                    self.stop("billing_anomaly")
                elif state in ("fatal", "unknown"):
                    self.stop("gateway_" + state)
            except BaseException:
                self.stop("receipt_write_failed")
                raise
            finally:
                self.active.remove(number)
                self.condition.notify_all()
        return price


def parse(text, valid):
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and valid(obj):
            encode(obj).encode("utf-8")
            return obj
    except (TypeError, ValueError, OverflowError, RecursionError):
        pass
    return None


class Session:
    def __init__(self, key, meter, send):
        self.key, self.meter, self.send = key, meter, send
        self.journal = meter.journal
        self.missing_turn = None

    def checkpoint(self):
        self.meter.check()

    def event(self, name, **kwargs):
        if self.meter.monitor:
            self.meter.monitor.event(self.key, name, **kwargs)

    def cache(self, step, stamp, compute):
        def checked():
            self.checkpoint()
            self.event("activity_start", kind="native_docker" if not step.startswith("boundary") else "work")
            try:
                return compute()
            finally:
                self.event("activity_end")

        return self.journal.cache(self.key, step, stamp, checked)

    def __call__(self, step, prompt, valid, *, turn=0):
        if self.missing_turn == turn:
            # A technical failure must not elicit a different follow-up prompt.
            return None
        messages = prompt.messages()
        # MAX_BYTES bounds the USD/CNY reservation. Radeon uses a points quota
        # and keeps the full prompt, including long native game histories.
        if not self.meter.amd:
            require(len(encode(messages).encode()) <= MAX_BYTES, "prompt exceeds reserved size")
        stamp = digest(messages)
        old = self.journal.lookup(self.key, step, stamp)
        ordinal = 1
        if old:
            if old["state"] in ("ok", "invalid", "failed", "lost"):
                if self.meter.amd and old["state"] == "failed":
                    self.missing_turn = turn
                return None if old["state"] != "ok" else unpacked(old["parsed"])
            if old["state"] not in ("retry", "fatal"):
                self.meter.stop("unreconciled_receipts")
                raise Pause(self.meter.stopped)
            ordinal = old["ordinal"] + 1
        while True:
            number = self.meter.admit(self.key, step, ordinal, turn, prompt, stamp)
            if number is None:  # the per-turn cap includes transport retries
                if self.meter.amd:
                    self.missing_turn = turn
                return None
            self.event("decision_start", turn_idx=turn, round_no=turn)
            self.event("request_start", role=prompt.kind)
            started = time.monotonic()
            try:
                reply = self.send(prompt)
                if reply.kind == "ok" and prompt.kind == "game_adapter":
                    raw = dict(
                        text=reply.text,
                        usage=reply.usage,
                        cost_usd=reply.price,
                        finish_reason=reply.finish,
                        tool_calls=[],
                    )
                    parsed = raw if valid(raw) else None
                else:
                    parsed = parse(reply.text, valid) if reply.kind == "ok" else None
                if reply.kind == "ok":
                    state = "ok" if parsed is not None else "invalid"
                elif reply.kind == "fatal":
                    state = "fatal"
                elif self.meter.amd and reply.kind in AMD_TRANSIENT:
                    room = not prompt.kind.startswith("game") or self.journal.turn_count(self.key, turn) < MAX_CALLS
                    state = "retry" if ordinal <= RETRIES and room else "failed"
                elif reply.status is None or 200 <= reply.status < 300:
                    state = "unknown"
                elif reply.status == 429 or (reply.kind in ("retry", "limit") and ordinal <= RETRIES):
                    state = "retry"
                else:
                    state = "failed"
            except BaseException:
                self.meter.settle(
                    number, Reply(status=None, kind="exception"), "unknown", time.monotonic() - started, None
                )
                raise
            elapsed = time.monotonic() - started
            price = self.meter.settle(number, reply, state, elapsed, parsed)
            self.event(
                "request_record",
                row=dict(
                    ok=state == "ok",
                    status_code=reply.status,
                    cost_usd=None if price is None else float(price),
                    usage=reply.usage,
                    latency_s=elapsed,
                ),
            )
            self.event("request_end")
            self.event("decision_end")
            if state == "retry":
                self.event("backoff")
                self.checkpoint()
                wait = max(ordinal, reply.retry_after)
                if self.meter.amd:
                    wait = max(wait, 5 if ordinal == 1 else 15)
                if wait > (AMD_MAX_COOLDOWN if self.meter.amd else 60) or ordinal > RETRIES:
                    self.meter.stop("rate_limited")
                    raise Pause(self.meter.stopped)
                if self.meter.amd:
                    self.meter.amd_backoff(wait)
                elif reply.status != 429:
                    time.sleep(wait)
                ordinal += 1
            elif state in ("fatal", "unknown"):
                raise Pause(self.meter.stopped)
            else:
                if self.meter.amd and state == "failed":
                    self.missing_turn = turn
                return parsed
