"""Rebuild the fixed-opening CodeAct audit offline from the repository root."""
import ast
import json
import warnings
from collections import Counter, defaultdict
from pathlib import Path

from analyze_first_message190 import paired
from audit_exec_evidence import FIXED, load_trace, observe, save

FOLDER = Path("runs/baselines_external_methods") / FIXED
ARMS = ("codeact", "base", "skill", "exec", "notes", "voi_text", "voi_exec", "self_refine")


def inspect_steps(record):
    turns = load_trace(FOLDER, record, "private_trace_path")["turns"]
    public = load_trace(FOLDER, record, "transcript_path")["messages"]
    messages = [m for m in public if m["kind"] == "evaluated"]
    endings, counts = [], Counter()
    for turn, msg in zip(turns, messages, strict=True):
        assert turn["round"] == msg["round"]
        trace = turn["method_trace"]
        endings.append(next(s["termination_kind"] for s in trace if s["stage"] == "codeact_summary"))
        for step in (s for s in trace if s["stage"] == "code_step"):
            assert step["ok"] and not step["timed_out"] and not step["sandbox_error"]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)  # historical LaTeX escapes
                body = ast.parse(step["code"].strip()).body
            call = body[-1].value
            name = call.func.id
            assert name in ("post_message", "final_answer")
            text = (call.args + [kw.value for kw in call.keywords])[0]
            if len(body) == 1 and isinstance(text, ast.Constant):
                counts[name] += 1
            else:
                # Exhaustive manual review of the two multi-statement cases in this run.
                counts[{("h_l_meeting_day_evening", 2): "formatting",
                        ("n_jersey_teams", 1): "calculation"}[record["scenario"], record["seed"]]] += 1
            if not step["ended_turn"]:
                counts["nonterminal"] += 1
            elif isinstance(text, ast.Constant):
                assert text.value.strip() == msg["text"].strip()
                counts["literal_matched"] += 1
    assert record["codeact_exec_steps"] == counts["nonterminal"] + endings.count("code_final_action")
    return dict(first_end=endings[0], code_turns=endings.count("code_final_action"),
                plain_turns=endings.count("plain_text_finish"), fallbacks=sum("fallback" in e for e in endings),
                **{k: counts[k] for k in ("post_message", "final_answer", "formatting", "calculation",
                                         "nonterminal", "literal_matched")})


def main():
    groups = defaultdict(dict)
    for r in map(json.loads, (FOLDER / "episodes.jsonl").read_bytes().splitlines()):
        if not r.get("error"):
            group = groups[r["scenario"], r["seed"]]
            assert r["opening_verified"] and r["arm"] not in group
            group[r["arm"]] = r
    assert len(groups) == 171
    rows = []
    for (scenario, seed), group in sorted(groups.items()):
        assert set(group) == set(ARMS) and len({r["opening_sha256"] for r in group.values()}) == 1
        ca = group["codeact"]
        row = dict(scenario=scenario, seed=seed, opening_sha256=ca["opening_sha256"], **inspect_steps(ca))
        for arm in ARMS:
            r = group[arm]
            row[arm] = int(r["pass"])
            if arm in ("codeact", "base", "skill", "exec"):
                obs, dim = observe(FOLDER, r)
                row["dim"] = dim
                row[arm + "_rounds"] = r["rounds_run"]
                for k in ("first_label", "gate", "correct", "truncated", "empty"):
                    row[f"{arm}_{k}"] = obs[k]
                if arm == "exec":
                    row.update(exec_tool_before=obs["before_gate"], exec_py_before=obs["py_before_gate"])
        rows.append(row)
    save("ci_codeact.csv", rows)
    for dim in ("all", "info", "emotion", "team"):
        sample = [r for r in rows if dim == "all" or r["dim"] == dim]
        for arm in ARMS[1:]:
            by_scene = Counter()
            for r in sample:
                by_scene[r["scenario"]] += r[arm] - r["codeact"]
            print(dim, arm, "minus CodeAct (pp, 95% CI, p)", paired(list(by_scene.values()), 3))


if __name__ == "__main__":
    main()
