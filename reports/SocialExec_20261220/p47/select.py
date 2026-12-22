"""Select two previously attainable gains before the P47 live probes."""
from pathlib import Path
import json
from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46 import groups as old
from reports.SocialExec_20261220.p46.groups import ROOT, check, read, rows, sha256_file, identify, SIDES
from reports.SocialExec_20261220.p46.run import A, V

HERE = Path(__file__).resolve().parent
SOURCES = [old.HERE / f for f in ("selection.json","all.csv","ct_opportunity.csv","recheck.csv","supplement.csv")]


def candidate_rows():
    old.locked()
    seed, aux, recheck, extra = (rows(f) for f in SOURCES[1:])
    verified = [{identify(r):int(r["recheck"]) for r in batch if r["benchmark"]=="ct"}
                for batch in (extra, recheck)]
    bound = {(r["item"],r["seat"],r["other"]):r for r in aux}
    result = []
    for r in seed:
        k = identify(r)
        if k[0] != "ct" or r["group"] not in SIDES:
            continue
        p1,p2 = [v[k] for v in verified]
        scores = [p1,p2,int(r["p3"]),int(r["p4"])]
        limits = bound[k[1:4]]
        check(r["group"] == limits["group"] and max(scores) <= int(limits["upper"]), "source mismatch")
        gain = max(scores)-float(r["mean"])
        result.append(dict(**r, p1=p1, p2=p2, span=max(scores)-min(scores), best=max(scores),
                           observed_gain=gain, eligible=int(gain>=50 and int(limits["mutual_positive"])>0)))
    check(len(result) == 16, "coverage")
    return result


def schedule(records):
    low, high = [min((r for r in records if r["group"] == side and r["eligible"]),
                     key=lambda r:(-r["observed_gain"],identify(r))) for side in SIDES]
    return [dict(**r, slot=i, sample=1+(i-1)//2, first_arm=a) for i,(r,a) in
            enumerate(((low,A),(high,V),(low,V),(high,A)),1)]


def frozen():
    old.locked()
    seal = read(HERE / "selection.json")
    for name,digest in seal["sha256"].items():
        check(sha256_file(ROOT/name) == digest, "changed P47 input " + name)
    return rows(HERE / "pilot.csv")


def main():
    if not (HERE / "selection.json").exists():
        candidates = candidate_rows()
        csv_report(HERE/"candidates.csv", candidates)
        csv_report(HERE/"pilot.csv", schedule(candidates))
        files = [*SOURCES, HERE/"PLAN.md", Path(__file__), HERE/"pilot.csv", HERE/"candidates.csv"]
        with (HERE / "selection.json").open("x", encoding="utf8", newline="\n") as f:
            json.dump(dict(sha256={p.resolve().relative_to(ROOT).as_posix():sha256_file(p) for p in files}),
                      f, indent=2)
            f.write("\n")
    for row in frozen():
        print(row["slot"], row["item"], row["seat"], row["other"], row["sample"], row["first_arm"])
    print(sha256_file(HERE / "selection.json"))


if __name__ == "__main__":
    main()
