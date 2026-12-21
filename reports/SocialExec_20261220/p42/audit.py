"""Offline P41/P42 reconciliation and CT b32 case study. Never execute the model's files."""
import ast
import hashlib
import json

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.workspace import domain
from .run import CAP, HERE, ROOT, analyze, check, eligible, original as project, p, read, root, same_openings, sha


def ledger():
    """Count requests once across experiments, without mixing their outcome denominators."""
    primary = read(project.HERE / "summary.json")
    series, calls, ids = [], [], set()
    check(eligible("b32") and not any(eligible(h) for h in ("d06", "d07")), "unexpected follow-up")
    same_openings("b32")
    for study, case in [("P41", c) for c in project.CASES] + [("P42", "b32")]:
        followup = study == "P42"
        dest = HERE if followup else project.HERE
        folder = root(case) if followup else project.folder(case)
        before = read(dest / case / "summary.json")
        stats, _, _, current = analyze.inspect(case, root=folder, dest=dest)
        check(stats == before and not ids.intersection(current), "usage or request identity changed")
        ids.update(current)
        m = read(folder / "frozen_manifest.json")
        cap = CAP if followup else 6144
        check(m["budget"]["max_tokens_per_call"] == cap and m["extra"]["steps"] == (1 if followup else 2),
              "cap or horizon")
        if followup:
            base = project.folder(case) / "frozen_manifest.json"
            check(m["extra"]["p41_sha256"] == sha(base), "reference changed")
            ref = read(base)
            check(all(m[k] == ref[k] for k in ("model", "effort", "shell_workspaces", "upstream", "docker_image_id"))
                  and m["budget"] == {**ref["budget"], "max_tokens_per_call": CAP}, "protocol drift")
        for e in p.read_jsonl(folder / "episodes.jsonl"):
            for t in read(folder / e["trace"])["turns"]:
                for i, c in enumerate(t["call_records"], 1):
                    check(c["requested_max_tokens"] == cap and c["output_tokens"] <= cap, "request cap")
                    if case == "b32":
                        calls.append(dict(study=study, arm=e["arm_alias"], number=i, stage=c["stage"],
                                          cap=cap, end=c["finish_reason"], input=c["input_tokens"],
                                          output=c["output_tokens"], reasoning=c["reasoning_tokens"],
                                          above_6144=int(c["output_tokens"] > 6144)))
        fields = ("decisions", "valid", "invalid", "model_calls", "length_stops", "repair", "tokens",
                  "cached", "uncached", "output_tokens", "reasoning_tokens", "unpriced", "manifest_sha256")
        series.append(dict(study=study, case=case, cap=cap, **{k: stats[k] for k in fields}))
    check(sum(x["model_calls"] for x in series) == len(ids), "coverage")
    for field in fields[:-1]:
        check(sum(x[field] for x in series if x["study"] == "P41") == primary["total"][field], field)
    csv_report(HERE / "series.csv", series)
    csv_report(HERE / "b32" / "requests.csv", calls)
    print(len(ids), "unique requests,", sum(x["tokens"] for x in series), "tokens including incomplete decisions")


def constant_forecast(turn, filename, key):
    """Describe the two saved CT functions in this case only, by syntax, not execution."""
    saved = turn["files"][filename]
    forecast = turn["audit"][key]
    code = saved["text"]
    check(not saved["clipped"] and hashlib.sha256(code.encode()).hexdigest() ==
          saved["sha256"] == forecast["version"], "program version")
    tree = ast.parse(code)
    fn, = [x for x in tree.body if isinstance(x, ast.FunctionDef)]
    ret = fn.body[-1]
    check(all(isinstance(x, ast.Expr) and isinstance(x.value, ast.Call) and isinstance(x.value.func, ast.Name)
              and x.value.func.id == "print" for x in fn.body[:-1]), "unexpected computation")
    check(isinstance(ret, ast.Return) and isinstance(ret.value, ast.Constant)
          and ret.value.value == forecast["value"], "nonconstant response")
    rule = forecast["candidates"][forecast["primary"]]
    return dict(file=filename, sha256=saved["sha256"], literal=ret.value.value,
                fit_correct=rule["fit_correct"], fit_total=rule["fit_total"],
                response=turn["outcome"]["reply"]["outcome"])


def offers():
    """Only compare actual proposals and immediate acceptance after the model has acted."""
    folder = root("b32")
    m = read(folder / "frozen_manifest.json")
    name = project.CASES["b32"]
    prefix = p.load_prefix(name, ROOT / "runs", m["upstream"], prior_views=True)
    check(prefix.metadata() == m["extra"]["cases"][name], "different CT state")
    seat = prefix.visible.view.seat_name
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        params = p._trial_projection(adapter, state, seat, prefix.visible.decision)["parameters"]
    by_offer = {}
    for e in p.read_jsonl(folder / "episodes.jsonl"):
        turn, = read(folder / e["trace"])["turns"]
        payload = turn["audit"]["submitted_action"]["payload"]
        check(payload["action"] == "propose", "unexpected action")
        by_offer.setdefault(tuple(payload["offer"]), {})[e["arm_alias"]] = turn["outcome"]
        if e["arm_alias"] == project.NEW:
            checks = [constant_forecast(turn, "auto.py", "forecast"),
                      constant_forecast(turn, "trial.py", "trial_forecast")]
    candidates = [("propose", list(k), v) for k, v in by_offer.items()]
    candidates.append(("accept", params["incoming_offer_for_me"], {}))
    rows = []
    for action, holding, chosen in candidates:
        own, = domain.query("ct", params, {"holdings": [holding]})["rows"]
        raw = {"action": action}
        if action == "propose":
            raw["offer"] = holding
        with p.replay(prefix.source, prefix.history) as (adapter, state):
            check(adapter.seat_view(state, seat) == prefix.visible.view, "branch drift")
            act, err, _ = adapter.parse_action(state, seat, json.dumps(raw))
            check(act is not None, err)
            out = p.branch(adapter, state, act)
            check(out["terminal"] and all(out == recorded for recorded in chosen.values()), "native response")
            check(own["gain"] == out["focal_gain"] and out["terminal_score"] ==
                  (own["gain"] if out["deal_reached"] else 0) - state.actions_count, "own net utility")
            rows.append(dict(action=action, holding=json.dumps(holding), selected=" ".join(chosen),
                             own_gain_if_deal=own["gain"], own_route=json.dumps(own["entered"]),
                             native_reply=(out["reply"] or {}).get("outcome"), deal=out["deal_reached"],
                             fees=state.actions_count, score=out["terminal_score"]))
    csv_report(HERE / "b32" / "offers.csv", rows)
    csv_report(HERE / "b32" / "programs.csv", checks)
    print("CT b32 checked", len(rows), "branches,", len(checks), "registered versions")


if __name__ == "__main__":
    ledger()
    offers()
