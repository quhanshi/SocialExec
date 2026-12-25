"""No requests to a provider. Set HANABI_GUEST_TESTS=1 for Docker integration tests."""
from collections import Counter
from itertools import permutations
import json
import os
import random
import unittest
from socialrsi.experiments.socialexec_loop.plan import dump, check_images
from socialrsi.experiments.socialexec_loop.prompt import observation
from .guest.cards import contexts, hand, marginals, partner_options, unseen
from .guest.public_play import PublicPlay, condition, key
from .verify import follow, prediction_miss


def clue(colors, ranks):
    return dict(color=None,rank=None,plausible_colors=list(colors),plausible_ranks=list(ranks))


def sample():
    return dict(
        fireworks={"R":1,"B":0},rank_copies=[2,2],life_tokens=2,deck_size=3,
        discard_pile=[],partner_hand=[dict(color="R",rank=1),dict(color="B",rank=1)],
        own_card_knowledge=[clue("R",[1]),clue("B",[0,1])],
        partner_card_knowledge=[clue("RB",[1]),clue("B",[0,1])],
        legal_moves=[dict(action_type="PLAY",card_index=i) for i in (0,1)]
            +[dict(action_type="REVEAL_COLOR",color="R",target_offset=1),
              dict(action_type="REVEAL_RANK",rank=1,target_offset=1),
              dict(action_type="DISCARD",card_index=0)])


class CardTests(unittest.TestCase):
    def test_distinct_slots_match_exhaustive_enumeration(self):
        rng = random.Random(124)
        for n in range(1,5):
            for _ in range(8):
                cards=[(rng.choice("RB"),rng.randrange(3)) for i in range(7)]
                knows=[clue("RB" if rng.randrange(2) else c, range(3) if rng.randrange(2) else [r])
                       for c,r in cards[:n]]
                prior=[combo for combo in permutations(cards,n) if all(
                    c in k["plausible_colors"] and r in k["plausible_ranks"]
                    for k,(c,r) in zip(knows,combo))]
                total,tables=marginals(cards,knows)
                self.assertEqual(total,len(prior))
                self.assertEqual(tables,[Counter(combo[i] for combo in prior) for i in range(n)])

    def test_slot_coupling_and_impossible_evidence(self):
        total,tables=marginals([("R",0),("B",0)], [clue("RB",[0]),clue("B",[0])])
        self.assertEqual(total,1)
        self.assertEqual(tables[0],{("R",0):1})
        with self.assertRaises(ValueError):
            marginals([("R",0)], [clue("B",[0])])
        with self.assertRaises(ValueError):
            unseen({**sample(),"deck_size":4})

    def test_positive_and_negative_clue(self):
        state=sample()
        moves=state["legal_moves"]
        self.assertEqual(partner_options(state,moves[2]),[[("R",1)],[("B",0),("B",1)]])
        other=dict(moves[2],color="B")
        self.assertEqual(partner_options(state,other)[0],[("R",1)])
        total,good=hand(state)
        self.assertEqual(condition(state,moves[2],total,good),(1.0,"sure"))
        self.assertEqual(condition(state,moves[-1],total,good),(0.0,"other"))

    def test_uniform_card_mass_and_terminal_branch(self):
        state=sample()
        total,good=hand(state)
        self.assertEqual(sum(good[0].values()),total)
        self.assertAlmostEqual(sum(good[1].values())/total,2/3)
        branches=contexts(state,state["legal_moves"][1],total,good)
        self.assertAlmostEqual(sum(w for _,w in branches),1)
        self.assertEqual(len(branches),2)
        state["life_tokens"]=1
        self.assertEqual(contexts(state,state["legal_moves"][1],total,good),[({"B":1,"R":1},1)])
        self.assertEqual(contexts(state,state["legal_moves"][1],total,[{},{}]),[])

    def test_visible_fields_only(self):
        s=sample()
        base=PublicPlay().prepare(s)
        from .runtime import check_view
        public = {**s, "fireworks":dict.fromkeys("RYGWB",0), "seat":"P0", "round":1,
                  "people":["P0","P1"], "information_tokens":7}
        check_view({"state":public,"history":[]})
        for k in ("partner_id","own_hand","seed","offline_truth","true_hand","future_actions"):
            with self.assertRaises(RuntimeError):
                check_view({"state":{**public,k:object()},"history":[]})
            with self.assertRaises(RuntimeError):
                check_view({"state":{**public,"partner_hand":[{"color":"B","rank":1,k:"bad"}]},"history":[]})
            self.assertEqual(base, PublicPlay().prepare({**s,k:object()}))
        self.assertEqual(base["certain"],[0])
        self.assertEqual(base["impossible"],[])


