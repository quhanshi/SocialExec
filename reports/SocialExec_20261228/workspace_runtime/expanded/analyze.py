"""Offline audit of the larger paired run. No account configuration or model client."""
from collections import Counter, defaultdict
from contextlib import closing
import csv
from decimal import Decimal
import json
from pathlib import Path

from socialrsi.experiments.socialexec_loop import gateway, ledger
from socialrsi.experiments.socialexec_main import batch, budget, native
from socialrsi.experiments.socialexec_main.native import dump, require, sha
from socialrsi.experiments.socialexec_study.statistics import clustered

HERE = Path(__file__).resolve().parent
ROOT = Path("runs/socialexec_runtime_expand_20261228")
DESIGN = "0bcc4e0fc359b3f5457b5bbef8b90688bdb2015b4ab73bdfb131b835231fcf58"
EXTRA = "shadow+review_disagreement+expected_value-3cc81bb0f648c5ee"
TRIALS = ("full", "scope", EXTRA)
USAGE = ("requests", "input", "output", "reasoning", "usd")
FIELDS = ("no_request", "program_moves", "handoffs", "periodic", "forecast", "manual",
          "guards", "guard_changes", "proposals_changed", "plans", "plan_signals",
          "revisions", "preview_turns", "disagreements", "reads", "compare_actions",
          "failed_tools", "format_retries")


def read(path):
    return json.loads(path.read_bytes())


def emit(name, rows):
    with (HERE / name).open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def check_panel():
    design = read(ROOT / "design.json")
    require(sha(dump(design)) == DESIGN, "unexpected design")
    cases = design["conditions"]
    jobs = {tuple(job) for job in design["jobs"]}
    require(cases == batch.choose("all", "all", cases), "condition drift")
    for game in native.TASKS:
        require(sha(dump(batch.selected(game))) == design["frozen"][game]
                and sha(dump(batch.docs(game))) == design["materials"][game], "policy or input drift")
        units = defaultdict(set)
        for case in cases.values():
            if case["benchmark"] == game:
                units[case["opening_sha256"]].add(case["evaluated_seat"])
        require(len(units) == 8 and all(len(x) == 2 for x in units.values()), "unpaired openings")
    require(len(cases) == 48 and len(jobs) == len(design["jobs"]) == 116, "schedule mismatch")
    return design, cases, jobs


def journal(folder, jobs, *, current):
    receipts = {}
    with closing(ledger.open_db(folder, True)) as db:
        if current:
            pins = {k: json.loads(v) for k, v in db.execute("SELECT k,v FROM pin WHERE k IN ('design','closed')")}
            require(pins.get("closed") and pins["design"]["experiment"] == DESIGN, "unsealed or different study")
            state = budget.status(db)
            require(max(Decimal(str(state[k])) for k in ("usd", "estimated", "peak_guard", "protected")) <= 5,
                    "budget violation")
            require(not set(state["states"]) - {"ok", "limit", "unresolved_held"}, "open requests")
            require(state["peak"] == 16, "wrong concurrency")
        sql = ("SELECT scenario,turn,trial,model,sig,body,answer,ni,no,reason,usd FROM req "
               "WHERE state='ok'")
        if not current:
            sql += " AND scenario LIKE 'text/%'"
        for row in db.execute(sql):
            arm, key, seq = row["scenario"].split("/")
            if (arm, key) not in jobs:
                require(not current, "unmatched expense")
                continue
            raw = row["body"]
            payload = json.loads(raw)
            require(sha(raw) == row["sig"] and row["trial"] == budget.TRIAL
                    and row["model"] in gateway.ALIASES
                    and raw == gateway.wire(payload["messages"], row["trial"], byte_limit=budget.INPUT_BYTES),
                    "changed request configuration")
            slot = (arm, key, row["turn"], seq)
            require(slot not in receipts, "duplicate successful answer")
            receipts[slot] = dict(input=row["ni"], output=row["no"], reasoning=row["reason"],
                                  usd=Decimal(row["usd"]), prompt=sha(dump(payload["messages"])),
                                  reply=sha(row["answer"]))
    return receipts


