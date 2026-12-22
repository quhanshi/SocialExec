"""Audit P61 with the native engines. Raw inputs are read only, with no model or saved-code execution."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
import json
from math import fsum, isclose, isfinite
from statistics import mean

from reports.SocialExec_20261220.p60.verify import FIELDS, counts, game_statistics, replay, write
from reports.SocialExec_20261220.p61.run import (
    ARMS, HERE, MODEL, ROOT, STUDY, check, original, p, panel, read, schedule, sha256_file,
)

GAMES = ("ct", "rhs", "hanabi")
HISTORY = original.HERE / "pairs_scored.csv"
HISTORY_HASH = "37fde4ba95ab580d2a6ce42f599e5cce1d6715bebaf08e396823ff272b2a390c"
KEY = ("game", "item", "seat", "other", "seed")
COUNTS = ("model_calls", "tools", "bash", "manual", "scheduled", "computation", "delivered",
          "bash_errors", "script_reuse", "domain_calls", "domain_delivered", "domain_preview",
          "comparison", "forecast", "suspend",
          "prompt", "followup", "new_version", "conflicts",
          "shown", "changed", "repair", "length")
AGENTS = "src/socialrsi/agents/social_tom/"


def sources(m, snapshot=False):
    """Pin policy files before revision. Engine, input and scoring files must always match the checkout."""
    for name, digest in m["hashes"].items():
        current = ROOT / name
        check(current.resolve().is_relative_to(ROOT.resolve()), "Unexpected source path")
        policy = name.startswith(AGENTS) and name.endswith(".py")
        copy = STUDY / "sources" / digest / current.name
        if current.exists() and sha256_file(current) == digest:
            if policy and snapshot and not copy.exists():
                copy.parent.mkdir(parents=True, exist_ok=True)
                with copy.open("xb") as out:
                    out.write(current.read_bytes())
                check(sha256_file(copy) == digest, "Copy mismatch")
        else:
            check(policy and copy.exists() and sha256_file(copy) == digest, f"Changed input {name}")


def verify_turn(turn, row, manifest, journal):
    audit, budget = turn["audit"], turn["budget"]
    calls, seat = turn["call_records"], row["evaluated_seat"]
    arm = manifest["extra"]["arm"]
    submit = (audit.get("submitted_action") or {}).get("payload")
    review = audit.get("decision_review") or {}
    evidence = audit.get("deliberation") or {}
    reuse = evidence.get("reuse") or {}
    bash, domain = audit.get("bash_audit", []), audit.get("domain_audit", [])
    step = turn["turn_idx"]
    check(turn["seat_name"] == seat and not turn["used_fallback"] and not audit.get("program_submitted"),
          "Unexpected actor or controller action")
    if arm == "A":
        check(not (review or evidence or bash or domain or budget["tool_calls"]), "Extra text intervention")
    else:
        check(evidence["revision"] == manifest["extra"]["control_revision"] and review["mode"] == "grounded"
              and evidence["domain"] == (arm == "SD") and (arm == "SD" or not domain), "Treatment drift")
        check(("visible_checks" in evidence) == (arm == "SD"), "Missing or leaked domain evidence")
        ref = manifest["workspace_by_game"][row["benchmark"]]["api_reference_sha256"]
        check(audit["api_reference_sha256"] == ref, "Reference drift")

    draft = review.get("draft") if arm != "A" else submit
    changed, shown = bool(review.get("changed")), bool(review.get("shown"))
    check(changed == bool(draft and submit and draft != submit), "Draft mismatch")
    check(not changed or (shown and review["status"] == "accepted" and review.get("evidence")), "Uncited change")
    check(sum(c["stage"] == "decision_review" for c in calls) == int(shown), "Unmetered review")
    check(len(calls) == budget["model_calls"] <= 5 and budget["tool_calls"] <= 3, "Turn budget drift")
    check(all(c["requested_max_tokens"] == 32768 and c["requested_effort"] == "low" for c in calls),
          "Request settings differ")
    actual = journal.pop((turn["request_attempt_id"], step), [])
    check([counts(e["usage"]) for e in actual] == [counts(c) for c in calls] and
          all(e["round_no"] == turn["round_no"] for e in actual), "Turn usage mismatch")
    check(counts(budget) == tuple(sum(c.get(k) or 0 for c in calls) for k in FIELDS), "Turn meter drift")
    selection = audit.get("action_comparison")
    summary = audit.get("bash_summary") or {}
    errors = sum(bool(e.get("exit_code") or e.get("timed_out") or e.get("comparison_error")) for e in bash)
    delivered = sum(bool(e.get("result_delivered") and e.get("exit_code") == 0
                         and not e.get("timed_out") and not e.get("comparison_error")) for e in bash)
    return dict(decision=step, round=turn["round_no"], valid=bool(submit), repair=turn["repair_attempted"],
                model_calls=len(calls), length=sum(c.get("finish_reason") == "length" for c in calls),
                token=budget["total_tokens"], tools=budget["tool_calls"], bash=len(bash),
                manual=sum(not e.get("scheduled_check") for e in bash),
                scheduled=sum(bool(e.get("scheduled_check")) for e in bash),
                computation=summary.get("task_computation_calls", 0), delivered=delivered, bash_errors=errors,
                script_reuse=bool(summary.get("cross_turn_script_reuse")),
                domain_calls=len(domain), domain_delivered=sum(bool(e["ok"] and e["result_delivered"]) for e in domain),
                domain_preview="visible_checks" in evidence,
                forecast=bool(audit.get("forecast")), comparison=bool(selection),
                suspend=bool(reuse.get("reason")), reason=reuse.get("reason", ""),
                prompt=bool(reuse.get("prompt_now")), followup=bool(reuse.get("followup")),
                operation=evidence.get("operation", ""), new_version=evidence.get("operation") == "replaced",
                conflicts=evidence.get("conflict_count", 0), trigger=evidence.get("review_reason", ""),
                review=review.get("status", ""), shown=shown, changed=changed,
                draft=json.dumps(draft, separators=(",", ":")) if draft else "",
                submitted=json.dumps(submit, separators=(",", ":")) if submit else "")


def conditional_score(row, trace):
    """Offline diagnostic conditional on each realized history. Never read by the policy."""
    if row["benchmark"] != "rhs" or row["parse_failed"]:
        return None
    seat = row["evaluated_seat"]
    events = [e for e in trace["events"] if e["kind"] == "rhs_round"]
    check(len(events) == 50 and sum(e["eval_payoff"] for e in events) == row["primary_score"],
          "Unexpected RHS events")
    values = []
    for e in events:
        q, action = e["q_truth"], e[seat + "_action"]
        check(0 <= q <= 1 and action in (0, 1) and seat in ("hider", "seeker"), "RHS record error")
        values.append((2*q - 1) if action == int(seat == "seeker") else (1 - 2*q))
    return fsum(values)


def check_ledger(status, ledger):
    usage = status["usage"]
    check(len(ledger) == usage["requests"] and sum(not e["ok"] for e in ledger) == usage["failed_requests"]
          and sum(e["cost_usd"] is None for e in ledger) == usage["unpriced_requests"]
          and isclose(fsum(e["cost_usd"] or 0 for e in ledger), usage["accounted_usd"], abs_tol=1e-8)
          and all(sum((e.get("usage") or {}).get(k) or 0 for e in ledger) == usage[k] for k in FIELDS),
          "Journal differs from final accounting")


def check_shared_inputs(manifests):
    base, candidate = manifests
    for arm in manifests:
        left, right = arm
        check(all(left[k] == right[k] for k in ("arms", "method_notes", "model", "effort", "budget",
                                                "docker_image_id", "protocol_version")), "Different treatment")
        policies = [{k:v for k,v in m["hashes"].items() if k.startswith(AGENTS)} for m in arm]
        check(policies[0] and policies[0] == policies[1], "Policy changed between batches")
        common = left["hashes"].keys() & right["hashes"].keys()
        check(all(left["hashes"][k] == right["hashes"][k] for k in common), "Shared inputs changed")
    for a,s in zip(base, candidate, strict=True):
        check(all(a[k] == s[k] for k in ("upstream", "split", "model", "effort", "budget", "episodes"))
              and all(a["extra"][k] == s["extra"][k] for k in ("native_settings", "protocol_by_game")),
              "Native protocol or inference budget drift")


def verified_manifests(arm, attempt):
    names = ("A1", f"{arm}{attempt}")
    backups = []
    batches = ("interactive", "ct")
    manifests = [[read(STUDY / name / b / "frozen_manifest.json") for b in batches] for name in names]
    check_shared_inputs(manifests)
    for name, group in zip(names, manifests, strict=True):
        for batch,m in zip(batches, group, strict=True):
            folder = STUDY / name / batch
            policies = {k:v for k,v in m["hashes"].items() if k.startswith(AGENTS)}
            digest = sha256(json.dumps(policies, sort_keys=True).encode()).hexdigest()
            backups.append(dict(arm=name, batch=batch, episodes=m["episodes"], policy_sha256=digest,
                                manifest_sha256=sha256_file(folder / "frozen_manifest.json"),
                                episodes_sha256=sha256_file(folder / "episodes.jsonl"),
                                requests_sha256=sha256_file(folder / "requests.jsonl")))
    return backups


def audit_batch(arm, batch, attempt=1, *, partial=False):
    root = STUDY / f"{arm}{attempt}" / batch
    m = read(root / "frozen_manifest.json")
    check(m == read(root / "preview_manifest.json"), "Preflight and live inputs differ")
    sources(m)
    tasks = schedule(arm, batch)
    planned = {t.record_key: t.manifest_entry() for t in tasks}
    cfg = m["extra"]
    revision = None if arm == "A" else (17 if arm == "SD" and attempt >= 2 else 16)
    check(m["tasks"] == list(planned.values()) and m["keys"] == list(planned)
          and m["model"] == MODEL and m["effort"] == "low" and m["arms"] == [ARMS[arm]]
          and (cfg["arm"], cfg["batch"], cfg["attempt"]) == (arm, batch, attempt)
          and cfg["control_revision"] == m["method_notes"][ARMS[arm]]["control_revision"] == revision
          and set(cfg["openings"]) == set(planned)
          and m["budget"]["max_tokens_per_call"] == 32768
          and m["budget"]["max_total_tokens_per_turn"] is None
          and m["budget"]["max_model_calls_per_turn"] == 5
          and m["budget"]["max_tool_calls_per_turn"] == 3, "Unexpected treatment")
    entries = list(p.read_jsonl(root / "episodes.jsonl"))
    ledger = list(p.read_jsonl(root / "requests.jsonl"))
    seen = {r["record_key"] for r in entries}
    check(len(seen) == len(entries) and seen <= planned.keys(), "Unexpected or duplicate episodes")
    if not partial:
        status = read(root / "progress.json")
        check(seen == set(planned) and status["state"] == "completed", "Batch incomplete")
        check_ledger(status, ledger)
    events = defaultdict(list)
    for e in ledger:
        check(e["record_key"] in planned and e["evaluated_model"] == MODEL, "Unplanned request")
        events[e["record_key"]].append(e)

    def inspect(row):
        key = row["record_key"]
        check(all(row[k] == v for k, v in planned[key].items()), "Episode identity drift")
        trace = read(root / row["trace"])
        check(trace["record_key"] == key and trace["score_raw"]["primary_score"] == row["primary_score"],
              "Score record mismatch")
        journal = defaultdict(list)
        for e in events[key]:
            if e["ok"]:
                journal[e["attempt_id"], e["turn_idx"]].append(e)
        common = dict(game=row["benchmark"], item=row["item_id"], seat=row["evaluated_seat"],
                      other=row["other_roles"], seed=row["env_seed"], arm=arm, attempt=attempt)
        steps = [{**common, **verify_turn(t, row, m, journal)} for t in trace["turns"]]
        check(not journal and [s["decision"] for s in steps] == list(range(1, len(steps)+1)),
              "Unmatched successful requests or unexpected decision order")
        check(sum(d["token"] for d in steps) == row["input_tokens"] + row["output_tokens"] and
              sum(d["model_calls"] for d in steps) == row["model_calls"], "Logical episode usage drift")
        replay(row, trace, steps)
        episode = dict(**common, score=row["primary_score"], pair=row["pair_key"], opening=row["opening_sha256"],
                       termination=row["termination_reason"], parse_failed=row["parse_failed"],
                       **game_statistics(row, trace), rhs_expected=conditional_score(row, trace),
                       turns=len(steps), valid=sum(d["valid"] for d in steps),
                       **{k:sum(d[k] for d in steps) for k in COUNTS},
                       requests=len(events[key]), failed=sum(not e["ok"] for e in events[key]),
                       physical_tokens=sum(sum(counts(e.get("usage") or {})[:2]) for e in events[key]),
                       usd=fsum(e["cost_usd"] or 0 for e in events[key]),
                       unpriced=sum(e["cost_usd"] is None for e in events[key]))
        return episode, steps

    order = {key: idx for idx, key in enumerate(planned)}
    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(inspect, sorted(entries, key=lambda r:order[r["record_key"]])))


def identity(row):
    return tuple(row[f] for f in KEY)


def prior():
    check(sha256_file(HISTORY) == HISTORY_HASH, "Historical comparison changed")
    with HISTORY.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    ref = {identity({**r, "seed": int(r["seed"])}): (float(r["text"]), float(r["socialexec"])) for r in rows}
    check(len(ref) == len(rows) == 48, "Invalid prior list")
    return ref


def pair_games(games, arm, attempt):
    reference = prior()
    expected = {(r["benchmark"], r["item_id"], r["seat"], r["partner"], int(r["env_seed"])) for r in panel()}
    check(arm in ("S", "SD") and len(expected) == 22, "Invalid candidate or screen")
    index = {(identity(r), r["arm"], r["attempt"]): r for r in games}
    check(len(games) == len(index) == 2*len(expected) and set(index) ==
          {(k, a, n) for k in expected for a, n in (("A", 1), (arm, attempt))}, "Incomplete or duplicate panel")
    pairs = []
    for k in sorted(expected):
        a, s = index[k, "A", 1], index[k, arm, attempt]
        check(a["pair"] == s["pair"] and a["opening"] == s["opening"], "Different opening")
        check(all(isfinite(r["score"]) and not r["parse_failed"] and r["valid"] == r["turns"]
                  for r in (a, s)), "Unresolved game or invalid decision")
        enhanced, old = reference[k]
        pairs.append(dict(zip(KEY, k), candidate=f"{arm}{attempt}", text=a["score"], new=s["score"],
                          delta=s["score"]-a["score"], enhanced=enhanced, r15=old,
                          vs_enhanced=s["score"]-enhanced, vs_r15=s["score"]-old,
                          text_expected=a["rhs_expected"], new_expected=s["rhs_expected"],
                          text_end=a["termination"], new_end=s["termination"],
                          text_usd=a["usd"], new_usd=s["usd"]))
    return pairs


def stats(rows):
    def average(field):
        return mean(r[field] for r in rows)
    items = {r["item"] for r in rows}
    leave = [mean(r["delta"] for r in rows if r["item"] != item) for item in items] if len(items) > 1 else []
    return dict(n=len(rows), items=len(items), text=average("text"), new=average("new"), delta=average("delta"),
                win=sum(r["delta"] > 0 for r in rows), tie=sum(r["delta"] == 0 for r in rows),
                loss=sum(r["delta"] < 0 for r in rows), omit_min=min(leave, default=None),
                omit_max=max(leave, default=None), enhanced=average("enhanced"), r15=average("r15"),
                text_usd=fsum(r["text_usd"] for r in rows), new_usd=fsum(r["new_usd"] for r in rows))


def summarize(pairs):
    check(Counter(r["game"] for r in pairs) == {"ct":12, "rhs":6, "hanabi":4}
          and len({identity(r) for r in pairs}) == 22 and len({r["candidate"] for r in pairs}) == 1,
          "Invalid panel size or mixed candidates")
    rows = [dict(game=g, candidate=pairs[0]["candidate"], **stats([r for r in pairs if r["game"] == g]))
            for g in GAMES]
    return rows, all(r["delta"] > 0 for r in rows)


def usage_by_game(games):
    for arm in sorted({r["arm"] for r in games}):
        for game in GAMES:
            group = [r for r in games if r["game"] == game and r["arm"] == arm]
            fields = ("turns", "requests", "failed", "unpriced", "physical_tokens", *COUNTS)
            yield dict(arm=arm, attempt=group[0]["attempt"], game=game, episodes=len(group),
                       **{k:sum(r[k] for r in group) for k in fields},
                       usd=fsum(r["usd"] for r in group))


def reviews(steps):
    """Change effects stop at the next focal decision. A nonterminal CT offer has no local score."""
    for r in steps:
        if not r["trigger"]:
            continue
        cols = (*KEY, "arm", "attempt", "decision", "trigger", "review", "shown", "changed",
                "draft", "submitted", "local_before", "local_after", "life_before", "life_after",
                "critical_before", "critical_after", "end_before", "end_after")
        diff = None
        if r["local_before"] is not None and r["local_after"] is not None:
            diff = r["local_after"] - r["local_before"]
        yield dict(**{k:r[k] for k in cols}, local_delta=diff)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=("S", "SD"), default="S")
    parser.add_argument("--attempt", type=int, choices=range(1, 11), default=1)
    args = parser.parse_args()
    out = HERE / f"{args.arm}{args.attempt}"
    inputs = verified_manifests(args.arm, args.attempt)
    audited = [game for arm, n in (("A", 1), (args.arm, args.attempt))
               for batch in ("interactive", "ct") for game in audit_batch(arm, batch, n)]
    games = [g for g, _ in audited]
    pairs = pair_games(games, args.arm, args.attempt)
    summary, met = summarize(pairs)
    steps = [d for _, ds in audited for d in ds]
    groups = [dict(game=g, axis=field, group=v,
                   **stats([r for r in pairs if r["game"] == g and r[field] == v]))
              for g in GAMES for field in ("other", "item", "seat")
              for v in sorted({r[field] for r in pairs if r["game"] == g})]
    for name, table in (("games", games), ("decisions", steps),
                        ("pairs", pairs), ("groups", groups), ("summary", summary),
                        ("ledger", list(usage_by_game(games))), ("inputs", inputs)):
        write(out / f"{name}.csv", table)
    signals = list(reviews(steps))
    if signals:
        write(out / "reviews.csv", signals)
    print("Verified", len(games), "native replays.", "All three strictly positive:", met)
    for r in summary:
        print(r["game"], r["n"], "delta", round(r["delta"], 4), "W/T/L", r["win"], r["tie"], r["loss"])
    print("Accounted USD", round(fsum(r["usd"] for r in games), 6),
          "unpriced", sum(r["unpriced"] for r in games))


if __name__ == "__main__":
    main()
