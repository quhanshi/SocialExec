"""Offline Avalon rollouts on the same 960 openings. Never supply labels to a policy."""
from itertools import combinations
from pathlib import Path
import json
import sys
if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
from upper_play import original, run, fingerprint, check
from reference_avalon import analyze
from measure_social import write

OUT = run.ROOT/"docs/reports/upper_bound_1218"
POLICIES = ("hard","votes","full")


def decide(view, policy):
    """Use only fields provided to the seat. Break ties from public data alone."""
    seat, log, size = view["evaluated_seat_id"],view["public_log"],view["team_size"]
    candidates = analyze(seat,log)[policy]
    check(bool(candidates),"No candidate left under the hypothesized strategy")
    team = tuple(view["current_team"])
    supports = {g:sum(set(g)<=set(c) for c in candidates) for g in combinations(range(5),size)}
    if not team:
        best = max(supports.values())
        pick = min((g for g,score in supports.items() if score==best),key=lambda g:fingerprint([seat,log,g]))
        return dict(action="propose_team",team=list(pick))
    return dict(action="vote_team",approve=2*supports[team]>=len(candidates))


def rollout(task,policy):
    adapter = run.av.AvalonBenchmarkAdapter()
    state = adapter.initialize(task.opening,seed=task.opening.env_seed+1000*task.repeat)
    while not adapter.is_terminal(state):
        v = adapter.seat_view(state,state.evaluated_seat_name).extra_visible
        action = decide(v,policy)
        adapter.execute_action(state,adapter.parse_action(state,json.dumps(action)))
    return adapter.score(state)


def main():
    rows = []
    for task,path in original("av"):
        scores = {"model":json.loads(path.read_bytes())["final_score"]}
        scores.update({name:rollout(task,name) for name in POLICIES})
        row = dict(key=task.record_key,case=task.opening.opening_id,seed=task.repeat)
        for name,s in scores.items():
            for k,field in (("win","good_victory"),("three","reached_three_quest_successes")):
                row[name+"_"+k] = int(s[field])
        rows.append(row)
    check(len(rows)==960,"Missing games")
    OUT.mkdir(exist_ok=True,parents=True)
    write(OUT/"avalon_games.csv",sorted(rows,key=lambda r:r["key"]))
    print({k:sum(r[k] for r in rows) for k in rows[0] if k.endswith(("_win","_three"))})


if __name__=="__main__":
    main()
