"""Public-rule toy checks for installed conditional decide(x) functions.

Run inside the pinned, networkless guest via run.py. No active seat, benchmark
snapshot, reward, policy identifier or example label is passed to decide(x).
"""
import json
from pathlib import Path
import pytest
from loop_edit import evaluate
from loop_events import valid


COLORS = 'RYGWB'
MINIMAL = [('G', 2, 2, 2), ('G', 2, 3, 2)]
# Deliberately disjoint colors and hand positions. No white card or progress 1.
# With a completed stack, its unique top card cannot also be held in hand.
EXTRA = [(c, h, r, i) for c in 'RBY' for h in (0, 2, 3, 4, 5)
         for r in range(5) for i in (1, 4) if (h, r) != (5, 4)]


def toy(color, height, rank, slot):
    """A local observation fragment for one known slot. Not a historical episode."""
    def unknown():
        return dict(color=None,rank=None,plausible_colors=list(COLORS),plausible_ranks=list(range(5)))
    known = [unknown() for _ in range(5)]
    known[slot] = dict(color=color, rank=rank, plausible_colors=[color], plausible_ranks=[rank])
    fire = {c: height if c==color else 0 for c in COLORS}
    moves = [dict(action_type=k,card_index=i) for k in ('PLAY','DISCARD') for i in range(5)]
    moves.extend(dict(action_type='REVEAL_COLOR',color=c,target_offset=1) for c in COLORS)
    moves.append(dict(action_type='REVEAL_RANK',rank=0,target_offset=1))
    state = dict(seat='P0',people=['P0','P1'],round=8,fireworks=fire,rank_copies=[3,2,2,2,1],
                 information_tokens=5,life_tokens=3,discard_pile=[],deck_size=40-height,
                 own_card_knowledge=known,partner_card_knowledge=[unknown() for _ in range(5)],
                 partner_hand=[dict(color=c,rank=0) for c in COLORS],legal_moves=moves)
    return dict(game='hanabi',state=state,history=[],hint={},stats={},
                base=dict(move=dict(action_type='DISCARD',card_index=0),p=0.5))


def observe(code, x):
    """Judge the proposal of the revision itself, excluding the fallback policy."""
    answer = evaluate(code, json.loads(json.dumps(x)))
    if answer is None:
        return 'defer'
    if not isinstance(answer,dict) or set(answer)-{'move','review','p'}:
        return 'malformed'
    if 'p' in answer and (type(answer['p']) not in (int,float) or not 0<=answer['p']<=1):
        return 'malformed'
    if type(answer.get('review', False)) is not bool:
        return 'malformed'
    if answer.get('review'):
        return 'review'
    if 'move' not in answer:
        return 'forecast'
    m=answer['move']
    if not valid('hanabi',x['state'],m):
        return 'illegal'
    if m['action_type']!='PLAY':
        return 'other'
    k=x['state']['own_card_knowledge'][m['card_index']]
    # "Can succeed" follows from the stated zero-based game rule; no preferred move is prescribed.
    compatible=[r==x['state']['fireworks'][c] for c in k['plausible_colors'] for r in k['plausible_ranks']]
    if not compatible:
        raise ValueError('empty test slot')
    if not any(compatible):
        return 'impossible'
    return 'certain' if all(compatible) else 'ambiguous'


def policy_cases():
    opts=json.loads(Path('candidates.json').read_text())
    for key in sorted(opts):
        for group, cases in (('pair', MINIMAL), ('extra', EXTRA)):
            for i, sample in enumerate(cases):
                yield pytest.param(key, group, sample, id=f'{key}-{group}-{i:03d}')


CANDIDATES=json.loads(Path('candidates.json').read_text())
RECORDS=[]


@pytest.mark.parametrize('key,group,sample', list(policy_cases()))
def test_no_certain_misplay(key,group,sample):
    """Record coverage; abstaining does not demonstrate that a play rule is correct."""
    c,h,r,slot=sample
    x=toy(c,h,r,slot)
    try:
        result=observe(CANDIDATES[key],x)
    except Exception:
        result='runtime_error'
    RECORDS.append((key,group,c,h,r,slot,result))
    if result in ('defer','forecast','review','other','ambiguous'):
        pytest.skip('no conclusive direct PLAY by this rule')
    if result!='certain':
        pytest.fail(f'known color={c}, progress={h}, rank={r}, slot={slot}, got {result}')
