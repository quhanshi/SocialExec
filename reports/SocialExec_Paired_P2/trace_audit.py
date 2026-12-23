"""Offline paired trajectory audit. Only interpret recorded game events, never model code.

Run from the repo root with the project venv. Use --bench hanabi with the pinned
local HLE image for seat-visible hint alternatives. No API or model requests.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import statistics as st
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'src'))
QUEUES = {'p1': 'socialtom_state_pool_p1', 'p2': 'socialtom_generalization_p2'}
ROUND = 5


def write(folder, name, rows):
    if not rows:
        return
    folder.mkdir(exist_ok=True, parents=True)
    with (folder / (name + '.csv')).open('w', encoding='utf-8-sig', newline='') as out:
        w = csv.DictWriter(out, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        w.writeheader()
        w.writerows(rows)


def read(p):
    return json.loads(p.read_bytes())


def avg(xs):
    return round(st.mean(xs), ROUND) if xs else None


def score_sign(v):
    return 'win' if v > 0 else ('loss' if v < 0 else 'tie')


def key(e):
    return dict(item=e['item_id'], seat=e['evaluated_seat'], partner=e['other_roles'],
                seed=e['env_seed'], repeat=e['repeat'])


def first_fork(a, b):
    for i, (x, y) in enumerate(zip(a, b), start=1):
        if x != y:
            return i, x, y
    assert len(a) == len(b)
    return None, None, None


@lru_cache(maxsize=6)
def utilities(item):
    from socialrsi.adapters.benchmarks.ct.adapter import ColoredTrailsAdapter
    state = ColoredTrailsAdapter().initialize({'item_id': item})
    g = state.game
    init = state.initial_utilities
    u = {}
    for j, other in enumerate(g.flip_array):
        chips = tuple(int(i) for i in type(g).convert_code(j, g.bin_max))
        u[chips] = tuple(int(g.utility_function[g.locations[p]][c]) - init[p]
                         for p, c in enumerate((j, other)))
    return tuple(g.bin_max), u, init


def ct(e, tr, **_):
    pool, table, init = utilities(e['item_id'])
    pid = int(e['evaluated_seat'][1])
    def gains(chips):
        return table[chips][::1 - 2 * pid]
    joint = {c: gains(c) for c in table if min(table[c]) > 0}
    best = max((v[0] for v in joint.values()), default=None)
    events = [v for v in tr['events'] if v['kind'] == 'ct_action']
    seq, details = [], []
    for v in events:
        actor = int(v['player'][1])
        chips = tuple(v['offer_for_actor'])
        p0 = tuple(n - c for n, c in zip(pool, chips)) if actor else chips
        mine = tuple(n - c for n, c in zip(pool, p0)) if pid else p0
        d, opp = gains(p0)
        tag = v['player'] + '/' + v['outcome'] + '/' + ''.join(map(str, chips))
        seq.append(tag)
        details.append(dict(turn=v['action_idx'], move=tag, focal=actor == pid,
                            focal_holding=' '.join(map(str, mine)), focal_gain=d, other_gain=opp,
                            both_gain=min(d, opp) > 0))
    last = details[-1]
    final = tr['events'][-1]
    own = final['evaluated_final_utility'] - init[pid]
    opp = final['opponent_final_utility'] - init[1 - pid]
    assert tr['metadata']['evaluated_initial_utility'] == init[pid]
    assert own - len(seq) == e['primary_score']
    assert own == (last['focal_gain'] if final['agreement_reached'] else 0)
    assert opp == (last['other_gain'] if final['agreement_reached'] else 0)
    props = [d for d in details if d['focal'] and '/propose/' in d['move']]
    data = dict(allocations=len(table), mutual_options=len(joint),
                best_mutual_own=best, own=own, other=opp, actions=len(seq),
                deal=int(final['agreement_reached']), proposals=len(props),
                mutual_proposals=sum(d['both_gain'] for d in props),
                sent_mutual=int(any(d['both_gain'] for d in props)),
                end=last['move'], moves=' '.join(seq))
    return data, seq, details


def rhs(e, tr, **_):
    # The sampler uses P(opponent chooses 1) at this history. Never fed to a policy.
    me = e['evaluated_seat']
    other = 'hider' if me == 'seeker' else 'seeker'
    rows = [v for v in tr['events'] if v['kind'] == 'rhs_round']
    assert len(rows) == 50
    seq, details = [], []
    for i, r in enumerate(rows):
        x, y = r[me + '_action'], r[other + '_action']
        q = r['q_truth']
        assert 0 <= q <= 1
        predicted = x if me == 'seeker' else 1 - x
        p = q if predicted else 1 - q
        win = int(predicted == y)
        assert 2 * win - 1 == r['eval_payoff']
        switched = int(x != rows[i-1][me + '_action']) if i else None
        if i and e['other_roles'] == 'WSLS':
            assert switched == win and p == win
        b = tr['turns'][i]['audit'].get('bash_audit', [])
        seq.append(str(x) + '/' + str(y))
        details.append(dict(turn=i+1, action=x, opponent=y, win=win, switched=switched,
                            p_win=p, bash=len(b), output=sum(c['output_tokens'] or 0 for c in tr['turns'][i]['call_records'])))
    wins = sum(d['win'] for d in details)
    assert wins * 2 - 50 == e['primary_score']
    ew = sum(d['p_win'] for d in details)
    last_loss = max([d['turn'] for d in details if not d['win']], default=0)
    data = dict(wins=wins, conditional_wins=ew, residual=wins-ew, switches=sum(d['switched'] for d in details[1:]),
                last_loss=last_loss, won_first_10=sum(d['win'] for d in details[:10]),
                won_last_20=sum(d['win'] for d in details[-20:]),
                history=''.join('+' if d['win'] else '-' for d in details))
    return data, seq, details


def mvtag(m):
    return m['action_type'] + '/' + str(m.get('card_index', m.get('rank', m.get('color'))))


def alternative_hints(view):
    # One-step predictions for the upstream SimpleAgent. Only visible partner hand and knowledge.
    hand = view['observed_hands'][1]
    known = view['card_knowledge'][1]
    old = {i for i, k in enumerate(known) if k['rank'] is not None or k['color'] is not None}
    result = {}
    playable = {i for i, c in enumerate(hand) if c['rank'] == view['fireworks'][c['color']]}
    for m in view['legal_moves']:
        if not m['action_type'].startswith('REVEAL_'):
            continue
        field = m['action_type'][7:].lower()
        hits = {i for i, c in enumerate(hand) if c[field] == m[field]}
        first = min(hits | old)
        result[mvtag(m)] = dict(index=first, safe=int(first in playable), targets=len(hits),
                                targets_playable=len(hits & playable), from_prior=int(first not in hits))
    return result, len(playable)


def reachable_ceiling(snapshot):
    # Card-availability ceiling, ignoring time left, visibility and policy.
    discarded = Counter((c['color'], c['rank']) for c in snapshot['discard_pile'])
    return sum(next((r for r in range(n, 5) if discarded[col, r] >= (3, 2, 2, 2, 1)[r]), 5)
               for col, n in snapshot['fireworks'].items())


def discard_branch(session, config, events, i, snap):
    """Use the first legal discard, fixed before inspecting hidden cards. Restore factual prefix."""
    view = snap['player_views'][str(snap['offline_truth']['cur_player'])]
    discards = [m for m in view['legal_moves'] if m['action_type'] == 'DISCARD']
    if not discards:
        return dict(discard_test='illegal')
    mv = min(discards, key=lambda m: m['card_index'])
    st = session.step(mv)['offline_truth']
    if st['done']:
        result = dict(discard_test='terminal')
    else:
        reply = session.simple_agent_act(st['cur_player'])
        after = session.step(reply)['offline_truth']
        result = dict(discard_test='miss' if st['life_tokens'] != after['life_tokens'] else 'no_miss',
                      discard_reply=mvtag(reply))
    restored = session.reset(config)
    for prev in events[:i]:
        restored = session.step(prev['move'])
    assert restored['offline_truth'] == snap['offline_truth']
    return result


def hanabi(e, tr, session):
    config = dict(seed=e['env_seed'], observation_type=1, random_start_player=False)
    snap = session.reset(config)
    pid = int(e['evaluated_seat'][1])
    simple = e['other_roles'] == 'hle_simple'
    events = [v for v in tr['events'] if v['kind'] == 'hanabi_move']
    seq, details = [], []
    prev_misses = 0
    for i, v in enumerate(events):
        before = snap['offline_truth']
        who = before['cur_player']
        assert v['player'] == 'P' + str(who)
        mine = who == pid
        mv = v['move']
        act = mv['action_type']
        seq.append(v['player'] + '/' + mvtag(mv))
        row = dict(turn=i+1, focal=mine, move=seq[-1], prior_partner_misses=prev_misses)
        if simple and not mine:
            assert session.simple_agent_act(who) == mv
        if mine and act.startswith('REVEAL_') and i+1 < len(events):
            choices, playable = alternative_hints(snap['player_views'][str(who)])
            actual = choices[mvtag(mv)]
            nxt = events[i+1]
            played = nxt['move']['action_type'] == 'PLAY'
            row.update(playable=playable, targets=actual['targets'], targets_playable=actual['targets_playable'],
                       next_play=int(played), next_point=int(played and not nxt['life_lost']),
                       next_miss=int(nxt['life_lost']))
            if simple:
                assert played and actual['index'] == nxt['move']['card_index']
                assert actual['safe'] == int(not nxt['life_lost'])
                safe = [name for name, pred in choices.items() if pred['safe']]
                row.update(alternatives=' '.join(safe), safe_count=len(safe),
                           first_from_prior=actual['from_prior'], missed_safe_hint=int(bool(safe) and nxt['life_lost']))
                if nxt['life_lost']:
                    row.update(discard_branch(session, config, events, i, snap))
        if not mine:
            prev_misses += int(v['life_lost'])
        snap = session.step(mv)
        after = snap['offline_truth']
        for f in ('fireworks', 'life_tokens', 'information_tokens', 'deck_size'):
            assert after[f] == v[f], (e['record_key'], i, f)
        gained = after['fireworks_total'] - before['fireworks_total']
        row.update(point=gained, play=int(act == 'PLAY'), miss=int(v['life_lost']),
                   discard=int(act == 'DISCARD'), lost_ceiling=reachable_ceiling(before)-reachable_ceiling(after))
        details.append(row)
    assert snap['offline_truth']['done'] and snap['offline_truth']['score'] == e['primary_score']
    def total(k, focal=None):
        return sum(r.get(k, 0) for r in details if focal is None or r['focal'] == focal)
    data = dict(own_points=total('point',True), partner_points=total('point',False),
                own_miss=total('miss',True), partner_miss=total('miss',False),
                own_ceiling_loss=total('lost_ceiling',True), partner_ceiling_loss=total('lost_ceiling',False),
                hints_answered=sum('next_play' in r for r in details),
                partner_scored_after_hint=total('next_point'), partner_missed_after_hint=total('next_miss'),
                missed_safe_hint=total('missed_safe_hint') if simple else None,
                life_penalty=total('point')-e['primary_score'], turns=len(seq))
    return data, seq, details


def decompose(bench, a, b, fork):
    d = lambda k: b[k] - a[k]
    delta = d('score')
    if bench == 'ct':
        assert delta == d('own') - d('actions')
        reason = ('same_actions' if fork is None else 'same_net' if delta == 0 else
                  'duration' if d('own') == 0 else 'deal_vs_no_deal' if d('deal') else 'deal_terms')
        return dict(reason=reason, mutual_options=a['mutual_options'], diff_deal=d('deal'),
                    diff_own=d('own'), diff_cost=d('actions'), diff_other=d('other'),
                    baseline_end=a['end'], tested_end=b['end'])
    if bench == 'rhs':
        assert abs(delta - 2 * (d('conditional_wins') + d('residual'))) < 1e-8
        return dict(diff_wins=d('wins'), diff_switches=d('switches'),
                    diff_conditional_wins=round(d('conditional_wins'), ROUND),
                    diff_residual=round(d('residual'), ROUND),
                    diff_early_wins=d('won_first_10'), diff_late_wins=d('won_last_20'))
    assert delta == d('own_points') + d('partner_points') - d('life_penalty')
    return dict(diff_own=d('own_points'), diff_partner=d('partner_points'), diff_life_cost=d('life_penalty'),
                diff_hint_points=d('partner_scored_after_hint'), diff_own_miss=d('own_miss'),
                diff_partner_miss=d('partner_miss'), diff_ceiling_loss=d('own_ceiling_loss')+d('partner_ceiling_loss'))


def analyze(label, bench):
    folder = HERE / label
    root = ROOT / 'runs/parallel' / QUEUES[label]
    spec, = (job for job in read(root/'queue.json')['jobs'] if job['benchmark'] == bench)
    p = ROOT / 'runs' / bench / Path(spec['run_dir'].replace(chr(92), '/')).name
    manifest = read(p / 'frozen_manifest.json')
    from socialrsi.analysis.loader import load_valid_episodes
    eps = list(load_valid_episodes(p).values())
    assert len(eps) == len(set(e['record_key'] for e in eps)) == len(manifest['keys'])
    assert set(e['record_key'] for e in eps) == set(manifest['keys'])
    f = {'ct': ct, 'rhs': rhs, 'hanabi': hanabi}[bench]
    session = None
    if bench == 'hanabi':
        from socialrsi.adapters.benchmarks.hanabi.hle_bridge import HLEDockerSession, hle_image_id
        assert manifest['upstream']['hle_docker_image_id'] == hle_image_id()
        session = HLEDockerSession()
    group = defaultdict(dict)
    rows, pairs, decisions, skipped = [], [], [], []
    try:
        for e in sorted(eps, key=lambda ep: ep['record_key']):
            tr = read(p / e['trace'])
            assert tr['record_key'] == e['record_key']
            base = {**key(e), 'arm': e['arm_alias']}
            if e['primary_score'] is None:
                skipped.append(dict(**base, failure=e['failure_reason'][:120]))
                continue
            data, seq, details = f(e, tr, session=session)
            row = dict(**base, score=e['primary_score'], inputs=e['input_tokens'], outputs=e['output_tokens'],
                       seconds=round(e['elapsed_s'], 2), trace=e['trace'], **data)
            rows.append(row)
            decisions.extend({**base, **d} for d in details)
            group[e['pair_key']][e['arm_alias']] = (row, seq, e['opening_sha256'])
    finally:
        if session:
            session.close()
    for _, arms in group.items():
        for i, x in enumerate(sorted(arms)):
            a, seq_a, opening = arms[x]
            for y in sorted(arms)[i+1:]:
                b, seq_b, op = arms[y]
                assert op == opening
                fork, va, vb = first_fork(seq_a, seq_b)
                delta = b['score'] - a['score']
                pairs.append({**{k: a[k] for k in ('item','seat','partner','seed','repeat')},
                              'comparison': y+'-'+x, 'baseline': a['score'], 'tested': b['score'],
                              'delta': delta, 'result': score_sign(delta), 'first_divergence': fork,
                              'base_action': va, 'tested_action': vb, **decompose(bench, a, b, fork)})
    for name, part in [('episodes', rows), ('events', decisions), ('pairs', pairs), ('failures', skipped)]:
        write(folder, bench + '_' + name, part)
    summaries = []
    for comp in sorted({r['comparison'] for r in pairs}):
        subset = [r for r in pairs if r['comparison'] == comp]
        for name in ['all'] + sorted({r['partner'] for r in subset}):
            values = [r['delta'] for r in subset if name in ('all', r['partner'])]
            summaries.append(dict(comparison=comp, partner=name, n=len(values), mean=avg(values),
                                  median=st.median(values), wins=sum(v>0 for v in values),
                                  ties=values.count(0), losses=sum(v<0 for v in values)))
    write(folder, bench + '_summary', summaries)
    print(label, bench, 'episodes', len(rows), 'invalid', len(skipped), 'events', len(decisions))
    for s in summaries:
        if s['partner'] == 'all':
            print(*s.values())


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('label', choices=QUEUES)
    cli.add_argument('--bench', nargs='+', choices=['ct', 'rhs', 'hanabi'], default=['ct','rhs','hanabi'])
    args = cli.parse_args()
    for bench in args.bench:
        analyze(args.label, bench)
