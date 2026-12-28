"""Replay every free-policy discard, hold its pre-action observation fixed for all policies."""
from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261226.factorial.hints import diagnostic
from reports.SocialExec_20261226.modular.transfer import variants
from reports.SocialExec_20261226.modular.transfer_ties import aligned
from .audit import save
from .native import setup, runtime
from .study import ROOT, dump, plan, opening, require, run, sources, sha

# Each policy receives its own copy. No actions, labels or scores are included in the request.
GUEST = """
import strategy as g
import original_order, original_math, translated, revised, manually, separate, freely

def evaluate(cls, view):
    actions = tuple(a for a in view['legal_moves'] if a['action_type']=='DISCARD')
    req = g.Request("discard",view,actions)
    frame = g._Input(req,view,view['round'],(),{'identity':()},None,actions)
    result = g._evaluate(g.bind(cls,g.QUESTION),frame,(g.QUESTION,),len(actions))
    rows = g.ranked(result['rows'],'identity')
    action = result['suggestion']
    top = [r['action'] for r in rows if r['rank']==1]
    assert action in top
    return action['card_index']

def compare(view):
    actions = tuple(a for a in view['legal_moves'] if a['action_type']=='DISCARD')
    action = freely.Candidate().choose(g.context(view,actions),g.deepcopy(actions))
    table = dict(free=action['card_index'])
    for name,mod in [('template',original_math),('same_order',original_order),('manual',manually),
                     ('sibling',translated),('v4',revised),('split',separate)]:
        table[name] = evaluate(mod.Candidate,g.deepcopy(view))
    return table

print("true")
"""


def main():
    plan.check_images(benchmarks=("hanabi",))
    jobs,bundles,_=setup()
    task=next(iter(jobs.values())).data
    _,base=run.settings()
    pack=dict(bundles["sibling"])
    same=variants(sources())["port"]
    for name,source in (("original_order",aligned(same)),("original_math",same)):
        pack[name+".py"] = run.files(task,base,"split",source)["candidate.py"]
    for name,arm in (("translated","sibling"),("revised","v4"),("manually","manual"),
                     ("separate","split"),("freely","free")):
        pack[name+".py"] = bundles[arm]["candidate.py"]

    def replay(k):
        job=jobs[k]
        record=run.read(ROOT/f"pure/{k}_free.json")
        rows=[]
        with runtime.Workspace(job.data,files=dict(pack)) as ws:
            require(ws.run(GUEST), "guest init")
            def decision(view,move,card):
                before=dump(view)
                chosen=ws.run(f"print(json.dumps(compare(json.loads({before!r}))))")
                require(chosen["free"]==move["card_index"],"free policy drift")
                rows.append(dict(id=k,turn=view["round"],view=sha(before),**chosen))
            d=diagnostic(job,"free",record,discard=decision,opening=opening)
            require(len(rows)==d["discards"],"missing comparison")
        return rows

    rows=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i,batch in enumerate(pool.map(replay,sorted(jobs)),1):
            rows.extend(batch)
            if i%12==0:
                print(i,"conditions",len(rows),"decisions",flush=True)
    save("decisions",rows)
    for x,y in (("free","template"),("free","same_order"),("free","manual"),
                ("manual","sibling"),("sibling","v4"),("sibling","split")):
        print(x,y,"equal",sum(r[x]==r[y] for r in rows),"of",len(rows))


if __name__=="__main__":
    main()
