"""Synthetic interface and rule fragments. No game instance, policy labels or scorer.

The first two cases and extended grid reproduce the public Hanabi regression suite
in reports/SocialExec_20261224/hanabi_toy_pytest/tools/play_cases.py.
"""
from loop_events import evidence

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
    # Neutral placeholders exercise the public hint schema without supplying strategy labels.
    hint = dict(chosen='DISCARD', deck=state['deck_size'], lives=3, rule='toy',
                safe=0, score=0, tok=5, why='toy')
    return dict(game='hanabi', state=state, history=[], hint=hint, stats={},
                base=dict(move=dict(action_type='DISCARD',card_index=0),p=0.5))


def rhs(role, n):
    history = []
    for k in range(n):
        own, other = k % 2, (k // 2) % 2
        win = (own == other) == (role == 'seeker')
        history.append(dict(round=k+1, my_choice=own, opponent_choice=other,
                            my_payoff=1 if win else -1))
    state = dict(seat=role, role=role, people=['seeker', 'hider'], max_rounds=50,
                 round=n+1, round_no=n+1, cumulative_payoff=sum(r['my_payoff'] for r in history))
    return dict(game='rhs', state=state, history=history, stats=evidence('rhs', history, role),
                hint=dict(mode='random'), base=dict(move=dict(action=n % 2), p=0.5))


def ct(n):
    # All neighbors of the start cost yellow. The seat has none, hence 4 unused chips.
    board = [[0, 1, 2, 3, 4], [1, 2, 4, 4, 0], [2, 4, 0, 4, 1],
             [3, 4, 4, 1, 2], [4, 0, 1, 2, 3]]
    mine, other = [1, 1, 1, 1, 0], [1, 0, 1, 0, 2]
    pool = [a+b for a, b in zip(mine, other)]
    people = ['P0', 'P1']
    seat = people[n % 2]
    history = [dict(id=i+1, player=people[i % 2], action='propose', offer_for_actor=row)
               for i, row in enumerate([[2, 1, 0, 0, 1], [1, 0, 1, 1, 1]][:n])]
    incoming = [a-b for a, b in zip(pool, history[-1]['offer_for_actor'])] if n else None
    rules = dict(start=[2, 2], action_cost=1, orthogonal_moves_only=True, pay_entered_color=True,
                 net_step_points=100, goal_bonus=500, unused_chip_points=50, no_deal_keeps_initial=True,
                 offer_resolution_order=['initial_withdraw', 'incoming_accept', 'counter'])
    state = dict(board=board, color_names=['White', 'Black', 'Magenta', 'Gray', 'Yellow'],
                 own_goal=[0, 4], own_initial_chips=mine, opponent_initial_chips=other,
                 total_chip_pool=pool, own_initial_utility=200, incoming_offer_for_me=incoming,
                 can_accept=bool(n), actions_elapsed=n, max_actions=100, rules=rules,
                 round=n//2+1, people=people, seat=seat)
    offer = [1, 0, 2, 0, 1]
    hint = dict(credible=False, demand=0, incoming_gain=0 if n else None,
                opp_goal=None, own_gain=0, propose=offer)
    return dict(game='ct', state=state, history=history, stats=evidence('ct', history, seat),
                hint=hint, base=dict(move=dict(action='propose', offer=offer), p=0.5))


def cases(game):
    """Only the independent observation is passed to decide. Labels stay inside pytest."""
    if game == 'hanabi':
        for color, height, rank, slot in MINIMAL + EXTRA:
            yield dict(color=color, progress=height, rank=rank, slot=slot), toy(color, height, rank, slot)
    elif game == 'rhs':
        for role in ('seeker', 'hider'):
            for n in (0, 1, 2, 8, 49):
                yield dict(role=role, history_length=n), rhs(role, n)
    elif game == 'ct':
        for n in (0, 1, 2):
            x = ct(n)
            s = x['state']
            yield dict(can_accept=s['can_accept'], pool=s['total_chip_pool'],
                       incoming=s['incoming_offer_for_me']), x
    else:
        raise ValueError('unknown game')
