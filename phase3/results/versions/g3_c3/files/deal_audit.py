#!/usr/bin/env python3
"""Pareto audit for two-party negotiation offers. Stdlib only."""
import argparse
import json
import sys
from itertools import product


def _f(x):
    return float(x)


def norm_values(raw):
    data = raw if isinstance(raw, dict) else json.loads(raw)
    out = {}
    for k, v in data.items():
        if isinstance(v, dict):
            out[k] = (_f(v.get('mine', 0)), _f(v.get('theirs', 0)), int(v.get('qty', 1)))
        elif isinstance(v, (list, tuple)):
            out[k] = (_f(v[0]), _f(v[1]), int(v[2]) if len(v) > 2 else 1)
        else:
            raise ValueError('bad value for ' + str(k))
    return out


def norm_offer(raw, items):
    data = raw if isinstance(raw, dict) else json.loads(raw)
    out = {k: [0, 0] for k in items}
    for k, v in data.items():
        if k not in out:
            continue
        if isinstance(v, dict):
            out[k] = [int(v.get('mine', 0)), int(v.get('theirs', 0))]
        elif isinstance(v, (list, tuple)):
            out[k] = [int(v[0]), int(v[1])]
        else:
            raise ValueError('bad offer for ' + str(k))
    return out


def score(offer, vals):
    mine = partner = 0.0
    for k, (qm, qt) in offer.items():
        if k in vals:
            mine += vals[k][0] * qm
            partner += vals[k][1] * qt
    return mine, partner


def find_improvement(offer, vals, partner_floor=None, my_floor=None):
    base_m, base_t = score(offer, vals)
    if partner_floor is None:
        partner_floor = base_t
    if my_floor is None:
        my_floor = base_m
    items = list(vals)
    total = sum(v[2] for v in vals.values())
    best = None

    def consider(cand):
        nonlocal best
        m, t = score(cand, vals)
        joint = m + t
        if m >= my_floor and t >= partner_floor and joint > base_m + base_t:
            key = (joint, m)
            if best is None or key > best[0]:
                moves = []
                for k in items:
                    d = cand[k][0] - offer[k][0]
                    if d > 0:
                        moves.append(str(d) + ' ' + k + ' to me')
                    elif d < 0:
                        moves.append(str(-d) + ' ' + k + ' to you')
                best = (key, cand, '; '.join(moves) if moves else 'reallocate', m, t, joint)

    if total <= 12:
        ranges = [range(vals[k][2] + 1) for k in items]
        for combo in product(*ranges):
            cand = {k: [combo[i], vals[k][2] - combo[i]] for i, k in enumerate(items)}
            consider(cand)
    else:
        for i in items:
            if offer[i][1] >= 1:
                c = {k: list(v) for k, v in offer.items()}
                c[i][1] -= 1
                c[i][0] += 1
                consider(c)
            if offer[i][0] >= 1:
                c = {k: list(v) for k, v in offer.items()}
                c[i][0] -= 1
                c[i][1] += 1
                consider(c)
        for i in items:
            if offer[i][1] < 1:
                continue
            for j in items:
                if i == j or offer[j][0] < 1:
                    continue
                c = {k: list(v) for k, v in offer.items()}
                c[i][1] -= 1
                c[i][0] += 1
                c[j][0] -= 1
                c[j][1] += 1
                consider(c)
    return best


def selftest():
    vals = norm_values({'A': {'mine': 5, 'theirs': 3, 'qty': 1}, 'B': {'mine': 2, 'theirs': 2, 'qty': 3}})
    offer = norm_offer({'A': {'mine': 0, 'theirs': 1}, 'B': {'mine': 2, 'theirs': 1}}, vals)
    m, t = score(offer, vals)
    assert (m, t) == (4.0, 5.0), (m, t)
    best = find_improvement(offer, vals)
    assert best is not None
    _, cand, desc, m2, t2, j2 = best
    assert m2 >= 4 and t2 >= 5 and j2 > 9, (m2, t2, j2)
    assert sum(v[2] * max(v[0], v[1]) for v in vals.values()) == 11
    print('selftest ok')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--selftest', action='store_true')
    p.add_argument('--values')
    p.add_argument('--offer')
    p.add_argument('--partner-offer')
    p.add_argument('--batna-mine', type=float, default=0.0)
    p.add_argument('--batna-partner', type=float, default=0.0)
    args = p.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.values or not args.offer:
        p.error('--values and --offer are required unless --selftest')
    vals = norm_values(args.values)
    offer = norm_offer(args.offer, vals)
    mine, partner = score(offer, vals)
    max_joint = sum(v[2] * max(v[0], v[1]) for v in vals.values())
    partner_floor = None
    if args.partner_offer:
        po = norm_offer(args.partner_offer, vals)
        _, partner_floor = score(po, vals)
    best = find_improvement(offer, vals, partner_floor=partner_floor, my_floor=mine)
    out = {
        'my_points': mine,
        'partner_points': partner,
        'joint': mine + partner,
        'max_joint': max_joint,
        'gap': max_joint - (mine + partner),
        'clears_batna': mine >= args.batna_mine and partner >= args.batna_partner,
        'verdict': 'accept',
        'improvement': None,
    }
    if best:
        _, cand, desc, m2, t2, j2 = best
        out['verdict'] = 'accept_with_amendment'
        out['improvement'] = {
            'description': desc,
            'allocation': cand,
            'my_points': m2,
            'partner_points': t2,
            'joint': j2,
        }
        out['amendment'] = ('I accept your offer with one correction that costs you nothing: '
                            + desc + '. That keeps you at or above your offered points and raises the team score.')
    elif not out['clears_batna']:
        out['verdict'] = 'renegotiate'
    print(json.dumps(out, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
