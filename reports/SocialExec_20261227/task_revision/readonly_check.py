"""One post-hoc input check: make the frozen selftest visible, without allowing edits to it."""
from contextlib import closing
from decimal import Decimal
import json
import sys

from . import evidence, offline, revise
from .editor import STEPS
from .revise import FILE_ROOT, HERE, TRIAL, dump, gateway, ledger, require, sha

ROOT = FILE_ROOT.parent / "skill_file_readonly_20261227"
OUT = HERE / "file_trial" / "readonly"
NAME = "pure/C"
CAP = 150_000_000


def setup():
    prior, account = revise.file_prior()
    sealed = json.loads((FILE_ROOT / "CLOSED").read_bytes())
    program = dict(revise.file_jobs())[NAME]
    with closing(ledger.open_db(FILE_ROOT, True)) as db:
        status = ledger.status(db)
        require(all(status[k] == sealed[k] for k in ("states", "usd", "estimated", "drop")), "bill drift")
        require(status["states"] == {"ok": 9}, "unsettled main run")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account")
        first = gateway.wire(program.messages(STEPS), TRIAL)
        ledger.lookup(db, (NAME, 1, TRIAL), first)
    cost = max(Decimal(status[k]) for k in ("usd", "estimated", "drop"))
    require(gateway.nano(cost) + CAP <= revise.CAP and gateway.nano(prior + cost) + CAP <= gateway.CAP, "budget")
    m = evidence.test(program.before)
    test = "".join(program.before.splitlines(keepends=True)[m.lineno-1:m.end_lineno])
    extra = "\n\n原文件的只读部分（不在可编辑正文内）\n" + test
    program.goal += extra
    messages = program.messages(STEPS)
    control = gateway.wire(messages, TRIAL)
    messages[1]["content"] = messages[1]["content"].replace(extra, "", 1)
    require(gateway.wire(messages, TRIAL) == first, "unmatched instructions")
    design = dict(version="readonly_original_test_1", scenario=NAME, cap=CAP, max_replies=STEPS,
                  original=sha(program.before), baseline=sha(first), prompt=sha(control), added=sha(extra))
    return program, design, account


def run():
    require(not (ROOT / "CLOSED").exists(), "sealed")
    program, design, account = setup()
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        client = revise._meter(db, design, account, root=ROOT)
        try:
            result = revise.submit(db, client, NAME, program)
            (ROOT / "pure_C.json").write_text(dump(result), encoding="utf8")
        finally:
            client.client.close()
            client.refresh()
            ledger.log(**ledger.status(db))


def export():
    program, design, _ = setup()
    with closing(ledger.open_db(ROOT, True)) as db:
        require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(design), "design")
        class Replay:
            ask = staticmethod(ledger.offline(db))
        result = revise.submit(db, Replay(), NAME, program)
        require(dump(result) == (ROOT / "pure_C.json").read_text(encoding="utf8"), "replay")
        status = ledger.status(db)
        usage = [dict(row) for row in db.execute(
            "SELECT turn,model,finish,ni,no,reason,usd,sig FROM req WHERE state='ok' ORDER BY id")]
        require(len(usage) == len(result["log"]) and status["states"] == {"ok": len(usage)}, "receipts")
        seal = {k: status[k] for k in ("states", "usd", "estimated", "drop", "peak_guard")}
        seal.update(hashes=[r["sig"] for r in usage], design=sha(dump(design)))
    OUT.mkdir(exist_ok=True, parents=True)
    source = result.pop("source")
    if result["status"] == "candidate":
        (OUT / "pure_C.py.txt").write_text(source, encoding="utf8", newline="\n")
        data = (revise.ROOT / "inputs" / "pure_C.z").read_bytes()
        after = offline.guest(data, source)
        require(after["selftest"] == "ok", "failed selftest")
        (ROOT / "observations.json").write_text(dump(after), encoding="utf8")
    result.update(usage=usage, design=design)
    (OUT / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf8")
    marker = ROOT / "CLOSED"
    if not marker.exists():
        marker.write_text(dump(seal), encoding="utf8")
    require(marker.read_text(encoding="utf8") == dump(seal), "changed ledger")
    print(result["status"], seal["usd"])


if __name__ == "__main__":
    step, = sys.argv[1:]
    if step == "run":
        run()
    elif step == "export":
        export()
    elif step == "preview":
        print(setup()[1])
    else:
        raise ValueError(step)
