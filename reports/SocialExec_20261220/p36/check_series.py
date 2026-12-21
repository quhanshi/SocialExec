"""Check the recorded source hashes for the historical contrasts and reconcile live usage. No gateway."""
import argparse
import csv
from pathlib import Path
from statistics import median

from reports.SocialExec_20261220.audit import csv_report
from .run import HERE, ROOT, ALIAS, pilot, p, read, check, run_dir, sha256_file

ARCHIVES = dict(P34=pilot.p34.RUN,P35_r1=pilot.run_dir("r1"),P35_r2=pilot.run_dir("r2"),
                **{"P36_"+s:run_dir(s) for s in pilot.SEEDS},
                P37=ROOT/"runs/prefix/socialexec_display_p37",P38=ROOT/"runs/prefix/socialexec_evidence_p38")


def verify_files(root,snapshot=False):
    source = root/"source"
    m = read(root/"frozen_manifest.json")
    check(m==read(root/"preview_manifest.json"),"preview")
    files = m["hashes"]
    for name,digest in files.items():
        part = Path(name)
        check(not part.is_absolute() and ".." not in part.parts and
              part.parts[0] in ("reports","resources","src","scripts","runs") and
              part.suffix in (".py",".md",".json"),"invalid source")
        local,archive = ROOT/part,source/part
        check(local.resolve().is_relative_to(ROOT) and archive.resolve().is_relative_to(root.resolve()),"paths")
        if archive.exists():
            check(sha256_file(archive)==digest,"archived file mismatch "+name)
            continue
        check(sha256_file(local)==digest,"missing original "+name)
        if snapshot:
            archive.parent.mkdir(parents=True,exist_ok=True)
            with archive.open("xb") as f:
                f.write(local.read_bytes())
            check(sha256_file(archive)==digest,"copy")
    return len(files)


def costs():
    rows = []
    for s in pilot.SEEDS:
        with (HERE/s/"turns.csv").open(encoding="utf-8-sig") as f:
            rows.extend(r for r in csv.DictReader(f) if r["arm"]==ALIAS)
    groups = {}
    for r in rows:
        phase = "first" if r["turn"]=="13" else ("followup_manual" if int(r["manual"]) else "followup_auto")
        groups.setdefault(phase,[]).append(r)
    result = []
    for k,v in groups.items():
        result.append(dict(phase=k,n=len(v),median_tokens=median(int(x["tokens"]) for x in v),
                           **{name:sum(int(x[name]) for x in v) for name in
                              ("model_calls","manual","automatic","repair","input_tokens","cached","uncached",
                               "output_tokens","reasoning_tokens","tokens")}))
    check(sum(r["n"] for r in result)==24 and sum(r["tokens"] for r in result)==
          read(HERE/"aggregate.json")["totals"]["all"][ALIAS]["tokens"],"phase coverage")
    return result


def reconcile(snapshot=False):
    results = []
    ids = set()
    for label,root in ARCHIVES.items():
        n = verify_files(root,snapshot)
        ledger = read(root/"progress.json")
        check(ledger["state"]=="completed" and not ledger["retries"],"incomplete")
        u = ledger["usage"]
        calls = list(p.read_jsonl(root/"requests.jsonl"))
        check(len(calls)==u["requests"] and all(q["ok"] for q in calls),"request coverage")
        for q in calls:
            check(q["request_id"] not in ids,"duplicated request")
            ids.add(q["request_id"])
        for metric in ("input_tokens","output_tokens","reasoning_tokens","cached_input_tokens"):
            check(u[metric]==sum(q["usage"][metric] for q in calls),metric)
        out = dict(batch=label,hashes=n,manifest_sha256=sha256_file(root/"frozen_manifest.json"),
                   model_requests=len(calls),tokens=u["input_tokens"]+u["output_tokens"],unpriced=u["unpriced_requests"],
                   elapsed_s=round(sum(x["elapsed_s"] for x in p.read_jsonl(root/"episodes.jsonl")),3))
        if label.startswith("P36"):
            expected = read(HERE/label[-3:]/"summary.json")["totals"][ALIAS]
            check((expected["tokens"],expected["model_calls"])==(out["tokens"],len(calls)),"P36 ledger")
        if label in ("P37","P38"):
            r = read(HERE.parent/label.lower()/"summary.json")
            check(r["complete"] and r["manifest_sha256"]==out["manifest_sha256"],"probe coverage")
        results.append(out)
    return results


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot",action="store_true",help="Archive missing hash-verified source files, never replace.")
    series = reconcile(parser.parse_args().snapshot)
    csv_report(HERE/"series.csv",series)
    csv_report(HERE/"cost_phases.csv",costs())
    print("Verified",len(series),"manifests,",sum(x["hashes"] for x in series),"file checks.")
    print("P36–P38 only", {k:sum(x[k] for x in series if not x["batch"].startswith(("P34","P35")))
                           for k in ("model_requests","tokens","unpriced")})
