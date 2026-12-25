"""Local invariants and opt-in native sandbox exercises. No live model access."""
import json
import os
import sys
import unittest
from unittest.mock import patch
from .plan import HERE, jobs, dump, check_images
from .prompt import public_only
from .rollout import episode
from .workspace import Workspace

# Watch and event modules are pure. No model-authored function is imported on the host.
with patch.object(sys, "path", [str(HERE / "guest"), *sys.path]):
    from loop_watch import Watch
    from loop_events import applicable, outcome


def policy(p, move=None):
    return dict(p=p, move=move or {"action":0}, status="base")


class WatchTests(unittest.TestCase):
    def test_trigger_and_rearm(self):
        w = Watch("rhs")
        for i in range(8):
            w.commit(i+1, policy(.1 if i >= 6 else .9), policy(.99), {"action":1}, True)
            row = w.settle([{"opponent_choice":1}])
            self.assertEqual(w.due(), ["two_misses","eight_auto"] if i==7 else [])
            self.assertEqual(row["automatic"], i+1)
        self.assertEqual(w.receipt()["active"]["n"], 8)
        self.assertEqual(w.receipt()["previous"]["hits"], 8)
        w.start_window()
        self.assertEqual(w.due(), [])
        w.start_window(True)
        self.assertIsNone(w.receipt()["previous"])

    def test_missing_tie_manual_break_and_early_trigger(self):
        w = Watch("rhs")
        for t,(a,y,auto) in enumerate([(.1,1,True),(.5,1,True),(.1,1,True),(.1,None,True),
                                       (.1,1,True),(.1,1,False),(.1,1,True),(.1,1,True)],1):
            w.commit(t,policy(a),policy(.99),{"action":0},auto)
            w.settle([{"opponent_choice":y}] if y is not None else [])
            self.assertEqual(w.due(), ["two_misses"] if t==8 else [])

    def test_applicability(self):
        x = {"action":"propose","offer":[2,0,2,1,2]}
        y = {"action":"propose","offer":[1,1,2,1,2]}
        self.assertFalse(applicable("ct",x,y))
        self.assertFalse(applicable("ct",{"action":"accept"},{"action":"accept"}))
        self.assertIsNone(outcome("ct",[x]))
        self.assertEqual(outcome("ct",[x,{"action":"accept"}]),1)
        w = Watch("ct")
        w.commit(1,policy(.8,x),policy(.9,y),x,True)
        self.assertFalse(w.settle([x,{"action":"propose"}])["paired"])
        self.assertIsNone(w.receipt()["active"])
        h = {"action_type":"DISCARD","card_index":2}
        w = Watch("hanabi")
        w.commit(1,policy(.8,h),policy(.1,{**h,"card_index":1}),h,True)
        row=w.settle([{"move":h},{"move":{"action_type":"PLAY"}}])
        self.assertEqual(row["y"],1)
        self.assertIsNone(row["previous"])
        self.assertIsNone(outcome("hanabi",[{"move":h}]))

    def test_public_gate(self):
        for k in ("q_truth","offline_truth","own_hand","partner_id","opponent_goal","environment_seed"):
            with self.assertRaises(RuntimeError):
                public_only({"history":[{k:1}]})