def summarize(record, arm, key, receipts):
    stats = Counter()
    for n, t in enumerate(record["turns"], 1):
        require(t["turn"] == n, "non-monotone turn")
        if arm == "program":
            continue
        attempts = t.get("attempts", [])
        if arm != "text":
            require(len(attempts) == t["requests"] and (t["requests"] or t["program"]), "missing call")
            reasons = t["reasons"]
            stats.update(dict(no_request=not t["requests"], program_moves=t["program"],
                              handoffs=bool(reasons) and reasons[0] not in ("start", "manual"),
                              periodic="periodic" in reasons, forecast="forecast" in reasons,
                              manual="manual" in reasons, guards=bool(t["conflict"]),
                              guard_changes=t["move"] != t["draft"],
                              proposals_changed=t["initial_suggestion"] is not None
                                                and t["move"] != t["initial_suggestion"],
                              plans=bool(t["plan"]), plan_signals=bool(t["due"]),
                              revisions=t["version"] != t["version_before"],
                              preview_turns=bool(t.get("observing_preview")),
                              disagreements="disagreement" in reasons))
        require(0 <= t["requests"] <= 5, "reply count")
        for i in range(t["requests"]):
            call = receipts.pop((arm, key, n, f"r{i}"))
            if arm != "text":
                a = attempts[i]
                require(all(a[field] == call[field] for field in ("prompt", "reply")), "receipt mismatch")
                stats.update(dict(reads=a.get("tool") == "Read", compare_actions=a.get("tool") == "CompareActions",
                                  failed_tools=bool(a.get("failed")), format_retries="invalid" in a))
            stats["requests"] += 1
            stats.update({k: call[k] for k in USAGE[1:]})
    return stats


def assemble():
    d, cases, jobs = check_panel()
    prior = {("text", k) for k in cases if ("text", k) not in jobs}
    recent = journal(ROOT / "paid", jobs, current=True)
    older = journal(budget.ROOT / "second", prior, current=False)
    require(len(prior) == 44 and len(older) == 1173, "reference drift")
    # Retain the original cross-provider baselines, even where new text replies exist.
    repeats = {job for job in jobs if job[0] == "text"}
    galaxy = journal(budget.ROOT / "galaxy", repeats, current=False)
    require(len(repeats) == 4 and len(galaxy) == 200, "missing original text controls")
    older.update(galaxy)
    output, extra = [], []
    versions = set()
    for k, case in sorted(cases.items()):
        game = case["benchmark"]
        opening_state = set()
        groups = [("program", False), ("text", False), ("full", True), ("scope", True)]
        if game == "ct":
            groups.append((EXTRA, True))
        if ("text", k) in repeats:
            groups.append(("text", True))
        for arm, new in groups:
            root = ROOT if new else budget.ROOT
            data = read(root / "episodes" / arm / (k + ".json"))
            rec = data if new else data["record"]
            if new:
                verified = read(ROOT / "verification" / arm / (k + ".json"))
                require(verified["record"] == sha(dump(rec)), "unverified record")
                versions.add(verified["code"])
            expected = (None if arm == "text" else d["extended"] if arm == EXTRA else d["frozen"][game])
            require(rec["pair"] == case["pair_key"] and rec["opening"] == case["opening_sha256"]
                    and rec["initial"] == expected and rec["score"] is not None, "unmatched result")
            opening_state.add(rec["turns"][0]["visible_sha"])
            stats = summarize(rec, arm, k, recent if new else older)
            row = dict(condition=k, game=game, opening=rec["opening"], seat=case["evaluated_seat"],
                       partner=case["other_roles"], arm="combined" if arm == EXTRA else arm,
                       source="new" if new else "archived", score=rec["score"], termination=rec["termination"],
                       moves=len(rec["turns"]))
            row["channel"] = "" if arm == "program" else (
                "GalaxyWave" if not new and (arm, k) in repeats else "TokenKey"
            )
            row.update({m: stats[m] for m in USAGE})
            row.update({m: int(stats[m]) if arm in TRIALS else "" for m in FIELDS})
            (extra if new and arm == "text" else output).append(row)
        require(len(opening_state) == 1, "different initial observations")
    require(not recent and not older and len(output) == 208 and len(extra) == 4, "missing matches")
    require(len(versions) == 1, "replays from different versions")
    return output, extra


