"""Exploratory program-only comparison at the same handoff opportunities as the A/S/E model.
Run after the aggregate program-only development result. No model call or model output is used.
"""
from episodes import reviewer,view,act,resettable,cases
from common_io import *
from concurrent.futures import ThreadPoolExecutor

def sequence(name,g,policy,predict,fresh):
    now=fresh(g)
    records=[]
    for j in range(1,51):
        c=view(now)
        p=predict(c)
        a=p['candidate']
        if p['trigger']:
            b=p['evidence']['p' if policy=='dynamic'else 'static']
            if abs(b-.5)>1e-12:
                a=int(b>.5)^int(g['evaluated_seat']=='hider')
        e=act(now,a)
        records.append(dict(event=e,packet=p,q=now.history[-1]['q_truth'],view_hash=sha(dump(c))))
    assert len(records)==50 and sum(r['event']['my_payoff']for r in records)==now.cumulative_payoff
    return dict(case=name,opponent=g['other_roles'],role=g['evaluated_seat'],method=policy,
             score=now.cumulative_payoff,turns=records)

def block(items):
    results=[]
    with resettable()as fresh:
        for name,g in items:
            for mode in ('static','dynamic'):
                with reviewer()as step:
                    results.append(sequence(name,g,mode,step,fresh))
            print('paired handoff',name,flush=True)
    return results

def run():
    targets=list(cases())
    assert len(targets)==12
    with ThreadPoolExecutor(max_workers=2)as ex:
        v=sum(ex.map(block,[targets[::2],targets[1::2]]),[])
    assert len(v)==24
    save(DATA/'program_handoff.json',sorted(v,key=lambda t:(t['case'],t['method'])))
if __name__=='__main__':run()
