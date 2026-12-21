"""Reconstruct exact, seat-visible prediction vectors in Docker. Never infer identity from rule names."""
import ast
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from unittest.mock import patch

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.workspace import rules
from .rollout import (PIN, SEAT, ShellWorkspace, ShellBackend, IMAGE, ARM, workspace_options, load, p, check,
                      unified, feedback, HERE)


def majority(values):
    c = Counter(values)
    return None if c[0]==c[1] else int(c[1]>c[0])


def group(rows):
    """The order of misses and None coverage matter, as does the current forecast."""
    buckets = {}
    for name,vector in rows.items():
        if vector[-1] is not None:
            buckets.setdefault(tuple(vector),[]).append(name)
    return buckets


def inspect_script(projections, source, registered, manifest):
    code = source["text"].encode("utf-8")
    check(not source["clipped"] and sha256(code).hexdigest()==source["sha256"]==registered["version"],"program")
    reversed_args = [fn.name for fn in ast.walk(ast.parse(code)) if isinstance(fn,ast.FunctionDef)
                     and [a.arg for a in fn.args.args]==["opp","my"]]
    ws = ShellWorkspace(episode="vectors",seat=SEAT,backend=ShellBackend(image=IMAGE),**workspace_options(ARM))
    check(ws.manifest()==manifest,"workspace")
    ws.forecast_benchmark = "rhs"
    for proj in projections:
        ws.begin_turn(**deepcopy(proj))
    ws.files[unified.AUTO] = code
    # Inspect the actual guest return at the call to the unmodified host validator.
    with patch.object(rules,"bind",wraps=rules.bind) as capture:
        ws.dispatch("bash",{"command":unified.RUN_CHECK},scheduled=True)
    e = ws.audit[-1]
    check(unified._complete(e) and capture.call_count==1,"execution")
    e["result_delivered"] = True
    fc = feedback.commit([e],ws.files)
    check(fc=={k:v for k,v in registered.items() if k!="revision"},"forecast drift")
    payload = capture.call_args.args[0]["candidates"]
    vectors = {k:tuple(v["past"]+[v["value"]]) for k,v in payload.items()}
    check(all(len(v)==len(projections) for v in vectors.values()),"missing values")
    return vectors,reversed_args


def measure(seed,opp):
    source,history,turns,_,_,meta,guest = load(seed,opp)
    projections,rows = [],[]
    with p.replay(source,history,prior_views=projections) as (adapter,state):
        check(p._digest(projections)==meta["prior_views_sha256"],"opening")
        for n,t in enumerate(turns,13):
            check(p._digest(asdict(adapter.seat_view(state,SEAT)))==t["visible_sha256"],"history")
            projections.append(p._trial_projection(adapter,state,SEAT,n))
            maps = {}
            for name,kind in (("auto.py","forecast"),("trial.py","trial_forecast")):
                f = t["audit"].get(kind)
                if not f:
                    continue
                vectors,rev = inspect_script(projections,t["files"][name],f,guest)
                maps[kind] = vectors[f["primary"]]
                buckets = group(vectors)
                raw = [v[-1] for v in vectors.values() if v[-1] is not None]
                distinct = [v[-1] for v in buckets]
                check(Counter(map(str,raw))==f["distribution"],"counts")
                recorded, = [x for x in t["audit"]["bash_audit"]
                             if x.get("forecast_committed" if kind=="forecast" else "trial_committed")]
                rows.append(dict(seed=seed,opponent=opp,turn=n,script=name,primary=f["primary"],
                                 stage=recorded.get("trial_event","active"),reversed_args=" ".join(rev),
                                 names=len(raw),unique=len(distinct),affected=int(len(raw)!=len(distinct)),
                                 groups=" / ".join("=".join(names) for names in buckets.values() if len(names)>1),
                                 ones=sum(raw),unique_ones=sum(distinct),majority=majority(raw),
                                 distinct_majority=majority(distinct),changed=int(majority(raw)!=majority(distinct)),
                                 primary_matches_active_vector=int(kind!="forecast" and
                                                                  maps[kind]==maps["forecast"]),
                                 version=f["version"]))
            # Only after vector comparison advance the recorded actions.
            a,err,_ = adapter.parse_action(state,SEAT,t["submitted"])
            check(a is not None,err)
            payoff = p.branch(adapter,state,a)
            check(payoff==t["outcome"],"score")
            for row in rows:
                if row["turn"]==n:
                    row.update(choice=payoff["choice"],observed=payoff["opponent_choice"])
    print(seed,opp,len(rows),flush=True)
    return rows


def main():
    rows = [x for unit in PIN for x in measure(*unit)]
    check(len(rows)==39,"registrations")
    for script in ("auto.py","trial.py"):
        r = [x for x in rows if x["script"]==script]
        print(script,len(r),{k:sum(x[k] for x in r) for k in ("affected","changed","primary_matches_active_vector")})
    csv_report(HERE/"duplicates.csv",rows)


if __name__=="__main__":
    main()
