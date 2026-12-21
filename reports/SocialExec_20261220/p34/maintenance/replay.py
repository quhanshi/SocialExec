"""Post-hoc P34 diagnostic using only existing CSVs. No LLM, Docker, or execution of recorded scripts."""
from collections import Counter, defaultdict
import csv
from fractions import Fraction
import json
from pathlib import Path

from .binding import Ledger

HERE = Path(__file__).resolve().parent


def read(name):
    with (HERE.parent / name).open(encoding="utf8") as f:
        return list(csv.DictReader(f))


def key(r):
    return (r["seed"], r["opponent"], int(r["turn"]))


def best_fit(options):
    """Diagnostic only. Do not break ties with a label, a future outcome or a submitted action."""
    scores = [(Fraction(hits, n), value) for value,hits,n in options.values() if n and value is not None]
    if not scores:
        return None
    highest = max(s for s,_ in scores)
    tied = {v for s,v in scores if s==highest}
    return tied.pop() if len(tied)==1 else None


def replay():
    turns = [r for r in read("turns.csv") if r["arm"]=="SocialExecV3"]
    registrations = {key(r):r for r in read("registrations.csv")}
    options = defaultdict(dict)
    for r in read("candidates.csv"):
        group = options[key(r)]
        assert r["name"] not in group
        group[r["name"]] = (int(r["value"]) if r["value"] else None,
                            int(r["fit_correct"] or 0),int(r["fit_total"] or 0))
    assert len(turns)==24 and len(registrations)==21 and registrations.keys()==options.keys()
    ledgers = defaultdict(Ledger)
    table, reviews, errors = [],[],Counter()
    for r in sorted(turns,key=key):
        k = key(r)
        seed, opp, turn = k
        if k not in registrations:
            assert not r["prediction"]
            errors["no_registration"] += r["payoff"]=="-1"
            continue
        reg = registrations[k]
        version = reg["version"]
        values = {name:t[0] for name,t in options[k].items()}
        ledger = ledgers[(seed,opp)]
        review = ledger.review(turn,version,values)
        assert bool(review)==bool(int(r["review"]))
        if review:
            reviews.append(dict(seed=seed, opponent=opp, before_turn=turn, **review))
        record = ledger.import_legacy(turn,version,values,int(reg["primary"]))
        rate_choice = best_fit(options[k])
        # Current outcome and model action are read only after freezing the diagnostic prediction.
        y, action = int(r["target"]),int(r["choice"])
        assert (action,y,record.value)==tuple(int(reg[f]) for f in ("action","target","primary"))
        ledger.reveal(turn,y)
        if action != y:
            errors["matches_wrong_primary" if action==record.value else "other"] += 1
        table.append(dict(seed=seed,opponent=opp,turn=turn,after_miss=int(bool(review)),
                     main=record.value,matching_names=sum(v==record.value for v in values.values()),
                     best_fit=rate_choice,action=action,target=y,
                     main_hit=int(record.value==y),action_hit=int(action==y),
                     fit_hit=int(rate_choice==y) if rate_choice is not None else None))
    assert all(r["best_fit"] is not None for r in table)
    assert sum(errors.values())==sum(r["payoff"]=="-1" for r in turns)
    return table, reviews, dict(errors)


def main():
    table,reviews,errors = replay()
    with (HERE/"comparison.csv").open("w",encoding="utf8",newline="") as f:
        w = csv.DictWriter(f,fieldnames=list(table[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(table)
    (HERE/"reviews.json").write_text(json.dumps(reviews,indent=2)+"\n",encoding="utf8")
    print("actual missed actions",errors)
    print("multiple names matching primary",sum(r["matching_names"]>1 for r in table))
    for name,rows in (("all",table),("after_miss",[r for r in table if r["after_miss"]])):
        print(name,len(rows),{k:sum(r[k] for r in rows) for k in ("main_hit","action_hit","fit_hit")})
        print("highest-fit vs observed choice",dict(Counter((r["action_hit"],r["fit_hit"]) for r in rows)))


if __name__=="__main__":
    main()