class LearningTests(unittest.TestCase):
    def test_adaptation_after_reveal_only(self):
        s=sample()
        a,b=PublicPlay(),PublicPlay()
        clue=s["legal_moves"][3]
        self.assertEqual(a.prepare(s),b.prepare(s))
        self.assertEqual(a.commit(clue),b.commit(clue))
        self.assertEqual(a.hint_weight,.5)
        a.observe(1)
        b.observe(0)
        positive=a.prepare(s)
        negative=b.prepare(s)
        self.assertGreater(positive["hint_weight"],.5)
        self.assertLess(negative["hint_weight"],.5)
        self.assertGreater(positive["replies"][key(clue)][1],negative["replies"][key(clue)][1])
        self.assertEqual(PublicPlay().hint_weight,.5)
        self.assertEqual(positive["observed"]["other_hint"],[1,1])

    def test_pending_and_no_reply(self):
        p=PublicPlay()
        s=sample()
        evidence=p.prepare(s)
        with self.assertRaises(ValueError):
            p.prepare(s)
        p.commit(s["legal_moves"][0])
        with self.assertRaises(ValueError):
            p.commit(s["legal_moves"][1])
        self.assertIsNone(p.observe(None)["reply_p"])
        self.assertEqual(evidence,p.prepare(s))
        self.assertIsNone(prediction_miss(.5,1))
        self.assertIsNone(prediction_miss(.7,None))

    def test_watch_restarts_and_counts_only_consecutive_errors(self):
        rows = [dict(turn=i+1,y=1,p=p) for i,p in enumerate(
            [.2, .5, .2, .2]+[.8]*6+[.3,.4,.5])]
        self.assertEqual(follow(rows,"p"),[(5,["two_misses"]),(13,["two_misses","eight_auto"])])


@unittest.skipUnless(os.getenv("HANABI_GUEST_TESTS")=="1","needs local workspace and HLE images")
class GuestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from .panel import groups
        check_images()
        cls.job=next(j for j in groups()["previous"] if j.scenario=="D06")

    def test_block_before_install_then_choose_again(self):
        from .runtime import Workspace, opening
        t=self.job.data
        with opening(t) as (game,state), Workspace(t) as ws:
            first=ws.send("begin",observation(game,state,t.evaluated_seat,1))
            idx=first["stats"]["impossible"][0]
            bad=dict(action_type="PLAY",card_index=idx)
            code="def decide(x): return {'move':"+repr(bad)+"}"
            rejected=ws.send("answer",dict(move="run",edit="install",code=code,auto=True))
            self.assertIn("cannot play",rejected["rejected"])
            self.assertIn("rejected",ws.send("answer",dict(move="run",auto=True,accept_loss=True)))
            chosen=ws.send("answer",dict(move="run",auto=True))
            ws.verify(chosen,{})
            self.assertEqual(chosen["turn"],1)
            self.assertEqual(chosen["version"],"base")
            self.assertEqual(chosen["move"],first["active"]["move"])
            self.assertEqual(chosen["decision"]["warned"],idx)

    def test_opt_in_is_specific_and_never_automatic(self):
        from .runtime import Workspace, opening
        t=self.job.data
        with opening(t) as (game,state), Workspace(t) as ws:
            first=ws.send("begin",observation(game,state,t.evaluated_seat,1))
            i,j=first["stats"]["impossible"][:2]
            def play(k):
                return dict(move=dict(action_type="PLAY",card_index=k),auto=False,accept_loss=True)
            self.assertIn("rejected",ws.send("answer",play(i)))
            self.assertIn("rejected",ws.send("answer",play(j)))
            approved=ws.send("answer",play(j))
            self.assertTrue(approved["decision"]["accepted_loss"])
            self.assertFalse(approved["program"])

    def test_shadow_and_automatic_interruption(self):
        from .runtime import Workspace, opening
        from socialrsi.experiments.socialexec_study.games import advance
        t=self.job.data
        seat=t.evaluated_seat
        with opening(t) as (game,state), Workspace(t) as ws:
            s=observation(game,state,seat,1)
            ws.send("begin",s)
            code=("def decide(x):\n"
                  "    bad = x['stats']['impossible']\n"
                  "    if x['state']['round'] == 1: return {'p':0.9}\n"
                  "    if not bad: return {'review':True}\n"
                  "    return {'move':{'action_type':'PLAY','card_index':bad[0]}}")
            reply=dict(move="run",auto=True,edit="install",code=code)
            first=ws.send("answer",reply)
            ws.verify(first,reply)
            self.assertEqual(first["backup"],"base")
            advance(game,state,seat,first["move"])
            h=game.workspace_moves(state,seat)
            settled=ws.send("settle",h[len(s["history"]):])
            self.assertTrue(settled["paired"])
            obs=observation(game,state,seat,2)
            check=ws.send("begin",obs)
            self.assertTrue(check["request"])
            self.assertEqual(check["reasons"],["no_playable_copy"] if check["stats"]["impossible"] else ["review"])
            self.assertEqual(check["audit"]["active"]["n"],1)
            feedback=dict(move="run",auto=True,edit="back")
            choice=ws.send("answer",feedback)
            ws.verify(choice,feedback)
            self.assertEqual(choice["version"],"base")
            self.assertEqual(choice["backup"],first["version"])


if __name__=="__main__":
    unittest.main()
