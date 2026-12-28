"""Paired model checks of six locked revisions and a one-line negative control."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
import sys

from socialrsi.workspace.policy_file import PolicyFile, decode
from socialrsi.experiments.socialexec_loop import prompt
from . import audit, editor, evidence, readonly_check, revise
from .revise import FILE_ROOT, HERE, TRIAL, dump, gateway, ledger, require, sha

ROOT = FILE_ROOT.parent / "skill_semantic_20261227"
OUT = HERE / "semantic_trial"
BASE = HERE / "file_trial"
CAP = 350_000_000
EXAMPLE_HASH = "466d43fa492d28a4665048254494258f63c1fae9e1b767fe012f98e0a8a1092c"
CHECK = """只使用任务目标、当前文件和本次提供的资料，独立复查程序。先核对数据来源、固定值、单位、索引和边界是否一致，沿调用路径检查中间计算能否影响最终输出。
优先修正有依据的问题，保留正确部分。资料不足时不要臆造规则。不强求改动。已有自测通过也不能保证逻辑正确。不得针对示例写特例。
在同一个 JSON 里附加 check 字段，用一两句简短文字写出最重要的问题及可核验依据，或说明未发现明确问题。不必输出推理过程。文件操作仍按原协议执行。"""


def prior():
    used, account = revise.file_prior()
    spent = Decimal(0)
    balances = []
    for folder in (FILE_ROOT, readonly_check.ROOT):
        seal = json.loads((folder / "CLOSED").read_bytes())
        with closing(ledger.open_db(folder, True)) as db:
            status = ledger.status(db)
            require(all(status[k] == seal[k] for k in ("usd", "drop", "estimated", "states")), "bill drift")
            require(set(status["states"]) == {"ok"} and seal["hashes"] ==
                    [r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")], "unverified prior requests")
            require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account")
            wallet = [Decimal(r[0]) for r in db.execute("SELECT val FROM wallet ORDER BY rowid")]
            balances.append((wallet[0], wallet[-1]))
            spent += max(Decimal(status[k]) for k in ("usd","estimated"))
    require(balances[0][1] == balances[1][0], "previous balance gap")
    used += max(spent, balances[0][0] - balances[-1][1])
    require(gateway.nano(used) + CAP <= gateway.CAP, "overall budget exceeded")
    return used, account


class Reviewer(editor.RulesEditor):
    def messages(self, left):
        messages = super().messages(left)
        messages[0]["content"] += "\n\n" + CHECK
        gateway.wire(messages, TRIAL)
        return messages

    def step(self, raw, finish="stop"):
        if finish != "stop":
            return super().step(raw, finish)
        cmd = decode(raw)
        cmd.pop("check", None)
        return super().step(dump(cmd), finish)


def references():
    rules = (OUT / "rules.md").read_text(encoding="utf8")
    schema = json.loads((OUT / "schema.json").read_bytes())
    sample = json.loads((OUT / "example.json").read_bytes())
    prompt.public_only(sample)
    require(set(sample) == {"view","history"} and set(sample["view"]) == set(schema["c.view"]), "example schema")
    require(sha(dump(dict(state=sample["view"], history=sample["history"]))) == EXAMPLE_HASH, "example drift")
    require(not any(x["hash"] == EXAMPLE_HASH for x in audit.rows("decisions.csv")), "example overlap")
    return "\n\n".join([f"rules.md\n{rules.strip()}", "schema.json\n"+dump(schema), "example.json\n"+dump(sample)])


def jobs():
    refs = references()
    goals = {n: p.goal for n,p in revise.file_jobs()}
    inputs = {}
    for name in goals:
        tag = name.replace("/", "_")
        run = json.loads((FILE_ROOT / (tag + ".json")).read_bytes())
        source = (BASE / "drafts" / (tag + ".py.txt")).read_text(encoding="utf8")
        require(run["status"] == "candidate" and sha(source) == run["sha"] and source == run["source"], "source")
        inputs[name] = source
    diag = json.loads((BASE / "pure_C_counts_check.json").read_bytes())
    control = PolicyFile(inputs["pure/C"])
    control.apply(diag["command"])
    require(control.version == diag["modified_sha"][:16] and sha(control.source) == diag["modified_sha"], "control")
    inputs["control/C"] = control.source
    order = ("pure/C", "brief/B", "pure/A", "brief/C", "pure/B", "brief/A", "control/C")
    for i, name in enumerate(order):
        source = inputs[name]
        t = evidence.test(source)
        test = "".join(source.splitlines(keepends=True)[t.lineno-1:t.end_lineno])
        extra = "\n\n以下文件只读，均不在 rules.py 的可编辑正文内。\n" + refs + "\n\ntests.py\n" + test
        goal = goals["pure/C" if name == "control/C" else name]
        pair = {"plain": Reviewer(source, goal), "docs": Reviewer(source, goal + extra)}
        a, b = [p.messages(editor.STEPS) for p in pair.values()]
        require(all(p.file.source in m[1]["content"] for p,m in zip(pair.values(),(a,b),strict=True)), "truncated view")
        b[1]["content"] = b[1]["content"].replace(extra, "", 1)
        require(a == b, "unmatched instructions or source")
        for arm in (("plain","docs") if i%2==0 else ("docs","plain")):
            yield arm+"/"+name, pair[arm]


def design(items):
    require(len(items) == 14 and len(set(n for n,_ in items)) == 14, "sample")
    return dict(version="semantic_refs_1", cap=CAP, max_replies=editor.STEPS,
                plan="Compare generic review with vs without read-only rules, schema, example and original test. "
                     "Measure completed and unchanged, retries, cost, legal outputs and action changes. "
                     "Check count correction and preservation on original and one-line control. "
                     "Check duplicate fallback in brief/B. Do not pool the extra control into the six sources.",
                requests={n: dict(source=sha(p.before), request=sha(gateway.wire(p.messages(editor.STEPS),TRIAL)))
                          for n,p in items}, order=[n for n,_ in items])


def run(items):
    require(not (ROOT / "CLOSED").exists(), "sealed")
    _, account = prior()
    spec = design(items)
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        client = revise._meter(db, spec, account, root=ROOT)

        def submit(item):
            name, program = item
            data = revise.submit(db, client, name, program)
            path = ROOT / (name.replace("/", "_") + ".json")
            path.write_text(dump(data), encoding="utf8")

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(submit, items))
        finally:
            client.client.close()
            client.refresh()
            ledger.log(**ledger.status(db))


if __name__ == "__main__":
    step, = sys.argv[1:]
    items = list(jobs())
    if step == "preview":
        spec = design(items)
        print("prior with holds", prior()[0], "cap", CAP/gateway.UNIT)
        for name, p in items:
            print(name, len(gateway.wire(p.messages(editor.STEPS),TRIAL).encode()), sha(p.before)[:12])
    elif step == "run":
        run(items)
    else:
        raise ValueError(step)
