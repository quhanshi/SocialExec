"""Post-hoc native score decomposition. No new model responses, no extrapolated reviewer actions."""
from counterfactual import *
from workspace import version

def follow(fresh,box,g,turn,src):
    s=fresh(g)
    out=[]
    for item in g['turns'][:turn]:
        e=act(s,item['action'])
        assert e==item['event']
        out.append(e)
    for i in range(turn,50):
        c=view(s)
        a=box.run(f"print(json.dumps(seat.forecast(seat.context(json.loads({dump(c)!r})),{src!r})[0]))")
        out.append(act(s,a))
    assert ADAPTER.is_terminal(s)
    return out

def total(events):
    return sum(e['my_payoff']for e in events)

def decompose(g,baseline,forks):
    original=[r['event'] for r in baseline['turns']]
    actual=[r['event'] for r in g['turns']]
    assert total(actual)==g['score'] and total(original)==baseline['score']
    # The previous continuation already contains every earlier accepted choice up to this turn.
    path=original
    source=''
    out=[]
    with resettable() as fresh,Guest(g['arm']) as box:
        for i,t in enumerate(g['turns'],1):
            assert path[:i-1]==actual[:i-1]
            x=t['packet']
            assert x['version']==version(source) and path[i-1]['my_choice']==x['candidate']
            assert path[i-1]['opponent_choice']==actual[i-1]['opponent_choice']
            if x['move'] is not None:continue
            # Only a revealed model move at its factual prefix may be inserted.
            mid=path if t['action']==x['candidate'] else follow(fresh,box,g,i,source)
            assert mid[:i]==actual[:i]
            after=mid
            edit=changed(t)
            if edit:
                source=t['patch'] if t['change']['result']=='install' else ''
                after=follow(fresh,box,g,i,source)
                pair=forks[i]
                for key,branch in [('old',mid),('new',after)]:
                    assert [r['event'] for r in pair[key]]==branch[i:i+8]
            assert after[:i]==actual[:i]
            v0,v1,v2=map(total,(path,mid,after))
            out.append(dict(case=g['case'],opponent=g['other_roles'],role=g['evaluated_seat'],
                       arm=g['arm'],at=i,cause=x['cause'],revised=int(edit),
                       different_move=int(t['action']!=x['candidate']),
                       before=v0,after_move=v1,after_edit=v2,
                       move_immediate=mid[i-1]['my_payoff']-path[i-1]['my_payoff'],
                       move_full=v1-v0,edit_full=v2-v1,net=v2-v0))
            path=after
    assert path==actual
    assert sum(r['net']for r in out)==g['score']-baseline['score']
    return out

def run(games,base,local):
    bs={r['case']:r for r in base}
    forks={r['case']:{x['at']:x for x in r['forks']} for r in local}
    candidates=sorted([g for g in games if g['kind']=='native'],key=index)
    assert len(candidates)==24
    with ThreadPoolExecutor(max_workers=3)as pool:
        tasks=[pool.submit(decompose,g,bs[g['case']],forks[g['case']]) for g in candidates]
        entries=[r for task in tasks for r in task.result()]
    save_lines(DATA/'sequential.jsonl',entries)
    for a in ARMS:
        v=[r for r in entries if r['arm']==a]
        print(dump(dict(arm=a,reviews=len(v),**{k:sum(r[k]for r in v)for k in ('different_move','revised','move_immediate','move_full','edit_full','net')})))

if __name__=='__main__':
    run(lines(DATA/'games.jsonl'),lines(DATA/'baseline.jsonl'),lines(DATA/'native_local.jsonl'))
