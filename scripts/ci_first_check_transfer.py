"""Transfer the frozen first-turn prompts to CI team coordination. Preview is offline."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from random import Random
from threading import Timer

import ci_library_check as source
from analyze_first_message190 import paired
from ci_library import Study, ci
from socialrsi.runtime.storage import read_jsonl

ROOT = ci.ROOT/"runs/ci_first_check_transfer"
RUN_ID = "team54_1214_v1"
PROMPTS = {a:source.PROMPTS[a] for a in ("exec", "guide", "python")}
PROMPTS["write"] = source.GUIDE+"\n"+source.WRITE
PROMPTS["masked"] = PROMPTS["python"]
MASK = "Python succeeded. The experiment withheld the output for this turn. Proceed using the available information."


def mask_receipt(name, result):
    if name != "private_run_python":
        return result
    obj = json.loads(result)
    if not obj.get("ok"):
        return result
    # Retain the normal success flag, elapsed time and status. The model still sees its code.
    for key in ("stdout","stderr","preview"):
        obj.pop(key, None)
    obj["note"] = MASK
    return json.dumps(obj, ensure_ascii=False)


class Turn:
    def __init__(self, arm):
        self.arm = arm
        self.log = []

    def tool_definitions(self, tools):
        return tools

    def __call__(self, *, system, dispatch_tool, **kwargs):
        first = not self.log
        if first and PROMPTS[self.arm]:
            system += "\n\n"+PROMPTS[self.arm]
        record = dict(first=first, masked=0)
        self.log.append(record)

        def dispatch(name, args):
            result = dispatch_tool(name, args)
            if first and self.arm == "masked":
                reduced = mask_receipt(name, result)
                record["masked"] += int(result != reduced)
                return reduced
            return result

        return source.run_private_chat_turn(system=system, dispatch_tool=dispatch, **kwargs)


class Transfer(Study):
    def configure_scope(self, arm, scope):
        scope.chat_turn_runner = Turn(arm)

    def freeze(self, frozen, tasks, run_dir):
        config = {a:dict(workspace_mode="chat_exec",use_skill=True,first_prompt=prompt)
                  for a,prompt in PROMPTS.items()}
        frozen.update(experiment_id="workspace/first_check_transfer", use_skill=True, arm_config=config)
        for path in (Path(__file__).resolve(),Path(source.__file__),Path(source.ci_library.__file__)):
            frozen["code_hashes"][path.relative_to(ci.ROOT).as_posix()] = ci.sha(path)
        protocol = frozen["protocol"]
        protocol.update(transfer=config, masked_receipt=MASK, primary="python minus exec, strict pass",
                        secondary=["python minus write", "python minus masked", "guide minus exec"])
        frozen["protocol_sha256"] = hashlib.sha256(json.dumps(protocol,sort_keys=True).encode()).hexdigest()


def plan():
    anchors = ci.plan(stage="all", environment="chat", seeds=[0,1,2], arms=["exec"],
                      dimensions=["keeping_the_team_on_track"])
    rng = Random(121425)
    rng.shuffle(anchors)
    tasks = [replace(t, arm=a) for t in anchors for a in rng.sample(list(PROMPTS),len(PROMPTS))]
    assert len({t.record_key for t in tasks}) == 270 and len({t.scenario for t in tasks}) == 18
    return tasks


def preview(tasks):
    seen = defaultdict(dict)
    def check(t, system, messages, opening):
        extra = "\n\n"+PROMPTS[t.arm] if PROMPTS[t.arm] else ""
        assert system.endswith(extra)
        seen[t.scenario,t.seed][t.arm] = (opening,system.removesuffix(extra),json.dumps(messages))
    info = ci.check_openings_offline(tasks, on_decision=check, study=Transfer())
    assert len(seen)==54 and all(set(g)==set(PROMPTS) and len(set(g.values()))==1 for g in seen.values())
    assert info["api_calls"] == 0
    demo = json.dumps(dict(ok=True, stdout="test-value", stderr="test-value", preview="test-value"))
    assert "test-value" not in mask_receipt("private_run_python",demo)
    assert mask_receipt("private_write",demo)==demo
    print(info)


def summary(folder):
    groups = defaultdict(dict)
    for r in read_jsonl(folder/"episodes.jsonl"):
        if r.get("error"):
            continue
        assert r["opening_verified"]
        t = json.loads((folder/r["transcript_path"]).read_bytes())
        private = json.loads((folder/r["private_trace_path"]).read_bytes())
        assert t["score"]["pass"] == r["pass"]
        first, *rest = private["active_turns"]
        assert first["first"] and all(not x["first"] and not x["masked"] for x in rest)
        assert r["arm"]=="masked" or not first["masked"]
        key = r["scenario"], r["seed"]
        assert r["arm"] not in groups[key]
        groups[key][r["arm"]] = (r["opening_sha256"], int(r["pass"]), int(bool(first["masked"])))
    assert len(groups)==54 and all(set(g)==set(PROMPTS) and len({v[0] for v in g.values()})==1
                                   for g in groups.values())
    for a in PROMPTS:
        print(a, "strict",sum(g[a][1] for g in groups.values()),"masked",sum(g[a][2] for g in groups.values()))
    for a,b in (("python","exec"),("python","write"),("python","masked"),("guide","exec")):
        change = Counter()
        for (scenario,_),g in groups.items():
            change[scenario] += g[a][1]-g[b][1]
        print(a,b,paired(list(change.values()),3))


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["preview","run","summary"],nargs="?",default="preview")
    p.add_argument("--max-balance-drop",type=float)
    p.add_argument("--stop-at")
    args = p.parse_args()
    folder = ROOT/RUN_ID
    if args.action=="summary":
        summary(folder)
    elif args.action=="preview":
        preview(plan())
    else:
        if not args.max_balance_drop or not 0<args.max_balance_drop<=6 or not args.stop_at:
            p.error("Specify a positive USD threshold up to 6 and an ISO deadline with UTC offset")
        delay = (datetime.fromisoformat(args.stop_at)-datetime.now().astimezone()).total_seconds()
        if delay <= 0:
            p.error("Deadline passed")
        timer = Timer(delay,(folder/".pause.request").touch)
        timer.daemon = True
        timer.start()
        try:
            result = ci.execute(plan(), run_id=RUN_ID, runs_root=ROOT, study=Transfer(), fixed_openings=True,
                                max_balance_drop=args.max_balance_drop, max_tokens=16_200_000,
                                concurrency=22,max_concurrency=30,docker_concurrency=4,show_progress=False)
            print(result["state"],result["balance"]["drawdown"])
            if result["state"]=="completed":
                summary(folder)
        finally:
            timer.cancel()
