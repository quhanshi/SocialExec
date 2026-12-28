"""Re-run direct controls with the same move-independent forecast API used in full.
Keep the initial records. Install corrected program logs only if every action, public
observation and score reproduces, allowing changes exclusively to forecast values.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from statistics import fmean

from socialrsi.experiments.socialexec_main import batch, native
from socialrsi.experiments.socialexec_main.budget import ROOT
from .audit import export


def without_probabilities(item):
    out = deepcopy(item)
    for t in out["record"]["turns"]:
        del t["proposal"]["p"]
    return out


def check(key, row):
    archive = ROOT/"original_program"/(key+".json")
    target = ROOT/"episodes"/"program"/(key+".json")
    native.save(archive, json.loads((archive if archive.exists() else target).read_bytes()))
    old = json.loads(archive.read_bytes())
    updated = dict(route=None, record=batch.episode("program",key,row,None))
    native.require(without_probabilities(updated) == without_probabilities(old), "control changed: "+key)
    native.save(ROOT/"timing"/(key+".json"), updated)
    pairs = [(x["proposal"]["p"], y["proposal"]["p"], y["actual"])
             for x,y in zip(old["record"]["turns"],updated["record"]["turns"],strict=True)]
    common = [(a,b,y) for a,b,y in pairs if None not in (a,b,y)]
    return dict(key=key, paired=len(common), turns=len(pairs), changed=sum(a!=b for a,b,y in common),
                brier_before=fmean((a-y)**2 for a,b,y in common), brier_after=fmean((b-y)**2 for a,b,y in common))


def screen_check():
    """Recheck each eligible simultaneous game with the final forecast interface."""
    from socialrsi.experiments.socialexec_main import episode
    rows = []
    cases = native.screen()
    for game,after in native.AFTER_MOVE.items():
        if after:
            continue
        data = json.loads((native.OUT/"screen"/(game+".json")).read_bytes())
        for label,digest in sorted(data["hashes"].items()):
            src = next(ROOT/f/game/label for f in ("rechecked","repaired","checked")
                       if (ROOT/f/game/label/"audit.json").is_file())
            rules = native.read(src)
            native.require(native.sha(native.dump(rules))==digest, "candidate mismatch")
            for key,case in cases.items():
                if case["benchmark"]!=game:
                    continue
                old = json.loads((ROOT/"screen"/game/label/(key+".json")).read_bytes())
                new = episode.run(case,rules,audit=True)
                native.require(without_probabilities(dict(record=old))==without_probabilities(dict(record=new)),
                               "selection changed for "+label+"/"+key)
                rows.append(dict(benchmark=game,candidate=label,key=key,score=old["score"],
                                 turns=len(old["turns"]),changed=sum(a["proposal"]["p"]!=b["proposal"]["p"]
                                 for a,b in zip(old["turns"],new["turns"],strict=True))))
            print("identical screen actions",game,label,len(rows),flush=True)
    export("screen_timing.csv",rows)


def main():
    native.plan.check_images()
    rows = {k:r for k,r in batch.conditions().items() if not native.AFTER_MOVE[r["benchmark"]]}
    with ThreadPoolExecutor(3) as pool:
        reports = list(pool.map(lambda k:check(k,rows[k]), rows))
    for r in reports:
        name = r["key"]+".json"
        item = (ROOT/"timing"/name).read_bytes()
        path = ROOT/"episodes"/"program"/name
        native.require(path.read_bytes() in (item, (ROOT/"original_program"/name).read_bytes()), "unrecognized prior")
        tmp = path.with_suffix(".checked")
        tmp.write_bytes(item)
        tmp.replace(path)
    export("timing.csv", reports)
    print("identical games", len(rows), "decisions", sum(r["turns"] for r in reports),
          "changed forecasts",sum(r["changed"] for r in reports),
          "Brier", [fmean(r[k] for r in reports) for k in ("brier_before","brier_after")])


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--screen",action="store_true")
    if parser.parse_args().screen:
        screen_check()
    else:
        main()
