"""Deterministic, local replies through the native decision interface. No provider or wallet."""
from concurrent.futures import ThreadPoolExecutor
import json

from socialrsi.experiments.socialexec_loop import plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from . import batch

BAD = {
    'ct': 'def decide(x):\n    return {"move":{"action":"accept"}}',
    'rhs': 'def decide(x):\n    return {"move":{"action":True}}',
    'hanabi': '''def decide(x):
    s = x["state"]
    for i, k in enumerate(s["own_card_knowledge"]):
        c, r = k["color"], k["rank"]
        if c is not None and r == s["fireworks"][c] + 2:
            return {"move":{"action_type":"PLAY","card_index":i}}''',
}
GOOD = 'def decide(x):\n    return {"move":x["base"]["move"],"p":0.62}'


def mock(key, t, trial, msgs):
    u = json.loads(msgs[1]['content'])
    if t > 1:
        require('pytest' not in u and 'draft_code' not in u, 'stale report')
        return dump(dict(move='run', auto=True))
    if key.startswith('B'):
        require('replies_left' not in u, 'control contamination')
        return dump(dict(edit='install', code=GOOD, move='run', auto=True))
    game = u['game']
    require(u['replies_left'] == 3-trial and u['active_rule'] == 'base'
            and u['previous_rule'] is None and u['audit']['automatic'] == 0, 'premature commit')
    if trial == 0:
        return dump(dict(edit='test', code=BAD[game]))
    report = u['pytest']
    if trial == 1:
        expected = 'warning' if game == 'hanabi' else 'failed'
        require(report['status'] == expected and u['draft_code'] == BAD[game], 'missing failure')
        return dump(dict(edit='test', code=GOOD))
    require(report['status'] == 'pass' and u['draft_code'] == GOOD, 'retest failed')
    return dump(dict(edit='install', tested=report['ticket'], move='run', auto=True))


def run():
    plan.check_images()
    tasks = list(batch.panel(1, True))
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(lambda z: batch.exercise(*z, mock), tasks))
    games = {}
    for i in range(0, len(rows), 2):
        pair = {r['arm']: r['payload'] for r in rows[i:i+2]}
        a, v = pair['B'], pair['V']
        require(a['opening'] == v['opening'] and a['pair'] == v['pair'] and a['score'] == v['score']
                and len(a['turns']) == len(v['turns']), 'native episode mismatch')
        for t, u in zip(a['turns'], v['turns']):
            require({k:x for k,x in t.items() if k != 'attempts'} ==
                    {k:x for k,x in u.items() if k != 'attempts'}, 'test affected state or handoff')
        games[v['game']] = dict(turns=len(v['turns']), identical=True,
                                handoffs=sum(bool(t['review']) for t in v['turns'][1:]))
    return dict(phase='dry', games=games, paths=len(rows), model_calls=0, tests=batch.counts(rows),
                fingerprint=sha(dump(batch.manifest(1, True, batch.budget('3')))))
