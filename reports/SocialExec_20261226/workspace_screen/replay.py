"""Offline RHS workspace probes. Model-written Python runs only in the project's isolated guest."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import csv
import json

from reports.SocialExec_20261220.p80 import observations, provenance
from reports.SocialExec_20261220.p80.author import HERE, canonical, read
from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.experiments.socialexec_study import rhs

OUT = Path(__file__).resolve().parent
SOURCE = Path("src/socialrsi/experiments/socialexec_loop/guest")
CACHE = Path("runs/verification/rhs_workspace_replay_20261226")
ANCHORS = ("i06", "m01", "n10")
IMAGE = read(HERE/"development.json")["image"]


def candidates():
    with (HERE/"candidates.csv").open(encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader(f) if r["eligible"] == "True"]


def observations_for(name):
    rows = observations.parent_rows(name)
    own = observations.observations(name)
    result = []
    for (row, t), signs in zip(rows, read(HERE/"observations"/(name+".json"))["payoffs"], strict=True):
        seeker = row["seat"] == "seeker"
        acts = row["actions"]
        observed = "".join(a if (s == "+") == seeker else str(1-int(a)) for a, s in zip(acts, signs, strict=True))
        result.append((row["seat"], acts, observed))
    assert Counter(result) == Counter((r["role"], r["own"], r["observed"]) for r in own)
    return result


# Only already observed moves are sent, one new reveal at a time. Each row has separate
# private memory. Inputs to advise are copies, with the original deterministic seed.
GUEST = """
import json, random, copy, importlib, strategy, signals
from loop_events import probability

def one(role, h, mem, forecast):
    turn = len(h) + 1
    c = dict(seat=role, round=turn, people=['seeker','hider'], role=role, round_no=turn, max_rounds=50,
             cumulative_payoff=sum(r['my_payoff'] for r in h), round_history=h)
    importlib.reload(signals)
    importlib.reload(strategy)
    random.seed(json.dumps(c, sort_keys=True, separators=(',', ':')))
    move, ev = strategy.advise(copy.deepcopy(c), copy.deepcopy(h), mem)
    assert set(move)=={'action'} and type(move['action']) is int and move['action'] in (0,1)
    if forecast:
        return [move['action'], ev.get('pred'), probability('rhs',{},move,ev)]
    return move['action']

def play(last):
    output = []
    same_prefix = {}
    assert len(last)==len(roles)
    for i, (role, feedback) in enumerate(zip(roles, last)):
        h = histories[i]
        if feedback:
            a,b = map(int,feedback)
            reward = 1 if (a==b)==(role=='seeker') else -1
            h.append(dict(round=len(h)+1,my_choice=a,opponent_choice=b,my_payoff=reward))
        key = json.dumps([role,h,memories[i]],separators=(',',':'))
        if key not in same_prefix:
            result = one(role,h,memories[i],forecast)
            same_prefix[key] = json.dumps([result,memories[i]],allow_nan=False)
        result, memories[i] = json.loads(same_prefix[key])
        output.append(result)
    print(json.dumps(output,separators=(',',':'),allow_nan=False))

memories = [{} for _ in roles]
histories = [[] for _ in roles]
"""


def probe(name, histories, steps, forecast=False):
    ws = provenance.load_program(name)
    files = dict(ws.checkout("rhs"))
    for f in ("loop_events.py", "loop_evidence.py"):
        files[f] = (SOURCE/f).read_bytes()
    key = canonical([name, ws.sha256, histories, IMAGE, steps, forecast, GUEST, canonical(
        [files[k].decode() for k in sorted(files)])])
    path = CACHE / (name+"-"+key[:16]+".json")
    if path.is_file():
        item = read(path)
        assert item["key"] == key and item["sha"] == ws.sha256 and item["hash"] == canonical(item["answers"])
        return item["answers"]
    roles = [r[0] for r in histories]
    prefix = f"roles={roles!r}\nforecast={forecast!r}\n" + GUEST
    answers = [[] for _ in roles]
    with closing(python_session(IMAGE, None, files=files)) as guest:
        for k in range(steps):
            last = [a[k-1]+b[k-1] if k else "" for _, a, b in histories]
            reply = guest.run_code(prefix+f"\nplay({last!r})", timeout_s=10)
            if not reply.get("ok") or reply.get("truncated"):
                raise ValueError((name, k, reply.get("stderr","")[-450:]))
            prefix = ""
            rows = json.loads(reply["stdout"])
            for record, value in zip(answers, rows, strict=True):
                record.append(value)
    CACHE.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(dict(key=key, sha=ws.sha256, hash=canonical(answers), answers=answers)),encoding="utf8")
    return answers


def scores(choices, rows):
    result = []
    for seq,(role,own,other) in zip(choices,rows,strict=True):
        assert len(seq)==len(own)==len(other)==50 and set(seq)<={0,1}
        result.append(sum(1 if (a==int(b))==(role=="seeker") else -1 for a,b in zip(seq,other,strict=True)))
    return result


def screen(worker_count=4, only=()):
    data = [t for t in candidates() if not only or t["name"] in only]
    histories = [r for anchor in ANCHORS for r in observations_for(anchor)]
    print("Frozen histories", len(histories), "candidates", len(data),flush=True)

    def run(row):
        name = row["name"]
        choices = probe(name, histories, 50)
        if name in ANCHORS:
            offset = 12*ANCHORS.index(name)
            assert all("".join(map(str,choices[i]))==histories[i][1] for i in range(offset,offset+12)), name
        return name,scores(choices,histories)

    results = {}
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        for name, raw in pool.map(run,data):
            results[name] = raw
            if len(results)%8==0 or len(results)==len(data):
                print("verified", len(results), "of", len(data),flush=True)
    return results


def controlled():
    paths = [r for pair in rhs.pairs() for r in pair]
    history = [(p["role"],"".join(map(str,p["focal"])),"".join(map(str,p["other"]))) for p in paths]
    output = probe("p03",history,max(rhs.CHECKS)+1,True)
    rows = []
    for i,(r, seq) in enumerate(zip(paths,output,strict=True)):
        s = r["matching_round"]
        if i%2:
            assert seq[:s] == output[i-1][:s]
        for k in rhs.CHECKS:
            a, direction, p = seq[k]
            assert direction in (None,0,1) and 0<=p<=1
            assert direction is None or (a==direction)==(r["role"]=="seeker")
            y, q = r["other"][k], r["q"][k]
            recent = rhs.reference(rhs.visible(r,k,{},False).facts)["Frequency4"]
            rows.append(dict(pair=r["pair"],branch="switch" if r["switch"] else "stable",
                             k=k, age=k-s+1,noise=r["noise"], role=r["role"],direct=direction, p=p,
                             brier=(p-y)**2, mse=(p-q)**2, correct=None if direction is None else int(y==direction),
                             neutral_mse=(0.5-q)**2, recent_mse=(recent-q)**2,recent_brier=(recent-y)**2))
    return rows


if __name__ == "__main__":
    screen()
    print("Controlled predictions",len(controlled()))
