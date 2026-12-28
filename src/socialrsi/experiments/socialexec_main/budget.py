"""Two sequential, separately metered accounts for the paired development campaign."""
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
import json
import time
import tomllib

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require

ROOT = Path("runs/socialexec_main_20261227")
ROUTES = {
    "galaxy": (gateway.URL, 10, 13, 15),
    "second": ("https://api.tokenkey.dev", 20, 21, 30),
}
# Same account. Keep the closed scope/CT journal intact when transferring RHS.
ROUTES["pair"] = (*ROUTES["second"][:3], 10)
ROUTES["judge"] = (*ROUTES["second"][:3], 4.39)
FOLLOWUPS = {"pair": ("recheck/C","scope/F","scope/R"), "judge": ("judgment/rhs/",)}
TRIAL = 3
INPUT_BYTES = 48000


def credentials(route):
    host, url_line, key_line, _ = ROUTES[route]
    lines = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()

    def entry(line, name):
        return tomllib.loads(lines[line-1].lstrip("# ").strip())[name].strip()

    require(entry(url_line, "base_url").rstrip("/") == host, "profile address changed")
    key = entry(key_line, "api_key")
    require(key and not key.startswith("<"), "missing key")
    return gateway.BillingProvider(url=host+"/v1/usage", api_key=key, timeout=20)


def design(route):
    return dict(protocol="socialexec-main-1", provider=ROUTES[route][0], model=plan.MODEL,
                output_limit=gateway.OUTPUT_LIMITS[TRIAL], effort="low", temperature="omitted",
                max_parallel=16, images=plan.IMAGES, cap_usd=ROUTES[route][-1])


class CampaignMeter(ledger.Meter):
    # A distinct, pinned study can reuse the same endpoint with its own journal.
    shared_study = False

    def __init__(self, db, route):
        self.route = route
        self.endpoint = ROUTES[route][0]
        folder, config = self.settings(route)
        self.ceiling = gateway.nano(config["cap_usd"])
        super().__init__(folder, db, config, cap=self.ceiling)
        self.last_increase = time.monotonic()
        if (self.shared_study or route=="judge") and db.execute("SELECT 1 FROM req WHERE state='limit' LIMIT 1").fetchone():
            # A resumed transfer should not immediately burst back to the worker limit.
            self.max_active = 1

    def settings(self, route):
        return ROOT/route, design(route)

    def ask(self, scenario, turn, trial, messages):
        reply = super().ask(scenario, turn, trial, messages)
        if self.shared_study or self.route=="judge":
            # The shared endpoint's available concurrency varies while other users work.
            with self.lock:
                now = time.monotonic()
                if (not self.stop and self.max_active < plan.WORKERS and
                        now >= max(self.cooldown,self.last_increase) + 45):
                    self.last_increase = now
                    self.max_active += 1
                    self.delay = max(.15, self.delay / 1.7)
                    ledger.log(phase="resume_capacity",concurrency=self.max_active)
                    self.lock.notify_all()
        return reply

    def get_account(self):
        return credentials(self.route)

    def refresh(self):
        if not self.shared_study and self.route not in FOLLOWUPS:
            return super().refresh()
        # A shared wallet cannot identify costs attributable to this experiment.
        # The base meter still holds $0.10 per live request and 125% of each receipt.
        w = gateway.balance(self.account)
        self.db.execute("INSERT INTO wallet VALUES(?,?)", (time.time(),str(w)))
        self.drop = 0
        committed = self.held-self.active*self.request_hold
        self.capacity = min(self.cap, committed+gateway.nano(w))
        self.since = self.db.execute("SELECT coalesce(max(id),0) FROM req WHERE state='ok'").fetchone()[0]
        self.last_wallet = time.monotonic()
        if gateway.nano(w) < gateway.RESERVE:
            self.stop = "wallet_guard"

    def encode(self, messages, trial):
        return gateway.wire(messages, trial, byte_limit=INPUT_BYTES)


def existing():
    return [r for r in ROUTES if (ROOT/r/"loop.sqlite3").is_file()]


def status(db):
    stats = ledger.status(db)
    stats.update(dict(zip(["input", "output", "reasoning"], db.execute(
        "SELECT sum(ni),sum(no),sum(reason) FROM req WHERE state='ok'").fetchone())))
    matched = db.execute("SELECT v FROM pin WHERE k LIKE 'settled/%' ORDER BY rowid DESC LIMIT 1").fetchone()
    if matched:
        stats["confirmed"] = json.loads(matched[0])
    return stats


def report():
    out = {}
    for route in existing():
        with closing(ledger.open_db(ROOT/route, True)) as db:
            out[route] = status(db)
    return out


def confirm_receipts(db):
    """Remove initial margin only from reconciled successes. Never free an unknown hold."""
    s = status(db)
    require(not set(s["states"]) - {"ok","limit","denied","unresolved_held"}, "inflight or ambiguous requests")
    require((s["since_last_response"] or 0) >= 180 and s["drop"] is not None, "wait for delayed billing")
    delta = Decimal(s["drop"])
    require(delta > 0 and abs(delta - Decimal(s["estimated"])) <= Decimal("0.000001"), "unmatched balance")
    rows = db.execute("SELECT id,usd,model,reserved FROM req WHERE state='ok' ORDER BY id").fetchall()
    require(rows, "no completed receipts")
    final = [(gateway.nano(max(Decimal(usd), gateway.estimated_drop(usd, model))), idx)
             for idx,usd,model,_ in rows]
    require(all(0 < price <= row[3] for (price, _), row in zip(final, rows)), "receipt exceeds margin")
    # Keep the greater of the summed receipts and observed balance difference, rounded up.
    require(sum(price for price, _ in final) >= gateway.nano(delta), "unallocated debit")
    db.execute("BEGIN IMMEDIATE")
    try:
        db.executemany("UPDATE req SET reserved=? WHERE id=? AND state='ok'", final)
        ledger.pin(db, "settled/"+str(rows[-1][0]), dict(through=rows[-1][0], requests=len(rows),
                   estimated=s["estimated"], observed=str(delta.quantize(Decimal("0.00000001")))))
        db.commit()
    except BaseException:
        db.rollback()
        raise


