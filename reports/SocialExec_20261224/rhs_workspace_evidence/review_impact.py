"""Read conditional paired decision effects from sealed local continuations."""
from common_io import *

def summarize(jobs,checks):
    rows=[];out=[]
    assert {c['job']for c in checks}=={k for k in jobs if k.startswith('native/')}
    for record in checks:
        k=record['job']
        g=jobs[k]
        assert record['record']==sha(dump(g))and record['verified']==50
        positions=[i for i,t in enumerate(g['turns'],1) if 'answer'in t]
        assert positions==[t['at']for t in record['rows']]
        for i,r in enumerate(record['rows']):
            j=r['at'];s=g['turns'][j-1]
            assert s['view_hash']==r['view_hash']
            a,b=r['model'],r['base']
            assert s['answer']['action']==a and s['packet']['candidate']==b
            assert bool(r['paths'])==(a!=b)
            if a!=b:
                assert len(r['paths'])==2
                for path,expected in zip(r['paths'],(b,a)):
                    assert len(path)==min(9,51-j)
                    assert path[0]['my_choice']==expected and path[0]['opponent_choice']==s['event']['opponent_choice']
                    for step,e in enumerate(path,j):
                        assert e['round']==step
                        assert e['my_payoff']==(1 if (e['my_choice']==e['opponent_choice'])==(g['role']=='seeker')else -1)
                assert r['paths'][1][0]==s['event']
            for h in (0,2,4,8):
                if a!=b:
                    u,v=[sum(e['my_payoff']for e in line[:h+1])for line in r['paths']]
                    net=v-u
                else:net=0
                rows.append(dict(job=k,case=g['case'],role=g['role'],arm=g['arm'],opponent=g['opponent'],at=j,
                    history=r['view_hash'],first=int(i==0),changed=int(a!=b),h=h,n=min(h,50-j),
                    immediate=2*s['event']['my_payoff'] if a!=b else 0,delta=net))
    for (c,h,j,identity),v in group(rows,'case','h','at','history'):
        for r in v:r['common']=int(len(v)==3)
    for name,ss in [('actual',rows),('common',[r for r in rows if r['common']]),('changes',[r for r in rows if r['changed']]),
                    ('first_common',[r for r in rows if r['common']and r['first']])]:
        for opp in ('all','WSLS','ToM2'):
            for (a,h),v in group([r for r in ss if opp in ('all',r['opponent'])],'arm','h'):
                out.append(dict(scope=name,opponent=opp,method=a,h=h,n=len(v),cases=len({r['case']for r in v}),
                    different=sum(r['changed']for r in v),mean=mean(r['delta']for r in v),
                    mean_per_case=mean(mean(x['delta']for x in vs)for _,vs in group(v,'case')),
                    **wtl(r['delta']for r in v)))
    return rows,out

def make():
    jobs=load(DATA/'pilot_jobs.json')
    checks=load(DATA/'pilot_forks.json')
    first=set(load(DATA/'first_pass.json')['jobs'])
    data={'pilot_fork_details':[],'pilot_fork_summary':[]}
    for name,subset in [('primary',first),('supplemented',set(jobs))]:
        if name=='supplemented'and first==set(jobs)and not any(r['stage']=='supplement'for r in load(DATA/'pilot_receipts.json')):continue
        a,b=summarize({k:v for k,v in jobs.items()if k in subset},[v for v in checks if v['job']in subset])
        for key,rows in zip(data,(a,b)):data[key].extend(dict(batch=name,**x)for x in rows)
    return data
if __name__=='__main__':
    data=make()
    for k,v in data.items():table(TABLES/(k+'.csv'),v)
    print(dump({k:len(v)for k,v in data.items()}))
