"""Check generation lineage and bind the input artifacts before the first screen rollout."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from .design import GAMES, HERE, RUN, ROOT, SYSTEM, digest, read, save_snapshot, seed, sha256_file
from .evaluate import signature
from .schedule import tasks
from .verify import image_id

BASE = "19aa38856ca22d67336e26ddad6e90f89f32a913"
ARMS = ("initial", "review", "feedback")


def artifact(folder, name):
    return read(HERE/folder/(name+".json"))


def sources():
    # Only source files used by the rollout or by the preloaded agent.
    paths = [HERE/(x+".py") for x in ("design","seal","evaluate","verify","schedule")]
    src = ROOT/"src/socialrsi"
    paths.extend(src/p for p in ("agents/social_tom/__init__.py", "agents/social_tom/workspace_c.py",
                                "agents/social_tom/local_baselines.py", "workspace/initial.py",
                                "workspace/shell.py", "workspace/unified.py", "workspace/shell_backend.py"))
    paths.extend([HERE/"PLAN.md", HERE/"conditions.json", HERE.parent/"p64/evaluate.py"])
    paths.extend((src/"workspace/shell_lib/starter").glob("*.*"))
    for d in ("feedback", "prompts", "snapshots", "receipts", "checks"):
        paths.extend((HERE/d).glob("*.json"))
    return {p.relative_to(ROOT).as_posix():sha256_file(p) for p in sorted(paths)}


def make_manifest(names, image):
    items = {}
    order = tasks()
    for name in names:
        match = re.fullmatch(r"(rhs|ct|hanabi)-(initial|review|feedback)(?:fix){0,2}", name)
        if not match:
            raise ValueError(name)
        game, arm = match.groups()
        assert (game,arm) not in items
        items[game,arm] = name
    assert set(items)=={(g,a) for g in GAMES for a in ARMS}
    versions = {}
    for game in GAMES:
        initial = items[game,"initial"]
        dev = artifact("feedback",initial)
        assert len(dev["cases"]) == len(order["offline_dev"][game])
        assert all(x["score"] is not None for x in dev["cases"])
        assert dev["sha256"]==seed(initial).sha256
        for arm in ARMS:
            name = items[game,arm]
            ws = seed(name)
            test = artifact("checks",name)
            assert (test["sha256"],test["image"]) == (ws.sha256,image)
            assert test["initial_files_unchanged"] and test["armed"]
            assert not test["error"] and not test["test_error"], name
            assert artifact("snapshots",name)["generation"] == artifact("receipts",name)
            parent = name
            while parent:
                receipt = artifact("receipts",parent)
                prompts = artifact("prompts",receipt["wave"])
                job, = (j for j in prompts["model_requests"] if j["record_key"]==parent)
                assert receipt["prompt_sha256"] == digest(SYSTEM+"\n"+job["user"])
                assert prompts["system"] == SYSTEM
                if receipt["arm"].endswith("fix"):
                    older = receipt["parent"]
                    assert older+"fix"==parent
                    old = artifact("receipts",older)
                    assert old["error"] or any(artifact("checks",older)[k] for k in ("error","test_error"))
                    assert receipt["parent_sha256"] == (old["sha256"] or old["raw_sha256"])
                    parent = older
                    continue
                assert receipt["arm"]==arm
                if arm=="initial":
                    assert not receipt["parent"]
                else:
                    assert receipt["parent"]==initial and receipt["parent_sha256"]==dev["sha256"]
                    data = json.dumps(dev["cases"],ensure_ascii=False,separators=(",",":"))
                    assert (data in job["user"]) == (arm=="feedback")
                break
            versions[name] = dict(arm=arm, sha256=ws.sha256, origin=initial)
        versions[game+"-r18"] = dict(arm="r18",sha256="R18Script")
    return dict(base_git=BASE, image=image, runner=signature(), versions=versions, inputs=sources())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names",nargs="+")
    args=parser.parse_args()
    path = HERE/"sealed.json"
    frozen = make_manifest(args.names, image_id())
    if path.is_file():
        if read(path)!=frozen:
            raise ValueError("Attempt to change frozen comparison")
    else:
        if any((RUN/"rollouts/screen").rglob("*.json")):
            raise ValueError("Screen results already exist")
        save_snapshot(path,frozen)
    print(" ".join(frozen["versions"]))


if __name__=="__main__":
    main()
