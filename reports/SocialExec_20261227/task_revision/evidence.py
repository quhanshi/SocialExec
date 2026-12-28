"""Read only public answers. Reinsert the exact frozen test, keeping failures in the denominator."""
import ast
import csv
from contextlib import closing
import json
import re
import sys
import textwrap
from .revise import ROOT,HERE,TRIAL,SYSTEM,CAP,samples,manifest,gateway,ledger,sha,dump,require
from ..task_table import play


def save(name, rows):
    with (HERE/(name+".csv")).open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def test(src):
    methods=[f for f in ast.parse(src).body[0].body if getattr(f,"name",None)=="selftest"]
    require(len(methods)==1, "missing or duplicate test")
    return methods[0]


def attach(before, answer):
    obj=json.loads(answer)
    require(type(obj) is dict and list(obj)==["code"] and type(obj["code"]) is str, "bad response format")
    src=obj["code"].strip()+"\n"
    require(not re.search(r"(?i)(api[_-]?key|authorization:|bearer |[sr][kc]-[a-z0-9_-]{18})",src),"blocked text")
    tree=ast.parse(src)
    require(len(tree.body)==1 and isinstance(tree.body[0],ast.ClassDef),"bad class")
    cls=tree.body[0]
    methods=[m for m in cls.body if isinstance(m,ast.FunctionDef)]
    require(methods and len({m.name for m in methods})==len(methods),"invalid methods")
    lines=src.splitlines(keepends=True)
    added_test=False
    for m in methods:
        if m.name=="selftest":
            require(not m.decorator_list,"unexpected decorated test")
            del lines[m.lineno-1:m.end_lineno]
            added_test=True
    m=test(before)
    body="".join(before.splitlines(keepends=True)[m.lineno-1:m.end_lineno])
    if m.col_offset!=methods[0].col_offset:
        body=textwrap.indent(textwrap.dedent(body)," "*methods[0].col_offset)
    full="".join(lines).rstrip()+"\n\n"+body
    require(ast.dump(test(full))==ast.dump(test(before)),"test changed")
    return play.source(dump({"code":full})),added_test


def export(final):
    jobs=list(samples())
    out=HERE/"drafts"
    out.mkdir(exist_ok=True)
    rows=[]
    with closing(ledger.open_db(ROOT,True)) as db:
        require(db.execute("select v from pin where k='design'").fetchone()[0]==dump(manifest(jobs)),"request drift")
        for name,msgs in jobs:
            r=db.execute("SELECT sig,state,model,finish,ni,no,reason,usd,answer,code FROM req WHERE scenario=? ORDER BY id DESC LIMIT 1",(name,)).fetchone()
            if not r or r["state"]!="ok":
                print(name,r["state"] if r else "not sent")
                require(not final,"missing receipt")
                continue
            require(r["model"]=="deepseek-v4-1-flash-261214","model changed")
            require(ledger.offline(db)(name,1,TRIAL,msgs)==r["answer"],"answer mismatch")
            old=msgs[1]["content"].split("\n\n程序\n",1)[1]
            n=sum(isinstance(n,ast.Assert) for n in ast.walk(test(old)))
            row=dict(name=name,finish=r["finish"],input_tokens=r["ni"],output_tokens=r["no"],
                     reasoning_tokens=r["reason"],usd=r["usd"],prior_sha=sha(old),request_sha=r["sig"],
                     response_sha=sha(r["answer"]),assertions=n,status="incomplete")
            if r["finish"]=="stop":
                try:
                    source,supplied_test=attach(old,r["answer"])
                except (ValueError,SyntaxError,TypeError,IndexError,RuntimeError) as e:
                    row.update(status="rejected",reason=(str(e)[:95] if type(e)==RuntimeError else type(e).__name__))
                else:
                    file=out/(name.replace("/","_")+".py.txt")
                    file.write_text(source,encoding="utf8",newline="\n")
                    row.update(status="accepted",source=file.relative_to(HERE).as_posix(),source_sha=sha(source),
                               supplied_test=int(supplied_test),changed=int(ast.dump(ast.parse(old))!=ast.dump(ast.parse(source))))
            print(name,row["status"],row.get("reason",""),r["no"],flush=True)
            rows.append(row)
        if final:
            status=ledger.status(db)
            require(len(rows)==6 and status["states"]["ok"]==6 and set(status["states"])<={"ok","unresolved_held","limit","denied"},"open requests")
            require(gateway.nano(status["peak_guard"])<=CAP,"cap")
            save("usage",rows)
            (HERE/"prompt.txt").write_text(SYSTEM+"\n\n任务目标\n<原任务表 JSON>\n\n程序\n<对应程序完整源码>\n",encoding="utf8")
            data={k:status[k] for k in ("usd","estimated","drop","states","peak_guard")}
            data.update(held=db.execute("select coalesce(sum(reserved),0) from req where state!='ok'").fetchone()[0]/gateway.UNIT,
                        hashes=[x[0] for x in db.execute("select sig from req order by id")])
            marker=ROOT/"CLOSED"
            if not marker.exists():
                marker.write_text(dump(data),encoding="utf8")
            require(marker.read_text(encoding="utf8")==dump(data),"ledger mismatch")
            print(status)


if __name__=="__main__":
    require(sys.argv[1:] in (["preview"],["seal"]), "preview or seal")
    export(sys.argv[1]=="seal")
