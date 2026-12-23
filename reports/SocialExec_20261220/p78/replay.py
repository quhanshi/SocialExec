"""Re-score P76 and P78's saved action sequences in the native engine. No agents or gateway."""
from reports.SocialExec_20261220.p65.evaluate import opening
from reports.SocialExec_20261220.p66.core import table, read, save_table
from reports.SocialExec_20261220.p67 import world
from .study import HERE, conditions, previous


def verify(label, source, tasks, expected):
    assert set(source)==set(tasks) and {(pair,a) for pair,v in source.items() for a in v}==set(expected)
    results=[]
    for pair,arms in source.items():
        t=tasks[pair]
        for arm,data in arms.items():
            moves=[dict(action=int(a)) for a in data] if isinstance(data,str) else data
            assert len(moves)==50 and all(m.get("action") in (0,1) for m in moves)
            with opening(t) as (game,state):
                payoff=[world.advance(game,state,t["evaluated_seat"],m)["payoff"] for m in moves]
                score,end=world.outcome(game,state)
            assert score==sum(payoff)==expected[pair,arm] and end=="completed_50_rounds"
            results.append(dict(study=label,pair=pair,arm=arm,rounds=len(moves),score=score))
    return results


def main():
    expected={}
    for row in table(previous.HERE/"games.csv"):
        key=row["pair"]
        expected[key,row["name"]]=float(row["score"])
        assert expected.setdefault((key,"base"),float(row["base"]))==float(row["base"])
    tasks={r["pair"]:r["task"] for r in previous.old.dev()+previous.more()}
    audit=verify("P76",read(previous.HERE/"trajectories.json"),tasks,expected)
    expected={(r["pair"],arm):float(r[arm]) for r in table(HERE/"pairs.csv")
              for arm in ("base","feedback","vote","rotated")}
    audit+=verify("P78",read(HERE/"moves.json"),{t["pair_key"]:t for t in conditions()},expected)
    assert len(audit)==168
    save_table(HERE/"replay.csv",audit)
    print(len(audit),"complete trajectories,",sum(row["rounds"] for row in audit),"native moves")


if __name__=="__main__":
    main()