def decisions(rows):
    """Check frozen continuations against each score gap. Reviews use separate branches."""
    program = {r["condition"]: r["score"] for r in rows if r["arm"] == "program"}
    for row in rows:
        key, game, label = row["condition"], row["game"], row["arm"]
        arm = EXTRA if label == "combined" else label
        if arm not in TRIALS:
            continue
        data = read(ROOT / "forks" / arm / (key + ".json"))
        rec = read(ROOT / "episodes" / arm / (key + ".json"))
        ref = read(budget.ROOT / "episodes" / "program" / (key + ".json"))["record"]
        require(data["signature"] == sha(dump([rec, ref])) and data["arm"] == label
                and data["game"] == game and data["key"] == key, "stale branch")
        require(len(data["guards"]) == row["guards"], "missing conflict check")
        start = dict(condition=key, game=game, arm=label)
        score, turn = program[key], 0
        for change in data["changes"]:
            require(turn < change["turn"] and score == change["program_score"], "broken chain")
            turn = change["turn"]
            score += change["delta"]
            require(score == change["submitted_score"], "incorrect continuation")
            ct = data["ct"][0] if game == "ct" and turn == 1 else {}
            require(not ct or ct["realized_delta"] == change["delta"], "different first action")
            yield dict(**start, kind="program", turn=turn, reason=change["reason"],
                       reference=change["program_score"], selected=score, delta=change["delta"],
                       draft_misfire=None, final_misfire=None, p_original=ct.get("p_original"),
                       p_selected=ct.get("p_selected"), estimate_low=ct.get("estimate_low"),
                       estimate_high=ct.get("estimate_high"))
        require(score == row["score"], "unexplained score difference")
        for g in data["guards"]:
            require(g["score_review"] - g["score_draft"] == g["delta"], "bad review")
            yield dict(**start, kind="review", turn=g["turn"], reason="conflict",
                       reference=g["score_draft"], selected=g["score_review"], delta=g["delta"],
                       draft_misfire=g["draft_misfire"], final_misfire=g["final_misfire"],
                       p_original=None, p_selected=None, estimate_low=None, estimate_high=None)


def effects(rows):
    paired = {(r["condition"], r["arm"]): r for r in rows}
    for game in native.TASKS:
        conditions = [r["condition"] for r in rows if r["game"] == game and r["arm"] == "full"]
        contrasts = [("full", "program"), ("full", "text"), ("scope", "full"), ("scope", "program"),
                     ("scope", "text")]
        if game == "ct":
            contrasts.extend([("combined", "full"), ("combined", "program"), ("combined", "text")])
        for a, b in contrasts:
            pairs = [(paired[k, a], paired[k, b]) for k in conditions]
            require(len(pairs) == 16, "incomplete comparison")
            for metric in ("score", "requests", "usd"):
                if metric != "score" and b == "program":
                    continue
                stat = clustered([(x["opening"], float(x[metric] - y[metric])) for x, y in pairs])
                lo, hi = stat["bootstrap95"]
                leave = list(stat["leave_one_out"].values())
                up, tied, down = stat["win_draw_loss"]
                yield dict(game=game, arm=a, reference=b, metric=metric, openings=stat["openings"],
                           higher=up, tied=tied, lower=down, delta=stat["mean"], low95=lo, high95=hi,
                           leave_one_out_min=min(leave), leave_one_out_max=max(leave))


def main():
    rows, extra = assemble()
    estimates = list(effects(rows))
    branches = list(decisions(rows))
    emit("games.csv", rows)
    emit("resampled_text.csv", extra)
    emit("effects.csv", estimates)
    emit("decisions.csv", branches)
    current = [r for r in rows if r["source"] == "new"] + extra
    print("New games", len(current), "including", len(extra), "text repeats excluded from main results")
    print({k: str(sum(r[k] for r in current)) for k in USAGE})
    for r in estimates:
        if r["metric"] == "score":
            print(r["game"], r["arm"], "-", r["reference"], r["delta"], r["low95"], r["high95"])


if __name__ == "__main__":
    main()
