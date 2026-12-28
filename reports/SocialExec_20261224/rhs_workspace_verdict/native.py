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
