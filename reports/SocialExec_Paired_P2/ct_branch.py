"""Single-step CT alternatives drawn from paired episodes. No inferred model continuation."""
from copy import deepcopy
import sys
from collections import defaultdict
from functools import lru_cache
from trace_audit import HERE, ROOT, QUEUES, key, read, write
import json
from socialrsi.adapters.benchmarks.ct.adapter import ColoredTrailsAdapter
from socialrsi.core.models import Action

adapter = ColoredTrailsAdapter()


@lru_cache(maxsize=32)
def initial(item, seat, partner, seed):
    return adapter.initialize(dict(item_id=item, evaluated_seat=seat, other_roles=partner), seed=seed)


def send(state, seat, chips):
    # The native CT engine interprets proposals equal to the incoming or initial hand.
    adapter.execute_action(state, Action(kind="negotiation", seat=seat, name="propose",
                                        payload=dict(action="propose",offer=list(chips))))
    adapter.advance_non_evaluated(state, None)


def outcome(state):
    if not adapter.is_terminal(state):
        return "counter", None
    score = adapter.score(state)
    return score["termination_reason"], score["primary_score"]


def extract(e, path):
    tr = read(path / e["trace"])
    return [v for v in tr["events"] if v["kind"] == "ct_action"]


def main(label):
    root = ROOT / 'runs/parallel' / QUEUES[label]
    job, = [j for j in read(root/'queue.json')['jobs'] if j['benchmark'] == 'ct']
    p = ROOT / 'runs' / 'ct' / job['run_dir'].replace(chr(92),'/').split('/')[-1]
    group = defaultdict(dict)
    for e in map(json.loads, (p/'episodes.jsonl').read_bytes().splitlines()):
        if e['primary_score'] is not None:
            group[e['pair_key']][e['arm_alias']] = (e, extract(e,p))
    branches = []
    for _, arms in sorted(group.items()):
        for a, (e, events) in sorted(arms.items()):
            seat = e['evaluated_seat']
            state = deepcopy(initial(e['item_id'],seat,e['other_roles'],e['env_seed']))
            adapter.advance_non_evaluated(state, None)
            for j, move in enumerate(events):
                if move['player'] != seat:
                    continue
                assert state.actions_count == j
                assert [x for x in state.events if x['kind']=='ct_action'] == events[:j]
                alt = {}
                for b, (_, seq) in sorted(arms.items()):
                    if b == a:
                        continue
                    for v in seq:
                        if v['player'] == seat and v['outcome'] == 'propose' and v['offer_for_actor'] != move['offer_for_actor']:
                            chips = tuple(v['offer_for_actor'])
                            if chips not in alt:
                                fork = deepcopy(state)
                                send(fork,seat,chips)
                                alt[chips] = (outcome(fork), [])
                            alt[chips][1].append(b+'@'+str(v['action_idx']))
                send(state, seat, move['offer_for_actor'])
                end, score = outcome(state)
                for chips, ((alt_end, alt_score), sources) in alt.items():
                    branches.append(dict(**key(e),arm=a,turn=j+1,actual=' '.join(map(str,move['offer_for_actor'])),
                                         actual_end=end,immediate_score=score,episode_score=e['primary_score'],
                                         source=' '.join(sources),swap=' '.join(map(str,chips)),swap_end=alt_end,
                                         swap_immediate_score=alt_score))
            assert [x for x in state.events if x['kind']=='ct_action'] == events
            assert outcome(state)[1] == e['primary_score']
    write(HERE / label,'ct_branches',branches)
    print(label,'matched episodes',sum(map(len,group.values())), 'alternatives',len(branches))


if __name__ == '__main__':
    main(sys.argv[1])
