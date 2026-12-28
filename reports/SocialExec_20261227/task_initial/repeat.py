"""Two independent replies per existing prompt. No retries of completed generations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tomllib

from . import generate as g
from .generate import TRIAL, dump, gateway, ledger, require, sha
from ..template_v4 import study

HERE = g.HERE / "repeat"
ROOT = g.ROOT.parent / "skill_initial_repeat_32k_20261227"
CAP = 420_000_000


def previous():
    prior, account = g.prior()
    seal = json.loads((g.ROOT / "CLOSED").read_bytes())
    with closing(ledger.open_db(g.ROOT, True)) as db:
        status = ledger.status(db)
        require(all(status[k] == seal[k] for k in ("states", "usd", "estimated", "drop")), "previous cost")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account")
        require(status["states"] == {"ok":12} and seal["hashes"] ==
                [r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")], "first journal")
        require(seal["design"] == sha(dump(g.design(list(g.jobs())))), "original experiment changed")
        require(Decimal(seal["prior"]) == prior, "prior changed")
        # The first 32k balance interval also includes late charges of the previous 16k run.
        # Even the deliberately conservative double-counted bound must fit the overall cap.
        require(gateway.nano(prior + max(Decimal(status[k]) for k in ("usd","estimated","drop"))) +
                CAP <= gateway.CAP, "shared budget")
        return prior + max(Decimal(status[k]) for k in ("usd","estimated")), account


def jobs():
    original = list(g.jobs())
    with closing(ledger.open_db(g.ROOT, True)) as db:
        for key, messages in original:
            ledger.offline(db)(key, 1, TRIAL, messages)
    for rep in (2, 3):
        for i in range(0, len(original), 2):
            pair = original[i:i+2]
            for key, messages in (pair[::-1] if rep == 2 else pair):
                yield f"r{rep}/{key}", messages


def design():
    cases = study.cases()
    require(len(cases) == 48 and len({j.spec["base_unit"] for j in cases.values()}) == 24, "panel")
    requests = {key:sha(gateway.wire(m, TRIAL)) for key,m in jobs()}
    require(len(requests) == 24 and len(set(requests.values())) == 12, "two repeats")
    return dict(version="initial_repeat_v1", cap=CAP, requests=requests, trial=TRIAL, original=g.ROOT.name,
                cases={k:v.spec["pair_key"] for k,v in cases.items()}, images=g.old.plan.IMAGES,
                plan="Both layouts x three tables x two lengths x three samples including the original 32k drafts. "
                "No repair, reranking or model during games. Static rejects and unfinished drafts never execute. "
                "Primary: selftest passes. Failed assertions only as a separate diagnostic. Keep all failure counts. "
                "Compare same replicate/table/length on common scored conditions, averaging by independent deck. "
                "Report new repeats separately and total. Frozen V4 and H22 references for context only.")


def run():
    require(not (ROOT/"CLOSED").exists(), "sealed")
    prior, account = previous()
    spec = design()
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        env = "GALAXYWAVE_API_KEY"
        old = os.environ.get(env)
        try:
            line = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
            os.environ[env] = tomllib.loads(line.lstrip("# ").strip())["api_key"]
            require(ledger.binding(gateway.safe_account()) == account, "unexpected account")
            meter = ledger.Meter(ROOT, db, spec, cap=CAP)
        finally:
            if old is None:
                os.environ.pop(env, None)
            else:
                os.environ[env] = old

        def ask(item):
            name, messages = item
            raw = meter.ask(name, 1, TRIAL, messages)
            print(name, len(raw), "reply characters", flush=True)

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(ask, jobs()))
        finally:
            meter.client.close()
            meter.refresh()
            status = ledger.status(db)
            ledger.log(**status)
        require(status["states"].get("ok") == 24 and set(status["states"]) <= {"ok","limit"}, "incomplete")
        require(gateway.nano(status["peak_guard"]) <= CAP, "guard")
        seal = {k:status[k] for k in ("states","usd","drop","estimated","peak_guard")}
        seal.update(prior=str(prior), design=sha(dump(spec)),
                    hashes=[r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")])
        (ROOT/"CLOSED").write_text(dump(seal), encoding="utf8")


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "preview":
        print("prior incl holds", previous()[0], "incremental cap", CAP/gateway.UNIT)
        spec = design()
        print("design", sha(dump(spec)), len(spec["requests"]), "new drafts", len(spec["cases"]), "games each")
    elif command == "run":
        run()
    else:
        raise ValueError(command)
