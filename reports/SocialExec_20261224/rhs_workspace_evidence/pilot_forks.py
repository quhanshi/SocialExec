"""Offline verification of all completed native games and local single-handoff contrasts.
Initial and substituted actions share the same public prefix. For the next eight turns
each path uses only P03, without extrapolating the model's subsequent decisions.
"""
from episodes import reviewer,resettable,cases,act,view
from run_local import seat
from common_io import *
from concurrent.futures import ThreadPoolExecutor
import sys

def replay(items):
    configs=dict(cases())
    out=[]
    with seat()as baseline,resettable()as fresh:
        for name,g in items:
            spec=configs[g['case']]
            s=fresh(spec)
            with reviewer()as step:
                for j,t in enumerate(g['turns'],1):
                    c=view(s)
                    z=step(c)
                    assert z==t['packet'] and t['view_hash']==sha(dump(c))
                    a=z['candidate'] if not z['trigger']else t['answer']['action']
                    assert act(s,a)==t['event'] and s.history[-1]['q_truth']==t['q']
                assert s.cumulative_payoff==g['score'] and len(g['turns'])==50
            rows=[]
            for j,v in enumerate(g['turns']):
                if 'answer'not in v:continue
                seq=[]
                model=v['answer']['action'];p03=v['packet']['candidate']
                if model!=p03:
                    for marker,a in [('base',p03),('actual',model)]:
                        s=fresh(spec)
                        for t in g['turns'][:j]: assert act(s,t['event']['my_choice'])==t['event']
                        assert sha(dump(view(s)))==v['view_hash']
                        e=act(s,a)
                        assert e['opponent_choice']==v['event']['opponent_choice'] and s.history[-1]['q_truth']==v['q']
                        if marker=='actual':assert e==v['event']
                        path=[e]
                        for i in range(j+1,min(50,j+9)):
                            b=baseline(view(s))['base'][0]
                            path.append(act(s,b))
                        seq.append(path)
                rows.append(dict(at=j+1,view_hash=v['view_hash'],model=model,base=p03,paths=seq))
            out.append(dict(job=name,case=g['case'],arm=g['arm'],verified=50,record=sha(dump(g)),rows=rows))
            print('verified',name,flush=True)
    return out

def collect(jobs,dest):
    records=sorted((k,t)for k,t in jobs.items() if k.startswith('native/'))
    cached=HERE/'verified_work.json'
    completed={x['job']:x for x in load(cached)} if cached.exists()else {}
    for k,v in completed.items():
        assert sha(dump(jobs[k]))==v['record']
    todo=[(k,v)for k,v in records if k not in completed]
    out=list(completed.values())
    if todo:
        with ThreadPoolExecutor(max_workers=2)as pool:
            out.extend(sum(pool.map(replay,[todo[i::2]for i in range(2)]),[]))
    assert len(out)==len(records)
    save(dest,sorted(out,key=lambda r:r['job']))
    print('verified games',len(out),'forks',sum(bool(t['paths'])for v in out for t in v['rows']))

if __name__=='__main__':
    if sys.argv[1:]==['in-progress']:
        import sqlite3
        with sqlite3.connect((HERE/'new.sqlite3').as_uri()+'?mode=ro',uri=True)as db:
            jobs={c:json.loads(v)for c,v in db.execute("select c,payload from jobs where c like 'native/%'")}
        collect(jobs,HERE/'verified_work.json')
    elif sys.argv[1:]==['finish']:collect(load(DATA/'pilot_jobs.json'),DATA/'pilot_forks.json')
    else:raise SystemExit('select in-progress or finish')
