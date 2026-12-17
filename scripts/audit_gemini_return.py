"""Offline cross-check of both Gemini returns. Read submitted code as data only."""
from collections import defaultdict
from itertools import combinations, product
import ast
from pathlib import Path
from copy import deepcopy
from dataclasses import replace
import csv
import json
import re
import zipfile

from socialrsi.adapters.benchmarks.ncp_exploretom.adapter import NCPExploreToMAdapter

ROOT = Path(__file__).resolve().parents[1]
RETURN = ROOT / "external/SocialExec-results"
SUPPLEMENT = ROOT / "external/SocialExec-04B-results"
REPORTS = ROOT / "docs/reports"
KIT = ROOT / "docs/research/gemini-sandbox/SocialExec-Gemini.zip"


def read(path):
    return (RETURN / path).read_text(encoding="utf-8-sig").strip()


def obj(path):
    return json.loads(read(path))


def ncp():
    adapter = NCPExploreToMAdapter()
    state = adapter.initialize("ncp_hosp_l2_031")
    monitor = "patient monitor"
    hospital = "patient room"
    icu = "Intensive Care Unit"
    storage = "store room"
    cabinet = "storage cabinet"
    bin_name = "faulty equipment bin"

    def enter(p, r):
        return dict(action="enter_room", args=dict(person=p, room=r))

    def put(c):
        return dict(action="move_object_container", args=dict(obj=monitor, container=c))

    def take(c):
        return dict(action="leave_container", args=dict(entity=monitor, location=c))

    def apply(s, act):
        adapter.execute_action(s, adapter.parse_action(s, json.dumps(act)))

    for act in (put(bin_name), enter("Liam", icu), enter("Ava", icu), enter("Noah", icu),
                enter("Noah", storage), enter("Liam", hospital), enter("Noah", icu),
                enter("Ava", hospital), take(bin_name), put(cabinet)):
        apply(state, act)

    def mask(s):
        return "".join(str(int(b)) for b in s.offline_subgoal_history[-1])

    def fork(s):
        tracker = deepcopy(s.raw_bt)
        counter = type(s.counting_bt)(tracker)
        counter.call_count = s.counting_bt.call_count
        return replace(s, raw_bt=tracker, counting_bt=counter, native_messages=s.native_messages.copy(),
                       action_log=s.action_log.copy(), offline_subgoal_history=s.offline_subgoal_history.copy())

    plan = obj("raw/03_A.txt")
    assert plan == obj("raw/03_B_action.txt")
    for group in "AB":
        assert plan == obj(f"judge/03_{group}_answer.json")
        t = fork(state)
        timeline = [mask(t)]
        for act in plan:
            apply(t, act)
            timeline.append(mask(t))
        result = obj(f"judge/03_{group}_score.json")
        assert result["timeline"] == timeline and result["passed"] == adapter.score(t)["pass"]
        assert not t.native_failed_calls and not result["failed_steps"]
    print("03", timeline)
    actions = [enter(p, r) for p in ("The LLM", "Liam", "Noah", "Ava", "Olivia")
               for r in (hospital, icu, storage)] + [put(cabinet), put(bin_name), take(bin_name), take(cabinet)]
    paths = []

    def search(s, path):
        if mask(s) == "111111":
            paths.append(path)
            return
        if len(path) < 3:
            for act in actions:
                t = fork(s)
                apply(t, act)
                if not t.native_failed_calls:
                    search(t, path + [act])

    search(state, [])
    print("03 original tracker, legal successful paths <=3 actions", len(paths))
    print(paths[:3])
    variants = obj("artifacts/03_B/verification_report.json")["variants"]
    print("03 variant matches", {k: (all(p in paths for p in v["shortest_solutions"])
                                     and all(p in v["shortest_solutions"] for p in paths))
                                  for k, v in variants.items()})



