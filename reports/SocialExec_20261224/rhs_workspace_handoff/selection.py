"""Post-hoc selection diagnostic on fixed, realized decision states. Entirely offline."""
from replay import resettable
from support import HERE, lines, save, save_lines, table, dump, sha, Guest, view, MODES
from native import act
from fractions import Fraction
import json, sqlite3, sys


def counterfactual(box,fresh,g,i,choice):
    state=fresh(g)
    for j,t in enumerate(g["turns"],1):
        if j<i:
            assert act(state,t["event"]["my_choice"])==t["event"]
            continue
        if j==i:
            assert sha(dump(view(state)))==t['c_hash']
            event=act(state,choice)
            assert event["opponent_choice"]==t["event"]["opponent_choice"]
            immediate=event['my_payoff']
            continue
        auto=box.step(view(state),['never'],fresh=j==i+1)['never']['move']
        act(state,auto['action'])
    return state.cumulative_payoff,immediate


def score_game(box,fresh,g,baseline):
    start=baseline[g["case"]]
    entries=[]
    for i,t in enumerate(g["turns"],1):
        w=t['packet']
        if w["receipt"] is None:continue
        a=w["candidate"]["action"]
        changed=a!=t["event"]["my_choice"]
        same,p=counterfactual(box,fresh,g,i,a)
        flip,q=counterfactual(box,fresh,g,i,1-a)
        assert same==start and p==-q
        entries.append(dict(case=g['case'],mode=g['mode'],turn=i,selected=changed,follow=same,
                            reverse=flip,difference=flip-same,instant=q-p,public_hash=t['c_hash']))
        if changed:start=flip
    assert start==g['score']
    return entries


def calc(folder,go,*,partial=False):
    baseline={g["case"]:g["score"]for g in lines(folder/'native_baseline.jsonl')}
    if partial:
        db=sqlite3.connect((HERE/'run.sqlite3').as_uri()+'?mode=ro',uri=True)
        try:games=[json.loads(r[0])for r in db.execute('select payload from jobs order by c')]
        finally:db.close()
    else:games=lines(folder/'native_live.jsonl')
    results=[]
    with Guest() as box,resettable() as fresh:
        for m in go:
            sub=[g for g in games if g['mode']==m]
            assert len(sub)==12
            for g in sub:
                p=folder/'selection_cache'/(g['case']+'_'+m+'.json')
                if not p.exists():
                    data=score_game(box,fresh,g,baseline)
                    save(p,dict(source=sha(dump(g)),rows=data))
                stored=json.loads(p.read_bytes());assert stored['source']==sha(dump(g))
                results.extend(stored['rows'])
            print(m,len(results),'public decision states replayed so far',flush=True)
    if not partial:save_lines(folder/'selection.jsonl',results)


def summarize(folder):
    details=lines(folder/'selection.jsonl')
    base={g["case"]:g['score']for g in lines(folder/'native_baseline.jsonl')}
    games=lines(folder/'native_live.jsonl')
    report=[]
    for m in MODES[1:]:
        for kind in ['all','WSLS','ToM2']:
            sub=[g for g in games if g['mode']==m and kind in ('all',g['other_roles'])]
            a=b=s=t=n=k=0
            for g in sub:
                rows=[r for r in details if r['case']==g['case'] and r['mode']==m]
                selected=[r for r in rows if r['selected']]
                for r in rows:
                    old=g['turns'][r['turn']-1]
                    assert r['public_hash']==old['c_hash'] and old['packet']['receipt'] is not None
                    assert r['selected']==(old['event']['my_choice']!=old['packet']['candidate']['action'])
                    assert r['instant']==(2 if r['selected'] else -2)*old['event']['my_payoff']
                    assert r['difference']==r['reverse']-r['follow']
                assert len(rows)==sum(x['packet']['receipt']is not None for x in g['turns'])
                assert sum(r['difference']for r in selected)==g['score']-base[g['case']]
                weight=Fraction(len(selected),len(rows)) if rows else 0
                a+=sum(r['difference']for r in selected)
                b+=sum(r['difference']for r in rows)*weight
                s+=sum(r['instant']for r in selected)
                t+=sum(r['instant']for r in rows)*weight
                n+=len(rows);k+=len(selected)
            report.append(dict(mode=m,group=kind,games=len(sub),reviews=n,changes=k,actual_sum=a,
                same_count_expected_sum=round(float(b),6),actual_instant=s,same_count_expected_instant=round(float(t),6),
                excess_per_game=round(float(a-b)/len(sub),6)))
    return report


if __name__=='__main__':
    out=HERE/sys.argv[1]
    if sys.argv[2:]==['early']:calc(out,['miss','three'],partial=True)
    else:
        calc(out,MODES[1:])
        report=summarize(out)
        table(out/'selection_summary.csv',report)
        for row in report:
            if row['group']=='all':print(dump(row))
