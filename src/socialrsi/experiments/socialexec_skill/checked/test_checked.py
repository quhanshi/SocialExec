"""Offline tests. Guest policies are never evaluated in the host interpreter."""
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from socialrsi.experiments.socialexec_loop import ledger, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, sha
from socialrsi.experiments.socialexec_study import games
from . import batch, dry, runtime


class Contract(unittest.TestCase):
    def test_budget_and_panel(self):
        for amount in ('0.099', '6', '5.000001', 'NaN', 'Infinity', 'garbage', None):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                batch.budget(amount)
        self.assertEqual(batch.budget('3'), 3_000_000_000)
        self.assertEqual(batch.budget('5'), 5_000_000_000)
        self.assertEqual(batch.manifest(12, True, batch.budget('5'))['cap'], 5_000_000_000)
        with self.assertRaises(RuntimeError):
            batch.manifest(1, False, 5_000_000_001)
        self.assertEqual(batch.budget('.10'), ledger.RESERVE)
        with self.assertRaises(RuntimeError):
            list(batch.panel(13))
        self.assertEqual(len(list(batch.panel())), 36)
        spec = batch.manifest(2, True, batch.budget('0.50'))
        self.assertEqual(len(spec['order']), 12)
        self.assertEqual(spec['order'][:4], ['BD01', 'VD01', 'VD05', 'BD05'])
        self.assertIn('guest/public_checks.py', spec['code'])
        self.assertIn('guest/public_cases.py', spec['code'])
        self.assertEqual(len(spec['workspaces']), 6)
        self.assertNotIn('or "install" with code string', runtime.INSTRUCTION)
        self.assertNotIn('or "install" with tested', prompt.INSTRUCTION)
        for phrase in ('hanabi', 'fireworks', 'hider', 'chips', 'discard', 'propose', 'opponent_choice'):
            self.assertNotIn(phrase, runtime.GUIDE.lower())

    def test_no_automatic_billing(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ledger, 'Meter') as meter:
            root = Path(folder)
            for filename in ('PAUSE', 'CLOSED'):
                marker = root/filename
                marker.touch()
                with self.assertRaises(RuntimeError):
                    batch.run(root, 1, True, batch.budget('1'))
                marker.unlink()
            with closing(ledger.open_db(root)) as db:
                ledger.pin(db, 'design', {'protocol': 'different'})
            with patch.object(plan, 'check_images'), self.assertRaisesRegex(RuntimeError, 'resume mismatch'):
                batch.run(root, 1, True, batch.budget('1'))
            meter.assert_not_called()

    def test_unchanged_start_and_guest_isolation(self):
        for _, job in batch.panel(1):
            base = runtime.workspace.checkout(job.data)
            seat = runtime.checkout(job.data)
            self.assertEqual(base['loop_seat.py'], seat['parent_seat.py'])
            self.assertEqual(base['strategy.py'], seat['strategy.py'])
            for key in base.keys() - {'loop_seat.py'}:
                self.assertEqual(base[key], seat[key])
            self.assertEqual(set(seat)-set(base), {'parent_seat.py', 'public_checks.py', 'public_cases.py'})
            self.assertNotIn('regression.py', seat)


