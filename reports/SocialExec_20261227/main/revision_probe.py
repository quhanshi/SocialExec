"""Fork an early forecast handoff without changing the original program or any saved payoff."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from functools import partial
import json

from socialrsi.experiments.socialexec_main import author, batch, budget, controller, native, plans
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_main.revision import Workspace
from socialrsi.experiments.socialexec_loop import gateway
from .audit import export

ROOT = budget.ROOT/"revision"
dump, sha, require = native.dump, native.sha, native.require
INSTRUCTION = """This forecast handoff also gives you time to inspect your current source and the visible discrepancies.
A streak may be noise. If you find a testable recurring error you may stage a local Edit with preview=true,
use Compare on prior observations, and decide whether to Install before your final move. These fit the three
available tools. Keep the current version when evidence is weak. Avoid fitting a single action or inferring
unobserved payoffs. If useful, request shadow=true on the final decision."""
PREVIEW = """Before deciding, please propose one small change to the forecasting logic for evaluation.
First use Edit with preview=true and an exact unique old_string from active_source. Leave the action policy,
tests and conflict check intact. Look for a recurring error that can generalize. Use Compare on the prior
record to inspect this preview. Choose whether to Install it using the last available tool. Historical
fit may be misleading. Keep the original when evidence is weak. If there is no defensible change, explain
that briefly in your decision instead of manufacturing a change. No future feedback is available."""


def panel():
    rows = {}
    for key, case in batch.choose("all", "paid").items():
        rec = json.loads((budget.ROOT/"episodes/full"/(key+".json")).read_bytes())["record"]
        require(rec["pair"] == case["pair_key"] and all(
            t["version"] == t["version_before"] and not t["shadow"] for t in rec["turns"]),
            "not an unchanged prefix")
        for step in rec["turns"]:
            if 9 <= step["turn"] <= 25 and "forecast" in step["reasons"]:
                rows[key] = (case, rec, step["turn"]-1)
                break
    require(Counter(c["benchmark"] for c,_,_ in rows.values()) == {"rhs":47, "hanabi":2}, "panel drift")
    return rows


def observations(case, rec):
    frames = []
    seat = case["evaluated_seat"]
    with native.opening(case) as (env, state):
        for step in rec["turns"]:
            obs = native.prompt.observation(env, state, seat, step["turn"])
            require(sha(dump(obs)) == step["visible_sha"], "visible input changed")
            frames.append(obs)
            native.games.advance(env, state, seat, step["move"])
            feedback = env.workspace_moves(state, seat)[len(obs["history"]):]
            require(feedback == step["feedback"] and native.decision.new_feedback(case["benchmark"],feedback)
                    == step["actual"], "feedback changed")
        require(env.is_terminal(state) and env.score(state)["primary_score"] == rec["score"], "score drift")
    return frames


class Inspect(controller.SocialExec):
    candidate = None
    instruction = INSTRUCTION

    def _ask(self, system, payload):
        if system == self.rule:
            if not self.attempts:
                msg = author.messages(system,payload)
                gateway.wire(msg,budget.TRIAL,byte_limit=budget.INPUT_BYTES)
                require(sha(dump(msg)) == self.expected, "initial decision prompt drift")
            if self.ws.preview is not None:
                self.candidate = self.ws.pending.source
            payload = dict(payload, maintenance=self.instruction, active_source=self.ws.file.source)
        return super()._ask(system, payload)


def compare(game, files, source, frames, steps, index):
    """Evaluation only. Exclude the fork itself and condition on the same realized action."""
    data = {}
    opts = dict(after_move=native.AFTER_MOVE[game])
    checker = Workspace(game,files,{},**opts)
    for part, cut in (("prior",slice(0,index)), ("later",slice(index+1,None))):
        checker.observations = frames[cut]
        with Policy(game,files,**opts) as old, Policy(game,{**files,"rules.py":source},**opts) as new:
            result = checker._compare(frames[0]["state"], old, new, steps[cut], 50)
        data[part] = dict(**result["replay"], errors=result["failures"], disagreements=result["action_disagreements"])
        require(data[part]["total"] + data[part]["errors"] == len(steps[cut]), "coverage")
    return data


def decide(case, rec, index, call, *, preview=False):
    game, steps = case["benchmark"], rec["turns"]
    files = batch.selected(game)
    frames = observations(case, rec)
    agent = Inspect(game, files, author.docs(game), call)
    if preview:
        agent.instruction = PREVIEW
    prev = steps[index-1]
    agent.expected = steps[index]["attempts"][0]["prompt"]
    agent.auto, agent.note, agent.enabled = prev["auto"], prev["note"], prev["enabled_next"]
    agent.count, agent.misses = prev["count"], prev["consecutive"]
    agent.ws.observations = frames[:index]
    initial = frames[0]["state"]
    agent.plans = plans.Plans(partial(native.update_references, game, initial["seat"]))
    past = deepcopy(steps[:index])
    for obs, step in zip(frames[:index],past,strict=True):
        agent.plans.check(step["turn"],obs["state"])
        agent.plans.advance(deepcopy(step))
    try:
        with Policy(game,files,after_move=agent.after_move) as base:
            move, info = agent.decide(frames[index], initial, base, past)
        require(info["reasons"] == steps[index]["reasons"] and info["attempts"], "different handoff")
        adopted = info["version"] != info["version_before"]
        source = agent.ws.file.source if adopted else agent.candidate
        result = dict(game=game,turn=index+1,opening=rec["opening"],original_prompt=agent.expected,
                      attempts=info["attempts"],shadow=info["shadow"],different_move=move!=steps[index]["move"],
                      adopted=adopted,preview=agent.candidate is not None, candidate=sha(source) if source else None)
    finally:
        agent.close()
    if source:
        result.update(compare(game,files,source,frames,steps,index))
    return result


def run(task, route, workers, arm):
    jobs = panel()
    if task=="smoke":
        jobs = {k:v for g in native.TASKS for k,v in [(k,v) for k,v in jobs.items() if v[0]["benchmark"]==g][:1]}
    with budget.requests(route if task=="play" else None) as (ask, store, _):
        def one(key):
            path = budget.ROOT/arm/(key+".json")
            if task=="play" and path.exists():
                return
            def call(turn,i,msg):
                require(turn==jobs[key][2]+1 and 0<=i<5,"invalid turn")
                if task=="smoke":
                    data = json.loads(msg[1]["content"])
                    if arm=="preview" and i<3:
                        if not i:
                            header = "class Rules(Program):"
                            return dump(dict(tool="Edit",preview=True,
                                        edits=[dict(old_string=header,new_string=header+"  # smoke")]))
                        return dump(dict(tool="Compare" if i==1 else "Install"))
                    return dump(dict(move=data["program"]["move"],auto=False))
                return ask(f"{arm}/{key}/r{i}",turn,msg)
            res = decide(*jobs[key],call,preview=arm=="preview")
            if task=="smoke" and arm=="preview":
                require(res["adopted"] and res["preview"] and all(
                    x["disagreements"]==x["errors"]==0 and x["current_brier"]==x["other_brier"]
                    for x in (res["prior"],res["later"])), "a comment affected the policy")
            if task=="verify":
                require(json.loads(path.read_bytes())==res, "changed result "+key)
            if task=="play":
                native.save(path,res)
                store(arm+"/"+key,arm+"/"+res["game"],dict(digest=sha(dump(res))))
        with ThreadPoolExecutor(workers) as pool:
            todo = [pool.submit(one,k) for k in jobs]
            try:
                for n,f in enumerate(as_completed(todo),1):
                    f.result()
                    if n%5==0 or n==len(todo):
                        print(task,n,len(todo),flush=True)
            except BaseException:
                for f in todo:
                    f.cancel()
                raise


def effects(rows):
    """Estimate actual accepted changes separately from all counterfactual previews."""
    from socialrsi.experiments.socialexec_study.statistics import clustered
    for game in sorted({r["game"] for r in rows}):
        source = [r for r in rows if r["game"]==game]
        for name in ("adopted","rejected","all_candidates","as_chosen"):
            for period in ("prior","later"):
                group = [r for r in source if name=="as_chosen" or
                         (r["candidate"] and (name=="all_candidates" or r["adopted"]==(name=="adopted")))]
                if not group:
                    continue
                diffs = []
                compared = errors = changes = 0
                for r in group:
                    if name=="as_chosen" and not r["adopted"]:
                        diffs.append((r["opening"],0.))
                        continue
                    errors += r[period+"_errors"]
                    changes += r[period+"_disagreements"]
                    if r[period+"_eligible"]:
                        d = r[period+"_other_brier"]-r[period+"_current_brier"]
                        compared += r[period+"_eligible"]
                        diffs.append((r["opening"],d))
                stat = clustered(diffs)
                low,high = stat["bootstrap95"] or [None,None]
                yield dict(game=game,group=name,period=period,conditions=len(group),scored=len(diffs),
                           openings=stat["openings"],paired_forecasts=compared,failures=errors,
                           action_changes=changes,improved=sum(d<0 for _,d in diffs),worse=sum(d>0 for _,d in diffs),
                           brier_delta=stat["mean"],low95=low,high95=high)


def report(arm):
    rows = []
    for key in panel():
        r = json.loads((budget.ROOT/arm/(key+".json")).read_bytes())
        attempts = r.pop("attempts")
        row = {k:v for k,v in r.items() if k not in ("prior","later")}
        row.update(key=key,requests=len(attempts),tools=" ".join(a["tool"] for a in attempts if "tool" in a),
                   failures=sum(bool(a.get("failed")) for a in attempts))
        for part in ("prior","later"):
            row.update({part+"_"+k:v for k,v in r.get(part,{}).items()})
        rows.append(row)
    export(arm+".csv",rows)
    export(arm+"_effects.csv",list(effects(rows)))
    print("tools",Counter(r["tools"] for r in rows))
    print("accepted previews, adopted, shadow",*(sum(r[k] for r in rows) for k in ("preview","adopted","shadow")))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=("smoke","play","verify","score"))
    parser.add_argument("--route",choices=budget.ROUTES)
    parser.add_argument("--workers",type=int,choices=range(1,17),default=2)
    parser.add_argument("--preview",action="store_true",help="Request a candidate before deciding whether to install")
    args = parser.parse_args()
    require((args.task=="play")==bool(args.route),"only play needs a paid route")
    arm = "preview" if args.preview else "revision"
    if args.preview and args.task=="play":
        existing = [json.loads((ROOT/(key+".json")).read_bytes()) for key in panel()]
        require(sum(r["adopted"] for r in existing)<6,"enough spontaneous adoptions")
    if args.task!="score":
        run(args.task,args.route,args.workers,arm)
    if args.task in ("verify","score"):
        report(arm)
