"""Rejoin command annotations by hash to raw private commands, without running any of them."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from social_seat import PYTHON
from social_repeat import directory
from measure_social import OUT, check, read, run, write


def entries(waves, additional=False):
    paths = [directory(w) if w else run.RUNS/"social_1214_v1" for w in waves]
    if additional:
        paths = [run.RUNS/f"social_1214_{name}_v1" for name in
                 ("avalon_follow","long0","long1","long2","long3","confirm_long")]
    for p in paths:
        for r in read(p/"episodes.jsonl"):
            if r.get("error") or not r["python_exec_calls"]:
                continue
            wave = r["repeat"] if r["bench"] != "hb" else r["seed"]
            tr=json.loads((p/r["trace"]).read_bytes())
            count=0
            for ti,t in enumerate(tr["turns"],1):
                for a in t["audit"]:
                    c=a["command"]
                    if PYTHON.search(c):
                        count+=1
                        yield dict(key=r["record_key"],wave=wave,bench=r["bench"],arm=r["arm"],
                                   turn=ti,call=a["call"],exit=a["exit_code"],chars=len(c),
                                   command_sha256=sha256(c.encode()).hexdigest())
            check(count==r["python_exec_calls"],"Command count mismatch")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--waves",nargs="+",type=int,default=[0,1,2,3])
    parser.add_argument("--additional", action="store_true")
    opts=parser.parse_args()
    with (OUT/"command_labels.csv").open(encoding="utf-8-sig") as src:
        labels={r["command_sha256"]:r["label"] for r in csv.DictReader(src)}
    rows=[]
    for e in entries(opts.waves,opts.additional):
        e["label"]=labels[e["command_sha256"]]
        rows.append(e)
    rows.sort(key=lambda x:(x["wave"],x["key"],x["turn"],x["call"]))
    write(OUT/("additional_commands.csv" if opts.additional else "commands.csv"),rows)
    if opts.additional:
        print(Counter((r["bench"],r["label"]) for r in rows))
        return
    for bench in ("hb","av","nc"):
        for waves in ([0],opts.waves):
            g=[r for r in rows if r["bench"]==bench and r["wave"] in waves]
            print(bench,waves,Counter(r["label"] for r in g),
                  Counter(k for k,key in {(r["label"],r["key"]) for r in g}))


if __name__=="__main__":
    main()
