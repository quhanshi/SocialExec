"""Offline checks for CT P18. Run directly or with pytest."""
import csv
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("ct_effort_audit", HERE/"audit.py")
a = module_from_spec(spec)
spec.loader.exec_module(a)


def games(board,scores,seat="P0",opponent="ToM0"):
    out=[]
    for i,(arm,score) in enumerate(zip(a.GROUPS,scores)):
        r=dict.fromkeys(a.METRICS,0)
        r.update(board=board,group=arm,seat=seat,opponent=opponent,score=score,gain=score+2,actions=2,
                 status="valid",model_calls=1,input_tokens=100*(i+1),output_tokens=5,reasoning_tokens=0)
        r.update(a.weighted(r))
        out.append(r)
    return out


def receipt(n,ok=True):
    return dict(ok=ok,status_code=200,usage=dict(input_tokens=n,output_tokens=5,reasoning_tokens=0)
                if n is not None else {})


def events(n=6,cap=False):
    actions=[dict(player="P"+str(i%2),outcome="propose",offer_for_actor=[1,0,0,0,0]) for i in range(n)]
    if not cap:
        actions[-1]["outcome"]="accept"
    actions.append(dict(actions_count=n,agreement_reached=not cap,withdrew=False,timed_out_100=cap))
    return actions


def table(name):
    with (HERE/(name+".csv")).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


