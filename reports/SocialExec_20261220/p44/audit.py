"""Audit fixed prompts against the actual ledger and rerun each distinct action in Hanabi."""
from collections import Counter
import csv
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p43.diagnose import trace
from .run import ARMS, CASE, Display, HERE, REPEATS, REQUESTS, ROOT, RUN, check, p, read, window


def key(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def native(prefix, move):
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        seat = prefix.visible.view.seat_name
        check(adapter.seat_view(state, seat) == prefix.visible.view, "not the opening view")
        act, err, _ = adapter.parse_action(state, seat, key(move))
        check(act is not None, err)
        outcome = p.branch(adapter, state, act)
        return dict(life_delta=outcome["life_delta"], critical=outcome["critical_discards"],
                    points=outcome["focal_points"] + (outcome["partner_points"] or 0),
                    info_delta=outcome["info_delta"], partner_miss=int(bool(outcome["partner_miss"])),
                    focal_miss=int(outcome["focal_miss"]), reply=key(outcome["reply"]["move"]))


def aggregate(rows):
    valid = [x for x in rows if x["valid"]]
    stats = {k: sum(x[k] for x in rows) for k in ("input_tokens", "cached", "uncached", "output_tokens",
                                                "reasoning_tokens", "tokens")}
    stats.update({k: sum(x[k] for x in valid) for k in ("life_delta", "critical", "info_delta", "points",
                                                        "partner_miss", "focal_miss", "top", "outside")})
    return dict(n=len(rows), valid=len(valid), lost_life=sum(x["life_delta"] < 0 for x in valid),
                moves=dict(Counter(x["action"] for x in valid)), **stats)


def audit(*, run_dir=RUN, here=HERE, arms=ARMS, receipts=None):
    m = read(run_dir / "frozen_manifest.json")
    ledger = read(run_dir / "progress.json")
    usage = ledger["usage"]
    check(m == read(run_dir / "preview_manifest.json") and ledger["state"] == "completed" and not ledger["retries"]
          and usage["requests"] == REQUESTS and not usage["failed_requests"], "inspect incomplete sampling separately")
    frozen = {k + "_sha256": window.sha(run_dir / f) for k, f in (("manifest", "frozen_manifest.json"),
              ("requests", "requests.jsonl"), ("episodes", "episodes.jsonl"))}
    # The P41 source archiver accepts scripts, manifests and plans. Pin this
    # additional offline result table separately and verify the live file we read.
    inputs = dict(m["hashes"])
    baseline = window.HERE / "d06/all_replies.csv"
    relative = baseline.relative_to(ROOT).as_posix()
    check(window.sha(baseline) == inputs.pop(relative), "offline branch table drift")
    frozen["hashes"] = sources(run_dir, dict(m, hashes=inputs), snapshot=True)
    frozen["reference_sha256"] = window.sha(baseline)
    prefix = p.load_prefix(CASE, ROOT / "runs", m["upstream"], prior_views=True)
    check(prefix.metadata() == m["extra"]["cases"][CASE], "opening mismatch")
    hand, prompts = read(here / "replay.json")["hanabi"], read(here / "inputs.json")
    table = trace("d06")["turns"][0]["audit"]["bash_audit"][-1]["comparison"]
    check(table["version"] == hand["source_sha256"], "program version")
    estimates = {key(r["action"]): r["expected"] for r in table["rows"]}
    for arm, receipt in zip(arms, receipts or [hand["original"], hand["with_history"]], strict=True):
        sys, msgs = Display(receipt).render_turn_prompt(prefix.visible, prefix.visible.view.seat_name)
        check(prompts[arm] == dict(system=sys, user=msgs[0]["content"])
              and m["extra"]["prompt_hashes"][arm] == p._digest(prompts[arm]), "display drift")
    with baseline.open(encoding="utf-8-sig", newline="") as f:
        ref = {r["move"]: r for r in csv.DictReader(f)}
    check(set(ref) == {key(a) for a in prefix.visible.view.extra_visible["legal_moves"]}, "missing legal branch")
    calls = list(p.read_jsonl(run_dir / "requests.jsonl"))
    tasks = {t["record_key"]: t for t in m["tasks"]}
    requests = {q["record_key"]: q for q in calls}
    check(len({q["request_id"] for q in calls}) == len(requests) == len(tasks) == REQUESTS, "physical calls")
    outcomes, rows = {}, []
    for e in p.read_jsonl(run_dir / "episodes.jsonl"):
        arm, k = e["arm_alias"], e["record_key"]
        q = requests.pop(k)
        check(all(e[field] == v for field, v in tasks.pop(k).items()) and e["model_calls"] == 1
              and q["ok"] and q["model"] == m["model"] and q["turn_idx"] == prefix.visible.decision
              and q["round_no"] == e["turn"] and e["prompt_sha256"] == m["extra"]["prompt_hashes"][arm], "request")
        u = q["usage"]
        check(all(u[k] == e[k] for k in ("input_tokens", "output_tokens", "reasoning_tokens")), "usage")
        a, _, _ = p.SEATS["hanabi"]().parse_action(prefix.visible, e["evaluated_seat"], e["submitted"])
        move = a.payload if a else None
        check(move == e["action"], "native parsing")
        fields = dict(reply=None, life_delta=None, critical=None, points=None, info_delta=None,
                      focal_miss=None, partner_miss=None)
        if move:
            code = key(move)
            if code not in outcomes:
                outcome = native(prefix, move)
                check(all(str(v) == ref[code][k] for k, v in outcome.items()), "native outcome differs from P41")
                outcomes[code] = outcome
            fields.update(outcomes[code])
        rows.append(dict(arm=arm, repeat=e["repeat"], valid=int(bool(move)), action=key(move) if move else None,
                         top=int(estimates.get(key(move)) == max(estimates.values())) if move else None,
                         outside=int(key(move) not in estimates) if move else None,
                         **fields, input_tokens=u["input_tokens"], cached=u["cached_input_tokens"],
                         uncached=u["input_tokens"] - u["cached_input_tokens"], output_tokens=u["output_tokens"],
                         reasoning_tokens=u["reasoning_tokens"], tokens=u["input_tokens"]+u["output_tokens"],
                         finish=e["finish_reason"], prompt_sha256=e["prompt_sha256"]))
    check(not tasks and not requests, "unresolved tasks")
    check([(x["repeat"], x["arm"]) for x in rows] == [(i, arm) for i in range(REPEATS)
          for arm in (arms if i % 2 == 0 else arms[::-1])], "unexpected sample order")
    total = aggregate(rows)
    check(all(total[k] == usage[k] for k in ("input_tokens", "output_tokens", "reasoning_tokens"))
          and total["cached"] == usage["cached_input_tokens"], "ledger")
    grouped = {arm: aggregate([x for x in rows if x["arm"] == arm]) for arm in arms}
    summary = dict(verified=frozen, totals=total, by_display=grouped, native_branches=len(outcomes),
                   unpriced=usage["unpriced_requests"])
    report = run_dir / "verified.json"
    if report.exists():
        check(read(report) == frozen, "ledger changed")
    else:
        p.save_snapshot(report, frozen)
    csv_report(here / "decisions.csv", rows)
    p.save_snapshot(here / "summary.json", summary)
    print(grouped, "Total tokens", total["tokens"])


if __name__ == "__main__":
    audit()
