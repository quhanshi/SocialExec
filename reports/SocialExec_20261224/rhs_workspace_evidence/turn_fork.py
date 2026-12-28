"""Exploratory local replay, single-move intervention, after observing the program-only result."""
from run_local import *

def part(group0):
    out=[]
    specs=dict(cases())
    with seat()as predict,resettable()as fresh:
        for baseline in group0:
            g=specs[baseline['case']]
            turns=baseline['turns']
            for j,z in enumerate(turns):
                packet=z['packet']
                if packet['base'][0]==packet['dynamic'][0]:continue
                s=fresh(g)
                for v in turns[:j]:
                    assert act(s,v['event']['my_choice'])==v['event']
                assert sha(dump(view(s)))==packet['view_hash']
                now=act(s,packet['dynamic'][0])
                assert now['opponent_choice']==z['event']['opponent_choice']
                assert now['my_payoff']==-z['event']['my_payoff']
                follow=[]
                for i in range(j+1,min(j+9,50)):
                    c=view(s)
                    initial=predict(c)
                    e=act(s,initial['base'][0])
                    follow.append(dict(event=e,q=s.history[-1]['q_truth'],view_hash=initial['view_hash']))
                out.append(dict(case=baseline['case'],turn=j+1,current=now,tail=follow))
            print('checked prefix group',baseline['case'],flush=True)
    return out

def run():
    assert lock()==load(DATA/'lock.json')
    initial=[t for t in load(DATA/'native.json') if t['mode']=='base']
    assert len(initial)==12
    with ThreadPoolExecutor(max_workers=2)as pool:
        forks=sum(pool.map(part,[initial[i::2] for i in range(2)]),[])
    assert len(forks)==sum(t['packet']['base'][0]!=t['packet']['dynamic'][0] for g in initial for t in g['turns'])
    save(DATA/'forks.json',sorted(forks,key=lambda x:(x['case'],x['turn'])))
    print('Local alternative decisions',len(forks))
if __name__=='__main__':run()
