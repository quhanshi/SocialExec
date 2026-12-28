"""Native TomSup games and fixed-prefix probes, local only. No inference dependencies."""
from common_io import *
from openings import all_cases
from component.probe import forecast
import sys,threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager

assert __debug__ and sha((HERE/'PLAN.md').read_bytes())==PLAN_HASH
assert sha((OLD/'proof.csv').read_bytes())==PARENT_HASH
for v in read_table(OLD/'proof.csv'):
    if v['file'].endswith('.py'):assert sha((OLD/v['file']).read_bytes())==v['sha256']
sys.path.insert(1,str(OLD.resolve()))
from support import template, IMAGE, ADAPTER, python_session, public, view
from native import act, cases
from continuation import resettable

MODES=('base','dynamic','gated')
SLOTS=threading.BoundedSemaphore(3)

@contextmanager
def seat():
    ws=template().checkout('rhs')
    for k in ('probe.py','guest.py','rhs_view.py','evidence.py'):
        ws[k]=(HERE/'component'/k).read_bytes().replace(b'\r\n',b'\n')
    box=python_session(IMAGE,SLOTS,files=ws)
    try:
        def run(code):
            r=box.run_code(code,timeout_s=10)
            if not r.get('ok'):raise RuntimeError(str(r.get('stderr'))[-500:])
            return json.loads(r['stdout'])
        assert run("import guest,json\nprint('true')") is True
        def predict(c):
            raw=dump(c)
            assert all(w not in raw for w in ('q_truth','env_seed','other_roles','noise','ToM2','switch','stable','WSLS'))
            result=run("print(json.dumps(guest.run(json.loads("+repr(raw)+")),allow_nan=False))")
            moves=[(r['my_choice'],r['opponent_choice'])for r in c['round_history']]
            p=result['base'][1] if result['base_explicit'] else None
            ref=forecast(moves,c['role'],result['base'][0],p)
            assert (ref['base'],ref['fired'])==(result['base'],result['fired'])
            assert all(ref[k][0]==result[k][0] and abs(ref[k][1]-result[k][1])<1e-12 for k in MODES)
            return dict(**result,view_hash=sha(raw))
        yield predict
    finally:
        box.close()

def native(t,batch,bs):
    rows=[]
    with seat()as predict,resettable()as fresh:
        for case,g in batch:
            for mode in MODES:
                s=fresh(g)
                turns=[]
                for i in range(1,51):
                    c=view(s)
                    packet=predict(c)
                    action=packet[mode][0]
                    e=act(s,action)
                    assert e['round']==i and e['my_choice']==action
                    turns.append(dict(event=e,q=s.history[-1]['q_truth'],packet=packet))
                assert ADAPTER.is_terminal(s)
                score=sum(t['event']['my_payoff'] for t in turns)
                assert score==s.cumulative_payoff
                if mode=='base':assert score==bs[case],(case,score,bs[case])
                rows.append(dict(case=case,seed=g['item_id'],role=g['evaluated_seat'],opponent=g['other_roles'],
                                 mode=mode,score=score,turns=turns))
            print('native',case,'3 x 50 turns checked',flush=True)
    return rows

def fixed(t,batch,old):
    rows=[]
    with seat()as predict:
        for wave,z in batch:
            for branch in BRANCHES:
                for age in AGES:
                    j=z['s']+age
                    h=list(zip(z['focal'][:j-1],z[branch][:j-1]))
                    c=public(z['role'],h)
                    packet=predict(c)
                    if wave=='prior':
                        r=old[z['case'],branch,j]
                        assert packet['base'][1]==r['base'] and packet['base_explicit']==r['base_explicit']
                    rows.append(dict(wave=wave,case=z['case'],group=branch,age=age,turn=j,packet=packet))
    return rows

def sample():
    old=load(DATA/'prior.json')
    cg=list(cases())[0]
    trials=[(wave,z) for wave,c in all_cases()for z in c[:1]]
    fx={ (t['case'],t['group'],t['turn']):t for t in old['points']}
    assert len(fixed(0,trials,fx))==16
    assert len(native(0,[cg],old['p03']))==3
    print('checks passed')

def freeze():
    assert not (DATA/'lock.json').exists() or load(DATA/'lock.json')==lock()
    save(DATA/'lock.json',lock())

def lock():
    names=['PLAN.md','extract.py','openings.py','common_io.py','run_local.py','component/probe.py',
        'component/guest.py','component/rhs_view.py','component/evidence.py','data/prior.json','data/fresh.json']
    return dict(version='rhs-evidence-dev1',parent=PARENT_HASH,files={k:sha((HERE/k).read_bytes()) for k in names})

def full():
    assert load(DATA/'lock.json')==lock()
    old=load(DATA/'prior.json')
    fxold={(t['case'],t['group'],t['turn']):t for t in old['points']}
    for kind,fun,pool,other in [('fixed',fixed,[(w,z)for w,zs in all_cases()for z in zs],fxold),
                                ('native',native,list(cases()),old['p03'])]:
        dest=DATA/(kind+'.json')
        if dest.exists():
            prior=load(dest)
            assert len(prior)==(640 if kind=='fixed' else 36) and load(DATA/'lock.json')==lock()
            print(kind,'already collected',len(prior),flush=True)
            continue
        with ThreadPoolExecutor(max_workers=3)as threads:
            jobs=[threads.submit(fun,k,pool[k::3],other) for k in range(3)]
            rows=sum((j.result() for j in jobs),[])
        rows.sort(key=lambda q:(q['case'],q.get('group',''),q.get('age',0),q.get('mode','')))
        assert len(rows)==(640 if kind=='fixed' else 36)
        assert load(DATA/'lock.json')==lock()
        save(dest,rows)
        print(kind,'records',len(rows),flush=True)

if __name__=='__main__':
    if sys.argv[1:]==['freeze']:freeze()
    elif sys.argv[1:]==['check']:sample()
    elif sys.argv[1:]==['dev']:full()
    else:raise SystemExit('choose freeze / check / dev')
