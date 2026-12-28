"""Last-decision ablation. Retain the earlier actor's plans and authorization.

No game policy lives in the adapter. Facts come from the previously published
exercise. The scorer, ground truth, branch identity and other fork stay outside
the actor. The intervention suppresses only a scheduled interruption.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
import json

from socialrsi.experiments.hanabi_gap import design, hle, protocol, scoring
from socialrsi.experiments.socialexec_skill.commitment import rescue, study
from socialrsi.experiments.socialexec_main import batch, budget, controller, native
from socialrsi.experiments.socialexec_main.runtime import plans
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_main.author import docs
from socialrsi.workspace.hanabi_faces import compact_hint
from ..mechanism_test.gap import prior
from .audit import export, require, dump, sha

ROOT = budget.ROOT/"commitment"
# Existing public task text, excluding the part that uses display ranks 1..5.
CONVENTION = protocol.RULES[protocol.RULES.index("Preserve attainable"):]
TERMS = protocol.PLAN[protocol.PLAN.index("The trigger "):protocol.PLAN.index("Reply ")]
REASSESS = """
At a plan review, reconstruct what action is warranted now before relying on the planned action.
Use the visible events since registration to identify the current objective and the affected target.
Check both the trigger and the cancellation condition. If the original commitment no longer fits,
derive the action for the current situation independently. Give the key evidence in your basis."""
EXTRA = ("ordinary","reassess")


def public_input(earlier, history, final):
    """Map a registered deadline to this final, publicly signaled decision opportunity."""
    initial = history[0]
    raw = earlier["raw"]
    belief = {k:raw["judgment"][k] for k in ("side","critical","target_slot")}
    declaration = deepcopy(raw["plan"])
    moves = [rescue.native_move(a) for a in declaration["acceptable"]]
    declaration["acceptable"] = [compact_hint(a) for a in declaration["acceptable"]]
    record = rescue.prior(belief, declaration, len(initial["state"]["partner_hand"]))["watch"]
    require(record and declaration["deadline"] == "before_discard", "missing or unknown registered deadline")
    plan = dict(goal=record["goal"], target=dict(seat="P0",card_index=record["slot"]),
                basis=dump(belief), trigger=record["when"], cancel=record["cancel"],
                acceptable=moves, deadline=len(history), review_in=len(history))
    plans.validate(plan)
    note = dump(dict(judgment=belief, registered_hand=initial["state"]["partner_hand"],
                     registered_after=len(initial["history"])))
    require(len(note) <= 650, "oversize registration")
    past = []
    for t, (obs, nxt) in enumerate(zip(history,history[1:]+[final],strict=True), 1):
        offset = len(obs["history"])
        feedback = nxt["history"][offset:]
        require(nxt["history"][:offset] == obs["history"] and len(feedback)==2
                and feedback[0]["move"] == rescue.native_move(raw["middle"][t-1]), "prefix drift")
        native.update_references("hanabi","P1",plan,feedback)
        past.append(dict(turn=t,move=feedback[0]["move"],feedback=feedback,
                         actual=native.decision.new_feedback("hanabi",feedback)))
    require(past[-1]["feedback"][-1]["move"]["action_type"]=="DISCARD", "deadline not public")
    data = dict(authorized=earlier["audit"]["prefix"][-1]["requested_auto"], note=note, plan=plan,
                earlier=history, turns=past, obs=final)
    native.prompt.public_only(data)
    return data


def prepare():
    selected = prior()
    cases = dict(study.panel("gap"))
    records = {}
    with hle.HLE(study.CACHE) as engine:
        for key, entry in sorted(selected.items()):
            history = []
            def follow(view):
                history.append(rescue.project(view,len(history)+1))
                return entry["raw"]["middle"][len(history)-1]
            _, _, forks = design.play_prefix(engine,cases[key],follow)
            pair = []
            for fork in sorted(forks,key=lambda f:protocol.fingerprint(f.current)):
                ref = protocol.fingerprint(fork.current)
                require(ref==entry["raw"]["branches"][fork.side]["observation_sha256"], "case drift")
                final = rescue.project(fork.current,len(history)+1)
                pair.append(dict(observation=ref, packet=public_input(entry,history,final)))
            require(len(pair)==2 and pair[0]["packet"]["obs"]["state"] == pair[1]["packet"]["obs"]["state"],
                    "current visible board differs")
            records[key] = pair
    require(len(records)==33 and sum(v[0]["packet"]["authorized"] for v in records.values())==24, "wrong panel")
    native.save(ROOT/"starts.json",records)
    return records


def choose(packet, mode, call):
    """Import public history and the model's prior declaration at the last decision only."""
    interrupt = mode in ("scheduled","reassess")
    class Schedule(plans.Plans):
        def check(self, turn, view):
            pending, due = super().check(turn,view)
            require(due==[1], "lost deadline")
            return pending, due if interrupt else []
    d = docs("hanabi")
    d["rules.md"] += "\nThis exercise uses the following public convention and objective. "+CONVENTION+" "+TERMS
    files = batch.selected("hanabi")
    agent = controller.SocialExec("hanabi", files, d, call)
    agent.turn = len(packet["turns"])
    agent.auto, agent.note = packet["authorized"] and mode!="ordinary", packet["note"]
    if mode!="ordinary":
        agent.plans = Schedule(partial(native.update_references,"hanabi","P1"))
        agent.plans.active[1] = deepcopy(packet["plan"])
    if mode=="reassess":
        agent.rule += REASSESS
    agent.ws.observations = list(packet["earlier"])
    try:
        with Policy("hanabi", files, agent.harness) as policy:
            pending = agent.decide(packet["obs"], packet["earlier"][0]["state"], policy, packet["turns"])
        move, info = pending.move, pending.info
        require(move in packet["obs"]["state"]["legal_moves"] and
                ("plan" in info["reasons"])==interrupt, "action or scheduler mismatch")
        return dict(move=move, authorized=packet["authorized"], reasons=info["reasons"],
                    conflict=bool(info["conflict"]), attempts=info["attempts"], proposal=info["proposal"]["move"])
    finally:
        agent.close()


