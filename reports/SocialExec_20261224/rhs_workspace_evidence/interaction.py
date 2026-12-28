"""Local one-move interventions; keep overlapping windows apart from full-game results."""
from common_io import *
from component.rhs_view import signal

def fork_tables(games,forks):
    base={g['case']:g['turns']for g in games if g['mode']=='base'}
    expect={(k,i)for k,v in base.items()for i,r in enumerate(v,1)if r['packet']['dynamic'][0]!=r['packet']['base'][0]}
    assert len(expect)==len(forks)
    parts=[];summaries=[]
    for alt in forks:
        k=alt['case'];j=alt['turn']
        expect.remove((k,j))
        obs=base[k];before=obs[j-1];e=alt['current']
        a=before['event'];p=before['packet']
        assert e['round']==j and e['my_choice']==p['dynamic'][0]!=a['my_choice']
        assert e['opponent_choice']==a['opponent_choice'] and e['my_payoff']== -a['my_payoff']
        assert len(alt['tail'])==min(50-j,8)
        for h in (0,1,2,4,8):
            tail=alt['tail'][:h]
            old=obs[j:j+len(tail)]
            assert len(old)==len(tail)
            for count,t in enumerate(tail,1):
                b=t['event']
                assert b['round']==j+count and b['my_payoff']==(1 if (b['my_choice']==b['opponent_choice'])==('seeker'in k) else -1)
            delta=e['my_payoff']-a['my_payoff']
            later=sum(t['event']['my_payoff']-s['event']['my_payoff'] for t,s in zip(tail,old))
            parts.append(dict(case=k,at=j,h=h,n=len(tail),full=int(len(tail)==h),
               first=int(not any(q['packet']['dynamic'][0]!=q['packet']['base'][0]for q in obs[:j-1])),
               immediate=delta,after=later,total=delta+later,
               response=int(any(t['event']['opponent_choice']!=s['event']['opponent_choice'] for t,s in zip(tail,old))),
               response_next=int(tail[0]['event']['opponent_choice']!=old[0]['event']['opponent_choice']) if tail else None,
               abs_shift=abs(tail[0]['q']-old[0]['q']) if tail else None))
    assert not expect
    for (h,),vv in group(parts,'h'):
        for subset,items in [('available',vv),('full',[t for t in vv if t['full']]),('first',[t for t in vv if t['first']])]:
            per_case=[mean(t['total']for t in v)for k,v in group(items,'case')]
            summaries.append(dict(h=h,scope=subset,n=len(items),cases=len(per_case),changed=sum(t['response']for t in items),
                next_available=sum(t['n']>0 for t in items),next_changed=sum(t['response_next']or 0 for t in items),
                abs_shift=mean(t['abs_shift']for t in items),immediate=mean(t['immediate']for t in items),
                later=mean(t['after']for t in items),delta=mean(t['total']for t in items),case_delta=mean(per_case),
                **wtl(t['total'] for t in items)))
    return parts,summaries

def compare_trajectories(games):
    """Score the two rules on each fixed public history as well as on their own histories."""
    cells=[]
    for (case,),v in group(games,'case'):
        paths={g['mode']:g for g in v}
        for env in ('base','dynamic'):
            seq=paths[env]; obs=seq['turns']
            for strategy in ('base','dynamic'):
                mysteps=[z['packet'][strategy][0] for z in obs]
                p=[z['packet'][strategy][1]for z in obs]
                success=[int((a==z['event']['opponent_choice'])==(seq['role']=='seeker'))for a,z in zip(mysteps,obs)]
                expected=[1-abs(a-z['q']) if seq['role']=='seeker' else abs(a-z['q'])for a,z in zip(mysteps,obs)]
                if env==strategy:assert sum(success)*2-50==seq['score']
                cells.append(dict(case=case,opponent=seq['opponent'],source=env,rule=strategy,
                    mse=mean((q-z['q'])**2 for q,z in zip(p,obs)),
                    expected_net=sum(expected)*2-50,one_step_sum=sum(success)*2-50,
                    changes=sum(a!=z['event']['my_choice'] for a,z in zip(mysteps,obs))))
    avg=[]
    for (opp,env,rule),g in group(cells,'opponent','source','rule'):
        avg.append(dict(opponent=opp,source=env,rule=rule,n=len(g),mse=mean(t['mse']for t in g),
            expected_net=mean(t['expected_net']for t in g),one_step_sum=mean(t['one_step_sum']for t in g),
            changes=sum(t['changes']for t in g)))
    return cells,avg

def handoff_table(games,baseline):
    rows=[];summary=[]
    for g in games:
        turns=g['turns'];name=g['case'];opp=g['opponent'];v=g['method']
        used=[];moves=[];bits=[];pending=None;errors=0;auto=0
        for t in turns:
            p=t['packet'];e=t['event']
            errors=errors+1 if pending is not None and pending!=bits[-1][1] else 0
            cause=('both' if errors==2 and auto==8 else 'error' if errors==2 else 'period'if auto==8 else None)
            assert cause==p['trigger']
            act=p['candidate']
            if cause:
                s=signal(bits)
                assert s==p['evidence']
                prob=s['p'] if v=='dynamic'else s['static']
                if abs(prob-.5)>1e-12:act=int(prob>.5)^int(g['role']=='hider')
                used.append(e['round'])
                if act!=p['candidate']:moves.append(e['round'])
                pending=None;errors=auto=0
            else:
                auto+=1
                pending=p['directed']
            assert act==e['my_choice']
            bits.append((act,e['opponent_choice']))
        assert len(turns)==50 and g['score']==sum(t['event']['my_payoff']for t in turns)
        rows.append(dict(case=name,opponent=opp,role=g['role'],method=v,base=baseline[name],
               score=g['score'],delta=g['score']-baseline[name],n=len(used),changes=len(moves),at=used,different=moves))
    for name in ('all','WSLS','ToM2'):
        for (mode,),vv in group([z for z in rows if name=='all'or z['opponent']==name],'method'):
            summary.append(dict(opponent=name,method=mode,n=len(vv),base=mean(t['base'] for t in vv),
                score=mean(t['score']for t in vv),delta=mean(t['delta'] for t in vv),**wtl(t['delta']for t in vv),
                reviews=sum(t['n']for t in vv),changes=sum(t['changes']for t in vv)))
    return rows,summary
def make():
    games=load(DATA/'native.json')
    v,s=fork_tables(games,load(DATA/'forks.json'))
    cells,avg=compare_trajectories(games)
    rows,comparisons=handoff_table(load(DATA/'program_handoff.json'),load(DATA/'prior.json')['p03'])
    return dict(forks=v,fork_summary=s,trajectories=cells,trajectory_summary=avg,handoff=rows,handoff_summary=comparisons)
if __name__=='__main__':
    x=make()
    for k,v in x.items():table(TABLES/(k+'.csv'),v)
    print(dump({k:len(v)for k,v in x.items()}))
