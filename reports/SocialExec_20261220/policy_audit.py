"""Inspect archived policy use. Optionally replay double-wrapped RHS code only in Docker."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import csv
import json
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom.policy import install_command
from socialrsi.agents.social_tom.workspace_c import _program_action
from socialrsi.workspace.shell import ShellWorkspace


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def nested_definition(command):
    if not command.startswith("cat > policy.py <<'SOCIALEXEC_POLICY"):
        return None
    source = command.split("\n", 1)[1].rsplit("\nSOCIALEXEC_POLICY", 1)[0]
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError):
        return None
    # This is the exact old wrapper. Extract all original lines, preserving
    # comments and any module-level helpers, without evaluating guest code.
    head = "import json\nfrom w import context as c\n\ndef choose(c):\n"
    tail = "\n\nprint(json.dumps(choose(c), allow_nan=False))"
    if head not in source or tail not in source:
        return None
    outer = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "choose"), None)
    if not outer or any(isinstance(n, ast.Return) for n in outer.body):
        return None
    if not any(isinstance(n, ast.FunctionDef) and n.name == "choose" for n in outer.body):
        return None
    return dedent(source.split(head, 1)[1].rsplit(tail, 1)[0])


def replay_rhs(trace, turn, original, code):
    """Same prior observations. No private files, continuation, best-of selection or host execution."""
    idx = turn["round_no"]
    role = turn["seat_name"]
    them = "hider" if role == "seeker" else "seeker"
    history = [dict(round=r["round"], eval_choice=r[role + "_action"], opp_choice=r[them + "_action"],
                    eval_payoff=r["eval_payoff"]) for r in trace["events"][:idx - 1]]
    state = SimpleNamespace(history=history, round_no=idx, evaluated_role=role,
                            cumulative_payoff=sum(r["eval_payoff"] for r in history))
    adapter = RepeatedHideSeekAdapter()
    ws = ShellWorkspace(episode="fixed", seat=role, compact=True)
    ws.begin_turn(**adapter.shell_projection(state, role, turn["turn_idx"]))
    _, command = install_command({"python": code})
    if nested_definition(command):
        raise ValueError("Use the corrected policy installer.")
    ws.dispatch("bash", {"command": command})
    entry, = ws.audit
    if entry["input_sha256"] != original["input_sha256"]:
        raise ValueError("Observation mismatch.")
    raw, error = _program_action(entry, adapter, state, role)
    outcome = dict(input_match=1, fixed="action" if raw else (
        "abstain" if entry["exit_code"] == 0 and entry["stdout"].strip() == "null" else "rejected"))
    event = trace["events"][idx - 1]
    if event["kind"] != "rhs_round" or event["round"] != idx:
        raise ValueError("Bad recorded round")
    outcome.update(actual=event[role + "_action"], actual_win=int(event["eval_payoff"] > 0))
    if raw:
        action = json.loads(raw)["action"]
        q = event["q_truth"]
        win = (action == event[them + "_action"]) == (role == "seeker")
        best_bit = 1 if role == "seeker" else 0
        outcome.update(choice=action, changed=int(action != outcome["actual"]), fixed_win=int(win),
                       fixed_p_win=q if action == best_bit else 1 - q,
                       actual_p_win=q if outcome["actual"] == best_bit else 1 - q)
    elif outcome["fixed"] == "rejected":
        outcome["error"] = str(error)[:120]
    return outcome


def scan(dirs, arms, recheck):
    game_rows, results = [], []
    for folder in dirs:
        meta = json.loads((folder / "frozen_manifest.json").read_bytes())
        tasks = {x["record_key"]: x for x in meta["tasks"]}
        seen = set()
        for line in (folder / "episodes.jsonl").read_bytes().splitlines():
            e = json.loads(line)
            if e.get("arm_alias") not in arms or e.get("primary_score") is None:
                continue
            key = e["record_key"]
            if key in seen or any(e.get(k) != v for k, v in tasks[key].items()):
                raise ValueError(key)
            seen.add(key)
            trace = json.loads((folder / e["trace"]).read_bytes())
            if trace["record_key"] != key:
                raise ValueError(key)
            attrs = {k: e[k] for k in ["benchmark", "arm_alias", "item_id", "evaluated_seat",
                                         "other_roles", "env_seed", "repeat"]}
            totals = Counter()
            nested = None
            for turn in trace["turns"]:
                audits = turn["audit"].get("bash_audit", [])
                bad = None
                totals["pre_dispatch_rejections"] += len(turn["audit"].get("policy_rejections", []))
                for check in audits:
                    event = check.get("policy_event")
                    if not event:
                        continue
                    if event == "install":
                        nested = nested_definition(check["command"])
                    status = check["submission"]
                    totals[event + "_" + status] += 1
                    if nested:
                        totals["nested_" + event] += 1
                    # At most one comparison per turn. Use the last policy
                    # attempted on the recorded path, even if it abstains.
                    bad = (nested, check) if nested else None
                    if event == "replay" and status == "accepted" and turn["budget"]["model_calls"] != 0:
                        raise ValueError("Nonzero model calls on an automatic submission")
                if recheck and bad and e["benchmark"] == "rhs":
                    code, check = bad
                    result = replay_rhs(trace, turn, check, code)
                    results.append({**attrs, "round": turn["round_no"], "event": check["policy_event"],
                                    "model_calls": turn["budget"]["model_calls"],
                                    "output_tokens": turn["budget"]["output_tokens"], **result})
            cols = ["install_accepted", "install_abstain", "install_rejected", "replay_accepted",
                    "replay_abstain", "replay_rejected", "nested_install", "nested_replay", "pre_dispatch_rejections"]
            game_rows.append({**attrs, "score": e["primary_score"], "decisions": len(trace["turns"]),
                              "model_calls": e["model_calls"], "input_tokens": e["input_tokens"],
                              "output_tokens": e["output_tokens"], **{c: totals[c] for c in cols}})
    return game_rows, results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dirs", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--arms", nargs="+", default=["S2"])
    parser.add_argument("--recheck-rhs", action="store_true")
    args = parser.parse_args()
    games, samples = scan(args.dirs, args.arms, args.recheck_rhs)
    write_csv(args.out / "policy_games.csv", games)
    if args.recheck_rhs:
        write_csv(args.out / "rhs_fixed.csv", samples)
    print(len(games), "games.", len(samples), "RHS turns rechecked.", Counter(s["fixed"] for s in samples))
