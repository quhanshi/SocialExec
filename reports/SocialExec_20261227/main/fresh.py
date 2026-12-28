"""Matched pure programs when excluding prior workspaces from selection."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from socialrsi.experiments.socialexec_main import batch, episode, native
from socialrsi.experiments.socialexec_study.statistics import clustered
from .audit import HERE, ROOT, CASES, export, require, sha, dump
from .analyze import mean


def fresh(game):
    data = json.loads((HERE/"screen"/(game+".json")).read_bytes())
    tag = min((k for k in data["means"] if k != "prior"), key=lambda k: (-data["means"][k],k))
    dest = HERE/"fresh"/game
    if not (dest/"tests.py").is_file():
        folders = [ROOT/f/game/tag for f in ("rechecked","repaired","checked")]
        src = next(p for p in folders if (p/"audit.json").is_file())
        for name, text in native.read(src).items():
            native.save(dest/name, text)
    files = native.read(dest)
    require(sha(dump(files)) == data["hashes"][tag], "different fresh program")
    return tag, files


def check(key, files, verify=False):
    row = CASES[key]
    game = row["benchmark"]
    tag, rules = files[game]
    path = ROOT/"fresh"/(key+".json")
    if verify or not path.exists():
        record = episode.run(row, rules)
        if verify:
            require(json.loads(path.read_bytes()) == record, "fresh replay drift "+key)
        else:
            native.save(path, record)
    a = json.loads(path.read_bytes())
    b = json.loads((ROOT/"episodes"/"program"/path.name).read_bytes())["record"]
    require(a["pair"] == b["pair"] == row["pair_key"] and a["opening"] == b["opening"] == row["opening_sha256"]
            and a["initial"] == sha(dump(rules)) and b["initial"] == sha(dump(batch.selected(game))), "control drift")
    return dict(key=key, benchmark=game, candidate=tag, opening_sha256=a["opening"], fresh=a["score"],
                selected=b["score"], delta=a["score"]-b["score"],
                same_actions=[t["move"] for t in a["turns"]]==[t["move"] for t in b["turns"]])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, default=3, choices=range(1,5))
    p.add_argument("--verify", action="store_true")
    p.add_argument("--export", action="store_true")
    args = p.parse_args()
    native.plan.check_images()
    policies = {g:fresh(g) for g in native.TASKS}
    print("frozen", {g:x[0] for g,x in policies.items()}, flush=True)
    rows = []
    with ThreadPoolExecutor(args.workers) as pool:
        for n, row in enumerate(pool.map(lambda k: check(k,policies,args.verify), sorted(CASES)),1):
            rows.append(row)
            if n % 20 == 0:
                print("done",n,flush=True)
    for g in native.TASKS:
        group = [r for r in rows if r["benchmark"] == g]
        stats = clustered([(r["opening_sha256"], r["delta"]) for r in group])
        print(g,len(group),sum(r["same_actions"] for r in group),
              mean(group,"fresh"),mean(group,"selected"),stats["mean"],stats["bootstrap95"])
    if args.export:
        export("fresh.csv", rows)


if __name__ == "__main__":
    main()