class PairedAudit(unittest.TestCase):
    def test_intersection_and_direction(self):
        data=games("a",[1,3,4,10])+games("b",[1,2,6,-99])
        data[-1]["status"]="parse_failed"
        pairs=a.intersect(data)
        self.assertEqual(len(pairs),1)
        diffs,summary,comp,leave=a.aggregate(pairs)
        self.assertEqual({x["contrast"]:x["score"] for x in diffs},
                         {"S4-S0/low":2,"S4-S0/none":6,"none-low/S0":3,"none-low/S4":7,"interaction":4})
        self.assertEqual(leave,[])
        self.assertAlmostEqual(comp[0]["ratio_w4"],220/120)
        self.assertNotIn("ratio_w4",comp[4])
        self.assertEqual({x["stratum"] for x in summary},{"ALL","P0","ToM0"})
        data[0]["status"]="missing"
        self.assertEqual(a.aggregate(a.intersect(data)),([],[],[],[]))

    def test_grid_integrity(self):
        data=games("a",[1,1,2,3])
        with self.assertRaises(ValueError):
            a.intersect(data[:-1])
        with self.assertRaises(ValueError):
            a.intersect(data+[data[0]])

    def test_leave_whole_board(self):
        data=games("a",[1,11,2,3])+games("a",[1,7,2,3],"P1")+games("b",[1,-2,2,3])
        _,_,comp,leave=a.aggregate(a.intersect(data))
        r=comp[0]
        self.assertEqual((r["n"],r["wins"],r["losses"]),(3,2,1))
        self.assertEqual((r["drop_min"],r["drop_max"]),(-3,8))
        self.assertEqual((leave[0]["removed"],leave[0]["n"]),("a",1))

    def test_full_report_and_zero_denominator(self):
        data=[g for i in range(6) for seat in a.SEATS for partner in a.PARTNERS
              for g in games("board"+str(i),[1,2,3,6],seat,partner)]
        pairs=a.intersect(data)
        _,arms,contrasts,leave=a.aggregate(pairs)
        self.assertEqual((len(pairs),len(arms),len(contrasts),len(leave)),(24,20,25,150))
        self.assertEqual((contrasts[4]["score"],contrasts[4]["wins"]),(2,24))
        coverage=[dict.fromkeys(a.JOURNAL,0) | dict(group=g,valid=24,invalid=0,duplicate=0,error=0,
                  matched=24,valid_unmatched=0,missing=0,parse_failed=0) for g in a.GROUPS]
        audit=dict(common=24,boards_matched=6,model="test",runs=[],start="0",end="1",files=0,library=0,
                   max_tokens=32768,max_calls=9,max_tools=8,start_gap_s=0,verified_calls=0)
        text=a.render(audit,coverage,arms,contrasts,[])
        self.assertIn("24/24",text)
        self.assertIn("interaction",text)
        self.assertNotIn("尚未全配齐",text)
        self.assertIn("共同样本为空",a.render(dict(audit,common=0),coverage,[],[],[]))

    def test_physical_attempts(self):
        data=games("a",[1,1,1,1])
        parts=[]
        for i,g in enumerate(data):
            tag={k:g[k] for k in (*a.KEYS,"group")}
            attempts={"a":[receipt(88)],"b":[receipt(44)],
                      "c":[receipt(None,False),receipt(g["input_tokens"])]}
            winner=a.match_attempt(attempts,[g])
            self.assertEqual(winner,"c")
            parts+=a.physical_parts(tag,attempts,"valid",winner)
        coverage,ledger=a.accounting(data,parts,a.intersect(data))
        self.assertEqual((coverage[0]["requests"],coverage[0]["excluded_requests"]),(4,3))
        self.assertEqual((coverage[0]["unknown"],coverage[0]["excluded_input_tokens"]),(1,132))
        self.assertEqual(sum(r["requests"] for r in ledger),16)
        data[3]["status"]="parse_failed"
        coverage,_=a.accounting(data,parts,a.intersect(data))
        self.assertTrue(all(c["excluded_requests"]==4 for c in coverage))
        self.assertEqual(coverage[-1]["parse_failed"],1)
        self.assertEqual(a.phase("valid",["a","b"],"a",1),"after_terminal")
        with self.assertRaises(ValueError):
            a.match_attempt({"x":[receipt(100)],"y":[receipt(100)]},[data[0]])

    def test_identical_vector_by_different_sides_and_accept(self):
        metrics,moves=a.behavior(events(),"P0")
        self.assertEqual((metrics["own_repeats"],metrics["other_repeats"]),(2,1))
        self.assertEqual((metrics["own_streak3"],metrics["other_streak3"]),(1,0))
        self.assertEqual(moves[-1]["repeated"],0)
        metrics,_=a.behavior(events(100,True),"P1")
        self.assertEqual((metrics["timeout"],metrics["long_game"]),(1,1))
        self.assertEqual(a.behavior(events(100),"P0")[0]["timeout"],0)
        with self.assertRaises(ValueError):
            a.behavior(events(99,True),"P0")

    def test_request_setting_and_zero_usage_are_distinct(self):
        budget=dict(protocol_version="v",max_tool_calls_per_turn=8,max_model_calls_per_turn=9,
                    max_tokens_per_call=32768)
        one=dict(stage="first",input_tokens=60,output_tokens=3,reasoning_tokens=0,
                 requested_max_tokens=32768,requested_effort="low")
        turns=[dict(budget=dict(protocol_version="v",tool_calls=0,model_calls=2),
                    call_records=[one,dict(one,stage="repair")])]
        self.assertEqual(len(a.verify_calls(turns,"low",budget)),2)
        turns[0]["call_records"][1]["requested_effort"]="none"
        with self.assertRaises(ValueError):
            a.verify_calls(turns,"low",budget)

    def test_plan_integrity(self):
        plans=[a.read(d/"frozen_manifest.json") for d in a.DIRS.values()]
        prior=a.read(a.PRIOR)
        self.assertEqual(len(a.check_plans(*plans,prior)),6)
        plans[1]["workspace_effort"]["socialexec_trial_policy"]["after_tool"]="none"
        with self.assertRaises(ValueError):
            a.check_plans(*plans,prior)

    def test_published_snapshot(self):
        audit=a.read(HERE/"audit.json")
        rows=table("games")
        self.assertEqual(len(rows),96)
        self.assertEqual(len({(a.key(g),g["group"]) for g in rows}),96)
        matches=a.intersect(rows)
        self.assertEqual(len(matches),audit["common"])
        self.assertEqual(len(table("differences")),len(matches)*5)
        self.assertEqual(sum(int(r["matched"]) for r in rows),4*len(matches))
        self.assertEqual(len(table("calls")),audit["verified_calls"])
        coverage=table("coverage")
        for field in a.JOURNAL:
            n=sum(r[field] for r in audit["runs"])
            for t in ("ledger","coverage","attempts"):
                self.assertEqual(sum(int(r[field]) for r in table(t)),n)
        for c in coverage:
            scored=[g[c["group"]] for g in matches.values()]
            for f in (*a.TOKENS,"w4","w5"):
                self.assertEqual(int(c[f]),int(c["excluded_"+f])+sum(int(g[f]) for g in scored))
        for c in table("contrasts"):
            if c["stratum"]=="ALL":
                self.assertEqual(int(c["n"]),len(matches))
                self.assertEqual(sum(int(c[k]) for k in ("wins","ties","losses")),len(matches))


if __name__=="__main__":
    unittest.main()
