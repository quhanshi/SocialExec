"""Build the preauthorized, public-prefix-only tasks. No provider dependency."""
from payload import *
from run_local import cases,view,ADAPTER,act,resettable,IMAGE,template,python_session,public,lock
from component.rhs_view import signal
from contextlib import contextmanager
import threading
from concurrent.futures import ThreadPoolExecutor
SLOTS=threading.BoundedSemaphore(8)
PREP=DATA/'pilot_inputs.json'

class Missing(Exception):pass

@contextmanager
def reviewer():
    ws=template().checkout('rhs')
    for k in ('evidence.py','rhs_view.py','probe.py','guest.py','reviewer.py'):
        ws[k]=(HERE/'component'/k).read_bytes().replace(b'\r\n',b'\n')
    ws['monitor.py']=(OLD/'component/monitor.py').read_bytes().replace(b'\r\n',b'\n')
    box=python_session(IMAGE,SLOTS,files=ws)
    try:
        def run(code):
            z=box.run_code(code,timeout_s=12)
            if not z.get('ok'):raise RuntimeError('local guest failed: '+str(z.get('stderr'))[-280:])
            return json.loads(z['stdout'])
        assert run('import json,reviewer\nprint(json.dumps(reviewer.start()))') is True
        def step(c,fixed=False):
            assert set(c)=={'role','round','seat','people','round_no','max_rounds','round_history','cumulative_payoff'}
            raw=dump(c)
            assert all(s not in raw for s in ('q_truth','env_seed','other_roles','noise','ToM2','switch','stable','WSLS'))
            code='c=json.loads('+repr(raw)+')\n'
            if fixed: code+="reviewer.start()\n"
            code+="r=reviewer.prepare(c)\n"
            if fixed: code+="r['evidence']=reviewer.signal([(z['my_choice'],z['opponent_choice']) for z in c['round_history']])\n"
            res=run(code+'print(json.dumps(r,allow_nan=False))')
            if res['evidence'] is not None:
                h=[(z['my_choice'],z['opponent_choice'])for z in c['round_history']]
                assert signal(h)==res['evidence']
            return res
        yield step
    finally:box.close()

def fixed_start(rows):
    out=[]
    with reviewer()as forecast:
        for z in rows:
            for branch in BRANCHES:
                for age in AGES:
                    j=z['s']+age
                    h=list(zip(z['focal'][:j-1],z[branch][:j-1]))
                    c=public(z['role'],h)
                    v=forecast(c,True)
                    out.append(dict(case=z['case'],group=branch,age=age,role=z['role'],history=h,base=v['p'],
                                    evidence=v['evidence'],view_hash=sha(dump(c))))
    return out

def prepare():
    targets=chosen()
    with ThreadPoolExecutor(3)as ex:
        results=list(ex.map(fixed_start,[targets[i::3]for i in range(3)]))
    records=sorted(sum(results,[]),key=lambda r:(r['case'],r['group'],r['age']))
    check_fixed(records)
    save(PREP,records)
    print('Public query states reproduced in offline guests',len(records))

def check_fixed(records):
    prior={(r['case'],r['group'],r['age']):r for r in load(DATA/'fixed.json') if r['wave']=='fresh'}
    expected={r['case']:r for r in chosen()}
    needed={(c,g,a)for c in expected for g in BRANCHES for a in AGES}
    assert len(records)==len(needed)==128
    for r in records:
        c,g,a=r['case'],r['group'],r['age']
        needed.remove((c,g,a))
        z=expected[c];t=z['s']+a
        prefix=list(zip(z['focal'][:t-1],z[g][:t-1]))
        assert r['role']==z['role'] and list(map(tuple,r['history']))==prefix
        pr=prior[c,g,a]['packet']
        assert r['view_hash']==pr['view_hash']==sha(dump(public(z['role'],prefix)))
        assert r['base']==(pr['base'][1]if pr['base_explicit'] else None)
        assert r['evidence']==signal(prefix)
        bodies=[json.loads(wire(arm,*fields(r)))for arm in ARMS]
        msgs=[json.loads(b['messages'][1]['content'])for b in bodies]
        for b in bodies:b['messages'][1]['content']=''
        assert bodies[0]==bodies[1]==bodies[2]
        assert set(msgs[0])=={'role','history','initial_p'}
        assert {k:v for k,v in msgs[2].items()if k not in ('mixed_p','change_ratio')}==msgs[1]
        assert {k:v for k,v in msgs[1].items()if k not in ('counts_by_my_previous','pooled_p')}==msgs[0]
        assert len({dump(v)for v in msgs})==3
    assert not needed

def fields(r):
    return r['role'],r['history'],r['base'],r['evidence']

def ask(arm,args,request):
    stage='first';sigs=[]
    for _ in range(2):
        raw=wire(arm,*args,stage)
        sigs.append(sha(raw))
        reply,finish=request(raw,stage)
        try:return dict(**parse(reply),attempts=sigs)
        except (TypeError,ValueError,RecursionError):
            stage='length' if finish=='length' else 'format'
    raise Missing('invalid response twice')

def fixed_id(r,arm):
    return '/'.join(['fixed',r['case'],arm,r['group'],str(r['age'])])

def play(k,g,arm,request):
    moves=[]
    seen=[]
    with reviewer()as step,resettable()as fresh:
        s=fresh(g)
        for j in range(1,51):
            c=view(s)
            z=step(c)
            rec=dict(packet=z,view_hash=sha(dump(c)))
            if z['trigger']:
                ans=ask(arm,(g['evaluated_seat'],seen,z['p'],z['evidence']),request)
                rec['answer']=ans
                action=ans['action']
            else:action=z['candidate']
            event=act(s,action)
            assert event['my_choice']==action and event['round']==j
            seen.append((action,event['opponent_choice']))
            moves.append(dict(**rec,event=event,q=s.history[-1]['q_truth']))
        assert ADAPTER.is_terminal(s) and s.cumulative_payoff==sum(v['event']['my_payoff'] for v in moves)
        return dict(case=k,role=g['evaluated_seat'],opponent=g['other_roles'],arm=arm,turns=moves,score=s.cumulative_payoff)

def scheduled():
    targets=chosen()
    jobs=load(PREP)
    def fixed_jobs(zs):
        out=[]
        for i,z in enumerate(zs):
            v=[q for q in jobs if q['case']==z['case']]
            for j,r in enumerate(v):
                a=(i+j)%3
                out.extend((fixed_id(r,k),k,r)for k in ARMS[a:]+ARMS[:a])
        return out
    yield 'fixed1',fixed_jobs(targets[:8])
    native=[]
    for i,(k,g) in enumerate(cases()):
        a=i%3
        native.extend(('native/'+k+'/'+arm,arm,(k,g))for arm in ARMS[a:]+ARMS[:a])
    yield 'native',native
    yield 'fixed2',fixed_jobs(targets[8:])

def mock():
    req=[]
    def answer(raw,stage):
        req.append(raw)
        return dump(dict(changed=False,p1=.4,action=1)),'stop'
    k,g=list(cases())[1]
    for arm in ARMS:
        t=play(k,g,arm,answer)
        assert len(t['turns'])==50 and sum('answer'in x for x in t['turns'])>0
    assert len(req)%3==0
    print('Three mock games complete',len(req),'local turns handed off')
if __name__=='__main__':prepare();mock()