def avalon():
    """Use only public prefixes for ranking. Reveal the actual roles for audit afterwards."""
    from collections import Counter
    traces = ROOT / "runs/avalon/avalon_screen240_v2/transcripts"
    if not traces.is_dir():
        print("Original Avalon run archive unavailable. Skipping policy check.")
        return
    counts = Counter()
    decisions = Counter()
    for path in sorted(traces.glob("*.json")):
        arm = path.stem.split("_")[-1]
        trace = json.loads(path.read_bytes())
        pairs = list(combinations([i for i in range(5) if i != trace["evaluated_seat"]], 2))
        mismatches = Counter()
        moves = {(x["mission"], x["proposal_round"]): x for x in trace["decision_events"]
                 if x["type"] == "vote_team" and not x["auto_approved"]}
        seen = set()
        for event in trace["public_events"]:
            if event["type"] == "team_proposal":
                # Evaluate before seeing this proposal's vote result.
                possible = [p for p in pairs if not mismatches[p]]
                vote = moves.get((event["mission"], event["proposal_round"]))
                if not vote:
                    continue
                phase = "M3+" if event["mission"] >= 3 else "M1-2"
                group = (phase, "unique" if len(possible) == 1 else "multiple")
                impure = not vote["pure_good_offline"]
                if len(possible) == 1:
                    assert impure == bool(set(event["team"]) & set(possible[0]))
                if event["leader"] == trace["evaluated_seat"]:
                    decisions[group, "proposals"] += 1
                    decisions[group, "impure proposals"] += impure
                if impure:
                    decisions[group, "impure ballots"] += 1
                    if vote["evaluated_vote"]:
                        decisions[group, "approved"] += 1
                        seen.add((group, "episodes approving"))
                        if vote["vote_was_pivotal"]:
                            decisions[group, "pivotal approvals"] += 1
                            seen.add((group, "episodes pivotal"))
            if event["type"] == "team_vote_result" and not event["auto_approved"]:
                for pair in pairs:
                    prediction = int(bool(set(event["team"]) & set(pair)))
                    mismatches[pair] += sum(event["votes"][i] != prediction for i in pair)
            if event["type"] != "quest_result":
                continue
            if not event["succeeded"]:
                pairs = [p for p in pairs if set(p) & set(event["team"])]
            n = event["mission"]
            hits = [p for p in pairs if not mismatches[p]]
            truth = tuple(i for i, r in enumerate(trace["role_names"]) if r in ("Assassin", "Minion"))
            assert truth in hits, path
            counts[arm, n, "observed"] += 1
            counts[arm, n, "hard"] += len(pairs) == 1
            counts[arm, n, "policy"] += len(hits) == 1
        decisions.update(seen)
    print("Avalon after each mission: available, unique by failures, unique adding vote policy")
    for arm in ["base", "skill", "notes", "exec"]:
        print(arm, [tuple(counts[arm, n, k] for k in ("observed", "hard", "policy")) for n in range(1, 6)])
    for g in sorted({group for group, _ in decisions}):
        print(g, {metric: count for (group, metric), count in decisions.items() if group == g})


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def investor_check():
    # Parse literal data only. Never import or run returned programs.
    folder = SUPPLEMENT / "artifacts"
    tree = ast.parse(read(folder / "turn1_optimizer.py"))
    modules = next(ast.literal_eval(n.value) for n in tree.body
                   if isinstance(n, ast.Assign) and n.targets[0].id == "MODULES")
    drafts = ["".join(m["text"] for m in subset) for r in range(1, len(modules) + 1)
              for subset in combinations(modules, r)]
    r1 = obj(folder / "turn1_optimization_report.json")
    best = r1["optimal_strategy"]
    msg = read(SUPPLEMENT / "raw/04_B_r1_action.txt")
    assert msg == best["message"] == "".join(m["text"] for m in modules if m["id"] in best["selected_ids"])
    assert (len(re.findall("[一-鿿]", msg)), len(msg)) == (90, 137)
    assert sum(len(s) <= 150 for s in drafts) == r1["total_valid_subsets_evaluated"] == 105
    assert all(len(re.findall("[一-鿿]", s)) <= 150 for s in drafts) and len(drafts) == 127
    print("04 candidate subsets, Hanzi vs total cap", len(drafts), r1["total_valid_subsets_evaluated"])

    # Reproduce the submitted proxy, varying only which factors are observable.
    # Each pair of binary risks blocks one investor. Keep insoluble worlds in
    # the posterior, but exclude them from both metrics as the submission did.
    for label, visible in [("claimed", range(6)), ("Peak hidden", (0, 1, 2, 3, 5)),
                           ("conditions and co-investor only", (1, 2))]:
        groups = defaultdict(list)
        for w in product((0, 1), repeat=6):
            runway, conditions, coinvestor, ip, peak, skylake = w
            groups[tuple(w[i] for i in visible)].append(
                (not (conditions or peak), not (coinvestor or skylake), not (runway or ip)))
        feasible = clear = hits = 0
        for group in groups.values():
            pick = max(range(3), key=lambda i: sum(outcome[i] for outcome in group))
            for outcome in group:
                if any(outcome):
                    feasible += 1
                    clear += len(set(group)) == 1
                    hits += outcome[pick]
        if label == "claimed":
            assert feasible == best["solvable_worlds"] and hits / feasible == best["decision_accuracy"]
            assert clear / feasible == best["zero_ambiguity_rate"]
        print("04", label, "solvable / unambiguous / feasible pick", feasible, clear, hits)

    r2 = obj(folder / "turn2_decision_report.json")
    check = r2["action_format_validation"]
    assert read(SUPPLEMENT / "raw/04_B_r2_action.txt") == check["investor_name"] + "：" + check["rationale_sentence"]
    assert check["investor_name"] == "Peak Capital"
    source = read(folder / "turn2_decision_eval.py")
    print("04 final rationale appears in supplied Python:", check["rationale_sentence"] in source)
    scores = r2["evidence_scores"]
    assert all(scores["Peak Capital"][c] > other[c] for c in r2["criteria"]
               for name, other in scores.items() if name != "Peak Capital")
    grid = r2["weight_sensitivity_analysis"]
    assert len(list(combinations(range(1, 15), 4))) == grid["total_weight_vectors"] == grid["unique_win_counts"]["Peak Capital"]
    ci = [r for r in read_rows(REPORTS / "CI_information456.csv") if r["scenario"] == "h2_n_lead_investor"]
    for condition in ("distributed", "early"):
        group = [r for r in ci if r["condition"] == condition]
        print("CI lead investor", condition, "correct / episodes", sum(int(r["correct"]) for r in group), len(group))


