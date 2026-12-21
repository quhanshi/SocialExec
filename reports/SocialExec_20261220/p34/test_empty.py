"""Inspect the actual frozen inputs. No model, Docker or native engine needed."""
import json
from pathlib import Path
import re

OPENINGS = json.loads(Path(__file__).with_name("openings.json").read_bytes())


def test_clean_openings():
    text = {k.rsplit("::",1)[0]:v for k,v in OPENINGS.items() if k.endswith("::text_base")}
    assert len(text)==6 and len(OPENINGS)==12
    assert len({entry["user"] for entry in text.values()})==6
    for key,a in text.items():
        b = OPENINGS[key+"::socialexec_v3"]
        assert a["user"]==b["user"]
        assert a["tools"] is None and [t["name"] for t in b["tools"]]==["bash"]
        assert b["system"].startswith(a["system"]+"\n\n")
        assert "w.predict" in b["system"] and "w.trials" in b["system"]
        assert not any(term in json.dumps(b) for term in
                       ("WSLS","ToM2","q_truth","b_truth","Last resolved forecast","Your private work",
                        "scheduled data","Rule A","Rule B","Rule C","Rule D","You planned to edit"))


def test_visible_rounds_and_payoff():
    for x in OPENINGS.values():
        u = x["user"]
        assert u.startswith("Current round: 13 / 50\nCompleted rounds: 12")
        rows = re.findall(r"Round (\d+): you=(\d), opponent=(\d), payoff=(-?\d+)",u)
        assert [int(row[0]) for row in rows]==list(range(1,13))
        assert all(int(r)==(1 if a==b else -1) for _,a,b,r in rows)
        assert "Your cumulative payoff: "+str(sum(int(r) for *_,r in rows))+"\n" in u
