"""No network, credentials, guest execution or live-response dependency."""
import json
import textwrap
import unittest
from unittest.mock import MagicMock, patch

import httpx
from reports.SocialExec_20261226.modular import generate as old
from reports.SocialExec_20261226.modular.swap import methods
from . import amd, build, costs, failures, local, online, radeon_run, replicate, results, study
from .workflow import Contract


class TestRevision(unittest.TestCase):
    def test_local_does_not_replace_H_or_enable_review(self):
        task=study.cases()["V001"].data
        current=local.runtime.checkout(task)
        plain=local.initial_files(task)
        reviewed=local.initial_files(task,reviewed=True)
        self.assertEqual(current,local.runtime.checkout(task))
        self.assertEqual([k for k in plain if plain[k]!=reviewed[k]],["candidate.py"])
        self.assertTrue(plain["candidate.py"].endswith(
            (study.HERE/"translated.py.txt").read_text(encoding="utf8").encode()))
        with self.assertRaises(RuntimeError):
            local.initial_files(study.replace(task,benchmark="ct"))

    def test_panels(self):
        jobs = study.cases()
        self.assertEqual(len(jobs),48)
        for block in (1,2,3,4):
            tasks = online.tasks(jobs,block)
            self.assertEqual(len(tasks),len(set(tasks)))
            for arm in study.MAIN:
                seats=[jobs[k].spec for k,a in tasks if a==arm]
                self.assertEqual(len({x["base_unit"] for x in seats}),6)
                self.assertEqual(len({(x["seat"],x["partner"]) for x in seats}),12)
        self.assertEqual(len({j.spec["base_unit"] for j in jobs.values()}),24)
        self.assertEqual(study.BUDGET,5*study.gateway.UNIT)

    def test_locked_methods(self):
        original = (old.HERE/"split.py.txt").read_text(encoding="utf8")
        incoming = methods((old.HERE/"joint.py.txt").read_text(encoding="utf8"))
        submitted = textwrap.dedent(incoming["value"]+"\n"+incoming["suggest"])
        draft = build.parse(json.dumps({"variants":[submitted]}),original)
        self.assertEqual(methods(draft)["weight"],methods(original)["weight"])
        review = build.parse(json.dumps({"variants":["def value(self,c,f,a,y): return 1"]}),draft,review=True)
        self.assertEqual([k for k in old.PARTS if methods(draft)[k]!=methods(review)[k]],["value"])
        with self.assertRaises((RuntimeError,ValueError)):
            build.parse(json.dumps({"variants":[submitted]}),draft,review=True)
        with self.assertRaises((RuntimeError,ValueError)):
            build.parse('{"variants":[]}',original)

    def test_contract_is_environment_independent(self):
        api=Contract("Bargaining with finite offers.", "Evaluate accepted or refused.", "Break ties.")
        msgs=api.review("select price","compute utility",[{"offer":2,"utility":4}])
        for text in ["Hanabi","H22","DISCARD","deck","secret","truth"]:
            self.assertNotIn(text, msgs[-1]["content"])

    def test_route_parity(self):
        messages=[dict(role="system",content="system"),dict(role="user",content="facts")]
        for trial,n in enumerate((8192,12288,16384)):
            expected=json.loads(study.gateway.wire(messages,trial))
            self.assertEqual(expected["max_tokens"],n)
            actual=radeon_run.Request(messages,trial).body()
            self.assertEqual(actual,dict(expected,model=amd.MODEL))
            self.assertEqual(actual["reasoning_effort"],"low")
            self.assertTrue(amd.CARD.endswith("-1214"))


class TestAudit(unittest.TestCase):
    def test_supplement_is_separate(self):
        self.assertEqual(len(replicate.jobs()),96)
        self.assertFalse(set(replicate.DECKS).intersection(study.SEEDS))
        self.assertEqual(replicate.CONTRASTS[0],("v4","sibling"))

    def test_no_inferred_delegation(self):
        move={"action_type":"DISCARD","card_index":1}
        msgs=[dict(content=json.dumps(dict(state=dict(legal_moves=[move]))))]
        missing=failures.inspect(msgs,json.dumps(dict(move=move)))
        self.assertEqual((missing["legal_manual"],missing["explicit_auto"],missing["format_only"]),(1,0,1))
        extra=failures.inspect(msgs,json.dumps(dict(move=move,auto=False,p=0.3)))
        self.assertEqual((extra["extra_p"],extra["explicit_auto"],extra["format_only"]),(1,1,1))
        self.assertEqual(failures.inspect(msgs,'{"move":{}}')["format_only"],0)
        self.assertEqual(failures.inspect(msgs,'{')["kind"],"no_object")

    def test_deck_weighting_and_absence(self):
        def row(idx,deck,score):
            return dict(id=str(idx),seat="A",partner="B",deck=deck,score=score,moves_sha256="test")
        pairs=[(row(i,d,a),row(i,d,b)) for i,(d,a,b) in
               enumerate([("a",14,12),("a",13,11),("b",12,13),("b",None,10)])]
        r=results.compare("g",pairs,"left","right")
        self.assertEqual((r["paired"],r["delta"],r["deck_delta"]),(3,1,0.5))
        self.assertEqual((r["worst_full"],r["best_full"]),(-1.75,4.5))
        self.assertEqual((r["win"],r["tie"],r["loss"]),(2,0,1))
        pairs[0][1]["partner"]="X"
        with self.assertRaises(RuntimeError):
            results.compare("g",pairs,"left","right")

    def test_usage_cache_is_a_subset(self):
        u=dict(input_tokens=100,output_tokens=5,cached_input_tokens=60,reasoning_tokens=4)
        self.assertEqual(costs.points(u,dict(prompt="2",completion="3",input_cache_read="1")),155)

    def test_explicit_serving_names_only(self):
        client=MagicMock()
        client.headers={"Authorization":"Bearer test-value"}
        prompt=radeon_run.Request([dict(role="system",content="system"),dict(role="user",content="test")],0)
        for name,want in ((radeon_run.RETURNED,"ok"),("unverified-suffix","fatal")):
            client.post.return_value=httpx.Response(200,json=dict(model=name,
                usage=dict(prompt_tokens=7,completion_tokens=1),
                choices=[dict(message=dict(content="ok"),finish_reason="stop")]))
            journal=MagicMock()
            journal.get.return_value={}
            with patch.object(radeon_run,"guard_paid_request"),patch("builtins.print"):
                result=radeon_run.send(client,journal,prompt)
            self.assertEqual(result.kind,want)
            self.assertEqual(journal.set.called,want=="ok")

    def test_transient_preserves_decision(self):
        meter=MagicMock()
        meter.limit=None
        meter.rate_streak=1
        meter.journal.lookup.return_value=None
        meter.journal.db.execute.return_value.fetchone.return_value=(0,)
        transmit=MagicMock(side_effect=[radeon_run.Reply(status=429,kind="limit",retry_after=38),
                                       radeon_run.Reply(text="ok")])
        self.assertEqual(radeon_run.answer(meter,transmit,"H/V037",5,0,[]),"ok")
        self.assertEqual([c.args[1:3] for c in meter.admit.call_args_list],
                         [("turn/5/1",1),("turn/5/1",2)])
        self.assertEqual([c.args[2] for c in meter.settle.call_args_list],["retry","ok"])
        meter.amd_backoff.assert_called_once_with(38)


if __name__=="__main__":
    unittest.main()
