"""Diagnostic limited to rounds where both frozen versions can still act autonomously.
No generated function runs here. Only score previously collected Docker predictions.
"""
from scoring import *
from component.monitor import INITIAL,advance,RULES

def length(play):
    state=INITIAL
    last=None
    for i,r in enumerate(play):
        pred=r['forecast'][2]
        state,cause,_=advance(state,pred,last,RULES['two8'],0.)
        if cause:return i
        last=r['event']['opponent_choice']
    return len(play)

def common_window(games,local):
    out=[]
    cg={g['case']:g for g in games if g['kind']=='native' and g['arm']=='C'}
    for k,d in local.items():
        g=cg[k]
        prior=0
        for pair in d['forks']:
            i=pair['at']
            assert i>prior
            prior=i
            a,b=pair['old'],pair['new']
            x,y=length(a),length(b)
            n=min(x,y)
            factual=g['turns'][i:i+8]
            assert next((j for j,r in enumerate(factual)if r['packet']['move'] is None),len(factual))==y
            assert [r['event']for r in b[:y]]==[r['event']for r in factual[:y]]
            score=lambda v:sum(t['event']['my_payoff']for t in v[:n])
            ca,cb=score(a),score(b)
            t=g['turns'][i-1]
            out.append(dict(case=k,role=g['evaluated_seat'],opponent=g['other_roles'],turn=i,
                 trigger=t['packet']['cause'],operation=t['change']['result'],before_auto=x,
                 after_auto=y,n=n,old=ca,new=cb,delta=cb-ca,
                 first_changed=next((j for j in range(1,n+1) if a[j-1]['forecast'][0]!=b[j-1]['forecast'][0]),None)))
    return out
