"""Offline replays. No base URL, credential access, or new model inference."""
from native import act, cases, MODES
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


def original(folder):
    # Run the original auto.py unchanged inside Docker, with the same visible w.c and w.moves.
    # Never execute a generated program on the host.
    checks=[]
    with Guest() as box,resettable() as fresh:
        box.execute("import sys,types,json,pathlib\nw=types.ModuleType('w')\nsys.modules['w']=w\nimport auto\nprint(1)")
        for g in lines(folder/'native_baseline.jsonl'):
            state=fresh(g)
            box.execute("pathlib.Path('memory.json').write_text('{}')\nprint(1)")
            for r in g['turns']:
                c=view(state)
                assert sha(dump(c))==r['c_hash']
                before=box.execute(f"w.c=json.loads({dump(c)!r})\nw.moves=w.c['round_history']\nauto.main()")
                assert before['evidence'].get('pred')==r['forecast']
                assert before['move']==dict(action=r['event']['my_choice'])
                assert act(state,before['move']['action'])==r['event']
            assert g['score']==state.cumulative_payoff
            checks.append(dict(case=g['case'],turns=len(g['turns']),program=template().sha256,score=g['score']))
    table(folder/'original_replay.csv',checks)
    print('original auto.py',sum(r['turns']for r in checks),'decisions and explicit forecasts verified')


def reproduce(box,fresh,g):
    state=fresh(g)
    for i,t in enumerate(g['turns'],1):
        c=view(state)
        assert sha(dump(c))==t['c_hash']
        mode=g['mode']
        r=box.step(c,[mode],fresh=i==1)[mode]
        assert r==t['packet']
        bit=t['event']['my_choice'] if r['move'] is None else r['move']['action']
        assert act(state,bit)==t['event']
    assert state.cumulative_payoff==g['score']


def decompose(box,fresh,base,g):
    """Start with pure P03. Keep an increasingly long prefix of actual overrides."""
    changes=[i for i,t in enumerate(g['turns'],1)
             if t['event']['my_choice']!=t['packet']['candidate']['action']]
    last=[t['event']for t in base['turns']]
    rows=[]
    for turn in changes:
        state=fresh(g)
        current=[]
        for i,t in enumerate(g['turns'],1):
            if i<=turn:
                move=t['event']['my_choice']
            else:
                # P03 uses only the public prefix and the deterministic tie seed.
                c=view(state)
                move=box.step(c,['never'],fresh=i==turn+1)['never']['move']['action']
            event=act(state,move)
            if i<=turn:assert event==t['event']
            current.append(event)
        now=current[turn-1];prev=last[turn-1];t=g['turns'][turn-1]
        assert current[:turn-1]==last[:turn-1] and t['packet']['receipt'] is not None
        assert prev['my_choice']==t['packet']['candidate']['action']!=now['my_choice']
        assert prev['opponent_choice']==now['opponent_choice']
        before=sum(x['my_payoff']for x in last)
        after=sum(x['my_payoff']for x in current)
        gain=now['my_payoff']-prev['my_payoff']
        assert gain in (-2,2)
        rows.append(dict(case=g['case'],mode=g['mode'],turn=turn,
                    public_prefix=t['c_hash'],program=prev['my_choice'],model=now['my_choice'],
                    opponent=now['opponent_choice'],score_before=before,score_after=after,
                    instant=gain,later=after-before-gain,delta=after-before,
                    later_opponent_diffs=sum(a['opponent_choice']!=b['opponent_choice']
                                            for a,b in zip(current[turn:],last[turn:]))))
        last=current
    assert last==[t['event']for t in g['turns']]
    assert sum(r['delta']for r in rows)==g['score']-base['score']
    return rows


def run(folder):
    base={g['case']:g for g in lines(folder/'native_baseline.jsonl')}
    rows=[]; checks=[]
    with Guest() as box,resettable() as fresh:
        for g in lines(folder/'native_live.jsonl'):
            case=g['case'];mode=g['mode']
            reproduce(box,fresh,g)
            effect=decompose(box,fresh,base[case],g)
            rows.extend(effect)
            checks.append(dict(case=case,mode=mode,turns=len(g['turns']),changes=len(effect),
                score=g['score'],baseline=base[case]['score'],instant=sum(r['instant']for r in effect),
                later=sum(r['later']for r in effect),delta=sum(r['delta']for r in effect)))
            if len(checks)%6==0:print('games replayed',len(checks),'interventions checked',len(rows),flush=True)
    table(folder/'contributions.csv',rows)
    table(folder/'replay_checks.csv',checks)
    return rows


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    if sys.argv[2:] == ['original']:original(folder)
    elif sys.argv[2:] == ['decompose']:run(folder)
    else:raise ValueError('original or decompose')
