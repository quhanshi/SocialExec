"""Selection used by the live supervisor and offline analysis. No credentials."""
import json


def pinned(db,key):
    return json.loads(db.execute('SELECT v FROM pin WHERE k=?',(key,)).fetchone()[0])


def actual_orders(order,lane):
    if lane=='G':return order
    if lane=='X':return order[:96]
    return order[:32]+order[80:]


def allocation(items):
    ab={k:v[:16]+v[40:] for k,v in items.items()}
    ab['X']=[entry for pair in zip(items['A'][16:40],items['B'][16:40],strict=True) for entry in pair]
    ids=[c.key for lane in 'ABX' for _,c in ab[lane]]
    if len(set(ids))!=128 or len(ids)!=128:raise ValueError('duplicate')
    return ab
