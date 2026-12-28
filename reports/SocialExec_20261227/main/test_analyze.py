"""Small, in-memory checks for the paired export. No gateway or simulator."""
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from unittest import TestCase
from unittest.mock import patch
import json

from reports.SocialExec_20261227.main import analyze, branches, metrics
from reports.SocialExec_20261227.main.audit import billing, commitments, model_intervals


def sample(opening, main, program=0, text=None):
    return dict(opening_sha256=opening, main=main, program=program, text=text,
                main_initial="a", program_initial="a")


class PairedTest(TestCase):
    def test_rhs_transfer_validates_original_free_answer_before_paying(self):
        from reports.SocialExec_20261227.main import judgment
        from unittest.mock import Mock
        key = "judgment/rhs/test/SelfReview/common/10/r0"
        msg = [{"role":"user","content":"visible history"}]
        ask = Mock(return_value="new")
        with TemporaryDirectory() as temp, patch.object(judgment.free,"FREE",Path(temp)):
            path = Path(temp)/"cache"/key/"10.json"
            path.parent.mkdir(parents=True)
            sig = judgment.sha(judgment.dump(judgment.free.body(msg)))
            path.write_text(json.dumps(dict(sig=sig,answer="saved")),encoding="utf8")
            self.assertEqual(judgment.transfer_reply(ask,key,10,msg),("saved","sybil"))
            with self.assertRaises(RuntimeError):
                judgment.transfer_reply(ask,key,10,[])
            ask.assert_not_called()
            self.assertEqual(judgment.transfer_reply(ask,key,12,msg),("new","judge"))
            ask.assert_called_once_with(key,12,msg)

    def test_transferred_rhs_uses_remaining_receipts_allocation(self):
        base = dict(usd="2",estimated="2",drop="12",peak_guard=4.39,protected=2.5,states={"ok":4})
        rows = [dict(site="judge",paid_quote_usd="2",requests=4)]
        self.assertTrue(next(billing(rows,{"judge":base}))["within_cap"])
        self.assertFalse(next(billing(rows,{"judge":dict(base,peak_guard=4.4)}))["within_cap"])

    def test_account_activity_is_separate_from_model_deltas(self):
        a = dict(label="a",t=1,requests=15,n=4,input=22,ni=2,output=45,no=2,
                 amount="3.75",usd="1.25",drop="2")
        b = dict(label="b",t=6,requests=18,n=7,input=35,ni=15,output=60,no=17,
                 amount="4",usd="1.5",drop="3")
        interval = next(model_intervals([a,b]))
        self.assertTrue(interval["model_matches"])
        self.assertEqual(interval["account_drop"],1)
        self.assertEqual(interval["provider_requests"],3)
        self.assertFalse(next(model_intervals([a,dict(b,no=18)]))["model_matches"])

    def test_service_repeat_changes_receipt_name_only(self):
        from types import SimpleNamespace
        from socialrsi.experiments.socialexec_main import batch
        row = batch.conditions()["C015"]
        def compare_agent(row, files, agent, **kw):
            session = SimpleNamespace(turn=1, limit=1, attempts=[], kind="decision", render=lambda: [])
            def accept(reply):
                session.result = reply
                return True
            session.accept = accept
            try:
                return agent.options, agent.rule, agent.harness.invoke(session)
            finally:
                agent.close()
        with patch.object(batch,"run",side_effect=compare_agent):
            base,repeat = [batch.episode(arm,"C015",row,lambda scenario,*_:scenario)
                           for arm in ("full","recheck")]
        self.assertEqual(base[:2],repeat[:2])
        self.assertEqual((base[2],repeat[2]),("full/C015/r0","recheck/C015/r0"))
        with patch.object(batch.plan,"check_images"):
            with self.assertRaises(RuntimeError):
                batch.schedule("text",{"C015":row},"pair",1)

    def test_wallet_drift_does_not_change_receipts_or_release_budget(self):
        rows = [dict(site="second",paid_quote_usd="1.2",requests=3)]
        def check(**overrides):
            base = dict(usd="1.2",estimated="1.2",drop="4.0",peak_guard=2.0,protected=1.5,states={"ok":3})
            return next(billing(rows,{"second":dict(base,**overrides)}))
        result = check()
        self.assertTrue(result["receipts_assigned"] and result["within_cap"])
        self.assertFalse(result["balance_matches"])
        self.assertEqual(str(result["difference"]),"2.8")
        self.assertTrue(check(drop="1.19999999")["balance_matches"])
        self.assertFalse(check(drop="30.01")["within_cap"])
        self.assertFalse(check(peak_guard=30.01)["within_cap"])
        self.assertFalse(check(states={"ok":4})["receipts_assigned"])

    def test_declined_edits_do_not_improve_the_installed_version(self):
        from reports.SocialExec_20261227.main import revision_probe as probe
        template = dict(game="rhs",opening="A",candidate="proposal",adopted=False)
        for window in ("prior","later"):
            template.update({window+"_"+key:v for key,v in dict(current_brier=.3,other_brier=.2,
                             eligible=3,errors=0,disagreements=1).items()})
        rows = [template,dict(template,adopted=True),dict(template,candidate=None)]
        summary = {r["group"]:r for r in probe.effects(rows) if r["period"]=="later"}
        self.assertAlmostEqual(summary["all_candidates"]["brier_delta"],-.1)
        self.assertAlmostEqual(summary["as_chosen"]["brier_delta"],-.1/3)
        self.assertEqual(summary["as_chosen"]["action_changes"],1)
        self.assertEqual(summary["rejected"]["conditions"],1)

    def test_fixed_reviews_have_no_label_or_future_moves(self):
        from reports.SocialExec_20261227.main import judgment as j
        paths,_ = j.dataset()
        for a,b in paths.values():
            k = a["matching_round"]-1
            memo = {j.sha(j.dump([a["role"],list(zip(a["focal"][:i],a["other"][:i]))])):.7
                    for i in range(k+1)}
            previous = {10:dict(p1=.2,changed=False,basis="visible choices")}
            x,y = [j.messages(j.rhs.visible(p,k,previous,True),memo) for p in (a,b)]
            self.assertEqual(x,y)
            data = json.loads(x[1]["content"])
            self.assertEqual(set(data), {"role","k","public","forecasts","check","program_p1","program_p_errors"})
            self.assertEqual((len(data["public"]),len(data["program_p1"])),(k,k+1))
            self.assertEqual([z["k"] for z in data["program_p_errors"]["differences"]],list(range(k-5,k+1)))
            del data["check"],data["program_p_errors"]
            naive = j.messages(j.rhs.visible(a,k,previous,False),memo)
            self.assertEqual(x[0],naive[0])
            self.assertEqual(data,json.loads(naive[1]["content"]))

    def test_fork_scores_skip_current_step_and_use_realized_actions(self):
        from reports.SocialExec_20261227.main import revision_probe as probe
        logged = []

        class Fake:
            def __init__(self, game, files, *, after_move):
                self.version = files["rules.py"]
                self.after_move = after_move
            def __enter__(self):
                return self
            def __exit__(self,*exc):
                pass
            def propose(self, initial, obs):
                return {"move":self.version}
            def forecast(self, initial, obs, move):
                logged.append((obs["state"],move,self.after_move))
                return int(self.version=="new")

        frames = [{"state":i} for i in range(3)]
        steps = [dict(turn=i+1,move="actual"+str(i),actual=int(i==2)) for i in range(3)]
        with patch.object(probe,"Policy",Fake):
            scores = probe.compare("rhs",{"rules.py":"old"},"new",frames,steps,1)
        self.assertEqual(logged, [(0,"actual0",False)]*2 + [(2,"actual2",False)]*2)
        self.assertEqual([scores[t]["disagreements"] for t in ("prior","later")], [1,1])
        self.assertEqual([scores[t]["other_brier"] for t in ("prior","later")], [1.,0.])

    def test_instruction_tokens_and_reasoning_are_not_added_twice(self):
        def turn(name, ni, no):
            return dict(key=name, input_tokens=ni, output_tokens=no, reasoning_in_output=no-1, score=2, requests=3)
        data = [turn("ct01", 10, 5), turn("ct02", 15, 5)]
        r = metrics.efficiency(data, {"ct01":turn("ct01", 20, 11)}, [turn("prep", 24, 9)])
        self.assertEqual((r["games"], r["saved_tokens"], r["marginal_token_crossover"]), (1, 16, 3))
        self.assertIsNone(metrics.efficiency(data, {"ct01":data[0]}, data)["marginal_token_crossover"])

    def test_plan_review_and_subsequent_goal_are_separate(self):
        plan = dict(trigger="a signal", cancel="no longer useful", deadline=2, goal_test={"field":"z"})
        a = dict(turn=1, due=[], reasons=["start"], auto=True, plan=plan, plan_results=[])
        b = dict(turn=2, due=[1], reasons=["manual","plan"], plan=None,
                 plan_results=[dict(id=1,status="declared",matched=True)])
        c = dict(turn=3, due=[], reasons=[], plan=None, plan_results=[],
                 plan_outcomes=[dict(id=1,goal_reached=False)])
        rec, = commitments("full","hanabi01",[a,b])
        self.assertEqual((rec["reviews"],rec["interrupted"],rec["goal_reached"]), (1,0,None))
        rec, = commitments("full","hanabi01",[a,b,c])
        self.assertEqual((rec["retired"],rec["observed_at"],rec["goal_reached"]), (2,3,False))

    def test_prefix_effects_include_later_offsets_and_skip_matching_moves(self):
        def trace(actions, outcome):
            return dict(score=outcome, termination="done", turns=[
                dict(turn=t, visible_sha=actions[:t-1], move=action, actual=None, feedback=action,
                     version="a", version_before="a", reasons=["manual"], proposal={"status": "ready"},
                     conflict=None, draft=action)
                for t, action in enumerate(actions, 1)])
        control = trace("000", 3)
        submitted = trace("101", 4)
        calls = []
        def branch(t, move):
            calls.append((t, move))
            return trace("100", 7) if t == 1 else submitted
        rows = branches.decompose(submitted, control, branch)
        self.assertEqual(calls, [(1, "1"), (3, "1")])
        self.assertEqual([r["delta"] for r in rows], [4, -3])
        with self.assertRaisesRegex(RuntimeError, "score drift"):
            branches.common(control, trace("000", 2))
        wrong = trace("001", 5)
        wrong["turns"][0]["feedback"] = "other"
        with self.assertRaisesRegex(RuntimeError, "environment drift"):
            branches.common(control, wrong)

    def test_actual_routes_do_not_relabel_cached_requests(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, route in enumerate(("galaxy", "second"), 1):
                (root / route).mkdir()
                with closing(analyze.ledger.open_db(root / route)) as db:
                    db.execute("INSERT INTO req(scenario, turn, state) VALUES ('full/C001/r0', ?, 'ok')", (i,))
                    db.execute("INSERT INTO req(scenario, turn, state) VALUES ('text/C001/r0', ?, 'limit')", (i,))
            path = root / "sybil/cache/text/R001/r0"
            path.mkdir(parents=True)
            (path / "1.json").touch()
            self.assertEqual(analyze.providers(root), {("full", "C001"): "galaxy+second",
                                                        ("text", "R001"): "sybil"})

    def test_cluster_weight_and_coverage(self):
        rows = [sample("first", 0), sample("second", 10), sample("second", 20), sample("third", None)]
        out = analyze.compare(rows, "main", "program")
        self.assertEqual((out["conditions"], out["paired"], out["openings"]), (4, 3, 2))
        self.assertEqual((out["delta"], out["condition_delta"]), (7.5, 10.0))
        self.assertEqual((out["win"], out["tie"], out["loss"]), (2, 1, 0))
        self.assertEqual((out["low95"], out["high95"]), (0, 15))
        self.assertEqual((out["leave_one_min"], out["leave_one_max"]), (0, 15))
        self.assertEqual(analyze.coverage(rows, "main")["scored"], 3)

    def test_sensitivity_keeps_complete_openings_with_one_provider(self):
        def row(k, provider="galaxy", other="galaxy", recovered=False):
            return dict(sample(k, 1, text=2), main_route=provider, text_route=other,
                        text_recovered_envelope=recovered)
        pairs = [row("a"), row("a", recovered=True), row("b"), row("b", other="galaxy+second"),
                 row("c", "sybil", "sybil"), row("d", "none", "none"), row("d"), dict(row("e"),text=None)]
        subsets = analyze.sensitivity(pairs, "main", "text")
        ids = {k: "".join(r["opening_sha256"] for r in v) for k,v in subsets.items()}
        self.assertEqual(ids, dict(strict_format="bbcdd", paid_only="aabbdd", same_provider="aacdd"))

    def test_ending_contributions_keep_original_opening_weights(self):
        rows = [dict(sample(k, score, text=2),main_end=end,text_end="done")
                for k,score,end in [("a",10,"done"),("b",0,"stopped"),("b",2,"done")]]
        rows.append(sample("c",4))
        result = list(analyze.endings(rows,"main"))
        self.assertEqual([r["weight"] for r in result],[.75,.25])
        self.assertEqual([r["contribution"] for r in result],[4,-.5])
        self.assertEqual(sum(r["contribution"] for r in result), analyze.compare(rows,"main","text")["delta"])

    def test_no_control_replacement(self):
        rows = [sample("a", 3, 0, 4), sample("b", 0), dict(sample("c", 7, 5, 0), main_initial="b")]
        out = analyze.compare(rows, "main", "program")
        self.assertEqual((out["different_initial"], out["paired"]), (1, 2))
        out = analyze.compare(rows, "main", "text")
        self.assertEqual((out["different_initial"], out["paired"]), (0, 2))
        out = analyze.compare(rows, "main", "text", common=["main", "text", "program"])
        self.assertEqual((out["delta"], out["low95"], out["high95"]), (-1, None, None))
        self.assertIsNone(analyze.compare([rows[1]], "main", "text")["delta"])

    def test_zero_actions_and_exact_pair(self):
        row = dict(pair_key="ct/0", opening_sha256="board")
        result = dict(pair="ct/0", opening="board", score=-1, initial="test", turns=[], termination="withdraw")
        with patch.object(Path, "is_file", return_value=True):
            for field in ("pair", "opening", None):
                record = {**result, **({field: "other"} if field else {})}
                payload = json.dumps(dict(route="galaxy", record=record)).encode()
                with patch.object(Path, "read_bytes", return_value=payload):
                    if field:
                        with self.assertRaisesRegex(RuntimeError, "pair mismatch"):
                            analyze.observe(Path(), "ct01", row, "main")
                    else:
                        got = analyze.observe(Path(), "ct01", row, "main")
                        self.assertEqual((got["main"], got["main_turns"], got["main_route"]), (-1, 0, "galaxy"))
