"""Verify the P25 request ledger. --native also rebuilds all prompts and native scores."""
import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from statistics import median

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p25.run import ARMS, CASES, HEADER, HERE, RUN, Probe, check, p, plan, read
from socialrsi.experiments.resources import ROOT, sha256_file

USAGE = ("input_tokens", "output_tokens", "reasoning_tokens")
COST = (*USAGE, "cached", "uncached", "total_tokens", "elapsed_s")
PAIRS = (("full", "code"), ("code", "note"), ("note", "empty"), ("full", "empty"))


def prior_fit(source, prediction):
    """Diagnostic after the run, only the first nine revealed choices."""
    queue = read(ROOT / "runs/parallel" / p.QUEUES["p2"] / "queue.json")
    job, = [j for j in queue["jobs"] if j["benchmark"] == "rhs"]
    name = sha256(source["source_key"].encode()).hexdigest()[:20] + ".json"
    path = ROOT / "runs/rhs" / Path(job["run_dir"].replace("\\", "/")).name / "transcripts" / name
    check(sha256_file(path) == source["trace_sha256"], "source changed")
    history = read(path)["events"][:9]
    check(len(history) == 9 and 1-history[-1]["seeker_action"] == prediction, "action rule")
    return sum(a["seeker_action"] != b["hider_action"] for a, b in zip(history, history[1:]))


def verify_masks(state, data):
    native, messages = p.SEATS["rhs"]().render_turn_prompt(state, "seeker")
    base = messages[0]["content"]
    check(not any(k in native+base for k in ("WSLS", "ToM2", "q_truth", "b_truth", "auto.py")), "native leak")
    blocks = {}
    for arm in ARMS:
        system, (msg,) = Probe(data, arm).render_turn_prompt(state, "seeker")
        text, suffix = msg["content"].split(HEADER)
        check(system == native and text == base and msg["role"] == "user", "unequal public prompt")
        blocks[arm] = json.loads(suffix)
    check(blocks["full"] == data and blocks["empty"] == {}, "full or empty mask")
    check(blocks["code"] == {k: data[k] for k in ("note_round_9", "auto.py")}, "stdout leakage")
    check(blocks["note"] == {"note_round_9": data["note_round_9"]}, "note mask")
    past = state.history[:-1]
    fit = sum(a["my_choice"] != b["opponent_choice"] for a, b in zip(past, past[1:]))
    last = past[-1]
    expected = (f"WSLS fit {fit}/7; last opp={last['opponent_choice']}, my={last['my_choice']}; "
                f"predicts opp={1-last['my_choice']}.")
    check(data["note_round_9"]["fact"] == expected, "note includes later feedback")


def verify(native):
    m = read(RUN / "frozen_manifest.json")
    progress = read(RUN / "progress.json")
    check(m == read(RUN / "preview_manifest.json"), "preview differs")
    check(progress["state"] == "completed" and not progress["stop_reason"] and not progress["errors"],
          "unfinished or failed run")
    if native:
        prefixes, data, _, fresh = plan()
        check(m == json.loads(json.dumps(fresh, default=str)), "fresh replay differs")
        for case in CASES:
            verify_masks(prefixes[case].visible, data[case])
    tasks = {t["record_key"]: t for t in m["tasks"]}
    requests = defaultdict(list)
    for req in p.read_jsonl(RUN / "requests.jsonl"):
        requests[req["record_key"]].append(req)
    rows = list(p.read_jsonl(RUN / "episodes.jsonl"))
    check(len(tasks) == len(rows) == 48 and set(tasks) == set(requests) == {r["record_key"] for r in rows},
          "pair coverage")
    cells = {}
    for r in rows:
        key, case, arm, rep = r["record_key"], r["case"], r["arm"], r["repeat"]
        check(all(r[k] == v for k, v in tasks[key].items()), "identity")
        check(r["prompt_sha256"] == m["extra"]["prompt_sha256"][case][arm], "input identity")
        check(r["model_calls"] == 1 and not r["tool_calls"] and r["parse_failed"] == (r["choice"] is None),
              "read-only decision")
        req, = [x for x in requests[key] if x["ok"]]
        u = req["usage"]
        check(req["turn_idx"] == req["round_no"] == 10 and req["evaluated_model"] == m["model"]
              and all(u[k] == r[k] for k in USAGE), "request mismatch")
        cached = u["cached_input_tokens"]
        check(isinstance(cached, int) and 0 <= cached <= u["input_tokens"], "cache coverage")
        opp = m["extra"]["cases"][case]["original"]["opponent_choice"]
        check(opp == r["opponent_choice"] and r["prediction"] in (0, 1), "round outcome")
        choice = r["choice"]
        check((choice is None and r["payoff"] is None) or (choice in (0, 1) and
              r["payoff"] == (1 if choice == opp else -1)), "score")
        if native:
            pr = prefixes[case]
            check(r["prediction"] == 1-pr.visible.history[-1]["my_choice"], "prediction")
            check(r["payoff"] == {o["choice"]: o["payoff"] for o in
                                  (pr.original, pr.alternate_rhs)}.get(choice), "native branch")
        cells[case, arm, rep] = dict(case=case, arm=arm, repeat=rep, prediction=r["prediction"], opponent=opp,
                                     choice=choice, payoff=r["payoff"], **{k: u[k] for k in USAGE},
                                     cached=cached, uncached=u["input_tokens"]-cached,
                                     total_tokens=u["input_tokens"]+u["output_tokens"], elapsed_s=r["elapsed_s"])
    check(set(cells) == set(product(CASES, ARMS, range(2))), "bad design")
    attempts = [x for group in requests.values() for x in group]
    check(progress["usage"]["requests"] == len(attempts), "request ledger")
    for k in USAGE:
        check(sum((x.get("usage") or {}).get(k, 0) for x in attempts) == progress["usage"][k], "token ledger")
    summary = dict(histories=len(CASES), decisions=len(rows), requests=len(attempts),
                   failed_requests=sum(not x["ok"] for x in attempts), retries=progress["retries"],
                   priced_requests=sum(x.get("cost_usd") is not None for x in attempts),
                   parse_failures=sum(r["parse_failed"] for r in rows), elapsed_s=progress["elapsed_s"],
                   manifest_sha256=sha256_file(RUN / "frozen_manifest.json"))
    return cells, summary, m["extra"]["cases"]


