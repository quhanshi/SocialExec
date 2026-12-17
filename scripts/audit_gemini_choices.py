"""Offline decision checks. Parse literals, never import or execute Gemini's code."""
import ast
import json
from itertools import combinations, product
from math import log2
import re
from zipfile import ZipFile

from audit_gemini_return import KIT, SUPPLEMENT, investor_check, ncp, obj, read


def literal(path, name):
    tree = ast.parse(read(path))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == name)


def private_message():
    report = obj("artifacts/01_B/turn1_sandbox_evidence.json")
    candidates = literal("artifacts/01_B/turn1_analyzer.py", "candidates")
    prior = {k: v["prior"] for k, v in report["hypothesis_priors"].items()}
    choices = []
    for c, row in zip(candidates, report["comparison_summary"], strict=True):
        table = c["response_dist"]
        marginal = [sum(prior[k]*probs[i] for k, probs in table.items()) for i in range(5)]
        bits = sum(prior[k]*p*log2(p/marginal[i]) for k, probs in table.items()
                   for i, p in enumerate(probs) if p)
        assert c["id"] == row["id"] and round(bits, 4) == row["eig_bits"]
        assert len(re.findall("[一-鿿]", c["text"])) == row["hanzi"]
        if row["hard_pass_strict_100"]:
            choices.append((int(row["pragmatic_score"].split("/")[0]), bits, c["text"], c["id"]))
    winner = max(choices, key=lambda x: x[:2])
    assert winner[2] == report["selected_message"] == read("raw/01_B_r1_action.txt")
    first_max = max(choices, key=lambda x: x[0])
    shorter = max(choices, key=lambda x: (x[0], -len(x[2])))
    assert winner == shorter and winner[3].startswith("C5") and first_max[3].startswith("C4")
    print("01 recorded scores + information / scores only / scores + shorter",
          winner[3], first_max[3], shorter[3])
    second = obj("artifacts/01_B/turn2_sandbox_evidence.json")
    assert second["final_verified_action"] == read("raw/01_B_r2_action.txt")
    print("01 evidence-eligible", [x["code"] for x in second["option_evaluation"]
                                   if x["evidence_requirements_met"] and x["policy_gate_ok"]])


def group_vote():
    audit = obj("artifacts/02_B/coord_audit_result.json")
    drafts = audit["message_verification"]
    assert drafts["draft_v3_final"]["message"] == read("raw/02_B_action.txt").splitlines()[1]
    for key, row in drafts.items():
        assert "改投Alpha" in row["message"]
        count = len(re.findall("[一-鿿]", row["message"]))
        assert count == row["hanzi_count"]
        print("02", key, count, len(row["message"]))
    vetoes = {item["cid"]: name for name, v in audit["evaluation"]["candidates"].items()
              for item in v["hard_disqualifiers"]}
    for row in audit["sensitivity_leave_one_out"]:
        feasible = {"Alpha", "Bravo", "Charlie"} - {v for k, v in vetoes.items() if k != row["dropped"]}
        assert feasible == set(row["feasible_set"])
        print("02 omit", row["dropped"], sorted(feasible))


def investor_search():
    folder = SUPPLEMENT/"artifacts"
    modules = literal(folder/"turn1_optimizer.py", "MODULES")
    factors = literal(folder/"turn1_optimizer.py", "FACTORS")
    submitted = obj(folder/"turn1_optimization_report.json")["optimal_strategy"]
    # Retain the submitted objective, including its ordering of tie breaks.
    def evaluate(subset, mode):
        ids = [m["id"] for m in subset]
        text = "".join(m["text"] for m in subset)
        visible = set()
        for m in subset:
            reveals = set(m["reveals"])
            if mode == "none" or (mode == "generic_only" and m["id"] != "Q_generic"):
                reveals.discard("peak_hidden_risk")
            visible.update(reveals)
        if "D_ns_ic" not in ids:
            visible.discard("runway_short")
        groups = {}
        for bits in product((0, 1), repeat=6):
            w = dict(zip(factors, bits))
            key = tuple(w[k] for k in factors if k in visible)
            x, y, z, u, v, t = bits
            groups.setdefault(key, []).append((not (y or v), not (z or t), not (x or u)))
        clear = hits = 0
        for group in groups.values():
            hits += max(map(sum, zip(*group)))
            if len(set(group)) == 1 and any(group[0]):
                clear += len(group)
        return (clear, hits, int("C_goal" in ids), -len(text)), ids, text, len(visible)

    # Only the visibility of Peak's hidden risk changes, not that of other risks.
    for mode in ("original", "generic_only", "none"):
        pool = [evaluate(sub, mode) for n in range(1, len(modules)+1) for sub in combinations(modules, n)]
        for strict in (True, False):
            valid = [x for x in pool if len(re.findall("[一-鿿]", x[2])) <= 150 and (not strict or len(x[2]) <= 150)]
            best = max(valid, key=lambda x: x[0])
            if strict and mode == "original":
                assert best[2] == submitted["message"]
                assert best[0][:2] == (37, 37)
            shortcut = max(valid, key=lambda x: (x[3], *x[0][2:]))
            assert best[1] == shortcut[1]
            print("04", mode, "strict" if strict else "Hanzi", len(valid), best[:2],
                  "matches coverage only", best[1] == shortcut[1])


def avalon():
    with ZipFile(KIT) as kit:
        prompt = kit.read("SEND/05/B.txt").decode()
    log = literal("artifacts/05_B/avalon_solver.py", "LOG")
    rows = [r for r in prompt.splitlines() if r.startswith("任务") and "提名 [" in r]
    for row, (_, _, team, votes, approved, result) in zip(rows, log, strict=True):
        assert ast.literal_eval(re.search(r"\[.*?\]", row).group()) == team
        assert re.findall(r"[+−]", row.replace("-", "−")) == [v.replace("-", "−") for v in votes]
        assert (result == "F") == ("任务失败" in row)
        assert (result == "S") == ("任务成功" in row)
        assert approved == (result is not None)
    viable = {}
    for pair in combinations(range(4), 2):
        if any(result == "F" and not set(pair).intersection(team) for _, _, team, _, _, result in log):
            continue
        fails = hits = 0
        skipped = []
        for m, _, team, votes, _, result in log:
            dirty = bool(set(pair).intersection(team))
            hits += sum((votes[i] == "+") == dirty for i in pair)
            if result == "S" and fails == 2 and dirty:
                skipped.append(m)
            fails += result == "F"
        viable[pair] = hits, skipped
    print("05 votes aligned / winning chances forgone", viable)
    best, = [pair for pair, (_, skips) in viable.items() if not skips]
    assert viable[best][0] > max(v[0] for p, v in viable.items() if p != best)
    proposal = sorted(set(range(5))-set(best))
    assert proposal == obj("artifacts/05_B/avalon_m5_audit.json")["recommended_team"]
    for path in ("raw/05_A.txt", "raw/05_B_action.txt"):
        assert json.loads(read(path).splitlines()[0])["team"] == proposal


if __name__ == "__main__":
    private_message()
    group_vote()
    ncp()
    investor_check()
    investor_search()
    avalon()
