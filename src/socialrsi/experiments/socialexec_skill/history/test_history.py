"""Contract tests. All policy execution (including synthetic fixtures) stays in offline Docker."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, sha
from socialrsi.experiments.socialexec_skill.checked import runtime as checked
from socialrsi.experiments.socialexec_study import games
from . import batch, dry, runtime, report


class Contract(unittest.TestCase):
    def test_budget_and_pinning(self):
        for value in ("0.09", "3.000000001", "4", "NaN", "Infinity"):
            with self.assertRaises(ValueError):
                batch.budget(value)
        cap = batch.budget("3")
        spec = batch.manifest(12, "all", cap)
        self.assertEqual(spec["workers"], 16)
        self.assertEqual(len(spec["workspaces"]), 36)
        self.assertEqual(len(spec["order"]), 72)
        self.assertEqual(spec["order"][:4], ["VD01", "HD01", "HD05", "VD05"])
        self.assertIn("guest/policy_replay.py", spec["code"])
        self.assertEqual(len(list(batch.panel(3, "rhs"))), 3)
        with self.assertRaises(RuntimeError):
            batch.manifest(1, "all", cap+1)
        with tempfile.TemporaryDirectory() as tmp, patch.object(plan, "check_images"), patch.object(ledger, "Meter") as m:
            root = Path(tmp)
            with closing(ledger.open_db(root)) as db:
                ledger.pin(db, "design", spec)
            with self.assertRaisesRegex(RuntimeError, "resume mismatch"):
                batch.run(root, 12, "rhs", cap)
            for name in ("PAUSE", "CLOSED"):
                f = root / name
                f.touch()
                with self.assertRaisesRegex(RuntimeError, "closed or paused"):
                    batch.run(root, 12, "all", cap)
                f.unlink()
            m.assert_not_called()

    def test_frozen_program(self):
        for _, job in batch.panel(1):
            original = checked.checkout(job.data)
            new = runtime.checkout(job.data)
            for k, data in original.items():
                self.assertEqual(data, new[k if k != "loop_seat.py" else "checked_seat.py"])
        for term in ("rhs", "hanabi", "seeker", "hider", "offer", "fireworks"):
            self.assertNotIn(term, runtime.GUIDE.lower())

    def test_no_counterfactual_or_private_fields(self):
        zero = dict(old=0, new=0)
        r = dict(turns=1, action_pairs=1, different=1, score_pairs=0, forecast_pairs=0,
                 net=None, wins_on_changes=None, brier=None, invalid=zero, review=zero, delegate=zero)
        for g in ("ct", "hanabi"):
            runtime.validate(g, dict(all=r, last8=r), 1)
            for bad in (dict(score_pairs=1), dict(forecast_pairs=1), dict(net=zero), dict(seed=1),
                        dict(brier=dict(old=1, new=1)), dict(delegate=dict(old=0, new="text"))):
                with self.assertRaises(RuntimeError):
                    runtime.validate(g, dict(all={**r, **bad}, last8={**r, **bad}), 1)
        with self.assertRaises(RuntimeError):
            runtime.validate("rhs", dict(all=r,last8=r), 1)

    def test_shared_control_cannot_diverge_early(self):
        row = dict(arm="V", scenario="D09", game="rhs", pair="a", opening="b", fork=None, wire=[])
        batch.check_pair(row, dict(row, arm="H"))
        with self.assertRaises(RuntimeError):
            batch.check_pair(row, dict(row, arm="H", payload={}))
        with self.assertRaises(RuntimeError):
            batch.check_pair(row, dict(row, arm="H", fork=[1,1]))


@unittest.skipUnless(os.getenv("LOOP_DOCKER_TESTS") == "1", "offline Docker required")
class Guest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plan.check_images()

    def test_history_prefix_rotation_and_ticket(self):
        job = next(batch.panel(1, "rhs"))[1]
        seat = job.data.evaluated_seat
        with games.opening(job.data) as (game, state), runtime.Workspace(job.data) as ws:
            ys = []
            for t in range(1, 13):
                obs = prompt.observation(game, state, seat, t)
                review = ws.send("begin", obs)
                ws.verify(review)
                self.assertTrue(review["request"])
                reply = dict(move="run", auto=False)
                if t in (1, 11):
                    code = """def decide(x):
    h = x["history"]
    if len(h) != x["state"]["round"]-1 or "q_truth" in x["state"] or "y" in x:
        return {"move":{"action":10}}
    h.append(1)
    return {"move":{"action":%s}, "p":0.3}
