"""Export visible generation inputs, finished source as plain text, and receipt-level audit."""
import ast
from contextlib import closing
from decimal import Decimal
import json
import re

from . import brief, generate, play
from .generate import ROOT, HERE, IDS, ledger, sha, gateway, dump, require
from .results import save


def clean(text):
    require(not re.search(r"(?i)(api[_-]?key|authorization:|bearer |[sr][kc]-[a-z0-9_-]{18})",text),
            "unexpected text; skip export")
    return text


def export_example(ok):
    request = json.loads(ok["table/C"]["body"])
    require([m["role"] for m in request["messages"]] == ["system", "user"], "two messages expected")
    system, user = (m["content"] for m in request["messages"])
    for arm in ("direct", "table"):
        base = json.loads(ok[arm + "/C"]["body"])
        base["messages"][1]["content"] += brief.BRIEF
        require(base == json.loads(ok["brief/" + arm + "/C"]["body"]), "unexpected supplement")
    doc = """# 用任务表 C 生成初始工作区的实际输入

[第一步的提示与三份任务表](tables.md) · [本次生成的源码](drafts/pure_tableC.py.txt)

以下是第二步首轮的两条完整消息。直接生成组删去 user 消息中的「决策说明」及其 JSON 段落，保留相同的规则、接口、兜底和自测要求。补测两组都在 user 消息末尾追加文末的文字。请求使用 `reasoning_effort=low`，`max_tokens=16384`，没有设置 temperature。

## system

```text
""" + system + """
```

## user

```text
""" + user + """
```

## 补测追加内容

```text
""" + brief.BRIEF + """
```
"""
    (HERE/"workspace_input.md").write_text(clean(doc), encoding="utf8", newline="\n")


def summarize(db):
    rows = list(db.execute("select scenario,state,model,ni,no,usd,finish,body,answer from req order by id"))
    require(all(r["state"] in ("ok","unresolved_held","limit","denied") for r in rows),"pending request")
    ok = {r["scenario"]:r for r in rows if r["state"]=="ok"}
    require(len(ok)==15,"expected all three tables and twelve attempts")
    code_dir = HERE/"drafts"
    code_dir.mkdir(exist_ok=True)
    details, billing = [], []
    for n in IDS:
        table = ok["plan/"+n]
        require(table["body"]==gateway.wire(generate.table_messages(),0),"wrong table input")
        obj = generate.parse_table(table["answer"])
        require(all(x in (HERE/"tables.md").read_text(encoding="utf8") for x in obj.values()),"modified table")
        for stage, prefix in (("pure",""),("brief","brief/")):
            bare = ok[prefix+"direct/"+n]
            added = ok[prefix+"table/"+n]
            msg = json.loads(added["body"])
            snippet = "\n\n决策说明\n"+table["answer"]
            require(msg["messages"][1]["content"].count(snippet)==1,"missing exact generated table")
            msg["messages"][1]["content"] = msg["messages"][1]["content"].replace(snippet, "")
            require(msg==json.loads(bare["body"]), "requests differ beyond the table")
            for arm,entry in (("table",added),("direct",bare)):
                line=dict(batch=stage,program=arm+n,finish=entry["finish"],
                          input_tokens=entry["ni"],output_tokens=entry["no"],usd=entry["usd"])
                details.append(line)
                if entry["finish"]!="stop":
                    continue
                try:
                    code=play.source(entry["answer"])
                except (RuntimeError,ValueError,SyntaxError,KeyError,TypeError):
                    line["syntax_or_contract"]="failed"
                    continue
                p=code_dir/f"{stage}_{arm}{n}.py.txt"
                p.write_text(clean(code),encoding="utf8",newline="\n")
                cls=ast.parse(code).body[0]
                active=ast.unparse([m for m in cls.body if getattr(m,"name",None)!="selftest"])
                line.update(syntax_or_contract="pass",source=str(p.relative_to(HERE).as_posix()),
                            source_sha256=sha(code))
                for key in ("rank_copies","discard_pile","deck_size","partner_card_knowledge",
                            "life_tokens","history","memory","choose_fallback"):
                    line["mentions_"+key]=int(key in active)
    for p in ("plan","table","direct","brief/table","brief/direct"):
        rr=[ok[p+"/"+n] for n in IDS]
        billing.append(dict(group=p,receipts=len(rr),input_tokens=sum(r["ni"] for r in rr),
                            output_tokens=sum(r["no"] for r in rr),usd=str(sum(Decimal(r["usd"]) for r in rr))))
    export_example(ok)
    save("source_audit", details)
    save("costs", billing)
    for entry in billing:
        print(entry)
    print(ledger.status(db))
    return ledger.status(db)


def seal():
    with ledger.exclusive(ROOT),closing(ledger.open_db(ROOT, True)) as db:
        status=summarize(db)
        require(gateway.nano(status["peak_guard"])<=generate.LIMIT,"cap exceeded")
        prior=generate.prior()[0]
        held=sum(r[0] for r in db.execute("select reserved from req where state='unresolved_held'"))
        data=dict(usd=status["usd"],drop=status["drop"],states=status["states"],peak_guard=status["peak_guard"],
                  unresolved_held=held/gateway.UNIT,previous_with_holds=str(prior),
                  prompt_hashes=[r[0] for r in db.execute("select sig from req order by id")])
        path=ROOT/"CLOSED"
        if path.exists():
            require(path.read_text(encoding="utf8")==dump(data),"sealed ledger changed")
        else:
            path.write_text(dump(data),encoding="utf8")


def reconcile():
    """One read of the same provider's wallet after settlement. No inference."""
    with ledger.exclusive(ROOT),closing(ledger.open_db(ROOT)) as db:
        require(not (ROOT/"CLOSED").exists(),"already sealed")
        require(db.execute("SELECT count(*) FROM req WHERE state='ok'").fetchone()[0] == 15,
                "not all final responses received")
        client = generate.meter(db)
        client.client.close()
        print(ledger.status(db))


if __name__=="__main__":
    import sys
    require(sys.argv[1:] in (["reconcile"], ["seal"]), "reconcile or seal")
    (reconcile if sys.argv[1]=="reconcile" else seal)()