@unittest.skipUnless(os.environ.get('LOOP_DOCKER_TESTS') == '1', 'requires offline Docker images')
class Guest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plan.check_images()
        cls.jobs = {j.data.benchmark: j for _, j in batch.panel(1)}

    def open_seat(self, game):
        task = self.jobs[game].data
        board, state = self.enterContext(games.opening(task))
        ws = self.enterContext(runtime.Workspace(task))
        obs = prompt.observation(board, state, task.evaluated_seat, 1)
        review = ws.send('begin', obs)
        ws.verify(review)
        return ws, obs, review

    def test_hanabi_warning_is_not_an_action_ban(self):
        ws, obs, review = self.open_seat('hanabi')
        src = dry.BAD['hanabi']
        out = ws.send('answer', dict(edit='install', code=src, move='run', auto=True, note='blocked'))
        r = out['tested']
        self.assertTrue(out['request'])
        self.assertEqual(r['status'], 'warning')
        self.assertEqual(r['total'], 146)
        self.assertEqual(r['exit'], 1)
        self.assertEqual(r['counts']['warning'], 19)
        self.assertEqual(r['examples']['warning']['input'], dict(color='G', progress=2, rank=4, slot=2))
        u = json.loads(runtime.messages(ws, obs, review, 1, None, r, src)[1]['content'])
        self.assertEqual(u['note'], '')
        self.assertEqual(u['pytest'], r)
        self.assertEqual(u['draft_code'], src)
        self.assertEqual(u['active_rule'], 'base')
        self.assertIsNone(u['previous_rule'])
        for key in ('true_hand', 'q_truth', 'own_hand', 'opponent_goal', 'seed'):
            with self.assertRaises(RuntimeError):
                runtime.messages(ws, obs, review, 1, None, {**r, key: 1}, src)
        decision = dict(edit='install', tested=r['ticket'], move='run', auto=True)
        self.assertIn('rejected', ws.send('answer', decision))
        self.assertIn('rejected', ws.send('answer', dict(decision, accept_warning=1)))
        result = ws.send('answer', dict(decision, accept_warning=True))
        ws.verify(result, dict(code=src))
        self.assertTrue(result['program'])
        self.assertEqual(result['note'], '')
        self.assertEqual(result['move'], r['preview']['move'])

    def test_illegal_ct_and_uncovered(self):
        ws, obs, review = self.open_seat('ct')
        for code in (dry.BAD['ct'], 'def decide(x): return {"move":{"action":"propose","offer":[0,0,0,0,3]}}',
                     'def decide(x): return {"move":{"action":"propose","offer":[-1,0,0,0,1]}}',
                     'def decide(x): return {"move":{"action":"propose","offer":[1,1]}}'):
            r = ws.send('answer', dict(edit='test', code=code))['tested']
            self.assertEqual(r['status'], 'failed')
            self.assertNotIn('ticket', r)
        code = 'def decide(x): return None'
        r = ws.send('answer', dict(edit='test', code=code))['tested']
        self.assertEqual(r['status'], 'uncovered')
        self.assertEqual(r['counts'], {'defer': 3})
        self.assertEqual(r['coverage']['explicit_moves'], 0)
        manual = ws.send('answer', dict(move={'action': 'withdraw'}, auto=False))
        ws.verify(manual)
        self.assertFalse(manual['changed'])
        self.assertEqual(manual['version'], 'base')
        self.assertFalse(manual['program'])

    def test_runtime_error_rejection_and_no_implicit_action(self):
        ws, obs, review = self.open_seat('rhs')
        for code, status in (
                ('def decide(x): import os', 'invalid'), ('def decide(x): return x[', 'invalid'),
                ('def decide(x): return {"p":True}', 'failed'), ('def decide(x): return {"p":1.1}', 'failed'),
                ('def decide(x): return {"review":1}', 'failed'),
                ('def decide(x): return {"p":x["history"][-1]["opponent_choice"]}', 'failed'),
                (dry.BAD['rhs'], 'failed')):
            r = ws.send('answer', dict(edit='test', code=code))['tested']
            self.assertEqual(r['status'], status)
            self.assertNotIn('ticket', r)
        def invalid(s, t, trial, msgs):
            return dump(dict(edit='test', code=dry.GOOD))
        with self.assertRaises(runtime.NoDecision) as exc:
            runtime.decide(self.jobs['rhs'], ws, obs, review, invalid)
        self.assertEqual(len(exc.exception.attempts), 3)
        self.assertIn('issue', exc.exception.attempts[-1])
        self.assertEqual(ws.send('answer', dict(move='run', auto=True))['version'], 'base')

    def test_pause_between_test_and_authorization_resume_replay_seal(self):
        """The client and wallet are fully local fakes. No account file is read."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        pause = root/'PAUSE'
        posts = []
        def wallet(account):
            return Decimal('20') - len(posts)*Decimal('0.00106')
        def fake_post(url, *, content, headers):
            msgs = json.loads(content)['messages']
            u = json.loads(msgs[1]['content'])
            t, trial = u['state']['round'], 3-u['replies_left']
            key = 'V'+self.jobs[u['game']].scenario
            answer = dry.mock(key, t, trial, msgs)
            posts.append((key, t, trial))
            if len(posts) == 1:
                pause.touch()
            body = dict(model=plan.MODEL, usage=dict(prompt_tokens=32, completion_tokens=32, cost=.001),
                        choices=[dict(finish_reason='stop', message=dict(content=answer))])
            return SimpleNamespace(status_code=200, content=dump(body))
        self.enterContext(patch.object(ledger, 'safe_account', return_value=SimpleNamespace(api_key='unit-only')))
        self.enterContext(patch.object(ledger, 'balance', side_effect=wallet))
        client = self.enterContext(patch.object(ledger.httpx, 'Client'))
        client.return_value.post.side_effect = fake_post
        self.enterContext(patch.object(ledger, 'log'))
        self.enterContext(patch.object(batch.study, 'log'))
        before = ledger.CAP
        cap = batch.budget('.50')
        with self.assertRaises(ledger.Halt):
            batch.run(root, 1, False, cap)
        self.assertEqual(ledger.CAP, before)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1:], (1,0))
        pause.unlink()
        with self.assertRaisesRegex(RuntimeError, 'resume mismatch'):
            batch.run(root, 1, False, cap+1)
        self.assertEqual(len(posts), 1)
        batch.run(root, 1, False, cap)
        self.assertEqual(len(posts), len(set(posts)), 'duplicate paid reply on resume')
        with closing(ledger.open_db(root, True)) as db:
            s = batch.summary(db)
            self.assertEqual(s['states'], dict(ok=len(posts)))
            self.assertEqual(s['pytest_completed_paths']['retested_pass_and_installed'], 3)
            self.assertEqual(s['done'], dict(ct=1, rhs=1, hanabi=1))
            self.assertLessEqual(s['peak_guard'], .50)
        prior = len(posts)
        client.return_value.post.side_effect = AssertionError('offline operation contacted gateway')
        batch.replay(root)
        batch.seal(root)
        self.assertEqual(len(posts), prior)
        self.assertTrue((root/'CLOSED').is_file())
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            batch.run(root, 1, False, cap)

    def test_retest_ticket_handoff_and_swap(self):
        ws = self.enterContext(runtime.Workspace(self.jobs['rhs'].data))
        h = []
        def begin():
            t = len(h)+1
            state = dict(seat='seeker', people=['seeker','hider'], role='seeker', round=t, round_no=t,
                         max_rounds=50, cumulative_payoff=sum(r['my_payoff'] for r in h), round_history=h)
            result = ws.send('begin', dict(state=state, history=h))
            ws.verify(result)
            return result
        def settle(result):
            action = result['move']['action']
            h.append(dict(round=len(h)+1, my_choice=action, opponent_choice=1, my_payoff=1 if action else -1))
            return ws.send('settle', h[-1:])
        def test(code):
            return ws.send('answer', dict(edit='test', code=code))['tested']
        def install(ticket):
            return ws.send('answer', dict(edit='install', tested=ticket, move='run', auto=True))
        def snapshot():
            return ws.run("print(json.dumps([seat.turn,seat.auto,seat.note,seat.memory,seat.prefix,"
                          "seat.watch.receipt(),seat.watch.pending,seat.pending,"
                          "open('policies.json').read()],sort_keys=True))")
        self.assertEqual(begin()['reasons'], ['start'])
        first = "def decide(x): return {'move':{'action':0},'p':0.1}"
        second = "def decide(x): return {'p':0.5}"
        before = snapshot()
        self.assertIn('rejected', install('fiction'))
        ticket = test(first)['ticket']
        self.assertNotIn('ticket', test(dry.BAD['rhs']))
        self.assertIn('rejected', install(ticket))
        valid = test(first)
        self.assertNotEqual(ticket, valid['ticket'])
        self.assertEqual(snapshot(), before)
        committed = install(valid['ticket'])
        ws.verify(committed, dict(code=first))
        self.assertTrue(settle(committed)['paired'])
        self.assertEqual(settle(begin())['streak'], 2)
        self.assertEqual(begin()['reasons'], ['two_misses'])
        self.assertIn('rejected', install(valid['ticket']))
        before = snapshot()
        r = test(second)
        self.assertEqual(r['coverage']['explicit_moves'], 0)
        self.assertEqual(r['coverage']['forecast_only'], 10)
        self.assertEqual(snapshot(), before)
        v2 = install(r['ticket'])
        ws.verify(v2, dict(code=second))
        self.assertEqual(v2['backup'], sha(first))
        self.assertEqual(settle(v2)['previous'], .1)
        for _ in range(7):
            settle(begin())
        review = begin()
        self.assertEqual(review['reasons'], ['eight_auto'])
        self.assertEqual(review['audit']['active']['n'], 8)
        before = snapshot()
        test(dry.GOOD)
        self.assertEqual(snapshot(), before)
        back = ws.send('answer', dict(edit='back', move={'action':1}, auto=False))
        ws.verify(back, {})
        self.assertEqual((back['version'], back['backup']), (sha(first), sha(second)))
        settle(back)
        self.assertEqual(begin()['reasons'], ['manual'])
        reset = ws.send('answer', dict(edit='reset', move='run', auto=True))
        ws.verify(reset, {})
        self.assertEqual((reset['version'], reset['backup']), ('base', sha(first)))


if __name__ == '__main__':
    unittest.main()