""" % (0 if t == 1 else 1)
                    first = ws.send("answer", dict(edit="test", code=code))
                    earlier = first["tested"]["ticket"]
                    second = ws.send("answer", dict(edit="test", code=code))
                    self.assertEqual(first["replay"], second["replay"])
                    self.assertIn("rejected", ws.send("answer", dict(reply, edit="install", tested=earlier)))
                    r = second["replay"]
                    self.assertEqual(r["all"]["turns"], t-1)
                    if t == 1:
                        self.assertIsNone(r["all"]["net"])
                        self.assertIsNone(r["all"]["brier"])
                    else:
                        for w, partial in (("all", ys), ("last8", ys[-8:])):
                            net = sum(1 if (y == 1) == (seat == "seeker") else -1 for y in partial)
                            self.assertEqual(r[w]["net"], dict(old=-net, new=net))
                            self.assertEqual(r[w]["different"], len(partial))
                            self.assertEqual(r[w]["forecast_pairs"], len(partial))
                        self.assertEqual(review["followup"]["all"]["turns"], 10)
                    reply.update(edit="install", tested=second["tested"]["ticket"])
                    result = ws.send("answer", reply)
                    ws.verify(result, dict(reply, code=code))
                elif t == 12:
                    self.assertEqual(review["followup"]["all"]["turns"], 1)
                    self.assertEqual(review["followup"]["all"]["different"], 1)
                    for line, field in (("return 1/0", "invalid"), ('return {"review":True}', "review")):
                        code = "def decide(x):\n    if len(x['history'])==3: "+line+"\n    return None"
                        test = ws.send("answer", dict(edit="test", code=code))
                        self.assertEqual(test["replay"]["all"][field]["new"], 1)
                        self.assertEqual(test["replay"]["all"]["action_pairs"], 10)
                        self.assertEqual(test["replay"]["all"]["delegate"]["new"], 10)
                    ticket = test["tested"]["ticket"]
                    bad = ws.send("answer", dict(edit="test", code="def decide(x): return 3"))
                    self.assertNotIn("replay", bad)
                    self.assertIn("rejected", ws.send("answer", dict(reply, edit="install", tested=ticket)))
                    result = ws.send("answer", dict(reply, edit="back"))
                    ws.verify(result, {})
                else:
                    result = ws.send("answer", reply)
                    ws.verify(result)
                games.advance(game, state, seat, result["move"])
                settled = ws.send("settle", game.workspace_moves(state,seat)[len(obs["history"]):])
                ys.append(settled["y"])
            self.assertEqual(settled["followup"]["all"]["turns"], 1)
            self.assertEqual(len(ws.run("print(json.dumps([x['state']['round'] for x,m,y in seat.frames]))")), 12)

    def test_watch_without_control_then_promote_and_drop(self):
        zero = 'def decide(x): return {"move":{"action":0},"p":.5}'
        one = 'def decide(x): return {"move":{"action":1},"p":.9}'
        ticket = []

        def policy(key, t, i, msgs):
            u = json.loads(msgs[1]["content"])
            self.assertEqual("shadow_rule" in u, t in (10,13))
            if t in (1, 2, 12):
                if i == 0:
                    return dump(dict(edit="test", code=zero if t == 1 else one))
                self.assertIn('"edit":"shadow"', msgs[0]["content"])
                test = u["pytest"]["ticket"]
                if t == 2:
                    ticket.append(test)
                    if i == 1:
                        # An invalid move must not start observation or invalidate the tested draft.
                        return dump(dict(edit="shadow", tested=test, move={"action":9}, auto=True))
                return dump(dict(edit="install" if t == 1 else "shadow", tested=test, move="run", auto=t==2))
            if t == 10:
                self.assertEqual(u["shadow_rule"], one)
                self.assertEqual(u["active_rule"], zero)
                self.assertEqual(u["previous_rule"], "base")
                self.assertEqual(u["shadow"]["all"]["different"], 8)
                self.assertEqual(u["followup"]["all"]["turns"], 9)
                self.assertEqual(u["reasons"], ["eight_auto"])
                if i == 0:
                    return dump(dict(edit="install", tested=ticket[0], move="run", auto=True))
                if i == 1:
                    self.assertIn("retry", u)
                    return dump(dict(edit="test", code=u["shadow_rule"]))
                self.assertNotEqual(u["pytest"]["ticket"], ticket[0])
                return dump(dict(edit="install", tested=u["pytest"]["ticket"], move="run", auto=False))
            if t == 11:
                self.assertEqual(u["previous_rule"], zero)
                return dump(dict(edit="back", move="run", auto=False))
            if t == 13:
                self.assertEqual(u["shadow"]["all"]["turns"], 1)
                return dump(dict(edit="drop", move="run", auto=False))
            return dump(dict(move="run", auto=True))

        job = next(batch.panel(1,"rhs"))[1]
        row = batch.exercise("H", "H", job, policy)
        turns = row["payload"]["turns"]
        self.assertEqual([t["move"]["action"] for t in turns[:14]], [0]*9+[1]+[0]*4)
        for t in turns[1:9]:
            self.assertEqual(t["shadow_prediction"]["output"]["move"]["action"], 1)
            self.assertEqual(t["backup"], "base")
            self.assertFalse(t["changed"])
        self.assertEqual([d["next_turns"] for d in report.tests(row) if d["tracked"]], [8,1])
        self.assertNotIn("shadow_prediction", turns[12])
        self.assertEqual(turns[12]["backup"], sha(one))

    def test_sequential_game_observed_action_only(self):
        with runtime.Workspace(next(batch.panel(1, "ct"))[1].data) as ws:
            result = ws.run("""
