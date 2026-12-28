"""Retrospective native forks: only the current shared factual prefix and chosen program are replayed."""
from common import *
from support import *
from socialrsi.adapters.benchmarks.rhs.adapter import RHSEpisodeState, TomSupSession
from socialrsi.adapters.benchmarks.rhs.splits import load_rhs_seeds
from contextlib import contextmanager
from collections import Counter


@contextmanager
def resettable():
    tool=TomSupSession()
    tool.start()
    specs={s.seed_id:s for s in load_rhs_seeds()}
    def fresh(g):
        role=g['evaluated_seat']; opp=g['other_roles']; seed=specs[g['item_id']]
        assert seed.split=='screen'
        tool.reset(opponent_name=opp,opp_agent_index=int(role=='seeker'),seed=seed.env_seed)
        return RHSEpisodeState(seed,seed.env_seed,role,opp,tool)
    try:yield fresh
    finally:tool.close()



def run_after(fresh,box,g,i,source):
    s=fresh(g)
    for t in g['turns'][:i]:
        assert act(s,t['action'])==t['event']
    results=[]
    for _ in range(min(8,50-i)):
        c=view(s)
        a=projection(box,c,{'seat':source})['seat']
        e=act(s,a[0])
        results.append(dict(p=a[1],forecast=a[2],status=a[3],event=e))
    return results

def futures(fresh,box,g,i,programs):
    # Do not resample duplicate strategies. Each distinct rollout starts from exactly the same factual prefix.
    seen={}
    out={}
    for name,source in programs.items():
        sig=version(source)
        if sig not in seen:seen[sig]=run_after(fresh,box,g,i,source)
        out[name]=seen[sig]
    if i<50:
        assert all(path0[0]['event']['opponent_choice']==g['turns'][i]['event']['opponent_choice']for path0 in out.values())
    return out

def prior_group(group):
    result=[]
    with resettable()as fresh,Guest('R')as b:
        for g in group:
            reset_box(b,'R')
            for i,(c,t)in enumerate(zip(publics(g),g['turns']),1):
                x=b.step(c)
                assert x['candidate']==t['packet']['candidate']
                if x['receipt']:
                    old=b.backup
                    active=b.source
                    installed=b.apply(t['patch'])
                    assert installed['version']==t['change']['version']
                    if x['comparison'] and i<50:
                        row=dict(case=g['case'],opponent=g['other_roles'],turn=i,
                              past=leader(x['comparison']),n=x['comparison']['n'])
                        paths=futures(fresh,b,g,i,dict(active=active,previous=old,chosen=b.source))
                        result.append(dict(**row,paths=paths))
    return result

def summarize_prior(rows):
    t=[]
    for r in rows:
        for horizon in (2,4,8):
            v={k:sum(x['event']['my_payoff']for x in branch[:horizon])for k,branch in r['paths'].items()}
            t.append(dict(case=r['case'],opponent=r['opponent'],turn=r['turn'],past=r['past'],past_n=r['n'],
                limit=horizon,n=len(r['paths']['active'][:horizon]),**v,leader=v['active'] if r['past']!='previous'else v['previous']))
    compact=[]
    for (opp,h),z in groupby(t,['opponent','limit']):
        compact.append(dict(opponent=opp,limit=h,windows=len(z),
            **{k:avg(r[k]for r in z)for k in ('leader','chosen','active','previous')},
            **wtl(r['leader']-r['active']for r in z)))
    return t,compact

if __name__=='__main__':
    gs=[g for g in lines(OLD/'data/games.jsonl')if g['kind']=='native' and g['arm']=='C']
    with ThreadPoolExecutor(max_workers=3)as ex:
        out=sum(ex.map(prior_group,[gs[i::3]for i in range(3)]),[])
    raw,summary=summarize_prior(out)
    save_lines(DATA/'prior_native.jsonl',out)
    table(HERE/'tables/prior_forks.csv',raw)
    table(HERE/'tables/prior_fork_summary.csv',summary)
    print(dump(summary))