def settle(route, *, close=False, recover=False, confirm=False):
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT/route)) as db:
        acct = credentials(route)
        ledger.pin(db, "account", ledger.binding(acct))
        ledger.pin(db, "design", design(route))
        db.execute("INSERT INTO wallet VALUES(?,?)", (time.time(), str(gateway.balance(acct))))
        if recover:
            # Even when the socket disappears we keep the entire per-call charge held.
            for row in db.execute("SELECT id,state,http,code FROM req WHERE state IN ('held','unknown')").fetchall():
                require(row["http"] in (None, 0, 500, 502, 503, 504, 520, 524), "check transport")
                db.execute("UPDATE req SET state='unresolved_held' WHERE id=?", (row["id"],))
        if confirm:
            require(route not in FOLLOWUPS,"shared account, keep all receipt margins")
            require(not db.execute("SELECT 1 FROM pin WHERE k='closed'").fetchone(), "campaign closed")
            confirm_receipts(db)
        s = status(db)
        if close:
            require(not set(s["states"]) - {"ok", "limit", "denied", "unresolved_held"}, "unsettled")
            fields = ("usd","estimated","protected","peak_guard") if route in FOLLOWUPS else ("drop","usd","estimated")
            require(s["drop"] is not None and max(Decimal(str(s[k])) for k in fields)
                    <= Decimal(str(ROUTES[route][-1])), "check balance")
            ledger.pin(db, "closed", True)
        return s


@contextmanager
def requests(route=None):
    """The same request can resume on a different host only after the first journal closes."""
    from contextlib import ExitStack
    import threading
    with ExitStack() as stack:
        if route:
            stack.enter_context(ledger.exclusive(ROOT))
        saved = {}
        for r in existing():
            if r != route:
                saved[r] = stack.enter_context(closing(ledger.open_db(ROOT/r, True)))
        meter = None
        lock = threading.RLock()
        if route:
            if route=="second" or route in FOLLOWUPS:
                require("galaxy" in saved and saved["galaxy"].execute(
                    "SELECT 1 FROM pin WHERE k='closed'").fetchone(), "close first journal first")
            if route in FOLLOWUPS:
                require("second" in saved and (ROOT/"second/PAUSE").exists(),"pause prior batch first")
                prior = saved["second"]
                require(prior.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] ==
                        dump(ledger.binding(credentials(route))), "shared account changed")
                require(not prior.execute("SELECT 1 FROM req WHERE state NOT IN ('ok','limit','denied')").fetchone(),
                        "unsettled previous requests")
                require(prior.execute("SELECT coalesce(sum(reserved),0) FROM req").fetchone()[0] +
                        gateway.nano(ROUTES["pair"][-1]) <= gateway.nano(ROUTES["second"][-1]),
                        "combined receipt budgets exceed second account allocation")
                if route=="judge":
                    require("pair" in saved and (ROOT/"sybil/PAUSE").exists(),
                            "pause free requests and finish the paid follow-up first")
                    pair = saved["pair"]
                    require(pair.execute("SELECT 1 FROM pin WHERE k='closed'").fetchone() and
                            pair.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] ==
                            dump(ledger.binding(credentials(route))), "unsealed or different follow-up account")
                    require(pair.execute("SELECT coalesce(sum(reserved),0) FROM req").fetchone()[0] +
                            gateway.nano(ROUTES[route][-1]) <= gateway.nano(ROUTES["pair"][-1]),
                            "RHS transfer exceeds remaining follow-up budget")
            folder = ROOT/route
            folder.mkdir(parents=True, exist_ok=True)
            db = stack.enter_context(closing(ledger.open_db(folder)))
            require(not db.execute("SELECT 1 FROM pin WHERE k='closed'").fetchone(), "campaign closed")
            meter = CampaignMeter(db, route)
            lock = meter.lock

        def ask(key, turn, messages):
            if route in FOLLOWUPS:
                require(key.startswith(FOLLOWUPS[route]),"unapproved follow-up task")
            body = gateway.wire(messages, TRIAL, byte_limit=INPUT_BYTES)
            with lock:
                for other in saved.values():
                    text = ledger.lookup(other, (key, turn, TRIAL), body)
                    if text is not None:
                        return text
            require(meter is not None, "offline request missing " + key + "/" + str(turn))
            return meter.ask(key, turn, TRIAL, messages)

        def store(tag, group, result):
            if meter:
                with lock:
                    db.execute("INSERT OR IGNORE INTO done VALUES (?,?,?,?)",
                               (tag, group, time.time(), dump(result)))
                    require(db.execute("SELECT payload FROM done WHERE scenario=?", (tag,)).fetchone()[0]
                            == dump(result), "result mismatch")
        try:
            yield ask, store, meter
        finally:
            if meter:
                meter.client.close()
                try:
                    meter.refresh()
                finally:
                    ledger.log(**status(db))