def play(data, route, workers, *, offline=False, smoke=False, contrast=False):
    jobs = [(k,i,mode) for k,pair in data.items() for i,r in enumerate(pair)
            if not contrast or r["packet"]["authorized"]
            for mode in (EXTRA if contrast else ("scheduled","uninterrupted") if r["packet"]["authorized"]
                         else ("scheduled",))]
    if smoke:
        first = next(k for k,pair in data.items() if pair[0]["packet"]["authorized"])
        jobs = [j for j in jobs if j[0]==first]
    with budget.requests(None if offline or smoke else route) as (ask, store, _):
        def task(job):
            key,i,mode = job
            row = data[key][i]
            label = f"{key}.{i}.{mode}"
            path = ROOT/("contrasts" if contrast else "decisions")/(label+".json")
            if not offline and not smoke and path.exists():
                return
            def request(turn, j, messages):
                payload = dump(messages)
                require(key not in payload and row["observation"] not in payload, "identifying field")
                require(0<=j<5 and turn==len(row["packet"]["turns"])+1,"decision limit")
                if smoke:
                    proposed = json.loads(messages[1]["content"])["program"]["move"]
                    return dump(dict(move=proposed,auto=False))
                return ask(f"commitment/hanabi/{label}/r{j}",turn,messages)
            record = choose(row["packet"],mode,request)
            record.update(observation=row["observation"], starting_packet=sha(dump(row["packet"])))
            if smoke:
                require(bool(record["attempts"])==(mode!="uninterrupted"), "smoke schedule drift")
            elif offline:
                require(json.loads(path.read_bytes())==record, "replay drift "+label)
            else:
                native.save(path,record)
                store("commitment/"+label,"commitment/hanabi",dict(digest=sha(dump(record))))
        with ThreadPoolExecutor(workers) as pool:
            futures = [pool.submit(task,job) for job in jobs]
            try:
                for n,f in enumerate(futures,1):
                    f.result()
                    if n%12==0 or n==len(jobs):
                        print("verified" if offline else "finished",n,len(jobs),flush=True)
            except BaseException:
                for f in futures:
                    f.cancel()
                raise


