"""A single shared USD budget. Record holds before sending and replay only exact requests."""
from contextlib import contextmanager, closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import threading
import time
import httpx

from socialrsi.runtime.reasoning import ReasoningCoverage

from .gateway import (URL, CAP, UNIT, RESERVE, balance, safe_account, guarded, estimated_drop,
                      nano, wire, decode)
from .plan import dump, sha, WORKERS, require


class Halt(RuntimeError):
    pass


def log(**kw):
    print(dump(dict(time=int(time.time()), **kw)), flush=True)


@contextmanager
def exclusive(path):
    """OS lock is released even on process death."""
    path.mkdir(exist_ok=True, parents=True)
    with (path/"run.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"0")
            f.flush()
        f.seek(0)
        import os
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def open_db(root, read=False):
    path = (Path(root)/"loop.sqlite3").resolve()
    db = sqlite3.connect(path.as_uri() + ("?mode=ro" if read else "?mode=rwc"), uri=True,
                         timeout=30, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    if not read:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS req(id INTEGER PRIMARY KEY, scenario TEXT, turn INTEGER, trial INTEGER,
            sig TEXT, body TEXT, started REAL, ended REAL, state TEXT, reserved INTEGER, http INTEGER,
            model TEXT, finish TEXT, ni INTEGER, no INTEGER, hit INTEGER, reason INTEGER, usd TEXT,
            answer TEXT, code TEXT, hints TEXT, reasoning_content TEXT);
        CREATE INDEX IF NOT EXISTS stage ON req(scenario, turn, trial);
        CREATE TABLE IF NOT EXISTS wallet(t REAL, val TEXT);
        CREATE TABLE IF NOT EXISTS done(scenario TEXT PRIMARY KEY, game TEXT, t REAL, payload TEXT);
        CREATE TABLE IF NOT EXISTS progress(scenario TEXT PRIMARY KEY, game TEXT, t REAL, turn INTEGER,
            status TEXT, version TEXT);
        CREATE TABLE IF NOT EXISTS pin(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS usage_log(t REAL, protected INTEGER, active INTEGER);
        """)
    return db


def status(db):
    states = dict(db.execute("SELECT state,count(*) FROM req GROUP BY state"))
    # Aggregation never needs to load the text itself. A sealed index-era run has only counts.
    columns = {r[1] for r in db.execute("PRAGMA table_info(req)")}
    saved = "reasoning_content IS NOT NULL" if "reasoning_content" in columns else "0"
    coverage = ReasoningCoverage()
    quoted = estimated = Decimal(0)
    for state, usd, model, tokens, present in db.execute(
            "SELECT state,usd,model,reason," + saved + " FROM req"):
        coverage.add(present, tokens)
        if state == "ok":
            quoted += Decimal(usd)
            estimated += estimated_drop(usd, model)
    times = db.execute("SELECT min(started),max(ended) FROM req").fetchone()
    held = db.execute("SELECT coalesce(sum(reserved),0) FROM req").fetchone()[0]
    w = [Decimal(x[0]) for x in db.execute("SELECT val FROM wallet ORDER BY rowid")]
    peak = db.execute("SELECT max(protected),max(active) FROM usage_log").fetchone()
    return dict(states=states, **coverage.counts(), done=dict(db.execute("SELECT game,count(*) FROM done GROUP BY game")),
                usd=str(quoted), estimated=str(estimated), drop=str(w[0]-w[-1]) if len(w)>1 else None,
                protected=round(held/UNIT,9), peak_guard=(peak[0] or 0)/UNIT, peak=peak[1] or 0,
                duration=round((times[1] or time.time())-times[0]) if times[0] else 0,
                since_last_response=round(time.time()-times[1]) if times[1] else None)


def binding(account):
    return sha("galaxy-loop-01-" + account.api_key)


def pin(db, key, value):
    db.execute("INSERT OR IGNORE INTO pin VALUES(?,?)", (key, dump(value)))
    require(db.execute("SELECT v FROM pin WHERE k=?", (key,)).fetchone()[0] == dump(value),
            "resume mismatch " + key)


def poll(root):
    with exclusive(root), closing(open_db(root)) as db:
        acct = safe_account()
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(binding(acct)),
                "wrong account")
        db.execute("INSERT INTO wallet VALUES(?,?)", (time.time(), str(balance(acct))))
        log(**status(db))


def lookup(db, key, payload):
    prior = db.execute("""SELECT sig,body,state,answer FROM req WHERE scenario=? AND turn=? AND trial=?
                       ORDER BY id DESC LIMIT 1""", key).fetchone()
    if not prior:
        return None
    require(prior["sig"] == sha(payload) and prior["body"] == payload, "cached prompt changed")
    if prior["state"] == "ok":
        return prior["answer"]
    if prior["state"] not in ("limit","denied","unresolved_held"):
        raise Halt("unreconciled request")
    return None


def offline(db):
    def read(scenario, turn, trial, messages):
        answer = lookup(db, (scenario,turn,trial), wire(messages,trial))
        require(answer is not None, "incomplete offline cache")
        return answer
    return read


class Meter:
    # The historical protocol remains pinned to its original account and ceiling.
    # Other campaigns can supply a separately pinned endpoint and spending limit.
    ceiling = CAP
    endpoint = URL
    # Campaigns may declare a tighter, separately pinned upper bound for small requests.
    request_hold = RESERVE

    def get_account(self):
        return safe_account()

    def __init__(self, root, db, manifest, *, cap=None):
        self.root, self.db = root, db
        self.cap = CAP if cap is None else cap
        require(type(self.cap) is int and RESERVE <= self.cap <= self.ceiling, "invalid meter budget")
        self.lock = threading.Condition(threading.RLock())
        self.account = self.get_account()
        pin(db, "design", manifest)
        pin(db, "account", binding(self.account))
        pin(db, "limits", [self.cap,RESERVE,"1.25"])
        if db.execute("SELECT 1 FROM req WHERE state NOT IN ('ok','limit','denied','unresolved_held')").fetchone():
            raise Halt("unknown request charge; reconcile first")
        # Do not modify historical journals on status, read-only replay or a rejected resume.
        if "reasoning_content" not in {row[1] for row in db.execute("PRAGMA table_info(req)")}:
            db.execute("ALTER TABLE req ADD COLUMN reasoning_content TEXT")
        self.held = db.execute("SELECT coalesce(sum(reserved),0) FROM req").fetchone()[0]
        self.initial = bool(db.execute("SELECT 1 FROM req WHERE state='ok'").fetchone())
        self.stop = None
        self.streak = self.limits = self.active = self.last = self.cooldown = 0
        self.max_active = WORKERS
        self.delay = .15
        self.refresh()
        self.client = httpx.Client(base_url=self.endpoint+"/v1/", headers={"Authorization":"Bearer "+self.account.api_key},
            timeout=httpx.Timeout(420, connect=20), follow_redirects=False,
            limits=httpx.Limits(max_connections=WORKERS, max_keepalive_connections=WORKERS))
        log(phase="ready", **status(db))

    def refresh(self):
        w = balance(self.account)
        self.db.execute("INSERT INTO wallet VALUES(?,?)", (time.time(), str(w)))
        first = Decimal(self.db.execute("SELECT val FROM wallet ORDER BY rowid LIMIT 1").fetchone()[0])
        self.drop = nano(max(first - w, 0))
        self.capacity = min(self.cap, nano(min(first,w)) + self.drop, nano(first))
        self.last_wallet = time.monotonic()
        self.since = self.db.execute("SELECT coalesce(max(id),0) FROM req WHERE state='ok'").fetchone()[0]
        if self.drop > self.cap or nano(w) < RESERVE:
            self.stop = "wallet_guard"

    def reserve(self, key, payload):
        with self.lock:
            cached = lookup(self.db, key, payload)
            if cached is not None:
                return None,cached
            amount = self.request_hold
            require(type(amount) is int and 0 < amount <= RESERVE, "invalid per-request hold")
            while True:
                if (self.root/"PAUSE").exists():
                    self.stop = "operator pause"
                if self.stop:
                    raise Halt(self.stop)
                now = time.monotonic()
                if now - self.last_wallet >= 120:
                    try:
                        self.refresh()
                    except Exception:
                        self.stop = "balance unavailable"
                    continue
                newer = self.db.execute(
                    "SELECT coalesce(sum(reserved),0) FROM req WHERE id>? OR state='held'", (self.since,)
                ).fetchone()[0]
                protected = max(self.held, self.drop + newer)
                if protected + amount > self.capacity:
                    if not self.active:
                        if self.held + amount <= self.capacity:
                            self.refresh()
                            if max(self.held,self.drop) + amount <= self.capacity:
                                continue
                        self.stop = "budget_guard"
                        raise Halt(self.stop)
                elif (self.active < (self.max_active if self.initial else 1)
                      and now >= self.cooldown and now - self.last >= self.delay):
                    r = self.db.execute("""INSERT INTO req(scenario,turn,trial,sig,body,started,state,reserved)
                                      VALUES(?,?,?,?,?,?,'held',?)""",
                                      (*key,sha(payload),payload,time.time(),amount))
                    self.held += amount
                    self.active += 1
                    self.last = now
                    self.db.execute("INSERT INTO usage_log VALUES(?,?,?)",
                                    (time.time(),protected+amount,self.active))
                    return r.lastrowid,None
                self.lock.wait(.18)

    def encode(self, messages, trial):
        return wire(messages, trial)

    def ask(self, scenario, turn, trial, messages):
        payload = self.encode(messages, trial)
        # The runner gives each scenario to exactly one worker under the process-wide file lock.
        key = scenario,turn,trial
        for retry in range(5):
            idx,cached = self.reserve(key,payload)
            if idx is None:
                return cached
            try:
                reply = self.client.post("chat/completions",content=payload.encode(),
                                         headers={"Content-Type":"application/json"})
                r = decode(reply,self.account.api_key)
            except Exception as exc:
                r = decode(None,None)
                r["detail"] = type(exc).__name__
            cost = guarded(r["price"])
            if r["state"] not in ("ok","limit","denied"):
                cost = max(RESERVE,cost)
            with self.lock:
                self.db.execute("""UPDATE req SET ended=?,state=?,reserved=?,http=?,model=?,finish=?,
                                 ni=?,no=?,hit=?,reason=?,usd=?,answer=?,code=?,hints=?,reasoning_content=? WHERE id=?""",
                    (time.time(),r["state"],cost,*(r[k] for k in (
                        "http","model","finish","ni","no","hit","reason","usd","answer","detail")),
                        dump(r.get("hints")),r.get("reasoning_content"),idx))
                self.held += cost-self.request_hold
                self.active -= 1
                if r["state"] == "ok":
                    if not self.initial:
                        log(phase="first",model=r["model"],usd=r["usd"])
                    self.initial = True
                    self.streak = 0
                    if idx % 32 == 0:
                        log(phase="meter",**status(self.db))
                elif r["state"] == "limit":
                    self.limits += 1
                    self.streak += 1
                    now = time.monotonic()
                    if now >= self.cooldown:
                        self.max_active = max(1,self.max_active//2)
                        self.delay = min(10,max(1.,self.delay*1.7))
                    delay = max(r["wait"],min(120,8*2**retry))
                    self.cooldown = max(self.cooldown,now+delay)
                    if self.streak >= 8 or self.limits >= 20 or delay>240 or retry == 4:
                        self.stop = "rate_limited"
                    log(phase="limit",tags=r.get("hints"),delay=delay,concurrency=self.max_active)
                else:
                    self.stop = "http_or_meter_guard"
                    log(phase="halt",http=r["http"],state=r["state"],tag=r["detail"])
                self.lock.notify_all()
            if r["state"] == "ok":
                return r["answer"]
            if self.stop or r["state"] != "limit":
                raise Halt(self.stop or "failed request")
        raise Halt("throttled")
