"""Post-hoc native check. Both continuations start after the same first accepted plan."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import threading
import time

from socialrsi.experiments.socialexec_loop import ledger, gateway, plan
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_skill.commitment import study, policy, comparison
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study.statistics import clustered

TARGET = study.ROOT/"native_forks"
SOURCE = study.ROOT/"native_comparison"
REFERENCE = study.ROOT/"native_reference"


def selected(source):
    jobs = dict(study.panel("native"))
    selections = []
    for k, payload in source.execute("SELECT scenario,payload FROM done ORDER BY scenario"):
        pair = json.loads(payload)
        ref, ctrl = pair["Compare"], pair["Hf"]
        t = next((i for i, e in enumerate(ref["audit"], 1) if e.get("update")), None)
        if not t:
            continue
        diff = None
        for x, y in zip(ref["turns"], ctrl["turns"]):
            require(x["observation_sha256"] == y["observation_sha256"], "different shared observation")
            if x["move"] != y["move"]:
                diff = x["turn"]
                break
            require(x["public_feedback"] == y["public_feedback"], "different shared feedback")
        selections.append((jobs[k], t, ref, ctrl["score"], diff))
    return selections


def continuation(item, variant, saved, ask):
    job, cut, ref, *_ = item
    ws = policy.Workspace(job.data, policy.TREATMENT)
    history = ref["turns"]
    calls = 0

    def query(k, t, trial, msgs, eligible):
        nonlocal calls
        ws.prepare(msgs)
        if ws.arm == policy.TREATMENT:
            comparison.prepare(msgs)
        if t <= cut:
            text = saved("Compare/"+k, t, trial, msgs)
            if variant == "Off" and t == cut and trial == len(history[t-1]["attempts"])-1:
                # Only disable the private watch. Keep the exact move, requested automation,
                # free-form note and any policy edit. The following turns use Hf.
                reply = json.loads(text)
                require(ws.memory is None and reply.pop("watch") == ref["audit"][t-1]["update"],
                        "different registered plan")
                ws.arm = policy.CONTROL
                return dump(reply)
            return text
        if variant == "On" and t == cut+1 and not trial:
            # Same pre-action frame. Discard the prior answer and sample both suffixes anew.
            saved("Compare/"+k, t, trial, msgs)
        calls += 1
        return ask(variant+"/"+k, t, trial, msgs)

    try:
        result = runtime.episode(job, query, workspace_factory=lambda task: ws)
    except runtime.NoDecision as exc:
        require(exc.turn > cut, "failure in frozen history")
        return dict(score=None, failure="no_decision", turn=exc.turn, calls=calls)
    require(dump(result["turns"][:cut-1]) == dump(history[:cut-1]), "earlier trajectory changed")
    at, original = result["turns"][cut-1], history[cut-1]
    require(all(at[k] == original[k] for k in ("observation_sha256", "move", "base", "program",
                "public_feedback", "version", "backup", "note", "settled")), "registration action changed")
    require(at["auto"] == (variant == "Off" and ref["audit"][cut-1]["requested_auto"]), "wrong handoff")
    require(variant == "On" or all(not e.get("checked") for e in ws.events), "disabled plan was consulted")
    return dict(score=result["score"], calls=calls, suffix=len(result["turns"])-cut,
                checked=sum(bool(e.get("checked")) for e in ws.events), transcript=sha(dump(result)))


def setup(source, cases):
    with closing(ledger.open_db(REFERENCE, True)) as ref:
        require(set(dict(source.execute("SELECT scenario,t FROM done"))) ==
                set(dict(ref.execute("SELECT scenario,t FROM done"))) and len(cases) == 12,
                "finish all native controls before forking")
        pins, paid = [], 0
        account = source.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0]
        for db in (source, ref):
            require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == account, "different accounts")
            pins.append(sha(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0]))
            status = ledger.status(db)
            require(not status["states"].get("held"), "live source")
            paid += max(db.execute("SELECT sum(reserved) FROM req").fetchone()[0],
                        gateway.nano(max(0, Decimal(status["drop"] or 0))))
    return dict(protocol="native_first_watch", source=pins, cap=study.CAP-paid,
                code=sha(Path(__file__).read_bytes()), program=study.manifest("native",study.panel("native"))["workspace"],
                cases=[(j.scenario, cut, sha(dump(ref))) for j, cut, ref, *_ in cases]), account


def run(action="replay", workers=6):
    live = action == "live"
    require(action in ("live", "replay") and 1 <= workers <= 12, "invalid action")
    plan.check_images(benchmarks=("hanabi",))
    with ledger.exclusive(study.ROOT), closing(ledger.open_db(SOURCE, True)) as source:
        cases = selected(source)
        spec, account = setup(source, cases)
        if live:
            require(not (TARGET/"CLOSED").exists() and spec["cap"] >= gateway.RESERVE, "no residual budget")
            require(dump(ledger.binding(gateway.safe_account())) == account, "account mismatch")
            (REFERENCE/"CLOSED").touch()
        with closing(study.init_db(TARGET) if live else ledger.open_db(TARGET, True)) as db:
            meter = ledger.Meter(TARGET, db, spec, cap=spec["cap"]) if live else None
            if not live:
                require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(spec), "fork drift")
            lock = meter.lock if live else threading.RLock()
            done = dict(db.execute("SELECT scenario,payload FROM done"))

            def cache(*args):
                with lock:
                    return ledger.offline(source)(*args)

            def ask(*args):
                if live:
                    return meter.ask(*args)
                with lock:
                    return ledger.offline(db)(*args)

            def pair(index_item):
                i, item = index_item
                key = item[0].scenario
                if live and (key in done or meter.stop):
                    return
                try:
                    order = ("On", "Off") if i%2 == 0 else ("Off", "On")
                    result = dump({a: continuation(item, a, cache, ask) for a in order})
                    if live:
                        with lock:
                            db.execute("INSERT INTO done VALUES(?,?,?,?)", (key,"forks",time.time(),result))
                            ledger.log(case=key, **ledger.status(db))
                    else:
                        require(done[key] == result, "fork mismatch "+key)
                except Exception as exc:
                    if live:
                        with lock:
                            meter.stop = meter.stop or type(exc).__name__+" "+key
                            meter.lock.notify_all()
                    raise

            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(pair, enumerate(cases)))
                if not live:
                    ledger.log(verified=len(done), stage="native_forks", new_requests=0)
            finally:
                if live:
                    meter.client.close()
                    try:
                        meter.refresh()
                    finally:
                        ledger.log(phase="end", guard=meter.stop, **ledger.status(db))


def fixed_effects(workers=4, *, other_discards=False):
    """Change one decision, using the same frozen continuation on both sides."""
    from socialrsi.workspace.hanabi_faces import to_faces

    def replay(job, history, cut, alternative):
        def fixed(k, t, trial, messages, eligible):
            require(trial == 0, "frozen action rejected")
            move = history[t-1]["move"] if t < cut else alternative if t == cut else None
            return dump(dict(move=to_faces(move) if move else "run", auto=t >= cut))
        result = runtime.episode(job, fixed)
        require(len(result["turns"]) >= cut, "short prefix")
        for t, earlier in enumerate(history[:cut]):
            step = result["turns"][t]
            require(step["observation_sha256"] == earlier["observation_sha256"]
                    and step["base"]["move"] == earlier["base"]["move"], "state or base drift")
            if t+1 < cut or alternative == earlier["move"]:
                require(step["public_feedback"] == earlier["public_feedback"], "changed public action or response")
        require(result["turns"][cut-1]["move"] == alternative and all(
            t["program"] and t["move"] == t["base"]["move"] for t in result["turns"][cut:]), "wrong continuation")
        return result["score"]

    def evaluate(case):
        job, arm, original = case
        values = []
        history = original["turns"]
        for t, e in zip(history, original["audit"], strict=True):
            a, b = t["base"]["move"], t["move"]
            if a == b:
                continue
            if other_discards:
                if e.get("checked") or a["action_type"] != "DISCARD" or b["action_type"] != "DISCARD":
                    continue
            elif not e.get("checked"):
                continue
            u = replay(job, history, t["turn"], a)
            v = replay(job, history, t["turn"], b)
            values.append(dict(case=job.scenario, arm=arm, turn=t["turn"], base=dump(to_faces(a)), chosen=dump(to_faces(b)),
                               base_score=u, chosen_score=v, delta=v-u))
        return values
    plan.check_images(benchmarks=("hanabi",))
    with closing(ledger.open_db(SOURCE, True)) as db:
        records = {k: json.loads(p) for k, p in db.execute("SELECT scenario,payload FROM done")}
        cases = [(job, arm, records[k][arm]) for k, job in study.panel("native")
                 for arm in (("Hf", "Compare") if other_discards else ("Compare",))]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [r for group in pool.map(evaluate, cases) for r in group]


def report():
    with closing(ledger.open_db(SOURCE, True)) as source, closing(ledger.open_db(TARGET, True)) as db:
        cases = selected(source)
        spec, _ = setup(source, cases)
        require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(spec), "design drift")
        records = {k: json.loads(v) for k, v in db.execute("SELECT scenario,payload FROM done")}
        status = ledger.status(db)
        money = {k: status[k] for k in ("states", "usd", "estimated", "protected", "drop", "peak_guard")}
        money["input_tokens"], money["output_tokens"] = db.execute(
            "SELECT SUM(ni),SUM(no) FROM req WHERE state='ok'").fetchone()
    rows = []
    for j, cut, ref, ctrl, diff in cases:
        rec = records[j.scenario]
        rows.append(dict(case=j.scenario, deck=j.spec["base_unit"], registration=cut,
                         requested_auto=ref["audit"][cut-1]["requested_auto"], first_difference_from_Hf=diff,
                         original=ref["score"], Hf=ctrl, On=rec["On"]["score"], Off=rec["Off"]["score"],
                         On_calls=rec["On"]["calls"], Off_calls=rec["Off"]["calls"],
                         checked=rec["On"].get("checked")))
    effects = {a+"-"+b: clustered([(r["deck"],r[a]-r[b]) for r in rows if r[a] is not None and r[b] is not None])
               for a,b in (("On","Off"), ("original","Off"), ("On","original"))}
    return rows, effects, money


if __name__ == "__main__":
    run()
