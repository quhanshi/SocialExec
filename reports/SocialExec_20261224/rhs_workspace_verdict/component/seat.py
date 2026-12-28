"""The RHS seat owns handoff, execution and the persistent prediction slot."""
import hashlib
import json
from pathlib import Path
import random
import monitor
import track
import revise
import strategy

SLOT=Path('active.py')

def replace_slot(source):
    tmp=SLOT.with_suffix('.new')
    tmp.write_text(source,encoding='ascii')
    tmp.replace(SLOT)

def version(source):
    if source is None:return None
    return hashlib.sha256(source.encode()).hexdigest() if source else 'base'

def start(arm):
    global group,memory,log,pending,previous,backup
    if arm not in ('R','D'):raise ValueError('arm')
    group,memory,log,pending,previous,backup=arm,{},track.Track(),None,None,None
    replace_slot('')
    return arm

def context(c):
    moves=c['round_history']
    if (c['role']!=c['seat'] or c['round']!=len(moves)+1 or
        any(x['round']!=i for i,x in enumerate(moves,1))):
        raise ValueError('public prefix')
    random.seed(json.dumps(c,sort_keys=True,separators=(',',':')))
    action,e=strategy.advise(c,moves,{})
    pred=e.get('pred')
    if pred is not None and (type(pred) is not int or pred not in (0,1)):
        raise ValueError('base bit')
    confidence=e.get('score',.6)
    p=None if pred is None else confidence if pred else 1-confidence
    h=[[x['my_choice'],x['opponent_choice'],x['my_payoff']] for x in moves]
    return c['role'], h, (action['action'],p,pred)

def forecast(ctx,source):
    role,h,(a,p,f)=ctx
    fallback=[a,.5 if p is None else p,f]
    if not source:return fallback+['base']
    try:q=revise.evaluate(source,h,p)
    except Exception as ex:return fallback+['error:'+type(ex).__name__]
    if q is None:return fallback+['delegate']
    if q==.5:return [a,q,None,'tie']
    pred=int(q>.5)
    return [pred if role=='seeker' else 1-pred,q,pred,'override']

def step(c):
    global pending,previous
    t=c['round']
    if pending is not None or (previous and (c['role'],t)!=(previous[0],previous[1]+1)):
        raise ValueError('out of order')
    ctx=context(c)
    role,h,(a,p,f)=ctx
    previous=(role,t)
    src=SLOT.read_text('ascii')
    pair=(version(src),version(backup))
    observed=h[-1][1] if h else None
    log.settle(t,observed,pair)
    curr=forecast(ctx,src)
    other=forecast(ctx,backup) if backup is not None else None
    candidate,prob,pred,status=curr
    receipt=monitor.check(memory,turn=t,version=pair[0],observed=observed,prediction=pred,mode='two8')
    comparison=None
    if receipt is not None:
        pending=(t,ctx,src)
        comparison=log.finish()
        if (comparison is None)!=(backup is None):raise ValueError('missing paired receipt')
    else:log.commit(t,pair,curr,other)
    return dict(turn=t,candidate=candidate,p1=prob,forecast=pred,base_action=a,base_p=p,
                base_forecast=f,version=pair[0],backup=pair[1],other=other,status=status,
                cause=memory['trial_watch']['cause'],receipt=receipt,
                move=candidate if receipt is None else None,
                comparison=comparison,show=comparison is not None and group=='D')

def proposal(patch):
    if pending is None:raise ValueError('no handoff')
    t,ctx,old=pending
    if old!=SLOT.read_text('ascii'):raise ValueError('slot diverged')
    new,result=old,'keep'
    if patch=='back':
        if backup is None:result='reject:NoPrevious'
        else:new,result=backup,'back'
    elif patch=='reset':
        new,result='','reset' if old else 'unchanged'
    elif patch not in ('','keep'):
        try:revise.evaluate(patch,ctx[1],ctx[2][1])
        except Exception as ex:result='reject:'+type(ex).__name__
        else:
            new=patch
            result='install' if new!=old else 'unchanged'
    return new,dict(result=result,version=version(new),backup=version(old if new!=old else backup))

def preview(patch):
    return proposal(patch)[1]

def apply(patch):
    global pending,backup
    new,change=proposal(patch)
    old=pending[2]
    if new!=old:
        replace_slot(new)
        backup=old
    pending=None
    return change
