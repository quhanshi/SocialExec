"""Transport for development rollouts. Only sends public prefixes to the guest."""
from pathlib import Path
import csv, json, hashlib, io, sys, threading, zipfile
from types import SimpleNamespace
from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.workspace.initial import InitialWorkspace

HERE=Path(__file__).resolve().parent
COMPONENT=HERE/'component'
P03=Path("reports/SocialExec_20261220/p80/programs/p03.json")
P03_SHA="851b7891b1a9e1598a7d897cde1068b35f127344ae4282b84969f714925611c4"
IMAGE="socialexec-ci:py312"
ARMS=("R","D")
ADAPTER=RepeatedHideSeekAdapter()
def template():
    x=InitialWorkspace.read(P03,'rhs')
    assert x.sha256==P03_SHA
    return x
def dump(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha(x):return hashlib.sha256(x if isinstance(x,bytes)else x.encode()).hexdigest()
def write(p,b):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():
        if p.read_bytes()!=b:raise ValueError(f'Conflicting output at {p.name}')
    else:
        with p.open('xb')as f:f.write(b)
def save(p,x):write(p,(dump(x)+'\n').encode())
def save_lines(p,rows):write(p,(''.join(dump(r)+'\n' for r in rows)).encode())
def lines(p):return [json.loads(r)for r in Path(p).read_text('utf8').splitlines()]
def table(p,rows):
    s=io.StringIO(newline='')
    w=csv.DictWriter(s,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader()
    for r in rows:w.writerow({k:dump(v)if type(v)in(list,dict)else v for k,v in r.items()})
    write(p,s.getvalue().encode('utf-8-sig'))
def view(state):
    role=state.evaluated_role
    p=ADAPTER.shell_projection(state,role,state.round_no)
    c={**p['parameters'],**p['context']}
    assert set(c)=={'role','round','seat','people','round_no','max_rounds','round_history','cumulative_payoff'}
    assert c['round_history']==ADAPTER.workspace_moves(state,role)
    assert all(set(r)=={'round','my_choice','opponent_choice','my_payoff'} for r in c['round_history'])
    return c
def public(role,bits):
    rows=[]
    for i,(a,b)in enumerate(bits,1):
        win=(a==b)==(role=='seeker')
        rows.append(dict(round=i,eval_choice=a,opp_choice=b,eval_payoff=1 if win else -1))
    return view(SimpleNamespace(history=rows,evaluated_role=role,round_no=1+len(rows),
        cumulative_payoff=sum(r['eval_payoff']for r in rows)))
