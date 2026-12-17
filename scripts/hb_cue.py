"""Three discussion prompts crossed with file access on HiddenBench's untouched split."""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
from random import Random
from types import SimpleNamespace

from socialrsi.experiments import hiddenbench as hb
from socialrsi.adapters.models.tool_chat import ToolChat
from ci_notes_transfer import HINT_LINE

ROOT = hb.ROOT / "runs/hiddenbench"
PROMPTS = {
    "plain": "",
    "general": ("Before committing, consider whether the evidence you have reviewed supports your decision. "
                "If needed, check the specific details and reconsider your conclusion carefully."),
    "cue": HINT_LINE,
}
ARMS = tuple(a+"_"+p for p in PROMPTS for a in ("skill","notes"))
PREFIX = ROOT/"hb_cue_prefix53_v1"
MAIN = ROOT/"hb_cue_holdout318_v1"


def design(stage):
    args = SimpleNamespace(model=hb.DEFAULT_MODEL, effort="low", rounds=2, full_profile=False,
                           seeds=[0], split="holdout", limit=None, arms=["skill"])
    base = hb.plan(args)
    assert len(base)==53
    rng = Random(1717)
    rng.shuffle(base)
    tasks, prefixes, openings = [], {}, {}
    for t in base:
        _, state, digest = hb.opening(t)
        q = t.question.id
        entry = dict(seed=state.seed,focus=t.focus,hash=digest)
        if stage=="prefix":
            tasks.append(t)
        else:
            p = PREFIX/"transcripts"/(t.record_key+".json")
            trace = json.loads(p.read_bytes())
            assert trace["seed"]==state.seed and not trace["final_votes"]
            assert json.dumps(trace["opening"],sort_keys=True)==json.dumps([asdict(x) for x in state.opening],sort_keys=True)
            prefixes[q] = {k:trace[k] for k in ("seed","initial_votes","discussion")}
            entry["prefix_sha256"] = hb.sha256_file(p)
            arms = list(ARMS)
            rng.shuffle(arms)
            tasks.extend(replace(t,arm=a) for a in arms)
        openings[str(q)] = entry
    return tasks, openings, prefixes


def run(stage, cap):
    tasks, openings, prefixes = design(stage)
    print(stage,len(tasks),len(openings),"model",hb.DEFAULT_MODEL,flush=True)
    if cap is None:
        return
    if not 0 < cap < float("inf"):
        raise ValueError("Specify a positive stage budget in USD")
    directory = PREFIX if stage=="prefix" else MAIN
    default, creds = hb.resolve_role_credentials(hb.DEFAULT_MODEL,hb.ROOT)
    skill,_,skill_hash = hb.load_universal_skill()
    paths = [Path(__file__),Path(hb.__file__),hb.DEFAULT_DATA_PATH,*hb.DEFAULT_PROMPT_DIR.glob("*.txt"),
             *(hb.ROOT/"src/socialrsi"/f for f in ("agents/hiddenbench.py","adapters/benchmarks/hiddenbench.py",
                 "agents/tool_loop.py","adapters/models/tool_chat.py","adapters/benchmarks/ci/dual_workspace.py"))]
    frozen = dict(experiment_id="workspace/hb_cue",model=hb.DEFAULT_MODEL,stage=stage,rounds=2,effort="low",
                  split="holdout",openings=openings,episodes=len(tasks),keys=[t.record_key for t in tasks],
                  primary="notes_cue minus skill_cue on focal final correctness; paired by question",
                  secondary="cue minus general on focal final correctness averaged over interfaces",
                  reminders=PROMPTS,skill_hash=skill_hash,budget=asdict(hb.POLICY),
                  hashes={p.relative_to(hb.ROOT).as_posix():hb.sha256_file(p) for p in paths})
    if stage!="prefix":
        ref=json.loads((PREFIX/"frozen_manifest.json").read_bytes())
        for k in ("hashes","model","skill_hash","budget","rounds","effort"):
            assert frozen[k]==ref[k]

    def worker(task,scheduler):
        arm,_,kind = task.arm.partition("_")
        with ToolChat(creds) as chat:
            record,trace = hb.play(replace(task,arm=arm),chat,skill=skill,capture=stage=="prefix",
                                   prefix=prefixes.get(task.question.id),reminder=PROMPTS[kind or "plain"])
        record.update(arm=task.arm,record_key=task.record_key,trace=f"transcripts/{task.record_key}.json")
        hb.save_snapshot(directory/record["trace"],trace)
        return record

    result = hb.execute_batch(tasks=tasks,run_dir=directory,frozen=frozen,worker=worker,
                             prepare=lambda _:None,prices=hb.load_prices(hb.ROOT),
                             billing_provider=hb.load_billing(hb.ROOT,default,evaluated_credentials=[creds]),
                             initial_concurrency=28,max_concurrency=48,max_balance_drop=cap,
                             max_tokens=1200000 if stage=="prefix" else 10500000,
                             secrets=(default.api_key,creds.api_key))
    print(result["state"],result["pending"])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=("prefix","main"))
    p.add_argument("--max-balance-drop",type=float)
    args=p.parse_args()
    run(args.stage,args.max_balance_drop)
