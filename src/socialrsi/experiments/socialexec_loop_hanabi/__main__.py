"""Offline native verification only. There is no provider in this entry point."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
from socialrsi.experiments.socialexec_loop.gateway import wire
from socialrsi.workspace import hanabi_faces
from socialrsi.experiments.socialexec_loop.plan import check_images, dump, sha, require
from .panel import groups
from .runtime import episode, HERE
from .verify import check_history, metrics


def delegate(case, turn, trial, messages):
    # Pure serialization check, no network access. Hold policy fixed to isolate the monitor.
    require(trial==0, "unexpected retry")
    wire(messages,trial)
    return dump({"move":"run","auto":True})


def native(j):
    observed = []
    result = episode(j, delegate, observe=observed.append)
    rows=[]
    for obs,t in zip(observed,result["turns"],strict=True):
        require(sha(dump(obs))==t["observation_sha256"], "view changed")
        rows.append(dict(state=obs["state"],command=t["move"],before=t["base"]["move"],
                         feedback=t["public_feedback"],source=t["reasons"],automatic=t["program"],
                         old_y=t["settled"]["y"],new_p=t["active"]["p"]))
    checked=check_history(rows,historical=False)
    return dict(case=j.scenario,deck=j.data.item_id,seat=j.data.evaluated_seat,
                partner=j.data.other_roles,opening=j.data.opening_sha256,score=result["score"],
                repeat=j.data.repeat,environment_seed=j.data.env_seed,
                steps=[dict(case=j.scenario,**r) for r in checked])


def fingerprint():
    return {p.relative_to(HERE).as_posix():sha(p.read_bytes()) for p in sorted(HERE.rglob("*.py"))
            if not p.name.startswith("test_")}


def run(out,workers=6,*,fresh=False):
    require(1<=workers<=16, "worker limit")
    check_images()
    parts=groups(fresh=fresh)
    manifest=dict(source=fingerprint(),hanabi_ranks=hanabi_faces.SCHEMA,
                  codec_sha256=sha(Path(hanabi_faces.__file__).read_bytes()),jobs={k:[j.data.pair_key for j in jobs] for k,jobs in parts.items()},
                  program=parts["previous"][0].data.initial_workspace.sha256)
    out.mkdir(exist_ok=True,parents=True)
    lock=out/"manifest.json"
    if lock.exists():
        require(manifest==json.loads(lock.read_bytes()),"source or panel changed; use a fresh directory")
    else:
        lock.write_text(dump(manifest),encoding="utf-8")

    def ensure(j):
        path=out/(j.scenario+".json")
        if not path.exists():
            data=native(j)
            temp=path.with_suffix(".part")
            temp.write_text(dump(data),encoding="utf-8")
            temp.replace(path)
        data=json.loads(path.read_bytes())
        require((data["opening"],data["case"],data["seat"],data["partner"])==
                (j.data.opening_sha256,j.scenario,j.data.evaluated_seat,j.data.other_roles),"cache mismatch")
        return data

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for group,jobs in parts.items():
            rows = list(pool.map(ensure,jobs))
            stats=metrics([r for result in rows for r in result["steps"]],False)
            print(group,len(rows),dump(stats),flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description="Check Hanabi signals by automatic delegation, no paid model")
    ap.add_argument("directory",type=Path)
    ap.add_argument("--workers",type=int,default=6)
    ap.add_argument("--fresh",action="store_true",help="Also verify two new sets of offline development seeds")
    a=ap.parse_args()
    run(a.directory,a.workers,fresh=a.fresh)
