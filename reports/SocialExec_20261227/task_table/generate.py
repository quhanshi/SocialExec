"""Metered task tables and paired workspace drafts. Do not execute model text here."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
import tomllib

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha

HERE = Path(__file__).resolve().parent
ROOT = Path("runs/hanabi_gap_v2/skill_table_20261227")
BEFORE = ROOT.parent / "policy_first_20261227_v4"
LIMIT = 350_000_000
IDS = ("A", "B", "C")
ARMS = ("table", "direct")
CASES = ["V%03d" % i for i in range(1, 13)]
SPEC = (HERE.parent / "v4_inputs/with_skill.md").read_text(encoding="utf8")
TABLE_SYS, TABLE_TEXT, CODE_SYS, EXAMPLE = re.findall(
    r"\x60\x60\x60text\n(.*?)\n\x60\x60\x60", SPEC.split("## 方案二")[1], re.S
)
RULES = TABLE_TEXT.split("\n\n任务分解 Skill")[0]
CODE = EXAMPLE.split("请根据上面的决策说明", 1)[1]
CODE = "请根据以上信息" + CODE
CODE += """
接口补充：c.history 中每项为 ('event', str(id), visible, {})，visible 含 id、player、move、misfire。
本轮只运行你编写的程序。框架会调用 seed、update、objects、matches、suggest 和 selftest；
无需实现的可用原有默认。若需要其他辅助计算，直接从 suggest 调用，不会自动填入预测或收益。
choose_fallback 已提供。只提交 Rules 这一个类，方法内不导入外部库。程序保持简洁，自测只使用自造数据。
"""
TABLE_SYS += ' 只返回 JSON 对象，四个字段 L1、L2、L3、L4 的值各为一段简短的中文文本。'


def messages(system, user):
    return [dict(role="system", content=system), dict(role="user", content=user)]


def table_messages():
    return messages(TABLE_SYS, TABLE_TEXT)


def code_messages(table=None):
    insert = "" if table is None else "\n\n决策说明\n" + table
    return messages(CODE_SYS, RULES + insert + "\n\n" + CODE)


def prior():
    total = Decimal(0)
    bindings = set()
    for name in ("galaxy", "galaxy_finish"):
        path = BEFORE / name
        frozen = json.loads((path / "CLOSED").read_bytes())
        with closing(ledger.open_db(path, True)) as db:
            status = ledger.status(db)
            bindings.add(json.loads(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0]))
        require(all(status[k] == frozen["status"][k] for k in ("usd", "drop", "states")), "prior bill drift")
        total += max(Decimal(status[k]) for k in ("drop", "estimated", "usd")) + Decimal(frozen["extra_hold"])
    require(len(bindings) == 1 and gateway.nano(total) + LIMIT <= 5 * gateway.UNIT, "prior budget")
    return total, bindings.pop()


def design():
    require("我优先细算提示" not in TABLE_TEXT + CODE and "ALREADY decided" not in CODE, "example leaked")
    return dict(version="hanabi_decomposition_1", model=plan.MODEL, cap=LIMIT, cases=CASES,
                groups=ARMS, drafts=IDS, table=sha(gateway.wire(table_messages(), 0)),
                code=sha(gateway.wire(code_messages(), 2)), program="same interface, no forced action branch",
                comparisons="All 3 programs per arm, pure native episodes, matched opening/seat/partner. "
                            "Compare means over same conditions. No screening, repair or feedback before scoring.",
                images=plan.IMAGES)


def meter(db):
    allowance, binding = prior()
    key = "GALAXYWAVE_API_KEY"
    old = os.environ.get(key)
    try:
        line = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
        os.environ[key] = tomllib.loads(line.lstrip("# ").strip())["api_key"]
        require(ledger.binding(gateway.safe_account()) == binding, "invalid prior account")
        print("prior with holds", allowance, "incremental cap", LIMIT / gateway.UNIT, flush=True)
        return ledger.Meter(ROOT, db, design(), cap=LIMIT)
    finally:
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old


def answer(db, label):
    rows = db.execute("SELECT answer FROM req WHERE scenario=? AND state='ok' AND finish='stop'", (label,)).fetchall()
    require(len(rows) == 1, "no unique completed response: " + label)
    return rows[0][0]


def parse_table(s):
    obj = json.loads(s)
    require(set(obj) == {"L1", "L2", "L3", "L4"} and all(
        isinstance(t,str) and t.strip() for t in obj.values()), "incomplete table")
    return obj


def run(stage):
    require(not (ROOT / "CLOSED").exists(), "sealed")
    if stage == "resume":
        # Use the existing hold-and-replay protocol, scoped to this independent journal.
        from ..template_v4 import resume
        resume.GW, resume.BUDGET = ROOT, LIMIT
        resume.protect()
        stage = "programs"
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        active = meter(db)
        def solicit(item):
            tag, trial, msgs = item
            raw = active.ask(tag, 1, trial, msgs)
            print(tag, len(raw), "chars", flush=True)
        try:
            if stage == "tables":
                jobs = [("plan/" + n, 0, table_messages()) for n in IDS]
            else:
                jobs = []
                for n in IDS:
                    text = answer(db, "plan/" + n)
                    parse_table(text)
                    for arm in (ARMS if n != "B" else ARMS[::-1]):
                        jobs.append((arm + "/" + n, 2, code_messages(text if arm == "table" else None)))
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(solicit, jobs))
        finally:
            active.client.close()
            active.refresh()
            result = ledger.status(db)
            ledger.log(**result)
            require(max(gateway.nano(result["drop"] or "0"),gateway.nano(result["peak_guard"])) <= LIMIT,
                    "incremental budget")


if __name__ == "__main__":
    step, = sys.argv[1:]
    require(step in ("preview", "tables", "programs", "resume"), "step")
    if step == "preview":
        print(prior()[0], design(), len(gateway.wire(code_messages(),2).encode()))
    else:
        run(step)
