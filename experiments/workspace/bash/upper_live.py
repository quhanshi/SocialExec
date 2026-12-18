"""Prospective paired full-game Avalon check. Model always retains control."""
from argparse import ArgumentParser
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import upper_play as base
from upper_play import run, fingerprint, check, TOKENS, reference_avalon as ref

DIRECTORY = base.directory("live")
SEED = 16
POLICY = (ref.METHOD + " At any team size, count which candidate good trios contain the entire "
          "proposed team. For proposals consider maximizing that count; for votes consider approving "
          "when at least half support the team. The decision remains yours.")


class Player:
    actions = None

    def __init__(self,*,view,call_model,arm,**kwargs):
        self.view, self.chat, self.arm = view,call_model,arm
        self.turn_records = []
        self.probe_records = []

    def respond(self,*,system,messages,phase,round_no,**kwargs):
        v = self.view().extra_visible
        prefix = system+"\n\n"+POLICY
        if self.arm=="result":
            prefix += "\n"+ref.feedback(ref.analyze(v["evaluated_seat_id"],v["public_log"]))
        result = self.chat(run.MODEL,prefix,messages,tools=None,reasoning_effort="low",
                           max_tokens=run.POLICY.max_tokens_per_call)
        budget = {k:result["usage"][k] for k in TOKENS}
        budget.update(model_calls=1,private_steps=0,tool_calls=0,python_exec_calls=0)
        self.turn_records.append(dict(prompt=fingerprint([prefix,messages]),phase=phase,round=round_no,
                                      answer=result["text"],budget=budget))
        return result["text"]

    def snapshot_private_files(self):
        return {}


def design():
    rng = Random(181254)
    openings = run.av.load_avalon_openings("holdout")
    tasks = [run.av.Episode(o,SEED,arm,run.MODEL,"low") for o in rng.sample(openings,len(openings))
             for arm in rng.sample(("method","result"),2)]
    check(len(tasks)==120,"Schedule")
    paths = [Path(__file__),Path(base.__file__),Path(ref.__file__)]
    spec = dict(experiment_id="upper_bound/full_avalon",model=run.MODEL,effort="low",seed=SEED,
                policy=POLICY,cap=run.POLICY.max_tokens_per_call,tasks=[t.manifest_entry() for t in tasks],
                primary="good-side win result minus method",secondary="three quests, calls, errors",
                code_and_data={**run.sources(),**{p.name:run.hb.sha256_file(p) for p in paths}})
    return tasks,spec


def play(task,chat):
    return run.av.play(task,chat,skill="",agent_factory=Player)


def main():
    p = ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--workers",type=int,default=18)
    args = p.parse_args()
    tasks,spec = design()
    if args.action=="preview":
        def mock(*args,**kwargs):
            return dict(text='{"action":"vote_team","approve":true}',usage={k:0 for k in TOKENS})
        for t in tasks[:4]:
            r,tr = play(t,mock)
            check(r["model_calls"]==len(tr["turns"]),"Mock journal")
        print(len(tasks),"games",len(tasks)//2,"openings",SEED)
        return
    result = run.execute(tasks,spec,DIRECTORY,lambda t,chat,sem:play(t,chat),
                         datetime.now().astimezone()+timedelta(minutes=75),args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
