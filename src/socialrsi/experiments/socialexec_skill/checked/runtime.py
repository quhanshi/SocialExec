"""Native loop adapter. Only the guest owns testing, version activation and handoff."""
import json
from pathlib import Path
import threading

from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.experiments.socialexec_loop import gateway, plan, prompt, rollout, workspace
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_study import games
from socialrsi.experiments.socialexec_study.decision import legal, new_feedback

HERE = Path(__file__).resolve().parent
GUEST = ('loop_seat.py', 'public_cases.py', 'public_checks.py')
GUIDE = (HERE/'SKILL.md').read_text(encoding='utf8').strip()
OLD = 'or "install" with code string. A valid edit takes effect BEFORE this move.'
NEW = ('or "install" with tested=<latest ticket> from this same turn. Never install raw code. '
       'An edit="test" with code only runs pytest, never takes an action, and consumes one reply. '
       'Only a final decision can change the policy before this move. '
       'replies_left includes your current reply. At 1 you MUST decide now, no new tests.')
require(prompt.INSTRUCTION.count(OLD) == 1, 'base instruction changed')
INSTRUCTION = (prompt.INSTRUCTION.replace(OLD, NEW)
               .replace('auto is required', 'On a final decision auto is required') + '\n\n' + GUIDE)


def checkout(task):
    files = workspace.checkout(task)
    require('parent_seat.py' not in files, 'workspace name collision')
    files['parent_seat.py'] = files.pop('loop_seat.py')
    for name in GUEST:
        require(name not in files, 'workspace name collision')
        files[name] = (HERE/'guest'/name).read_bytes().replace(b'\r\n', b'\n')
    return files


class Workspace(workspace.Workspace):
    def __init__(self, task, direct=False):
        self.active, self.previous = '', None
        self.name, self.direct = task.benchmark, direct
        self.session = python_session(plan.IMAGE, threading.BoundedSemaphore(1), files=checkout(task), checked=True)


def check_report(game, report, code):
    """Transport allowlist. The guest alone determines a test's outcome."""
    allowed = {'status', 'total', 'counts', 'examples', 'coverage', 'pytest', 'exit',
               'issue', 'preview', 'ticket', 'source_sha256'}
    require(set(report) <= allowed and type(code) is str and len(code.encode()) <= 2400
            and report['source_sha256'] == sha(code), 'receipt/source mismatch')
    require(report['status'] in ('invalid', 'failed', 'pass', 'uncovered', 'warning'),
            'unexpected report status')
    counts = report.get('counts', {})
    require(set(counts) <= {'move','forecast','defer','review','error','warning','unknown_play','certain_play'}
            and all(type(v) is int and v >= 0 for v in counts.values())
            and sum(counts.values()) == report['total'], 'unexpected test counts')
    require(set(report.get('coverage', {})) <= {'explicit_moves','forecast_only','decidable_plays'}
            and set(report.get('preview', {})) <= {'status','p','move','error'}, 'unexpected test summary')
    inputs = {'hanabi': {'color','progress','rank','slot'}, 'ct': {'can_accept','incoming','pool'},
              'rhs': {'role','history_length'}}
    for kind, item in report.get('examples', {}).items():
        require(kind in ('warning','error') and set(item) <= {'input','issue','returned_move','returned_p'}
                and set(item['input']) == inputs[game]
                and set(item.get('returned_move', {})) <= {'action','action_type','card_index','offer'},
                'unexpected counterexample fields')
    require(('ticket' in report) == (report['status'] in ('pass','uncovered','warning')),
            'test status/ticket mismatch')
    prompt.public_only(report)


def messages(ws, obs, review, trial, error=None, report=None, code=None):
    base = prompt.messages(ws.name, obs, review, ws.active, ws.previous, error)
    u = protocol.checked(base, ws.name)
    u['replies_left'] = 3 - trial
    if report is not None:
        check_report(ws.name, report, code)
        u.update(pytest=report, draft_code=code)
    prompt.public_only(u)
    content = dump(u)
    require(not protocol.BAD.search(content), 'sensitive string rejected')
    payload = [dict(role='system', content=prompt.rules(ws.name)+'\n'+INSTRUCTION),
               dict(role='user', content=content)]
    gateway.wire(payload, trial)  # same size and trial limits as the original paired study
    return payload


