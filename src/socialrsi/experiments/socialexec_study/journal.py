"""Durable, single-writer batch state. Never infer spend from a balance change."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import zlib
from collections import Counter
from decimal import Decimal
from pathlib import Path

from socialrsi.runtime.reasoning import ReasoningCoverage

from .common import encode, require

CAP = Decimal("3")
# The two maximum tariffs cover 96 KiB of prompt plus 32,768 generated tokens.
RESERVE = Decimal("0.075")
CAP_CNY = Decimal("20")
RESERVE_CNY = Decimal("0.50")
MAX_BYTES = 98304
REJECTIONS = (400, 401, 402, 403, 404, 405, 422, 429)
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memo (
    job TEXT, step TEXT, stamp TEXT NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY(job,step));
CREATE TABLE IF NOT EXISTS results (job TEXT PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS faults (job TEXT, reason TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY, job TEXT NOT NULL, step TEXT NOT NULL, ordinal INTEGER NOT NULL,
    turn INTEGER, kind TEXT, stamp TEXT, prompt BLOB, admitted REAL, reserved TEXT NOT NULL,
    state TEXT NOT NULL, http INTEGER, elapsed REAL, usage TEXT, cost TEXT, charge TEXT,
    request_id TEXT, reply BLOB, parsed BLOB, finish TEXT, estimate TEXT, reasoning_content TEXT, UNIQUE(job,step,ordinal));
CREATE INDEX IF NOT EXISTS decision ON attempts(job,turn);
"""


def packed(value):
    return zlib.compress(encode(value).encode(), 3)


def unpacked(value):
    return json.loads(zlib.decompress(value))


def decimal(value):
    require(not isinstance(value, bool), "invalid USD")
    amount = Decimal(str(value))
    require(amount.is_finite() and amount >= 0, "nonfinite or negative USD")
    return amount


def manifest(suite, only, settings, jobs):
    return dict(suite=suite, only=list(only), protocol=settings, jobs={j.record_key: j.spec for j in jobs})


def compatible(old, new, extend=False):
    if old == new:
        return
    require(
        extend
        and old["suite"] == "pilot"
        and new["suite"] == "screen"
        and old["protocol"] == new["protocol"]
        and all(new["jobs"].get(k) == v for k, v in old["jobs"].items()),
        "run identity changed (inputs, code, budget, model or tools). Use a different run name",
    )


