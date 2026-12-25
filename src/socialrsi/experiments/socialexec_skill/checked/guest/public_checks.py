"""Executed in a fresh Python child inside the same offline seat, never on the host."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
import json
import os
import sys

import pytest

from loop_edit import check, evaluate
from loop_events import valid
from public_cases import cases


def inspect_result(game, x, answer):
    """Check the proposal itself. A delegation to base is not a tested choice."""
    if answer is None:
        return 'defer', None
    if type(answer) is not dict or set(answer) - {'move', 'p', 'review'}:
        return 'error', 'return None or dict with move, p, review only'
    if 'p' in answer and (type(answer['p']) not in (int, float) or not 0 <= answer['p'] <= 1):
        return 'error', 'p must be a number in [0,1]'
    if type(answer.get('review', False)) is not bool:
        return 'error', 'review must be boolean'
    state = x['state']
    if 'move' in answer and not valid(game, state, answer['move']):
        return 'error', {'rhs': 'action must be integer 0 or 1',
                         'ct': 'check can_accept or the five integer offer bounds',
                         'hanabi': 'move absent from legal_moves'}[game]
    if answer.get('review'):
        return 'review', None
    if 'move' not in answer:
        return ('forecast' if 'p' in answer else 'defer'), None
    move = answer['move']
    if game != 'hanabi' or move['action_type'] != 'PLAY':
        return 'move', None
    card = state['own_card_knowledge'][move['card_index']]
    possible = [r == state['fireworks'][c] for c in card['plausible_colors']
                for r in card['plausible_ranks']]
    if possible and not any(possible):
        return 'warning', 'PLAY cannot succeed for any visible possibility (rank == progress required)'
    return ('certain_play' if possible and all(possible) else 'unknown_play'), None


def pytest_generate_tests(metafunc):
    metafunc.parametrize('index', range(len(SAMPLES)))


def test_rule(index):
    label, x = SAMPLES[index]
    answer = None
    try:
        # A candidate can change its local dict. Test against the original copy.
        answer = evaluate(SOURCE, json.loads(json.dumps(x)))
        kind, issue = inspect_result(GAME, x, answer)
    except Exception as exc:
        kind, issue = 'error', type(exc).__name__
        if isinstance(exc, KeyError) and exc.args and type(exc.args[0]) is str:
            issue += ' on ' + exc.args[0][:40]
    COUNTS[kind] += 1
    if issue:
        if kind not in EXAMPLES:
            item = dict(input=label, issue=issue)
            if type(answer) is dict:
                # No unrestricted object repr, traceback, or arbitrary nested output in receipts.
                got = {}
                move = answer.get('move')
                if type(move) is dict:
                    for field in ('action', 'action_type', 'card_index', 'offer'):
                        value = move.get(field)
                        if type(value) in (bool, int, str) and len(str(value)) <= 32:
                            got[field] = value
                        if field == 'offer' and type(value) is list and len(value) <= 6 and all(
                                type(v) is int and abs(v) <= 1000000 for v in value):
                            got[field] = value
                if got:
                    item['returned_move'] = got
                p = answer.get('p')
                if type(p) in (bool, int, float) and abs(p) <= 1000000:
                    item['returned_p'] = p
            EXAMPLES[kind] = item
        pytest.fail(issue, pytrace=False)
    if kind in ('defer', 'review'):
        pytest.skip('no executed override')


def main():
    global GAME, SOURCE, SAMPLES, COUNTS, EXAMPLES
    GAME, SOURCE = json.load(sys.stdin)
    try:
        check(SOURCE)
    except (SyntaxError, ValueError, TypeError, RecursionError, OverflowError) as exc:
        reason = type(exc).__name__
        if type(exc) is ValueError:
            reason += ': ' + str(exc)[:70]
        if isinstance(exc, SyntaxError):
            reason += ' at line ' + str(exc.lineno)
        print(json.dumps(dict(status='invalid', issue=reason, total=0)))
        return
    SAMPLES, COUNTS, EXAMPLES = list(cases(GAME)), Counter(), {}
    # No on-disk test cache, configuration discovery, external plugins or report text on the wire.
    with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
        rc = pytest.main([__file__, '-q', '-p', 'no:cacheprovider', '--noconftest',
                          '--tb=no', '--disable-warnings', '--capture=no'])
    expected = 1 if EXAMPLES else 0
    if not SAMPLES or sum(COUNTS.values()) != len(SAMPLES) or int(rc) != expected:
        raise RuntimeError('incomplete pytest run')
    status = 'failed' if COUNTS['error'] else 'warning' if COUNTS['warning'] else 'pass'
    if COUNTS['review'] + COUNTS['defer'] + COUNTS['unknown_play'] == len(SAMPLES):
        status = 'uncovered'
    coverage = dict(explicit_moves=sum(COUNTS[k] for k in ('move','certain_play','unknown_play','warning')),
                    forecast_only=COUNTS['forecast'])
    if GAME == 'hanabi':
        coverage['decidable_plays'] = COUNTS['certain_play'] + COUNTS['warning']
    print(json.dumps(dict(status=status, total=len(SAMPLES), counts=dict(COUNTS), examples=EXAMPLES,
                          coverage=coverage, pytest=pytest.__version__, exit=int(rc)), allow_nan=False))
