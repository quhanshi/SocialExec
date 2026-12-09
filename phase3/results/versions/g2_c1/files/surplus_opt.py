import argparse, json, sys

def parse_pairs(s):
    d = {}
    if not s: return d
    for part in s.split(','):
        part = part.strip()
        if not part: continue
        k, v = part.split(':')
        d[k.strip()] = float(v)
    return d

def max_share_split(items, mv, tv):
    mine, theirs = {}, {}
    for it, q in items.items():
        myv = mv.get(it, 0); thv = tv.get(it, 0)
        if myv >= thv:
            mine[it] = q; theirs[it] = 0
        else:
            mine[it] = 0; theirs[it] = q
    return mine, theirs

def value_of(alloc, vals):
    return sum(alloc.get(it,0)*vals.get(it,0) for it in alloc)

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--items'); p.add_argument('--my-values'); p.add_argument('--their-values')
    p.add_argument('--my-batna', type=float, default=0)
    p.add_argument('--their-batna', type=float, default=0)
    p.add_argument('--offer')
    p.add_argument('--selftest', action='store_true')
    a = p.parse_args()
    if a.selftest:
        items = {'food':3,'water':3,'firewood':3}
        mv = {'food':5,'water':3,'firewood':2}
        tv = {'food':1,'water':4,'firewood':3}
        mine, theirs = max_share_split(items, mv, tv)
        assert mine['food']==3 and mine['water']==0 and mine['firewood']==0
        joint = sum(items[i]*max(mv[i],tv[i]) for i in items)
        assert joint == 3*5+3*4+3*3
        print('selftest OK'); sys.exit(0)
    items = parse_pairs(a.items)
    mv = parse_pairs(a.my_values); tv = parse_pairs(a.their_values)
    mine, theirs = max_share_split(items, mv, tv)
    thv = value_of(theirs, tv)
    guard = 0
    while thv < a.their_batna and guard < 200:
        guard += 1
        candidates = [(it, mv.get(it,0), tv.get(it,0)) for it in mine if mine[it]>0]
        if not candidates: break
        it, myv_i, thv_i = min(candidates, key=lambda x: (x[1], -x[2]))
        if thv_i <= 0: break
        mine[it] -= 1; theirs[it] = theirs.get(it,0)+1
        thv += thv_i
    myv = value_of(mine, mv)
    joint = sum(items[i]*max(mv.get(i,0),tv.get(i,0)) for i in items)
    out = {'efficient_split_for_me': mine, 'efficient_split_for_them': theirs,
           'my_value': myv, 'their_value': thv, 'joint_max': joint,
           'my_batna': a.my_batna, 'their_batna': a.their_batna,
           'above_my_batna': myv >= a.my_batna, 'above_their_batna': thv >= a.their_batna}
    if a.offer:
        offer = parse_pairs(a.offer)
        ov_me = value_of(offer, mv)
        rem = {it: items[it]-offer.get(it,0) for it in items}
        ov_th = value_of(rem, tv)
        inefficient = []
        for it in items:
            if offer.get(it,0) > 0 and tv.get(it,0) > mv.get(it,0):
                inefficient.append(it)
            if rem[it] > 0 and mv.get(it,0) > tv.get(it,0):
                inefficient.append(it)
        out['offer_eval'] = {'my_value': ov_me, 'their_value': ov_th,
                             'joint': ov_me+ov_th, 'efficient': not inefficient,
                             'inefficient_items': inefficient,
                             'joint_gap': joint - (ov_me+ov_th),
                             'gap_to_my_optimal': myv - ov_me}
    print(json.dumps(out, indent=2))

if __name__ == '__main__':
    main()
