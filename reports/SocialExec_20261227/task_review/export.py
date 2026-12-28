"""Verify the six identical-format requests and export only public review messages."""
from contextlib import closing
import csv
import json
import re
from .review import HERE, ROOT, TRIAL, CAP, SYSTEM, samples, ledger, manifest, require, sha, gateway, dump


def export():
    tasks = list(samples())
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT, True)) as db:
        require(db.execute("select v from pin where k='design'").fetchone()[0] == dump(manifest(tasks)), "input mismatch")
        stat = ledger.status(db)
        require(stat["states"] == {"ok": 6} and gateway.nano(stat["peak_guard"]) <= CAP, "incomplete or over budget")
        output = {}
        usage = []
        for name, m in tasks:
            row = db.execute("select model,finish,ni,no,reason,usd from req where scenario=?", (name,)).fetchone()
            require(row["finish"] == "stop" and row["model"] == "deepseek-v4-1-flash-261214", "model or finish")
            data = json.loads(ledger.offline(db)(name, 1, TRIAL, m))
            require(set(data)=={"review","test"} and all(isinstance(x,str) and x for x in data.values()), "output schema")
            require(not re.search(r"(?i)(api[_-]?key|authorization:|bearer |[sr][kc]-[a-z0-9_-]{18})", dump(data)), "redact")
            output[name] = data
            usage.append([name, row["model"], row["ni"], row["no"], row["reason"], row["usd"],
                          sha(m[1]["content"].split("\n\n程序\n",1)[1]), sha(gateway.wire(m,TRIAL))])
        seal = {k:stat[k] for k in ("states","usd","estimated","drop","peak_guard")}
        seal["hashes"] = [u[-1] for u in usage]
        lock = ROOT / "CLOSED"
        if not lock.exists():
            lock.write_text(dump(seal), encoding="utf8")
        require(lock.read_text(encoding="utf8")==dump(seal),"ledger changed")
    (HERE/"responses.json").write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    (HERE/"prompt.txt").write_text(SYSTEM+"\n\n任务目标\n<该程序对应的四层任务表 JSON 原文>\n\n程序\n<该份工作区的 Rules 完整源码>\n", encoding="utf8")
    with (HERE/"usage.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["program","model","input_tokens","output_tokens","reasoning_tokens","receipt_usd","source_sha256","request_sha256"])
        writer.writerows(usage)
    print(stat["usd"], [sum(row[i] for row in usage) for i in (2,3,4)], list(output))


if __name__ == "__main__":
    export()
