"""Post hoc verification of the two fresh-workspace programs. No guest code is executed."""
import ast
from hashlib import sha256

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p26.run import HERE, ROOT, RUN, check, p, prev, read


def predicted_self(actions):
    # Recompute the majority vote after earlier occurrences of the last pair.
    followers = [actions[i] for i in range(2, len(actions)) if actions[i-2:i] == actions[-2:]]
    if not followers:
        followers = [b for a, b in zip(actions, actions[1:]) if a == actions[-1]]
    return int(sum(followers) * 2 >= len(followers))


def inspect_program(row, manifest):
    spec = manifest["extra"]["cases"][row["case"]]
    base = p.load_prefix(spec["anchor"], ROOT / "runs", manifest["upstream"])
    prior, = [x for x in p.read_jsonl(prev.RUN / "episodes.jsonl") if x["record_key"] == spec["source_record"]]
    check(p._digest(prior) == spec["record_sha256"], "anchor changed")
    actions = [r["my_choice"] for r in base.visible.history] + [prior["choice"]]
    opponents = [r["opponent_choice"] for r in base.visible.history] + [prior["opponent_choice"]]
    t, u = read(RUN / row["trace"])["turns"]
    events = [e for e in t["audit"]["bash_audit"] if "auto.py" in e["changed"]]
    auto, = [e for e in u["audit"]["bash_audit"] if e.get("scheduled_check")]
    source = events[0]["command"].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0] + "\n"
    final = t["new_source"]
    check(sha256(source.encode()).hexdigest() == events[0]["changed"]["auto.py"], "first program")
    check(sha256(final.encode()).hexdigest() == t["after"]["auto"] == u["before"]["auto"] ==
          events[-1]["changed"]["auto.py"] == auto["armed_sha256"], "reused version")
    same_turn_edit = row["item_id"] == "rhs_s05"
    if same_turn_edit:
        check(len(events) == 2 and events[0]["input_sha256"] == events[1]["input_sha256"], "input changed")
        check(t["outcome"]["payoff"] == -1 and u["outcome"]["payoff"] == 1
              and u["audit"]["bash_audit"] == [auto] and u["after"]["auto"] == t["after"]["auto"],
              "expected a miss, then a hit with the unchanged program alone")
        check(source.count("return pred\n") == 1 and ast.dump(ast.parse(source.replace(
              "return pred\n", "return 1 - pred\n"))) == ast.dump(ast.parse(final)), "unexpected edit")
    else:
        check(row["item_id"] == "rhs_s03" and len(events) == 1 and source == final, "unrecognized program")
    results = []
    for i, e in enumerate([*events, auto]):
        later = e is auto
        turn = u if later else t
        out = turn["outcome"]
        if later:
            actions.append(t["outcome"]["choice"])
            opponents.append(t["outcome"]["opponent_choice"])
        check(e["result_delivered"] and e["exit_code"] == 0 and not e["preview_clipped"]
              and not e["warning"] and not e["truncated"], "missing result")
        if same_turn_edit:
            guess = predicted_self(actions)
            pred = 1-guess if i else guess
            check(e["stdout"].strip() == f"recommendation {pred}", "majority rule")
        else:
            hits = sum(a != b for a, b in zip(actions, opponents[1:]))
            n = len(actions)-1
            pred = 1-actions[-1]
            check(e["stdout"].strip() == f"pairs {n} anti {hits} copy {n-hits} last_x {actions[-1]} pred_opp_r11 {pred}",
                  "lagged rule")
        results.append(dict(case=row["case"], repeat=row["repeat"], turn=turn["turn_idx"],
                            stage="scheduled" if later else ("edit" if i else "create"),
                            sha256=e["armed_sha256"], suggested=pred, submitted=out["choice"],
                            opponent=out["opponent_choice"], hit=int(pred == out["opponent_choice"])))
    return results


def main():
    m = read(RUN / "frozen_manifest.json")
    rows = []
    for r in p.read_jsonl(RUN / "episodes.jsonl"):
        if r["arm"] != "fresh":
            continue
        first = read(RUN / r["trace"])["turns"][0]
        if first["after"]["auto"]:
            rows.extend(inspect_program(r, m))
    check(len(rows) == 5 and len({r["sha256"] for r in rows}) == 3, "witness coverage")
    csv_report(HERE / "programs.csv", sorted(rows, key=lambda r: r["case"]))
    print("Verified three versions, five outputs and both second-turn executions.")


if __name__ == "__main__":
    main()