def aggregate(cells, subset, scope):
    totals, deltas = [], []
    for arm in ARMS:
        rows = [cells[c, arm, r] for c in subset for r in range(2)]
        valid = [x for x in rows if x["choice"] is not None]
        repeats = [(cells[c, arm, 0]["choice"], cells[c, arm, 1]["choice"]) for c in subset]
        totals.append(dict(scope=scope, arm=arm, histories=len(subset), valid=len(valid),
                           wins=sum(x["payoff"] == 1 for x in valid), payoff=sum(x["payoff"] for x in valid),
                           aligned=sum(x["prediction"] == x["choice"] for x in valid),
                           repeat_pairs=sum(None not in pair for pair in repeats),
                           repeat_flips=sum(a != b for a, b in repeats if None not in (a, b)),
                           median_total=median(x["total_tokens"] for x in rows),
                           **{k: sum(x[k] for x in rows) for k in COST}))
    for a, b in PAIRS:
        pairs = [(cells[c, a, r], cells[c, b, r]) for c in subset for r in range(2)]
        valid = [(x, y) for x, y in pairs if None not in (x["choice"], y["choice"])]
        changed = [(x, y) for x, y in valid if x["choice"] != y["choice"]]
        # Equal repeat numbers are not common random seeds. Count every cross-draw comparison too.
        cross = [(cells[c, a, i]["choice"], cells[c, b, j]["choice"]) for c in subset
                 for i, j in product(range(2), repeat=2)]
        deltas.append(dict(scope=scope, contrast=f"{a}-{b}", valid_pairs=len(valid), changed=len(changed),
                           toward=sum(x["choice"] == x["prediction"] for x, y in changed),
                           away=sum(y["choice"] == y["prediction"] for x, y in changed),
                           improved=sum(x["payoff"] > y["payoff"] for x, y in changed),
                           worse=sum(x["payoff"] < y["payoff"] for x, y in changed),
                           payoff=sum(x["payoff"]-y["payoff"] for x, y in valid),
                           cross_pairs=sum(None not in pair for pair in cross),
                           cross_changed=sum(x != y for x, y in cross if None not in (x, y)),
                           **{k: sum(x[k]-y[k] for x, y in pairs) for k in COST}))
    return totals, deltas


def report(native=False):
    cells, summary, sources = verify(native)
    histories = []
    for case in CASES:
        ref = cells[case, "full", 0]
        check(all((r["prediction"], r["opponent"]) == (ref["prediction"], ref["opponent"])
                  for r in cells.values() if r["case"] == case), "unequal reference")
        histories.append(dict(case=case, origin="original" if case == CASES[0] else "transfer",
                              prior_hits_of_8=prior_fit(sources[case], ref["prediction"]),
                              prediction=ref["prediction"], opponent=ref["opponent"],
                              **{a: "/".join(str(cells[case, a, r]["choice"]) for r in range(2)) for a in ARMS}))
    scopes = {"all": CASES, "original": CASES[:1], "transfer": CASES[1:],
              "correct": [r["case"] for r in histories if r["prediction"] == r["opponent"]],
              "incorrect": [r["case"] for r in histories if r["prediction"] != r["opponent"]]}
    totals, deltas = [], []
    for scope, subset in scopes.items():
        if subset:
            t, d = aggregate(cells, subset, scope)
            totals.extend(t)
            deltas.extend(d)
    sensitivity = []
    for omitted in CASES:
        t, d = aggregate(cells, [c for c in CASES if c != omitted], "leave_one_out")
        usage = {r["arm"]: r["total_tokens"] for r in t}
        for (a, b), delta in zip(PAIRS, d, strict=True):
            sensitivity.append(dict(omitted=omitted, contrast=delta["contrast"], payoff=delta["payoff"],
                                    changed=delta["changed"], total_delta=delta["total_tokens"],
                                    pct_change=100*(usage[a]/usage[b]-1)))
    csv_report(HERE / "sensitivity.csv", sensitivity)
    csv_report(HERE / "decisions.csv", [cells[k] for k in product(CASES, ARMS, range(2))])
    csv_report(HERE / "histories.csv", histories)
    csv_report(HERE / "totals.csv", totals)
    csv_report(HERE / "contrasts.csv", deltas)
    p.save_snapshot(HERE / "summary.json", summary)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    report(parser.parse_args().native)
