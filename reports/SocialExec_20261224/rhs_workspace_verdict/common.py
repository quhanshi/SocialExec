"""Offline-only audit of public views and model receipts. No requests or account access."""
from support import *
from native import act,cases
from workspace import version
from review import wire,parse,MODEL
from design import pairs,event,BRANCHES,truth,AGES
from collections import Counter,defaultdict
from decimal import Decimal
from statistics import fmean

DATA=HERE/'data'
FIXED={r['case']:r for r in pairs()}
NATIVE=dict(cases())
DEFAULT=Path('reports/SocialExec_20261224/rhs_workspace_handoff/dev/native_baseline.jsonl')
from requests_local import contexts,path,key,copies,without_scores
from workspace import resulting,Guest
from concurrent.futures import ThreadPoolExecutor
OLD=Path('reports/SocialExec_20261224/rhs_workspace_revision')
def changed(r):
    return 'change' in r and r['change']['version']!=r['packet']['version']
def selected(x,change):
    ver=change['version']
    if ver==x['version']:return 'active'
    if ver==x['backup']:return 'previous'
    if ver=='base':return 'reset'
    return 'write'
def leader(z):
    x=z['active']['brier']-z['previous']['brier']
    return 'tie' if abs(x)<1e-9 else 'active' if x<0 else 'previous'
def avg(vals):
    vals=[x for x in vals if x is not None]
    return round(fmean(vals),9) if vals else None
def mse(x,q):return (x-q)**2 if q is not None else None
def delta(a,b):return a-b if a is not None and b is not None else None
def net(a,b,role):return 1 if (a==b)==(role=='seeker')else -1
def label(g):return g.get('branch',g.get('other_roles'))
def explicit(x):return x['forecast'] is not None or x['status']=='tie'
def groupby(rows,keys):
    d=defaultdict(list)
    for r in rows:d[tuple(r[k]for k in keys)].append(r)
    return sorted(d.items())
def wtl(v):
    z=list(v)
    return dict(better=sum(x>1e-9 for x in z),same=sum(abs(x)<=1e-9 for x in z),worse=sum(x< -1e-9 for x in z))
def projection(box,ctx,versions):
    # All function sources are literal JSON strings, evaluated only in the networkless guest.
    labels=list(versions)
    source=repr(dump([versions[k]for k in labels]))
    arg=repr(dump(ctx))
    data=box.run(f"_v=seat.context(json.loads({arg}))\nprint(json.dumps([seat.forecast(_v,s) for s in json.loads({source})],allow_nan=False))")
    return dict(zip(labels,data))
def publics(g):
    bits=[]
    for t in g['turns']:
        v=public(g['evaluated_seat'],bits)
        assert sha(dump(v))==t['c_hash']
        yield v
        bits.append((t['event']['my_choice'],t['event']['opponent_choice']))
def reset_box(box,arm):
    assert box.run(f'print(json.dumps(seat.start({arm!r})))')==arm
    box.source,box.backup,box.arm='',None,arm
