"""Post hoc terminal accounting of actual changes. Never add overlapping eight-turn windows."""
from common_io import *
from pilot_audit import public_c

def part(jobs,tail,base):
    rows=[];games=[];summary=[]
    for g in sorted(jobs,key=lambda g:(g['case'],g.get('arm',g.get('method')))):
        case=g['case'];arm=g.get('arm',g.get('method'));role=g['role']
        ref=[r['event']for r in base[case]['turns']]
        seq=[r['event']for r in g['turns']]
        initial=sum(r['my_payoff']for r in ref)
        assert initial==base[case]['score']
        score=initial;out=[]
        for i,t in enumerate(g['turns'],1):
            a=t['event'];before=ref[i-1]
            assert a['opponent_choice']==before['opponent_choice'] and before['my_choice']==t['packet']['candidate']
            if a==before:continue
            assert t['packet']['trigger']and a['my_choice']!=before['my_choice']
            alt=tail[case,t['view_hash']]
            assert alt['turn']==i and i+len(alt['tail'])==50
            prefix=seq[:i]
            bits=[(r['my_choice'],r['opponent_choice']) for r in prefix]
            for j,r in enumerate(alt['tail'],i+1):
                assert sha(dump(public_c(role,bits)))==r['view_hash']
                e=r['event'];x=e['my_choice'];y=e['opponent_choice']
                assert j==e['round'] and e['my_payoff']==(1 if (x==y)==(role=='seeker')else -1)
                bits.append((x,y));prefix.append(e)
            end=sum(e['my_payoff'] for e in prefix)
            assert end==alt['score']
            step=a['my_payoff']-before['my_payoff'];net=end-score
            out.append(dict(case=case,method=arm,opponent=g['opponent'],at=i,base=before['my_choice'],action=a['my_choice'],
                     prefix_hash=t['view_hash'],before=score,after=end,immediate=step,later=net-step,terminal=net,
                     different_responses=sum(u['opponent_choice']!=v['opponent_choice']for u,v in zip(ref,prefix))))
            ref=prefix;score=end
        assert ref==seq and score==g['score']
        assert sum(t['terminal'] for t in out)==score-initial
        rows.extend(out)
        games.append(dict(case=case,method=arm,opponent=g['opponent'],seed=case[4:7],score=score,P03=initial,
            changes=len(out),immediate=sum(t['immediate']for t in out),later=sum(t['later']for t in out),net=score-initial))
    for method in ('A','S','E','static','dynamic'):
        for opponent in ('all','ToM2','WSLS'):
            u=[g for g in games if g['method']==method and opponent in ('all',g['opponent'])]
            if not u: continue
            changes=[r for r in rows if r['method']==method and opponent in ('all',r['opponent'])]
            assert len(changes)==sum(x['changes']for x in u)
            summary.append(dict(method=method,opponent=opponent,n=len(u),different=len(changes),
                immediate=sum(t['immediate']for t in changes),later=sum(t['later']for t in changes),total=sum(t['net']for t in u),
                **wtl(t['terminal']for t in changes),lost_then_up=sum(t['immediate']<0<t['terminal']for t in changes),
                won_then_down=sum(t['immediate']>0>t['terminal']for t in changes)))
    return rows,games,summary

def make():
    raw=load(DATA/'terminal.json')
    tail={(r['case'],r['view_hash']):r for r in raw}
    base={g['case']:g for g in load(DATA/'native.json')if g['mode']=='base'}
    jobs=load(DATA/'pilot_jobs.json')
    native={k:g for k,g in jobs.items()if 'turns'in g}
    first=load(DATA/'first_pass.json')['jobs']
    local=load(DATA/'program_handoff.json')
    assert len(tail)==len(raw)
    d=dict(pilot_terminal_changes=[],pilot_terminal_games=[],pilot_terminal_summary=[])
    for phase,ids in [('primary',set(first)),('supplemented',set(jobs))]:
        x,y,z=part([g for k,g in native.items()if k in ids]+local,tail,base)
        if phase=='supplemented':assert {(r['case'],r['prefix_hash'])for r in x}==set(tail)
        for key,values in zip(d,(x,y,z)):d[key].extend(dict(batch=phase,**t)for t in values)
    return d
if __name__=='__main__':
    d=make()
    for name,rows in d.items():table(TABLES/(name+'.csv'),rows)
    print(dump({k:len(v)for k,v in d.items()}))