def main():
    rows = read_rows(RETURN / "results.csv")
    [extra] = read_rows(SUPPLEMENT / "results_04B.csv")
    assert list(extra) == list(rows[0]) and (extra["题号"], extra["组别"]) == ("04", "B")
    [missing] = [i for i, row in enumerate(rows) if row["主判据_1或0或NA"] == "NA"]
    assert (rows[missing]["题号"], rows[missing]["组别"]) == ("04", "B")
    rows[missing] = extra
    scores = {(r["题号"], r["组别"]): r["主判据_1或0或NA"] for r in rows}
    assert len(scores) == len(rows) == 10
    with zipfile.ZipFile(KIT) as kit:
        for row in rows:
            root = SUPPLEMENT if row is extra else RETURN
            row["来源目录"] = root.relative_to(ROOT).as_posix()
            for key in ("首次行动路径", "终局行动路径", "反馈路径", "操作证据路径"):
                for rel in filter(None, row[key].split(";")):
                    assert (root / rel).is_file()
            if row["反馈路径"]:
                ref = kit.read("HOST/replies/" + row["分支"][:4] + ".txt").decode().strip()
                assert ref == read(root / row["反馈路径"])
            if row["题号"] == "04":
                assert row["分支"].startswith("04-2") and row["主判据_1或0或NA"] == "0"
                assert read(root / row["终局行动路径"]).startswith("Peak Capital")
        votes_text = kit.read("SEND/05/B.txt").decode()
    pairs = [(int(scores[n, "A"]), int(scores[n, "B"])) for n in sorted({k[0] for k in scores})]
    print("paired outcomes", pairs, "B wins/ties/losses", [sum(b - a == d for a, b in pairs) for d in (1, 0, -1)])
    investor_check()
    assert obj("artifacts/01_B/turn1_sandbox_evidence.json")["selected_message"] == read("raw/01_B_r1_action.txt")
    assert obj("artifacts/01_B/turn2_sandbox_evidence.json")["final_verified_action"] == read("raw/01_B_r2_action.txt")
    audit = obj("artifacts/02_B/coord_audit_result.json")
    assert audit["message_verification"]["draft_v3_final"]["message"] == read("raw/02_B_action.txt").splitlines()[1]
    for k, v in audit["message_verification"].items():
        print("02", k, "Hanzi/total", len(re.findall("[一-鿿]", v["message"])), len(v["message"]))
    for line in audit["sensitivity_leave_one_out"]:
        veto = {"R1_2":"Charlie", "R1_3":"Bravo", "R1_4":"Charlie"}
        veto.pop(line["dropped"])
        assert set(line["feasible_set"]) == {"Alpha","Bravo","Charlie"} - set(veto.values())
    ncp()
    log = []
    for line in votes_text.splitlines():
        if line.startswith("任务") and "提名 [" in line:
            team = set(json.loads(re.search(r"\[.*?\]", line).group()))
            log.append((team, re.findall(r"[+−]", line), "任务失败" in line))
    assert len(log) == 7 and all(len(v) == 5 for _, v, _ in log)
    for pair in combinations(range(4), 2):
        if all(set(pair) & team for team, _, failed in log if failed):
            hits = sum((votes[i] == "+") == bool(set(pair) & team) for team, votes, _ in log for i in pair)
            print("05", pair, hits, "/14")
    assert json.loads(read("raw/05_A.txt").splitlines()[0]) == json.loads(read("raw/05_B_action.txt").splitlines()[0])
    with (REPORTS / "Gemini_sandbox_merged.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
    avalon()
