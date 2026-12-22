"""Intermediate CT check only. A positive gate never certifies a complete panel."""
import argparse
from statistics import mean

from .diagnose import details
from .verify import HERE, STUDY, audit_batch, check, identity, p, read, reviews, write


def audit(attempt):
    baseline = {r["pair"]:r for r,_ in audit_batch("A","ct")}
    candidate = audit_batch("SD","ct",attempt)
    name = f"SD{attempt}"
    folder = STUDY / name / "ct"
    out = HERE / name
    rows = {}
    for r,t in candidate:
        other = baseline[r["pair"]]
        check(identity(r) == identity(other) and r["opening"] == other["opening"], "Unmatched gate")
        check(all(g["turns"] == g["valid"] and not g["parse_failed"] for g in (r,other)), "Invalid CT game")
        rows[r["pair"]] = dict(item=r["item"],seat=r["seat"],partner=r["other"],seed=r["seed"],
                               candidate=name,text=other["score"],new=r["score"],delta=r["score"]-other["score"],
                               text_end=other["termination"],new_end=r["termination"],
                               turns=r["turns"],reviews=r["shown"],changed=r["changed"],requests=r["requests"],
                               usd=r["usd"],unpriced=r["unpriced"])
    check(rows.keys() == baseline.keys() and len(rows) == 12, "CT list incomplete")
    traces = sorted(p.read_jsonl(folder/"episodes.jsonl"), key=lambda r:r["pair_key"])
    diagnostic = [step for r in traces for step in details((r,read(folder/r["trace"]),"SD"))]
    signals = list(reviews([step for _,steps in candidate for step in steps]))
    cases = [rows[key] for key in sorted(rows)]
    write(out / "ct_gate.csv",cases)
    write(out / "ct_candidate.csv",diagnostic)
    if signals:
        write(out / "ct_reviews.csv",signals)
    avg = mean(r["delta"] for r in cases)
    print(name, "CT only. Verified all pairs. Delta",avg,"advance to full panel",avg>0)
    print("Known USD",sum(r["usd"] for r in cases),"unpriced",sum(r["unpriced"] for r in cases))
    return avg > 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--attempt",type=int,default=2,choices=range(2,11))
    audit(cli.parse_args().attempt)
