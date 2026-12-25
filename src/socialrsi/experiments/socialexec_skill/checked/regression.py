"""Read-only regression on the sealed A/B study. Never a model run or a new score."""
from collections import Counter
from contextlib import closing
import json
from concurrent.futures import ThreadPoolExecutor

from socialrsi.experiments.socialexec_loop import archive, ledger, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, sha, require
from socialrsi.experiments.socialexec_study import games

from . import runtime

PROOF = '01508fa17124e34bef7f57def030c5a700805f41949fd7f964a3514fdb177311'
CHECKPOINTS = (('BD33', 11, 20), ('BD38', 17, 22), ('BD37', 1, None))


def read(root):
    raw = (root/'verified.json').read_bytes()
    require((root/'CLOSED').is_file() and sha(raw) == PROOF, 'expected sealed skill_paired_01')
    with closing(ledger.open_db(root, True)) as db:
        rows = dict(db.execute('SELECT scenario,payload FROM done'))
    require({k: sha(v) for k,v in rows.items()} == json.loads(raw)['rows'], 'changed historical payload')
    return {k: json.loads(v)['payload'] for k,v in rows.items() if 'payload' in json.loads(v)}


def source(turn):
    code = turn['attempts'][-1]['reply']['code']
    require(turn['edit'] == 'install' and sha(code) == turn['version'], 'historical source mismatch')
    return code


def screen(game, rows, job):
    """Repeat submission in a noncommitting guest. No game action, feedback or new API traffic."""
    statuses, counts, flagged = Counter(), Counter(), []
    task = job.data
    with archive.replay_indices(), runtime.Workspace(task) as ws, games.opening(task) as (board, state):
        obs = prompt.observation(board, state, task.evaluated_seat, 1)
        ws.verify(ws.send('begin', obs))
        for key, item in sorted(rows.items()):
            if item['game'] != game:
                continue
            for t in item['turns']:
                if not t['changed'] or t['edit'] != 'install':
                    continue
                out = ws.send('answer', dict(edit='test', code=source(t)))
                require(out['request'] and out['version'] == 'base' and out['backup'] is None,
                        'screening changed the initial seat')
                r = out['tested']
                require(r['source_sha256'] == t['version'], 'incorrectly attributed report')
                counts.update(r.get('counts', {}))
                statuses[r['status']] += 1
                if r['status'] in ('warning', 'failed', 'invalid'):
                    flagged.append([key, t['turn']])
    return dict(versions=sum(statuses.values()), statuses=dict(statuses), cases=dict(counts), flagged=flagged)


def reproduce(row, job, point, later):
    """Use earlier actions to reach exactly one observed position; stop after the decision."""
    task = job.data
    old = row['turns']
    expected = old[point-1]
    require(row['opening'] == task.opening_sha256 and row['pair'] == task.pair_key, 'opening mismatch')
    with archive.replay_indices(), runtime.Workspace(task) as ws, games.opening(task) as (board, state):
        for turn in range(1, point+1):
            obs = prompt.observation(board, state, task.evaluated_seat, turn)
            require(sha(dump(obs)) == old[turn-1]['observation_sha256'], 'different public prefix')
            review = ws.send('begin', obs)
            ws.verify(review)
            require(review['request'], 'unexpected delegation')
            if turn < point:
                move = old[turn-1]['move']
                result = ws.send('answer', dict(move=move, auto=False))
                ws.verify(result)
                games.advance(board, state, task.evaluated_seat, move)
                ws.send('settle', board.workspace_moves(state, task.evaluated_seat)[len(obs['history']):])

        def scripted(s, t, trial, messages):
            require(s == job.scenario and t == point, 'unexpected request')
            u = json.loads(messages[1]['content'])
            if trial == 0:
                return dump(dict(edit='test', code=source(expected)))
            r = u['pytest']
            if trial == 1:
                require(r['preview']['move'] == expected['move'], 'old proposal not reproduced')
                if later:
                    require(r['status'] == 'warning' and r['counts']['warning'] == 19, 'warning missing')
                    return dump(dict(edit='test', code=source(old[later-1])))
            require(r['status'] == 'pass' and r['counts']['certain_play'] > 0, 'expected exercised play')
            return dump(dict(edit='install', tested=r['ticket'], move='run', auto=True))

        final, attempts = runtime.decide(job, ws, obs, review, scripted)
        require(final['backup'] == 'base' and final['turn'] == point, 'revision rotated more than once')
        require(final['version'] == old[(later or point)-1]['version'], 'wrong revision')
        require(final['move'] == (review['base']['move'] if later else expected['move']), 'unexpected result')
        return dict(scenario=job.scenario, turn=point, matched=True, correction_turn=later,
                    reports=[a['pytest']['status'] for a in attempts if 'pytest' in a],
                    original=expected['move'], authorized=final['move'])


def run(root):
    plan.check_images()
    rows = read(root)
    jobs = {j.scenario: j for j in plan.jobs()}
    with ThreadPoolExecutor(max_workers=5) as pool:
        screens = {j.data.benchmark: pool.submit(screen, j.data.benchmark, rows, j)
                   for j in list(jobs.values())[:3]}
        tests = [pool.submit(reproduce, rows[k], jobs[k[1:]], t, r) for k,t,r in CHECKPOINTS]
        results = {g: f.result() for g,f in screens.items()}
        positions = [f.result() for f in tests]
    hanabi = results['hanabi']
    require(hanabi['flagged'] == [['BD33', 11], ['BD38', 17]] and hanabi['versions'] == 11
            and sum(hanabi['cases'].values()) == 1606 and hanabi['cases']['warning'] == 38
            and hanabi['cases']['certain_play'] == 175, 'Hanabi regression differs')
    return dict(phase='regression', screened=results, positions=positions, model_calls=0)
