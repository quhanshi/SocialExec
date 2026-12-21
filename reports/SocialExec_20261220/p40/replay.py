"""V4.4 on the same successful P36 submissions and native actions as P39. Offline only."""
from concurrent.futures import ThreadPoolExecutor
import csv
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p39 import replay as baseline
from .run import ARM, HERE, prior, read, check


def main():
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows=[r for block in pool.map(baseline.replay,[(*k,ARM) for k in baseline.ref.PIN]) for r in block]
    with (prior.HERE/"replay.csv").open(encoding="utf-8-sig") as f:
        old=[x for x in csv.DictReader(f) if x["arm"]==prior.ARM]
    check(len(rows)==len(old)==24,"coverage")
    for r,b in zip(rows,old,strict=True):
        for k in ("seed","opponent","turn","active","trial","warnings","duplicates","review","tool_calls"):
            check(b[k]==("" if r[k] is None else str(r[k])),"divergence in "+k)
    data=read(prior.HERE/"replay.json")
    data[ARM]={k:sum(x[k] for x in rows) for k in ("system_chars","user_chars","extra_chars","tool_calls","duplicates")}
    data[ARM].update(n=len(rows),trials=sum(x["trial"] is not None for x in rows),
                     alerts=sum(bool(x["warnings"]) for x in rows))
    check(data[ARM]["trials"]==15 and data[ARM]["tool_calls"]==42,"same work")
    csv_report(HERE/"replay.csv",rows)
    (HERE/"replay.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    print({k:r["extra_chars"] for k,r in data.items()})


if __name__=="__main__":
    main()
