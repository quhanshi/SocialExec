"""Construct a blinded decision packet. Verify its program output against a separate scorer."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from socialrsi.experiments.socialexec_main import batch, budget, native
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_main.runtime.versions import Workspace
from .study import BASE, ROOT, require, load, save, dump, sha


def old(arm,key):
    return load(budget.ROOT/"episodes"/arm/(key+".json"))["record"]


def panel():
    cases = batch.conditions()
    result = {}
    for r in native.rows(BASE/"provider.csv"):
        k = r["key"]
        arm = "recheck" if r["recheck"] else "full"
        require(r["matched_route"]==r["text_route"] and cases[k]["benchmark"]=="ct","route drift")
        result[k] = (cases[k],arm)
    require(len(result)==68 and len({x[0]["opening_sha256"] for x in result.values()})==34,"incomplete panel")
    return result


def public_candidates(key,case,arm):
    draft,control = old(arm,key),old("program",key)
    require(control["initial"]==draft["initial"]==sha(dump(batch.selected("ct"))) and
            draft["pair"]==control["pair"]==case["pair_key"] and
            draft["opening"]==control["opening"]==case["opening_sha256"],"unmatched history")
    if not draft["turns"]:
        require(not control["turns"] and draft["score"]==control["score"],"unmatched inactivity")
        return None
    a,b = control["turns"][0],draft["turns"][0]
    require(b["turn"]==1 and a["visible_sha"]==b["visible_sha"] and
            b["initial_suggestion"]==a["move"]==b["proposal"]["move"] and
            b["version_before"]==b["version"] and b["reasons"]==["start"],"wrong draft")
    return a,b


def cohort(tag):
    return {k:load(f) for f in sorted((ROOT/"packets"/tag).glob("*.json")) for k in [f.stem]}


def gain(state,view,move):
    # Scorer only, never used for decisions. No access to the other player's private goal.
    if move["action"]=="withdraw":
        return 0
    holdings = move.get("offer",view["incoming_offer_for_me"])
    g,i = state.game,state.evaluated_seat_id
    code = type(g).convert_chips(holdings,g.bin_max)
    return int(g.utility_function[g.locations[i]][code])-view["own_initial_utility"]


def prepare(entry,policy,files):
    key,(case,arm) = entry
    result = {}
    with native.opening(case) as (env,state):
        if env.is_terminal(state):
            require(public_candidates(key,case,arm) is None,"decision missing")
            return result
        obs = native.prompt.observation(env,state,case["evaluated_seat"],1)
        view = obs["state"]
        proposed = policy.propose(view,obs)
        for tag,group in (("primary",arm),("scope","scope")):
            a,b = public_candidates(key,case,group)
            if tag=="scope" and a["move"]==b["move"]:
                continue
            require(sha(dump(obs))==a["visible_sha"] and a["proposal"]==proposed,"evaluator changed play")
            actions = [a["move"]]
            if b["move"]!=a["move"]:
                actions.append(b["move"])
            ws = Workspace("ct", files, {}, comparison="compare_actions")
            try:
                evidence = ws.tool(dict(tool="CompareActions",actions=actions),policy,view,obs,[])
            finally:
                ws.close()
            facts = []
            for action,row in zip(actions,evidence["actions"],strict=True):
                require(action==row["move"] and row["forecast"]==(a["proposal"]["p"] if action==a["move"]
                                                                 else b["program_p"]),"forecast drift")
                actual = gain(state,view,action)
                computed = row["outcomes"][0]["gain"]
                facts.append(dict(action=action,expected=actual,reported=computed,match=computed==actual))
            # This allow-list excludes current or future rewards, responses, prompts and private scorer data.
            data = dict(view=view,history=obs["history"],program=proposed,
                        draft=dict(move=b["move"],basis=b["basis"],prediction=b["prediction"]))
            native.prompt.public_only(data)
            save(ROOT/"packets"/tag/(key+".json"),dict(data=data,evidence=evidence))
            result[tag] = facts
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--attempt",type=int,default=0)
    p.add_argument("--smoke",action="store_true")
    args = p.parse_args()
    files = native.read(ROOT/f"workspace{args.attempt}")
    entries = list(panel().items())
    if args.smoke:
        entries = entries[:4]
    def worker(subset):
        with Policy("ct",files) as policy:
            policy.selftest()
            return {k:prepare((k,v),policy,files) for k,v in subset}
    with ThreadPoolExecutor(args.workers) as pool:
        outputs = list(pool.map(worker,[entries[i::args.workers] for i in range(args.workers)]))
    checked = {k:v for out in outputs for k,v in out.items()}
    for tag in ("primary","scope"):
        pts = [v[tag] for v in checked.values() if tag in v]
        values = [z for rows in pts for z in rows]
        print(tag,len(pts),"divergent",sum(len(x)==2 for x in pts),"calculations",len(values),
              "exact",sum(x["match"] for x in values),flush=True)
        if not args.smoke:
            require((len(pts),sum(len(x)==2 for x in pts))==((67,13) if tag=="primary" else (16,16)),
                    "coverage drift")
    if not args.smoke:
        save(ROOT/"checks.json",dict(version=sha(dump(files)),checks=checked,attempt=args.attempt))


if __name__=="__main__":
    main()
