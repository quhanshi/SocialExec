"""Exploratory local audit. Complete each distinct handoff deviation with P03 to round 50."""
from run_local import *
import sqlite3

def part(tasks):
    specs=dict(cases())
    records=[]
    with seat()as predict,resettable()as fresh:
        for case,h,turn,prefix in tasks:
            now=fresh(specs[case])
            for i,t in enumerate(prefix,1):
                assert sha(dump(view(now)))==t['view_hash']
                if i==turn:
                    assert h==t['view_hash']
                    a=predict(view(now))['base'][0]
                    assert a==t['packet']['candidate']!=t['event']['my_choice']
                assert act(now,t['event']['my_choice'])==t['event']
            tail=[]
            for _ in range(turn+1,51):
                p=predict(view(now))
                e=act(now,p['base'][0])
                tail.append(dict(event=e,view_hash=p['view_hash']))
            assert ADAPTER.is_terminal(now) and len(tail)==50-turn
            records.append(dict(case=case,view_hash=h,turn=turn,tail=tail,score=now.cumulative_payoff))
    return records

def run():
    if (DATA/'pilot_jobs.json').exists():
        jobs=load(DATA/'pilot_jobs.json')
    else:
        with sqlite3.connect((HERE/'new.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
            jobs={k:json.loads(v)for k,v in db.execute("select c,payload from jobs where c like 'native/%' order by c")}
    full=[g for g in jobs.values()if 'turns'in g]+load(DATA/'program_handoff.json')
    assert len(full)==60 and all(len(g['turns'])==50 for g in full)
    tasks={}
    for g in full:
        for turn,t in enumerate(g['turns'],1):
            if t['packet']['candidate']==t['event']['my_choice']:continue
            assert t['packet']['trigger']
            key=(g['case'],t['view_hash'])
            record=(*key,turn,g['turns'][:turn])
            if key in tasks:
                assert [a['event']for a in tasks[key][-1]]==[a['event']for a in record[-1]]
            tasks[key]=record
    queue=[tasks[key]for key in sorted(tasks)]
    with ThreadPoolExecutor(max_workers=2)as pool:
        records=sum(pool.map(part,[queue[i::2]for i in range(2)]),[])
    assert len(records)==len(tasks)
    save(DATA/'terminal.json',sorted(records,key=lambda r:(r['case'],r['turn'],r['view_hash'])))
    print('Verified continuations',len(records),'P03 steps',sum(len(r['tail']) for r in records))
if __name__=='__main__':run()
