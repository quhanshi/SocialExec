"""File-based revisions. Keep the original one-shot manifests available for offline replay."""
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tomllib
from ..task_review import review
from ..task_table.generate import dump, gateway, ledger, require, sha

ROOT = review.ROOT.parent / "skill_revision_20261227"
FILE_ROOT = ROOT.parent / "skill_file_revision_20261227"
HERE = Path(__file__).resolve().parent
CAP = 350_000_000
TRIAL = 2
SYSTEM = """请对照任务目标检查当前程序，重点关注尚未实现、过度简化或与目标不一致的计算逻辑。直接修订程序，保留已经合理的实现。如果无需修改，可以保留原程序。无需设计测试用例。
保持原程序的接口和运行约定，只用当前可见信息。Program 基类、choose_fallback、math、Counter、deepcopy 已提供。不得导入、访问外部数据或使用随机数。
只返回一个 JSON 对象，唯一字段 code 为修订后的完整 class Rules(Program) 源码。原 selftest 由框架原样保留，请省略该方法。无需解释，不输出测试或其他文字。请保持简洁，源码不超过 20000 字节。"""


def samples():
    for label, prior_messages in review.samples():
        yield label, [dict(role="system", content=SYSTEM), prior_messages[1]]


def manifest(rows):
    return dict(version=1, requests={s:sha(gateway.wire(m,TRIAL)) for s,m in rows}, cap=CAP,
                population="All 6 previously table-guided programs. One independent answer per draft. "
                "Only the original table and source. No prior diagnosis, no scores, no sampled play.",
                evaluation="Report incomplete and invalid drafts. Preserve the original selftest. "
                "Check remaining-copy accounting in executed code, evidence-based partner adaptation, "
                "first-choice fallback and legal choice from existing inputs. No new games.")


def prior():
    used, account = review.prior()
    seal = json.loads((review.ROOT / "CLOSED").read_bytes())
    with closing(ledger.open_db(review.ROOT, True)) as db:
        state = ledger.status(db)
        require(all(state[k] == seal[k] for k in ("drop","states","usd")), "old budget changed")
        require(state["states"] == {"ok":6} and seal["hashes"] == [r[0] for r in db.execute("select sig from req order by id")], "review drift")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account mismatch")
        used += max(Decimal(state[k]) for k in ("usd","estimated","drop"))
        for label,m in samples():
            prev=json.loads(db.execute("SELECT body FROM req WHERE scenario=?", (label,)).fetchone()[0])
            require(prev["messages"][1]==m[1], "user content mismatch")
    require(gateway.nano(used) + CAP <= gateway.CAP, "budget")
    return used,account


def file_prior():
    used, account = prior()
    seal = json.loads((ROOT / "CLOSED").read_bytes())
    with closing(ledger.open_db(ROOT, True)) as db:
        state = ledger.status(db)
        require(all(state[k] == seal[k] for k in ("drop", "states", "usd", "estimated")), "bill drift")
        require(seal["hashes"] == [r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")], "revision drift")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account mismatch")
        pending = sum(x[0] for x in db.execute("SELECT reserved FROM req WHERE state!='ok'"))
        used += max(Decimal(state[k]) for k in ("usd", "estimated", "drop")) + Decimal(pending) / gateway.UNIT
    require(gateway.nano(used) + CAP <= gateway.CAP, "budget")
    return used, account


def file_jobs():
    from .editor import RulesEditor
    for label, msgs in samples():
        goal, source = msgs[1]["content"].split("\n\n程序\n", 1)
        yield label, RulesEditor(source, goal)


def file_design(jobs):
    from .editor import STEPS
    requests = {s: dict(source=sha(editor.before), prompt=sha(gateway.wire(editor.messages(STEPS), TRIAL)))
                for s, editor in jobs}
    require(len(requests) == 6, "sample")
    return dict(version="file_revision_1", requests=requests, cap=CAP, max_replies=STEPS,
                evaluation="All six frozen sources. Check only existing selftests. Keep incomplete attempts.")


def _meter(db, design, account, *, root=FILE_ROOT):
    env = "GALAXYWAVE_API_KEY"
    previous = os.environ.get(env)
    try:
        line = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
        os.environ[env] = tomllib.loads(line.lstrip("# ").strip())["api_key"]
        require(ledger.binding(gateway.safe_account()) == account, "different account")
        require(gateway.RESERVE <= design["cap"] <= CAP, "invalid run allowance")
        return ledger.Meter(root, db, design, cap=design["cap"])
    finally:
        if previous is None:
            os.environ.pop(env, None)
        else:
            os.environ[env] = previous


def submit(db, client, name, editor):
    def ask(step, messages):
        raw = client.ask(name, step, TRIAL, messages)
        row = db.execute("SELECT finish,answer FROM req WHERE scenario=? AND turn=? AND trial=? "
                         "AND state='ok' ORDER BY id DESC LIMIT 1", (name, step, TRIAL)).fetchone()
        require(row and row["answer"] == raw, "missing or mismatched receipt")
        return raw, row["finish"]

    result = editor.revise(ask)
    result.update(name=name, original=sha(editor.before))
    print(name, result["status"], len(result["log"]), "replies", flush=True)
    return result


def run(jobs):
    require(not (FILE_ROOT / "CLOSED").exists(), "sealed")
    _, account = file_prior()
    design = file_design(jobs)
    with ledger.exclusive(FILE_ROOT), closing(ledger.open_db(FILE_ROOT)) as db:
        client = _meter(db, design, account)
        try:
            for name, editor in jobs:
                result = submit(db, client, name, editor)
                # One separate record per input. An incomplete edit never replaces an original.
                path = FILE_ROOT / (name.replace("/", "_") + ".json")
                path.write_text(dump(result), encoding="utf8")
        finally:
            client.client.close()
            client.refresh()
            ledger.log(**ledger.status(db))


if __name__ == "__main__":
    step, = sys.argv[1:]
    jobs = list(file_jobs())
    if step == "preview":
        print("prior with holds", file_prior()[0], "incremental cap", CAP / gateway.UNIT)
        print(dump(file_design(jobs)))
    elif step == "run":
        run(jobs)
    else:
        raise ValueError(step)
