"""Post-hoc, no inference. Same edit point and same review move, eight automated rounds."""
from offline import *
from workspace import Guest
from concurrent.futures import ThreadPoolExecutor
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



def run_after(fresh,box,g,cut,source):
    s=fresh(g)
    for t in g['turns'][:cut]:
        assert act(s,t['action'])==t['event']
    played=[]
    for _ in range(min(8,50-cut)):
        public_context=view(s)
        command=f"print(json.dumps(seat.forecast(seat.context(json.loads({dump(public_context)!r})),{source!r}),allow_nan=False))"
        proposal=box.run(command)
        e=act(s,proposal[0])
        played.append({'forecast':proposal,'event':e})
    return played

def native_check(g,baseline):
    out=[]
    qs={}
    with resettable() as fresh:
        for row in [baseline]+g:
            s=fresh(row)
            p=[]
            for t in row['turns']:
                assert sha(dump(view(s)))==t['c_hash']
                assert act(s,t['event']['my_choice'])==t['event']
                p.append(s.history[-1]['q_truth'])
            assert ADAPTER.is_terminal(s) and s.cumulative_payoff==row['score']
            qs[row.get('arm','P03')]=p
        c=next((row for row in g if row['arm']=='C'),None)
        if c and any(changed(t) for t in c['turns']):
            with Guest('C') as box:
                before=''
                for i,t in enumerate(c['turns'],1):
                    if not changed(t):continue
                    after=t['patch'] if t['change']['result']=='install' else ''
                    assert version(before)==t['packet']['version'] and version(after)==t['change']['version']
                    new=run_after(fresh,box,c,i,after)
                    old=run_after(fresh,box,c,i,before)
                    if i<50:
                        first=next(r for r in c['turns'][i]['packet']['shadow'] if r[0]==i)
                        assert first[1]==old[0]['forecast'] and first[2]==new[0]['forecast']
                        assert new[0]['event']['opponent_choice']==old[0]['event']['opponent_choice']==c['turns'][i]['event']['opponent_choice']
                    out.append(dict(case=c['case'],at=i,old=old,new=new))
                    before=after
    return dict(case=baseline['case'],qs=qs,forks=out)

def main():
    games=lines(DATA/'games.jsonl')
    baseline=lines(DATA/'baseline.jsonl')
    with ThreadPoolExecutor(max_workers=4)as ex:
        jobs=[ex.submit(native_check,[g for g in games if g['case']==b['case']],b)for b in baseline]
        data=[j.result() for j in jobs]
    save_lines(DATA/'native_local.jsonl',data)
    print(dump(dict(episodes=sum(len(r['qs'])for r in data),changes=sum(len(r['forks'])for r in data))))
if __name__=='__main__':main()