@unittest.skipUnless(os.environ.get("LOOP_DOCKER_TESTS")=="1","requires installed Docker images")
class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_images()
        cls.panel=jobs()

    def test_sandboxed_versions(self):
        task=next(j.data for j in self.panel if j.scenario=="D09")
        history=[]
        with Workspace(task,False) as ws:
            def begin():
                t=len(history)+1
                c=dict(seat="seeker",role="seeker",round=t,round_no=t,max_rounds=50,
                       cumulative_payoff=0,people=["seeker","hider"],round_history=history)
                result=ws.send("begin",dict(state=c,history=history))
                ws.verify(result)
                return result

            def answer(**kw):
                r=ws.send("answer",kw)
                if not r.get("rejected"):
                    ws.verify(r,kw)
                return r

            def finish(res,opp=1):
                h=dict(round=len(history)+1,my_choice=res["move"]["action"],opponent_choice=opp,my_payoff=1)
                history.append(h)
                return ws.send("settle",[h])

            self.assertEqual(begin()["reasons"],["start"])
            self.assertIn("rejected",answer(move="run",auto=True,edit="back"))
            for bad in ("def decide(x):\n import os", "def decide(x): return {'p':2}",
                        "def decide(x): return {'move':{'action':3}}"):
                self.assertIn("rejected",answer(move="run",auto=True,edit="install",code=bad))
            res=answer(move="run",auto=True,edit="install",
                       code="def decide(x): return {'move':{'action':0},'p':0.1}")
            self.assertEqual(res["backup"],"base")
            self.assertEqual(res["move"],{"action":0})
            self.assertTrue(finish(res)["paired"])
            self.assertEqual(finish(begin())["streak"],2)
            r=begin()
            self.assertEqual(r["reasons"],["two_misses"])
            self.assertEqual(r["audit"]["active"]["n"],2)
            self.assertEqual(r["audit"]["active"]["brier"],.81)
            manual=answer(move={"action":1},auto=False,edit="back")
            self.assertEqual(manual["version"],"base")
            self.assertEqual(manual["backup"],res["version"])
            self.assertFalse(manual["program"])
            finish(manual)
            self.assertEqual(begin()["reasons"],["manual"])
            r=answer(move="run",auto=True,edit="install",code="def decide(x): return {'p':0.5}")
            self.assertTrue(r["program"])
            finish(r)
            for _ in range(7):
                finish(begin())
            self.assertEqual(begin()["reasons"],["eight_auto"])
            r=answer(move={"action":1},auto=True,edit="install",
                     code="def decide(x): return {'review':True}")
            finish(r)
            self.assertEqual(begin()["reasons"],["review"])
            finish(answer(move="run",auto=True,edit="reset"))
            self.assertEqual(ws.active,"")

    def test_real_three(self):
        # Independent environments and fresh Docker workspaces. A transparent edit forces both slots.
        for j in self.panel[:3]:
            def respond(scenario, turn, trial, msgs):
                self.assertEqual(trial,0)
                obj=json.loads(msgs[1]["content"])
                self.assertNotIn("opening",obj)
                self.assertNotIn("partner",obj)
                if turn==1:
                    return dump(dict(move="run",auto=True,edit="install",
                                     code="def decide(x):\n return x['base']"))
                if obj["previous"] is not None:
                    return dump(dict(move="run",auto=True,edit="back"))
                return dump(dict(move="run",auto=True))
            direct=episode(j)
            row=episode(j,respond)
            self.assertEqual(row["score"],direct["score"])
            self.assertEqual([t["move"] for t in row["turns"]],[t["move"] for t in direct["turns"]])
            self.assertTrue(row["turns"][0]["changed"])
            self.assertTrue(all(t["previous"] is not None for t in row["turns"]))
            self.assertTrue(all(t["settled"]["paired"] for t in row["turns"] if t["settled"]["y"] is not None))


class BillingTests(unittest.TestCase):
    def test_exact_cache_and_limits(self):
        from tempfile import TemporaryDirectory
        from decimal import Decimal
        from pathlib import Path
        from types import SimpleNamespace
        from contextlib import closing
        from . import ledger as l
        from .gateway import MODEL, wire, decode, RESERVE, CAP, guarded
        msgs=[dict(role="system",content="synthetic"),dict(role="user",content="test")]
        with TemporaryDirectory() as folder, closing(l.open_db(Path(folder))) as db:
            payload={"model":MODEL,"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}],
                     "usage":{"prompt_tokens":20,"completion_tokens":12,"total_tokens":32,"cost":"0.001"}}
            mock=SimpleNamespace(status_code=200,content=dump(payload).encode())
            fake=SimpleNamespace(api_key="test-no-provider-access")
            with patch.object(l,"safe_account",return_value=fake), patch.object(l,"balance",return_value=Decimal(10)), \
                    patch.object(l.httpx,"Client") as cc:
                cc.return_value.post.return_value=mock
                m=l.Meter(Path(folder),db,{"test":True})
                self.assertEqual(m.ask("dev",1,0,msgs),"{}")
                self.assertEqual(m.ask("dev",1,0,msgs),"{}")
                self.assertEqual(l.offline(db)("dev",1,0,msgs),"{}")
                self.assertEqual(cc.return_value.post.call_count,1)
                self.assertEqual(m.held,guarded(1_000_000))
                self.assertEqual(l.status(db)["peak_guard"],RESERVE/10**9)
                with self.assertRaises(RuntimeError):
                    m.ask("dev",1,0,[msgs[0],dict(role="user",content="changed")])
                m.held=CAP-RESERVE+1
                with self.assertRaises(l.Halt):
                    m.ask("dev",2,0,msgs)
                self.assertEqual(cc.return_value.post.call_count,1)
                with self.assertRaises(RuntimeError):
                    wire([msgs[0],dict(role="user",content="z"*30000)],0)
                payload["model"]="another-route"
                mock.content=dump(payload).encode()
                self.assertEqual(decode(mock,None)["state"],"unverified")

    def test_unknown_is_blocking(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from contextlib import closing
        from . import ledger as l
        from .plan import sha
        with TemporaryDirectory() as folder, closing(l.open_db(Path(folder))) as db:
            db.execute("INSERT INTO req(scenario,turn,trial,state,body,sig) VALUES(?,?,?,'held',?,?)",
                       ("dev",1,0,"a",sha("a")))
            with self.assertRaises(l.Halt):
                l.lookup(db,("dev",1,0),"a")


if __name__ == "__main__":
    unittest.main()