class Journal:
    def __init__(self, root, *, create=False):
        self.root = Path(root)
        path = self.root / "study.sqlite3"
        if create:
            self.root.mkdir(exist_ok=True, parents=True)
        require(create or path.is_file(), "unknown run")
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if create:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript(SCHEMA)
        # Archived gateway journals are readable without migrating or rewriting them.
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(attempts)")}
        self.has_estimate = "estimate" in columns
        self.has_reasoning = "reasoning_content" in columns

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()

    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM meta WHERE name=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, encode(value)))

    def bind(self, current, extend=False):
        old = self.get("manifest")
        if old is not None:
            compatible(old, current, extend)
        else:
            require(not self.count() and not self.finished(), "missing original manifest")
        self.set("manifest", current)

    def recover(self, *, seal_missing=False):
        """Under the run lock only. Never reissue an ambiguous paid attempt."""
        if self.get("manifest")["protocol"]["mode"] == "scripted":
            # Lost fixture responses carry no external effects and are deterministic.
            with self.lock, self.db:
                self.db.execute("DELETE FROM attempts WHERE state='pending' AND reserved='0'")
        elif seal_missing:
            with self.lock, self.db:
                self.db.execute(
                    "UPDATE attempts SET state='lost',charge=reserved WHERE state IN ('pending','unknown')"
                )

    def count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]

    def finished(self):
        with self.lock:
            return {r[0] for r in self.db.execute("SELECT job FROM results")}

    def results(self):
        with self.lock:
            return {k: unpacked(v) for k, v in self.db.execute("SELECT job,data FROM results ORDER BY job")}

    def finish(self, key, result):
        data = packed(result)
        with self.lock, self.db:
            self.db.execute("INSERT INTO results VALUES(?,?)", (key, data))

    def fault(self, key, reason):
        with self.lock, self.db:
            self.db.execute("INSERT INTO faults VALUES(?,?,?)", (key, reason, time.time()))

    def cache(self, key, step, stamp, compute):
        with self.lock:
            row = self.db.execute(
                "SELECT stamp,data FROM memo WHERE job=? AND step=?", (key, step)
            ).fetchone()
        if row:
            require(stamp == row["stamp"], f"replay mismatch at {key}/{step}")
            return unpacked(row["data"])
        result = compute()
        blob = packed(result)
        with self.lock, self.db:
            self.db.execute("INSERT INTO memo VALUES(?,?,?,?)", (key, step, stamp, blob))
        return result

    def lookup(self, key, step, stamp):
        with self.lock:
            row = self.db.execute(
                "SELECT state,stamp,ordinal,parsed FROM attempts WHERE job=? AND step=? "
                "ORDER BY ordinal DESC LIMIT 1",
                (key, step),
            ).fetchone()
        if row:
            require(stamp == row["stamp"], f"request changed at {key}/{step}")
        return row

    def reserve(self, key, step, ordinal, turn, prompt, stamp, amount):
        with self.lock, self.db:
            if not self.has_reasoning:
                self.db.execute("ALTER TABLE attempts ADD COLUMN reasoning_content TEXT")
                self.has_reasoning = True
            result = self.db.execute(
                "INSERT INTO attempts(job,step,ordinal,turn,kind,stamp,prompt,admitted,reserved,state) "
                "VALUES(?,?,?,?,?,?,?,?,?,'pending')",
                (
                    key,
                    step,
                    ordinal,
                    turn,
                    prompt.kind,
                    stamp,
                    packed(prompt.messages()),
                    time.time(),
                    str(amount),
                ),
            )
            return result.lastrowid

    def settle(self, number, response, state, elapsed, price, charge, answer):
        # The receipt and the reusable answer have exactly the same commit point.
        with self.lock, self.db:
            cur = self.db.execute(
                "UPDATE attempts SET state=?,http=?,elapsed=?,usage=?,cost=?,charge=?,request_id=?,"
                "reply=?,parsed=?,finish=?,estimate=?,reasoning_content=? WHERE id=? AND state='pending'",
                (
                    state,
                    response.status,
                    elapsed,
                    encode(response.usage),
                    None if price is None else str(price),
                    str(charge),
                    response.request_id,
                    packed(response.text),
                    packed(answer),
                    response.finish,
                    encode(response.estimate) if response.estimate is not None else None,
                    response.reasoning_content,
                    number,
                ),
            )
            require(cur.rowcount == 1, "attempt has no outstanding reservation")

    def turn_count(self, key, turn):
        with self.lock:
            return self.db.execute(
                "SELECT COUNT(*) FROM attempts WHERE job=? AND turn=?", (key, turn)
            ).fetchone()[0]

    def billing(self):
        with self.lock:
            column = "estimate" if self.has_estimate else "NULL AS estimate"
            saved = "reasoning_content IS NOT NULL" if self.has_reasoning else "0"
            rows = list(
                self.db.execute(
                    "SELECT job,ordinal,state,http,usage,cost,charge,reserved," + column +
                    "," + saved + " AS has_text FROM attempts"
                )
            )
        return totals(rows, amd=self.get("manifest", {}).get("protocol", {}).get("provider") == "amd")

    def export(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM attempts ORDER BY id")
            for row in rows:
                item = dict(row)
                item.setdefault("reasoning_content", None)
                for name in ("prompt", "reply", "parsed"):
                    if item[name] is not None:
                        item[name] = unpacked(item[name])
                if item["usage"]:
                    item["usage"] = json.loads(item["usage"])
                item["estimate"] = json.loads(item["estimate"]) if item.get("estimate") else None
                yield item

    def status(self):
        meta = self.get("manifest")
        require(meta, "uninitialized run")
        with self.lock:
            total = len(meta["jobs"])
            done = self.finished()
            active = self.get("activity", {})
            errors = {
                k: reason
                for k, reason in self.db.execute("SELECT job,reason FROM faults ORDER BY ts")
                if k not in done
            }
            billing = self.billing()
        mode = meta["protocol"]["mode"]
        return dict(
            suite=meta["suite"],
            mode=mode,
            jobs=total,
            completed=len(done),
            unfinished=sorted(set(meta["jobs"]) - done),
            faults=errors,
            **active,
            pause_requested=self.get("pause", False),
            budget_usd=meta["protocol"].get("budget_usd"),
            budget_cny=meta["protocol"].get("budget_cny"),
            account=self.get("account"),
            gateway_requests=billing["attempts"] if mode == "live" else 0,
            **billing,
        )


def totals(rows, *, amd=False):
    actual = held = charged = Decimal(0)
    estimated_usd = estimated_cny = held_cny = charged_cny = Decimal(0)
    counts, usage = Counter(), Counter()
    coverage = ReasoningCoverage()
    bad = False
    for row in rows:
        state = row["state"]
        counts[state] += 1
        counts["retries"] += int(row["ordinal"] > 1)
        counts["rate_limits"] += int(row["http"] == 429)
        reserve = decimal(row["reserved"])
        if state == "pending":
            held += reserve
            if reserve == RESERVE:
                held_cny += RESERVE_CNY
            continue
        cost = decimal(row["cost"]) if row["cost"] is not None else None
        charge = decimal(row["charge"])
        estimate = row["estimate"] if "estimate" in row.keys() else None
        if isinstance(estimate, str):
            estimate = json.loads(estimate)
        # Older journals recorded a rejected, unpriced request as zero. Keep it
        # out of the priced subtotal even when reading those archives.
        rejected = (
            state not in ("ok", "invalid")
            and row["http"] in REJECTIONS
            and cost in (None, Decimal(0))
            and charge == 0
        )
        if estimate is not None:
            require(cost is None and charge == decimal(estimate["USD"]), "inconsistent tariff estimate")
            cny = decimal(estimate["CNY"])
            estimated_usd += charge
            estimated_cny += cny
            charged_cny += cny
            counts["estimated"] += 1
            bad |= cny > RESERVE_CNY
        else:
            require(
                (cost is None and (charge == reserve or rejected)) or cost == charge, "inconsistent receipt"
            )
            if reserve == RESERVE and charge > 0:
                charged_cny += RESERVE_CNY
        bad |= charge > reserve or (not amd and cost is None and estimate is None and state in ("ok", "invalid"))
        charged += charge
        actual += cost or 0
        counts["unpriced"] += int(cost is None and estimate is None and not rejected)
        counts["rejected_without_charge"] += int(rejected)
        tokens = json.loads(row["usage"] or "{}")
        coverage.add(row["has_text"] if "has_text" in row.keys() else False, tokens.get("reasoning_tokens"))
        for k, v in tokens.items():
            if v is not None:
                usage[k] += v
    return dict(
        attempts=len(rows),
        **coverage.counts(),
        retries=counts["retries"],
        in_flight=counts["pending"],
        ambiguous=counts["unknown"],
        sealed_missing=counts["lost"],
        failed_requests=len(rows) - counts["pending"] - counts["ok"],
        parse_failures=counts["invalid"],
        rate_limits=counts["rate_limits"],
        unpriced=counts["unpriced"],
        billing_anomaly=bad,
        rejected_without_charge=counts["rejected_without_charge"],
        successful_requests=counts["ok"],
        failure_rate=(
            (len(rows) - counts["pending"] - counts["ok"]) / (len(rows) - counts["pending"])
            if len(rows) > counts["pending"]
            else None
        ),
        reported_usd=None if amd else str(actual),
        estimated_requests=counts["estimated"],
        estimated_usd=None if amd else str(estimated_usd),
        estimated_cny=None if amd else str(estimated_cny),
        held_cny=None if amd else str(held_cny),
        booked_cny=None if amd else str(charged_cny + held_cny),
        held_usd=None if amd else str(held),
        booked_usd=None if amd else str(charged + held),
        usage=dict(usage),
    )