class NoDecision(rollout.InvalidReview):
    def __init__(self, scenario, turn, attempts):
        super().__init__(f'{scenario} turn {turn}: no decision in three replies')
        self.turn = turn
        self.attempts = attempts


def decide(job, ws, obs, review, ask):
    """One pending seat turn can consume at most three replies, including tests and retries."""
    turn = review['turn']
    attempts, error, report, draft = [], None, None, None
    for trial in range(3):
        msgs = messages(ws, obs, review, trial, error, report, draft)
        content = ask(job.scenario, turn, trial, msgs)
        entry = dict(prompt_sha256=sha(dump(msgs)))
        attempts.append(entry)
        try:
            reply = json.loads(content)
            if type(reply) is not dict or len(dump(reply).encode()) > 8000 or protocol.BAD.search(dump(reply)):
                raise ValueError('bad reply')
        except (ValueError, TypeError, RecursionError, UnicodeError):
            error = entry['issue'] = 'Invalid JSON or output size. Return one concise JSON decision.'
            continue
        if reply.get('edit') == 'test' or (reply.get('edit') == 'install' and 'code' in reply):
            if trial == 2:
                entry['issue'] = 'no reply remaining for authorization'
                continue
            report, draft = None, None
        result = ws.send('answer', reply)
        if result.get('rejected'):
            error = entry['issue'] = result['rejected'] + '. Return a valid decision or keep the current rule.'
            continue
        entry['reply'] = reply
        if result['request']:
            report = entry['pytest'] = result['tested']
            draft = reply['code']
            require(result['turn'] == turn and result['version'] == review['version']
                    and result['backup'] == review['backup'] and sha(draft) == report['source_sha256'],
                    'noncommitting test changed versions or draft')
            error = None
            continue
        if result['edit'] == 'install':
            require(report and report.get('ticket') and reply.get('tested') == report['ticket']
                    and result['version'] == report['source_sha256'], 'unauthorized install')
            ws.verify(result, dict(reply, code=draft))
        else:
            ws.verify(result, reply)
        return result, attempts
    raise NoDecision(job.scenario, turn, attempts)


def episode(job, ask, event=lambda *args: None):
    task = job.data
    name, seat = task.benchmark, task.evaluated_seat
    require(job.spec['split'] == 'screen' and callable(ask), 'development decisions only')
    turns = []
    with games.opening(task) as (game, state), Workspace(task) as ws:
        while not game.is_terminal(state):
            turn = len(turns)+1
            require(turn <= 100 and game.current_actor(state) == seat, 'invalid turn')
            obs = prompt.observation(game, state, seat, turn)
            result = ws.send('begin', obs)
            ws.verify(result)
            review, attempts = None, []
            if result['request']:
                review = result
                result, attempts = decide(job, ws, obs, review, ask)
            require(result['turn'] == turn and not result['request'], 'no action committed')
            move = result['move']
            require(legal(name, obs['state'], move), 'illegal committed move')
            games.advance(game, state, seat, move)
            history, before = game.workspace_moves(state, seat), obs['history']
            require(history[:len(before)] == before, 'public history drift')
            feedback = history[len(before):]
            prompt.public_only(feedback)
            settled = ws.send('settle', feedback)
            require(new_feedback(name, feedback) == settled['y'] and settled['turn'] == turn,
                    'event alignment error')
            # The scoring field stays in local records only, after commitment.
            q = state.history[-1].get('q_truth') if name == 'rhs' else None
            turns.append(dict(**result, review=review, attempts=attempts, public_feedback=feedback,
                              settled=settled, observation_sha256=sha(dump(obs)), offline_q=q))
            event(turn, result)
        raw = game.score(state)
        require(raw['primary_score'] is not None and not raw.get('parse_failed'), 'missing score')
        require(name != 'rhs' or len(turns) == 50, 'RHS incomplete')
        if name == 'hanabi' and raw['auxiliary_metrics']['life_exhausted']:
            require(raw['primary_score'] == 0, 'life exhaustion must score zero')
        return dict(scenario=job.scenario, game=name, seat=seat, arm='checked',
                    opening=task.opening_sha256, pair=task.pair_key, score=raw['primary_score'],
                    termination=raw['termination_reason'], turns=turns, auxiliary=raw['auxiliary_metrics'])
