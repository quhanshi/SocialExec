"""One independent, non-leading desk review per original goal and frozen draft."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tomllib
from ..task_table import generate as old
from ..task_table.generate import dump, gateway, ledger, require, sha

ROOT = old.ROOT.parent / "skill_review_20261227"
HERE = Path(__file__).resolve().parent
CAP = 240_000_000
TRIAL = 0
SYSTEM = """请检查下面的程序是否实现了你写下的任务目标，给出你的判断和具体的代码依据。
再自选一个小测试，写清输入、根据代码推断的输出和这个测试能说明什么。无需改写程序或运行对局。
Program 基类、choose_fallback 及标准运行环境均已提供。只返回 JSON 对象，review 和 test 两个字段各为一段中文。"""


def samples():
    with closing(ledger.open_db(old.ROOT, True)) as source:
        for stage, prefix in (("pure", ""), ("brief", "brief/")):
            for n in old.IDS:
                goal = old.answer(source, "plan/" + n)
                old.parse_table(goal)
                draft = json.loads(old.answer(source, prefix + "table/" + n))["code"]
                saved = (old.HERE / "drafts" / f"{stage}_table{n}.py.txt").read_text(encoding="utf8")
                require(saved == draft.strip() + "\n", "changed source")
                user = "任务目标\n" + goal + "\n\n程序\n" + saved
                yield stage + "/" + n, old.messages(SYSTEM, user)


def manifest(rows):
    return dict(version=1, requests={s: sha(gateway.wire(m, TRIAL)) for s, m in rows},
                cap=CAP, sample="all six table-based drafts, one fresh review per draft, no follow-ups",
                scoring="Separate overall goal mismatch, concrete source evidence, remaining card counts, "
                        "updating partner beliefs based on later evidence and first-row fallback. "
                        "Verify each proposed test separately. No online games or scores.")


def prior():
    used, account = old.prior()
    seal = json.loads((old.ROOT / "CLOSED").read_bytes())
    with closing(ledger.open_db(old.ROOT, True)) as db:
        state = ledger.status(db)
        require(all(state[k] == seal[k] for k in ("drop", "states", "usd")), "old budget changed")
        require(db.execute("select v from pin where k='account'").fetchone()[0] == dump(account), "account mismatch")
        require(seal["prompt_hashes"] == [r[0] for r in db.execute("select sig from req order by id")], "old request drift")
        pending = sum(x[0] for x in db.execute("select reserved from req where state!='ok'"))
        used += max(Decimal(state[k]) for k in ("usd", "estimated", "drop")) + Decimal(pending) / gateway.UNIT
    require(gateway.nano(used) + CAP <= gateway.CAP, "budget")
    return used, account


def run(rows):
    require(not (ROOT/"CLOSED").exists(), "sealed")
    used, account = prior()
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        line = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
        env = "GALAXYWAVE_API_KEY"
        previous = os.environ.get(env)
        try:
            os.environ[env] = tomllib.loads(line.lstrip("# ").strip())["api_key"]
            require(ledger.binding(gateway.safe_account()) == account, "different account")
            client = ledger.Meter(ROOT, db, manifest(rows), cap=CAP)
        finally:
            if previous is None:
                os.environ.pop(env, None)
            else:
                os.environ[env] = previous
        def single(item):
            label, messages = item
            data = client.ask(label, 1, TRIAL, messages)
            print(label, len(data), "chars", flush=True)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(single, rows))
        finally:
            client.client.close()
            client.refresh()
            ledger.log(**ledger.status(db))


if __name__ == "__main__":
    rows = list(samples())
    require(len(rows) == len(manifest(rows)["requests"]) == 6, "sample")
    step, = sys.argv[1:]
    if step == "preview":
        print("prior incl holds", prior()[0], "new cap", CAP / gateway.UNIT)
        for name, msg in rows:
            print(name, len(gateway.wire(msg, TRIAL).encode()), "bytes")
    elif step == "run":
        run(rows)
    else:
        raise ValueError(step)
