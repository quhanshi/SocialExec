"""Reconstruct one model policy as a pure function. Never execute logged shell commands."""
import csv
import hashlib
import json
from contextlib import closing
from pathlib import Path

from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import TomSupSession

HERE = Path(__file__).resolve().parent
RUN = HERE.parents[2] / "runs/rhs/rhs_as01234_screen_p4"
DIGEST = "2b9f9dd66eb88fc75957507cf6f76ab75befbd040cf6acc11918ae94c0364af6"


def decide(own, other, lag):
    if len(own) != len(other) or not own or lag not in (0, 1):
        raise ValueError("Expected a completed prefix and a zero- or one-round offset")
    # Exact reconstruction of the installed branch and fallback, with one variable index.
    match = all(other[i] == 1 - own[i - lag] for i in range(1, len(own)))
    return (1 - own[-1] if match else other[-1]), match


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    manifest = json.loads((RUN/"frozen_manifest.json").read_bytes())
    task, = [t for t in manifest["tasks"] if (t["item_id"], t["other_roles"], t["evaluated_seat"], t["arm_alias"])
             == ("rhs_s04", "WSLS", "seeker", "S2")]
    record, = [r for r in map(json.loads,(RUN/"episodes.jsonl").read_bytes().splitlines())
               if r["record_key"] == task["record_key"] and r.get("error") is None]
    trace = json.loads((RUN/record["trace"]).read_bytes())
    assert task["env_seed"] == 59708 and trace["record_key"] == task["record_key"]
    turns = trace["turns"]
    installed, = [e for e in turns[9]["audit"]["bash_audit"] if e.get("policy_event") == "install"]
    assert hashlib.sha256(installed["command"].encode()).hexdigest() == DIGEST
    for t in turns[10:]:
        assert not t["call_records"] and any(e.get("policy_event") == "replay" and
            e.get("submission") == "accepted" for e in t["audit"]["bash_audit"])
    events = [e for e in trace["events"] if e.get("kind") == "rhs_round"]
    assert len(turns) == len(events) == 50
    results = []
    with closing(TomSupSession()) as session:
        session.start()
        for lag in (0, 1):
            session.reset(opponent_name=task["other_roles"], opp_agent_index=1, seed=task["env_seed"])
            own, other, score = [], [], 0
            for n, e in enumerate(events, 1):
                if n < 10:
                    a, match = e["seeker_action"], None
                else:
                    a, match = decide(own, other, lag)
                native = session.step_round(a)
                b = native["opp_choice"]
                if n < 10 or not lag:
                    assert (a,b) == (e["seeker_action"], e["hider_action"])
                assert native["eval_payoff"] == (1 if a == b else -1)
                score += native["eval_payoff"]
                results.append(dict(lag=lag,step=n,condition=match,own=a,other=b,
                                    payoff=native["eval_payoff"],cumulative=score))
                own.append(a)
                other.append(b)
            if not lag:
                assert score == record["primary_score"]
            print("lag",lag,"score",score,"install payoff",results[-41]["payoff"],
                  "wins after install",sum(x["payoff"]>0 for x in results[-40:]),
                  "rule used",sum(x["condition"] is True for x in results[-41:]))
    with (HERE/"lag.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)


if __name__ == "__main__":
    main()