from policy_replay import compare, summarize
def sample(g, m, o, a, y):
    return summarize([compare({'game':g}, m, y, {'move':o,'status':'rule','p':.2},
                              {'move':a,'status':'rule','p':.8})])
p = {'action':'propose','offer':[1,0,0,0,1]}
q = {'action':'propose','offer':[0,1,0,0,1]}
h = {'action_type':'PLAY','card_index':0}
k = {'action_type':'PLAY','card_index':1}
print(json.dumps([sample('ct',p,p,p,1), sample('ct',p,p,q,0), sample('ct',p,q,q,0),
                  sample('hanabi',h,h,k,0), sample('hanabi',h,h,h,None), sample('hanabi',k,k,k,1)]))""")
            self.assertEqual([r["forecast_pairs"] for r in result], [1,0,0,0,0,1])
            self.assertEqual([r["different"] for r in result], [0,1,0,1,0,0])
            self.assertTrue(all(r["net"] is None and r["wins_on_changes"] is None for r in result))

    def test_paid_path_with_local_replies_resume_and_proof(self):
        class LocalMeter:
            def __init__(self, root, db, spec):
                self.lock = threading.Condition(threading.RLock())
                self.stop, self.db, self.client = None, db, self

            def ask(self, key, t, i, msgs):
                body = gateway.wire(msgs, i)
                answer = dry.scripted(key, t, i, msgs)
                self.db.execute("INSERT INTO req(scenario,turn,trial,sig,body,state,answer,"
                                "reserved,usd,reason) VALUES (?,?,?,?,?,'ok',?,0,'0',0)",
                                (key, t, i, sha(body), body, answer))
                return answer

            def close(self):
                pass

            def refresh(self):
                pass

        with tempfile.TemporaryDirectory() as tmp, patch.object(ledger, "Meter", LocalMeter):
            root = Path(tmp)
            batch.run(root, 1, "rhs", batch.budget("3"))
            with closing(ledger.open_db(root)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM req WHERE turn=1").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM req WHERE turn=2 AND trial=2").fetchone()[0], 2)
                saved = db.execute("SELECT payload FROM done WHERE scenario='HD09'").fetchone()[0]
                db.execute("DELETE FROM done WHERE scenario='HD09'")
                db.execute("DELETE FROM req WHERE scenario='HD09'")
            batch.run(root, 1, "rhs", batch.budget("3"))
            batch.replay(root)
            with closing(ledger.open_db(root, True)) as db:
                self.assertEqual(db.execute("SELECT payload FROM done WHERE scenario='HD09'").fetchone()[0], saved)
                self.assertEqual(batch.proof_for(root, db)["task"], "rhs")
            r = report.run(root)
            self.assertEqual(r["drafts_on_completed_paths"]["H"]["first_adopted"], 1)
            self.assertEqual(r["games"]["rhs"]["shown"]["ties"], 1)
            with patch.object(ledger, "Meter") as meter:
                batch.run(root, 1, "rhs", batch.budget("3"))
                meter.assert_not_called()
