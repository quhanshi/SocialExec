"""First drafts only. No feedback loop, edit requests, gameplay, or observation replay."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sys

from ..task_revision import semantic, revise
from ..task_table import generate as old, brief
from ..task_table.generate import dump, gateway, ledger, require, sha

HERE = Path(__file__).resolve().parent
PILOT = semantic.ROOT.parent / "skill_initial_files_20261227"
ROOT = semantic.ROOT.parent / "skill_initial_files_32k_20261227"
CAP = 350_000_000
TRIAL = 3
ARMS = ("inline", "files")
READ_ONLY = ("rules.md", "schema.json", "example.json")
SYSTEM = """一次生成可跨局复用的初始工作区。已提供全部只读资料，策略和自测从空白开始。只返回一个 JSON 对象，不要 Markdown 或解释。源码合计最多 20000 个 UTF-8 字节。
对照资料核对数据来源、固定值、索引、单位与边界。可直接读取的当前环境参数优先从可见字段读取。不要为给出的示例编写特例。
"""
FORMAT = {
    "inline": """待写文件 rules.py。只返回 {"code":"完整源码"}。只写一个 class Rules(Program)，在类中实现 selftest(self)，self 为当前策略实例。""",
    "files": """待写文件 rules.py 和 tests.py。只返回 {"rules.py":"策略完整源码","tests.py":"自测完整源码"}。rules.py 只写 class Rules(Program)，不要在类中写自测。tests.py 只写一个顶层函数 def selftest(policy):，policy 为当前 Rules 实例。框架传入实例，不用导入文件。""",
}


def prior():
    used, account = semantic.prior()
    seal = json.loads((semantic.ROOT / "CLOSED").read_bytes())
    with closing(ledger.open_db(semantic.ROOT, True)) as db:
        status = ledger.status(db)
        require(all(status[k] == seal[k] for k in ("states", "usd", "estimated", "drop")), "previous cost")
        require(set(status["states"]) == {"ok"} and seal["hashes"] ==
                [r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")], "previous journal")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account")
        used += max(Decimal(status[k]) for k in ("usd", "estimated", "drop"))
    # The cap was raised while the pilot was running. Never mix its answers into the pairs.
    if (PILOT / "loop.sqlite3").exists():
        with closing(ledger.open_db(PILOT, True)) as db:
            require((PILOT / "PAUSE").exists(), "pilot not paused")
            require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "pilot account")
            require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] ==
                    dump(design(list(jobs()), trial=2)), "pilot design")
            status = ledger.status(db)
            require(set(status["states"]) == {"ok"} and status["drop"] is not None, "unsettled pilot")
            used += max(Decimal(status[k]) for k in ("usd", "estimated", "drop"))
    require(gateway.nano(used) + CAP <= gateway.CAP, "budget")
    return used, account


def materials():
    files = {k:(semantic.OUT / k).read_text(encoding="utf8") for k in READ_ONLY}
    obj = json.loads(files["example.json"])
    semantic.prompt.public_only(obj)
    require(set(obj) == {"view","history"} and sha(dump(dict(state=obj["view"], history=obj["history"])))
            == semantic.EXAMPLE_HASH, "unknown public example")
    require(set(obj["view"]) == set(json.loads(files["schema.json"])["c.view"]), "field mismatch")
    return files


def instructions():
    # The test location is specified only in the system instructions for each arm.
    start, tail = old.CODE.split("    # 5.", 1)
    code = start.replace("增加 selftest(self)，覆盖", "自测用断言覆盖")
    code += "接口补充：" + tail.split("接口补充：", 1)[1]
    code = code.replace("只提交 Rules 这一个类，", "按系统要求提交源码，")
    require("def selftest" not in code and "任务分解 Skill" not in code, "interface drift")
    return code


def tables():
    with closing(ledger.open_db(old.ROOT, True)) as db:
        replay = ledger.offline(db)
        result = {letter:replay("plan/"+letter, 1, 0, old.table_messages()) for letter in old.IDS}
        for text in result.values():
            old.parse_table(text)
        return result


def jobs():
    inputs = materials()
    docs = "\n\n".join(k + "（只读）\n" + (v.strip() if k.endswith(".md") else dump(json.loads(v)))
                         for k,v in inputs.items())
    prompts = tables()
    for i, (variant, suffix) in enumerate((("pure",""), ("brief", brief.BRIEF))):
        for j, letter in enumerate(old.IDS):
            user = docs + "\n\n决策说明\n" + prompts[letter] + "\n\n" + instructions() + suffix
            for arm in (ARMS if (i+j)%2 == 0 else ARMS[::-1]):
                yield f"{arm}/{variant}/{letter}", old.messages(SYSTEM + FORMAT[arm], user)


def design(items, trial=TRIAL):
    require(len(items) == len(dict(items)) == 12, "expected six pairs")
    pairs = dict(items)
    for k,v in pairs.items():
        require(v[1] == pairs["files/" + k.split("/",1)[1]][1], "unmatched instructions")
    require(gateway.OUTPUT_LIMITS[TRIAL] == 32768, "initial generation must use 32768 tokens")
    return dict(version="initial_files_v1", cap=CAP, trial=trial, max_replies=1,
                requests={k:sha(gateway.wire(m,trial)) for k,m in items},
                documents={k:sha(v) for k,v in materials().items()},
                plan="Three fixed decomposition tables x normal/compact. Same public material and base. "
                     "One embedded selftest vs two separate sources. Check complete, parseable, runnable, "
                     "assertions, actual field usage under own tests, tokens and cost. No repairs or gameplay. "
                     "Original table drafts used for historical reference only.")


def run():
    require(not (ROOT / "CLOSED").exists(), "sealed")
    used, account = prior()
    items = list(jobs())
    print("prior with holds", used, "cap", CAP/gateway.UNIT, flush=True)
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        meter = revise._meter(db, design(items), account, root=ROOT)

        def submit(pair):
            key, messages = pair
            raw = meter.ask(key, 1, TRIAL, messages)
            print(key, len(raw), "reply characters", flush=True)

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(submit, items))
        finally:
            meter.client.close()
            meter.refresh()
            ledger.log(**ledger.status(db))


if __name__ == "__main__":
    step, = sys.argv[1:]
    if step == "preview":
        items = list(jobs())
        print("prior incl holds", prior()[0], "cap", CAP/gateway.UNIT, "design", sha(dump(design(items))))
        for name, m in items:
            print(name, len(gateway.wire(m,TRIAL).encode()))
    elif step == "run":
        run()
    else:
        raise ValueError(step)
