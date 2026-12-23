"""Offline unit tests plus numerical reconciliation of the most recent P20 snapshot."""
import csv
from importlib.util import module_from_spec,spec_from_file_location
from pathlib import Path
import unittest

HERE=Path(__file__).resolve().parent
spec=spec_from_file_location("b21_audit",HERE/"audit.py")
a=module_from_spec(spec)
spec.loader.exec_module(a)


def row(arm,repetition,score,opp="ToM0",status="valid"):
    r=dict.fromkeys(a.METRICS,0)
    r.update(arm=arm,repeat=repetition,score=score,opponent=opp,status=status,
             gain=score+2,actions=2,model_calls=1,w4=24,w5=25,input_tokens=20,output_tokens=1,
             first_action="propose",first_hold="1 0 0 1 2",first_reply="accept",first_gain=600,
             first_other_gain=550,final_hold="1 0 0 1 2",p4_allocation=1,termination="deal_accepted")
    return r


def moves(*values):
    return [dict(step=j+1,side="own" if j%2==0 else "other",outcome=choice,chips=" ".join(vec))
            for j,(choice,vec) in enumerate(values)]


def table(name):
    with (HERE/(name+".csv")).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


class FixedBoard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b=a.board()

    def test_real_board_both_distributions(self):
        fast=moves(("propose","10012"),("accept","00121"))
        low=moves(("propose","00121"),("propose","00112"),("accept","10021"))
        later=moves(("propose","10022"),("propose","00112"),("propose","10012"),("accept","00121"))
        self.assertEqual([a.resolve(x,self.b)["score"] for x in (fast,low,later)],[598,47,596])
        self.assertEqual(a.resolve(fast,self.b)["other_score"],548)
        self.assertEqual(a.resolve(low,self.b)["first_other_gain"],0)
        self.assertEqual(a.resolve(moves(("withdraw","00112")),self.b)["score"],-1)
        with self.assertRaises(ValueError):
            a.resolve(moves(("propose","10012"),("accept","00112")),self.b)

    def test_history_scope(self):
        initial=("propose","10012")
        reply=("accept","00121")
        other=("propose","00112")
        records=[(row("S0",0,0),moves(initial,reply)),(row("S4",0,0),moves(initial,reply)),
                 (row("S0",1,0,"ToM1"),moves(initial,other)),
                 (row("A",0,0),moves(initial,other,initial,reply))]
        data=a.history_groups(records)
        self.assertEqual(len(data),3)
        same=next(r for r in data if r["n"]==3)
        self.assertEqual((same["arms"],same["agreements"],same["conflicts"]),(3,1,2))

    def test_repeat_id_does_not_control_sampling(self):
        rows=[row("S4",0,8),row("S4",1,2),row("S0",0,8),row("S0",1,1),
              row("S0",2,20,status="parse_failed"),row("S4",2,-5,"ToM1")]
        c,p=a.pair_rows(rows)
        total,off,same=c[:3]
        self.assertEqual((total["n"],off["n"],same["n"]),(4,2,2))
        self.assertEqual((total["wins"],total["ties"],total["losses"]),(2,1,1))
        self.assertEqual((same["p_win"],same["p_tie"],same["p_loss"]),(.5,.5,0))
        self.assertEqual(total["score"],same["score"])
        self.assertEqual(len(p),4)
        self.assertNotIn("score",c[3])
        rows.append(row("S0",0,11))
        with self.assertRaises(ValueError):
            a.pair_rows(rows)

    def test_unmatched_repeats(self):
        c,_=a.pair_rows([row("S4",0,9),row("S0",1,10)])
        self.assertEqual([q["n"] for q in c[:3]],[1,1,0])
        self.assertEqual(c[0]["p_loss"],1)
        self.assertNotIn("p_win",c[2])

    def test_first_occurrence_only(self):
        g=row("S0",1,47)
        mv=moves(("propose","00121"),("propose","00112"),("propose","10012"),
                 ("propose","00112"),("accept","10021"))
        events=a.response_table([(g,mv)])
        self.assertEqual([e["answer"] for e in events],["propose","accept"])
        s=a.opening_stats([g],[g],events)[0]
        self.assertEqual((s["got_00112"],s["counter_10012"],s["accept"]),(1,1,0))
        self.assertEqual((s["same_prefix"],s["same_counter_10012"],s["same_accept"]),(1,1,0))

    def test_complete_render(self):
        games=[row(arm,i,i,opp) for arm in a.ARMS for opp in a.OPP for i in range(10)]
        c,p=a.pair_rows(games)
        self.assertEqual((len(c),len(p)),(18,600))
        self.assertEqual((c[0]["wins"],c[0]["ties"],c[0]["losses"]),(45,10,45))
        self.assertEqual(c[2]["ties"],10)
        summary,freq,paths=a.distribution(games)
        self.assertEqual((len(summary),len(paths)),(6,6))
        self.assertEqual(sum(r["count"] for r in freq),180)
        info=dict.fromkeys(a.ct.JOURNAL,0)
        info.update(start="a",end="b",valid=60)
        text=a.report(info,summary,freq,a.opening_stats(summary,games,[]),c,[],[])
        self.assertIn("60/60",text)
        self.assertNotIn("未全齐",text)

    def test_fixed_seed(self):
        m=a.read(a.RUN/"frozen_manifest.json")
        a.verify_plan(m,self.b)
        m["tasks"][-1]["env_seed"]=1021
        with self.assertRaises(ValueError):
            a.verify_plan(m,self.b)

    def test_costs_and_exclusions(self):
        g=row("A",1,3)
        parts=[]
        for ok,in_score in [(True,1),(True,0),(False,0)]:
            q=dict(ok=ok,usage=dict(input_tokens=20,output_tokens=1,reasoning_tokens=0) if ok else {})
            parts.append(dict(opponent="ToM0",arm="A",in_score=in_score,**a.ct.receipt_counts([q])))
        costs=a.costs([g],parts)[0]
        self.assertEqual((costs["requests"],costs["excluded_requests"],costs["unknown"]),(3,2,1))
        parts[1]["in_score"]=1
        with self.assertRaises(ValueError):
            a.costs([g],parts)

    def test_published(self):
        info=a.read(HERE/"audit.json")
        games,parts,coverage,comp,pairs=map(table,("games","attempts","coverage","comparisons","pairs"))
        self.assertEqual(len(games),60)
        self.assertEqual(len({(r["opponent"],r["arm"],r["repeat"]) for r in games}),60)
        self.assertEqual(len(coverage),6)
        self.assertEqual(sum(int(g["valid"]) for g in coverage),info["valid"])
        for g in table("openings"):
            self.assertEqual(int(g["got_00112"]),sum(int(g[k]) for k in ("accept","propose","withdraw","no_reply")))
            self.assertLessEqual(int(g["same_prefix"]),int(g["got_00112"]))
        for h in table("histories"):
            self.assertEqual(int(h["pairs"]),int(h["agreements"])+int(h["conflicts"]))
        for field in a.ct.JOURNAL:
            self.assertEqual(sum(int(r[field]) for r in parts),info[field])
            self.assertEqual(sum(int(r[field]) for r in coverage),info[field])
        for c in comp:
            group=[p for p in pairs if (p["opponent"],p["contrast"])==(c["opponent"],c["contrast"])]
            keep={"same_index":{"1"},"all":{"1","0"},"different_index":{"0"}}[c["scope"]]
            selected=[p for p in group if p["same_index"] in keep]
            self.assertEqual(len(selected),int(c["n"]))
            if selected:
                self.assertAlmostEqual(sum(float(c[k]) for k in ("p_win","p_tie","p_loss")),1)
                self.assertEqual(int(c["wins"]),sum(float(r["score"])>0 for r in selected))
                self.assertAlmostEqual(float(c["score"]),a.fmean(float(r["score"]) for r in selected))


if __name__=="__main__":
    unittest.main()
