"""Small paired development games, native payoff. No review policy on the host."""
from support import *
from socialrsi.adapters.benchmarks.rhs.splits import load_rhs_seeds
from itertools import product
from statistics import fmean


def cases():
    seeds={s.seed_id:s for s in load_rhs_seeds()}
    for j,role,opp in product((3,4,5),('seeker','hider'),('WSLS','ToM2')):
        item=f'rhs_s{j:02d}'
        seed=seeds[item]
        assert seed.split=='screen' and seed.env_seed=={3:57812,4:59708,5:51729}[j]
        yield f'{item}_{role}_{opp}',dict(item_id=item,evaluated_seat=role,other_roles=opp)


def act(state,bit):
    role=state.evaluated_role
    a,error,_=ADAPTER.parse_action(state,role,dump(dict(action=bit)))
    if error or a is None:raise ValueError("Invalid move")
    ADAPTER.execute_action(state,a)
    return ADAPTER.workspace_moves(state,role)[-1]


def decide(packet,reviewer,c):
    if packet['move'] is not None:
        return packet['move']['action']
    return reviewer(c,packet['receipt'])


def inspect_game(box,case,params):
    """Play unmodified P03. Shadow other gates with a reviewer returning the same action."""
    state=ADAPTER.initialize(params)
    rows=[]
    try:
        for i in range(1,51):
            c=view(state)
            packets=box.step(c,fresh=i==1)
            proposal=packets['never']['candidate']['action']
            assert all(decide(x,lambda *_:proposal,c)==proposal and x['candidate']['action']==proposal
                       for x in packets.values())
            event=act(state,proposal)
            rows.append(dict(c_hash=sha(dump(c)),event=event,
                         forecast=packets['never']['forecast'],probability=packets['never']['p1'],
                         review={m:x['receipt']for m,x in packets.items()}))
        assert ADAPTER.is_terminal(state) and len(rows)==50
        return dict(case=case,**params,score=state.cumulative_payoff,turns=rows)
    finally:ADAPTER.close_state(state)


def played_game(box,case,params,mode,reviewer):
    """No access to any counterfactual. A reviewer receives exactly the current view and note."""
    state=ADAPTER.initialize(params)
    rows=[]
    try:
        for i in range(1,51):
            c=view(state)
            packet=box.step(c,[mode],fresh=i==1)[mode]
            bit=decide(packet,reviewer,c)
            event=act(state,bit)
            rows.append(dict(c_hash=sha(dump(c)),packet=packet,event=event))
        assert ADAPTER.is_terminal(state) and len(rows)==50
        return dict(case=case,**params,score=state.cumulative_payoff,mode=mode,turns=rows)
    finally:ADAPTER.close_state(state)


def audit(g):
    turns=g['turns']
    role=g['evaluated_seat']
    assert len(turns)==50 and sum(v['event']['my_payoff']for v in turns)==g['score']
    for i,r in enumerate(turns):
        x=r['event']
        assert x['round']==i+1
        assert ((role=='seeker')==(x['my_choice']==x['opponent_choice']))==(x['my_payoff']==1)
        for mode,note in r['review'].items():
            if note is not None and mode!='periodic':
                prev=turns[i-1]
                assert prev['review'][mode] is None
                assert note['forecast']==prev['forecast']!=note['revealed']==prev['event']['opponent_choice']
    pred=[r for r in turns if r['forecast']is not None]
    return dict(case=g['case'],seat=role,opponent=g['other_roles'],score=g['score'],
                explicit=len(pred),no_pred=50-len(pred),
                wrong=sum(r['forecast']!=r['event']['opponent_choice'] for r in pred),
                losses_no_pred=sum(r['forecast']is None and r['event']['my_payoff']==-1 for r in turns),
                **{m:sum(r['review'][m] is not None for r in turns)for m in MODES})


def run_base(folder):
    data=[]
    with Guest()as box:
        for case,params in cases():
            p=folder/'baseline'/f'{case}.json'
            if not p.exists():save(p,inspect_game(box,case,params))
            g=json.loads(p.read_bytes())
            assert g['case']==case
            data.append(g)
            print(case,g['score'],flush=True)
    summary=list(map(audit,data))
    save_lines(folder/'native_baseline.jsonl',data)
    table(folder/'native_baseline.csv',summary)
    print('auto program mean',fmean(r['score']for r in summary))
    print({m:sum(r[m]for r in summary)for m in MODES})


if __name__=='__main__':
    run_base(HERE/sys.argv[1])