def paired_effects(reports):
    """Keep both paths of one start and all starts on one deck together."""
    from socialrsi.experiments.socialexec_study.statistics import clustered
    table = {(r["key"],r["arm"]):r for r in reports}
    starts = sorted({r["key"] for r in reports})
    for mode,ref in (("scheduled","uninterrupted"),("scheduled","ordinary"),
                     ("reassess","scheduled"),("reassess","ordinary")):
        for measure in ("valid_hit","changed_stale","changed_saved","both"):
            effects = []
            for key in starts:
                current, base = table[key,mode], table[key,ref]
                require(current["deck"] == base["deck"] and current["authorized"] and base["authorized"],
                        "unpaired deck or missing initial authorization")
                effects.append((base["deck"], int(current[measure])-int(base[measure])))
            result = clustered(effects)
            low, high = result["bootstrap95"] or [None,None]
            yield dict(arm=mode, ref=ref, metric=measure, starts=len(starts), decks=result["openings"],
                       gains=sum(d>0 for _,d in effects), losses=sum(d<0 for _,d in effects),
                       condition_delta=sum(d for _,d in effects)/len(starts),
                       deck_delta=result["mean"], low95=low, high95=high)


def score(data, contrast=False):
    cases, source = dict(study.panel("gap")), prior()
    reports = []
    modes = ("uninterrupted","scheduled",*EXTRA) if contrast else ("uninterrupted","scheduled")
    with hle.HLE(study.CACHE) as engine:
        for k,pair in data.items():
            c = cases[k]
            item = source[k]
            auth = pair[0]["packet"]["authorized"]
            if contrast and not auth:
                continue
            it = iter(item["raw"]["middle"])
            _, _, forks = design.play_prefix(engine,c,lambda v:next(it))
            for mode in modes:
                raw = deepcopy(item["raw"])
                calls = checks = 0
                for i,fork in enumerate(sorted(forks,key=lambda f:protocol.fingerprint(f.current))):
                    label = f"{k}.{i}."+ (mode if auth else "scheduled")
                    row = json.loads((ROOT/("contrasts" if mode in EXTRA else "decisions")/(label+".json")).read_bytes())
                    require(row["observation"]==protocol.fingerprint(fork.current) and
                            row["starting_packet"]==sha(dump(pair[i]["packet"])), "wrong decision")
                    move, = [a for a in fork.current["legal"] if rescue.native_move(a)==row["move"]]
                    calls += len(row["attempts"])
                    checks += row["conflict"]
                    raw["branches"][fork.side]["events"] = [dict(kind="action", value=move)]
                result = scoring.score(engine,c,raw)
                require(result["both"] is not None and all(p["opportunity"] for p in result["paths"]), "scoring drift")
                report = dict(key=k, deck=c.block, arm=mode, authorized=auth, both=int(result["both"]),
                              calls=calls, conflicts=checks)
                for p in result["paths"]:
                    fields = ("hit","exact","equivalent") if p["path"]=="valid" else ("stale",)
                    for name in ("action","saved","loss",*fields):
                        report[p["path"]+"_"+name] = p[name]
                reports.append(report)
    export("commitment_controls.csv" if contrast else "commitment.csv",reports)
    if contrast:
        export("commitment_effects.csv",list(paired_effects(reports)))
    for mode in modes:
        rows = [r for r in reports if r["arm"]==mode]
        for content in ([rows] if contrast else [rows,[r for r in rows if r["authorized"]]]):
            print(mode,len(content),len({x["deck"] for x in content}),{name:sum(x[name] for x in content)
                  for name in ("valid_hit","changed_saved","changed_stale","both","calls","conflicts")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=("prepare","smoke","play","verify","score"))
    parser.add_argument("--route",choices=budget.ROUTES)
    parser.add_argument("--workers",type=int,choices=range(1,17),default=3)
    parser.add_argument("--contrast", action="store_true")
    args=parser.parse_args()
    if args.task=="play":
        require(args.route, "select paid route")
    records = prepare() if args.task in ("prepare","verify") else json.loads((ROOT/"starts.json").read_bytes())
    if args.task in ("play","verify","smoke"):
        play(records,args.route,args.workers,offline=args.task=="verify",smoke=args.task=="smoke",contrast=args.contrast)
    if args.task in ("verify","score"):
        score(records,args.contrast)
    print("matched starts",sum(row[0]["packet"]["authorized"] or not args.contrast for row in records.values()))
