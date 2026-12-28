"""Offline verification of real choices plus no-record decisions on D's own public history."""
from continuation import *
from audit import validate

def review_case(g,t):
    return key(g)+'/'+t['attempts'][0]

def process(group,replicas):
    stats=Counter()
    rows=[]
    native=[]
    with Guest('R')as b,resettable()as fresh:
        for g in group:
            reset_box(b,g['arm'])
            observations=list(publics(g))
            targets=[]
            for i,(c,t)in enumerate(zip(observations,g['turns']),1):
                x=b.step(c)
                assert x==t['packet'],(path(g),i)
                stats['verified_turns']+=1
                if not x['receipt']:continue
                stats['verified_reviews']+=1
                actual=b.preview(t['patch'])
                assert actual==t['change']
                if x['show']:
                    ident=review_case(g,t)
                    if ident in replicas:
                        a=replicas[ident]
                        alt=b.preview(a['patch'])
                        record=dict(path=path(g),case=g['case'],kind=g['kind'],group=label(g),at=i,
                            id=ident,n=x['comparison']['n'],result_hidden=alt,
                            hidden_hash=a['attempts'][0],hidden_action=a['action'],hidden_p1=a['p1'],
                            result_shown=actual,shown_action=t['action'],shown_p1=t['p1'],
                            earlier=leader(x['comparison']),prior=x['comparison'],
                            pick_hidden=selected(x,alt),pick_shown=selected(x,actual))
                        old_policy=resulting(b.source,b.backup,a['patch'],alt)
                        new_policy=resulting(b.source,b.backup,t['patch'],actual)
                        targets.append((record,dict(shown=new_policy,hidden=old_policy,active=b.source,previous=b.backup)))
                assert b.apply(t['patch'])==actual
            fixed=g['kind']=='fixed'
            if fixed:
                qs=[truth(FIXED[g['case']],g['branch'],i+1)for i in range(len(g['turns']))]
            else:
                s=fresh(g)
                qs=[]
                for r in g['turns']:
                    assert sha(dump(view(s)))==r['c_hash']
                    assert act(s,r['action'])==r['event']
                    qs.append(s.history[-1]['q_truth'])
                assert s.cumulative_payoff==g['score'] and ADAPTER.is_terminal(s)
                native.append(dict(path=path(g),qs=qs))
                stats['verified_native']+=1
            for row,programs in targets:
                at=row['at']
                trace=[]
                for j in range(at,min(at+8,len(observations))):
                    p=projection(b,observations[j],programs)
                    if j==at:
                        z=g['turns'][j]['packet']
                        assert p['shown']==[z['candidate'],z['p1'],z['forecast'],z['status']]
                    trace.append(dict(at=j+1,y=g['turns'][j]['event']['opponent_choice'],q=qs[j],values=p))
                    stats['paired_followup_turns']+=1
                row['trace']=trace
                if not fixed:
                    # Different proposed rules resume after the SAME observed D move.
                    branches=futures(fresh,b,g,at,{k:programs[k] for k in ('hidden','shown')})
                    if trace:
                        for k,fork in branches.items():
                            assert fork[0]['event']['my_choice']==trace[0]['values'][k][0]
                            assert fork[0]['p']==trace[0]['values'][k][1]
                    # Secondary check: the blind model may also have chosen a different current action.
                    # Restore the same input state and change that movement before extending its program.
                    if row['hidden_action']!=row['shown_action']:
                        s=fresh(g)
                        for prior in g['turns'][:at-1]:
                            assert act(s,prior['action'])==prior['event']
                        e=act(s,row['hidden_action'])
                        assert e['opponent_choice']==g['turns'][at-1]['event']['opponent_choice']
                        row['alternative_current']=e
                        tail=[]
                        for _ in range(min(8,50-at)):
                            advice=projection(b,view(s),{'hidden':programs['hidden']})['hidden']
                            tail.append(act(s,advice[0]))
                        row['alternative_tail']=tail
                    row['branches']=branches
                rows.append(row)
            stats['paths']+=1
    return rows,native,stats

def replay(games,probes,workers=4):
    replicas={r['context']:r for r in probes}
    with ThreadPoolExecutor(max_workers=workers)as ex:
        jobs=[ex.submit(process,games[j::workers],replicas)for j in range(workers)]
        pieces=[task.result()for task in jobs]
    records=sorted(sum([z[0]for z in pieces],[]),key=lambda r:(r['path'],r['at']))
    native=sorted(sum([z[1]for z in pieces],[]),key=lambda r:r['path'])
    checks=sum([z[2] for z in pieces],Counter())
    unique={}
    for r in records:
        s={k:v for k,v in r.items()if k not in ('path','group','trace','branches')}
        if r['id']in unique:assert s==unique[r['id']]
        else:unique[r['id']]=s
    assert set(unique)==set(replicas)
    assert checks['paths']==len(games)
    checks.update(dict(contexts=len(unique),paired_paths=len(records)))
    return records,native,checks

if __name__=='__main__':
    games=lines(DATA/'games.jsonl')
    probes=lines(DATA/'copies.jsonl')
    raw,qs,checks=replay(games,probes)
    save_lines(DATA/'paired.jsonl',raw)
    save_lines(DATA/'native_q.jsonl',qs)
    save(DATA/'replay.json',checks)
    print(dump(checks))
