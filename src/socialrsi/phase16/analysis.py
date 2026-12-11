"""Offline summaries; workspace behaviour is not a proxy for correctness."""
from collections import Counter, defaultdict
import json
from pathlib import Path
from socialrsi.runtime.accounting import usage_report


def summarize(path: Path) -> dict:
    episodes = {}
    errors = Counter()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("error") is not None:
            errors[row["record_key"]] += 1
            continue
        if row["record_key"] in episodes:
            raise ValueError(f"Duplicate completed episode: {row['record_key']}")
        episodes[row["record_key"]] = row
    arms = defaultdict(Counter)
    blocks = defaultdict(dict)
    for rec in episodes.values():
        arm = rec["arm"]
        stat = arms[(rec["model"], rec["reasoning_effort"], arm)]
        key = (rec["model"], rec["reasoning_effort"], rec["condition_id"], rec["seed"])
        blocks[key][arm] = rec["pass"]
        stat["episodes"] += 1
        stat["strict_pass"] += int(rec["pass"] is True)
        stat["pass_missing"] += int(rec["pass"] is None)
        for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "inner_llm_calls", "total_ci_cost_usd"):
            stat[k] += rec.get(k) or 0
        reused = False
        used_library = False
        exec_count = 0
        for t in rec["turns_trace"]:
            stat["turns"] += 1
            stat["fallback_turns"] += int(t.get("fallback_used", False))
            for e in t.get("tool_events", []):
                if e.get("budget_exhausted"):
                    stat["budget_exhausted_tool_attempts"] += 1
                    continue
                stat["tool_" + e["tool"]] += 1
                if e["tool"] == "workspace_read":
                    stat["workspace_read_errors"] += int(not e.get("ok", True))
                    stat["library_doc_reads"] += int(bool((e.get("output") or {}).get("library_document")))
                if e["tool"] == "run_python":
                    exec_count += 1
                    stat["python_calls"] += 1
                    code = str((e.get("input") or {}).get("code") or "")
                    stat["inline_python_chars"] += len(code)
                    stat["python_errors"] += int(not e.get("ok"))
                    stat["python_ok"] += int(bool(e.get("ok")))
                    data = e.get("output") or {}
                    lib = data.get("library") or {}
                    calls = lib.get("guest_reported_calls") or {}
                    if calls:
                        if not used_library:
                            stat["execs_until_first_observed_library_use_sum"] += exec_count
                            used_library = True
                        stat["observed_library_execs"] += 1
                        stat["observed_multi_operation_execs"] += int(len(calls) > 1)
                        for name, n in calls.items():
                            stat["guest_reports_" + name] += n
                        stat["library_result_visible_before_submit"] += int(
                            bool(e.get("result_seen_before_submit")))
                    if lib.get("journal_rejected"):
                        stat["rejected_library_journals"] += 1
                    changes = data.get("workspace_changes") or {}
                    stat["script_files_created_or_changed"] += sum(
                        p.endswith(".py") for p in changes.get("created", []) + changes.get("modified", []))
                if e["tool"] in ("workspace_read", "run_python"):
                    reused |= bool((e.get("output") or {}).get("reused_from_earlier_round"))
        stat["episodes_with_explicit_reuse"] += int(reused)
        stat["episodes_with_observed_library_use"] += int(used_library)
    comparisons = [("A5_library", "A4_native"), ("A5_library", "A8_native_exec"),
                   ("A6_guided", "A5_library"), ("A7_hybrid", "A8_native_exec"),
                   ("A5_library", "A3_empty"), ("C1_persistent", "C0_round_local"),
                   ("A5_library", "A1_skill"), ("A5_library", "A2_notes"),
                   ("A9_empty_guided", "A3_empty"), ("A10_empty_inventory", "A3_empty"),
                   ("A11_empty_guided_inventory", "A9_empty_guided"),
                   ("A11_empty_guided_inventory", "A10_empty_inventory"),
                   ("A12_notes_guided", "A2_notes"), ("A9_empty_guided", "A12_notes_guided"),
                   ("A3_empty", "C3_empty_round_local"),
                   ("B9_combined_inventory", "B6_combined"),
                   ("A13_library_quickstart", "A5_library"),
                   ("A14_easy_library", "A13_library_quickstart"),
                   ("A14_easy_library", "A5_library"),
                   ("A14_easy_library", "A8_native_exec"),
                   ("A15_easy_guided", "A14_easy_library"),
                   ("A15_easy_guided", "A11_empty_guided_inventory"),
                   ("A14_easy_library", "A1_skill")]
    comparisons += [(name, "B0_none") for name in (
        "B1_inventory", "B2_guide", "B3_templates", "B4_catalog", "B5_examples",
        "B6_combined", "B7_check", "B8_dynamic_inventory", "B9_combined_inventory")]
    paired = defaultdict(Counter)
    for (model, effort, _, _), block in blocks.items():
        for left, right in comparisons:
            if left not in block or right not in block:
                continue
            result = paired[(model, effort, f"{left}-{right}")]
            a, b = block[left], block[right]
            if a is None or b is None:
                result["unscored"] += 1
            else:
                result["paired"] += 1
                result["win"] += int(a and not b)
                result["loss"] += int(b and not a)
                result["tie"] += int(a == b)
    return {"completed": len(episodes), "recorded_failed_attempts": sum(errors.values()),
            "request_usage": usage_report(path.parent),
            "arms": {"/".join(k): dict(v) for k, v in sorted(arms.items())},
            "paired_strict_pass": {"/".join(k): dict(v) for k, v in sorted(paired.items())},
            "notes": ["Library calls are guest-reported; valid-looking output does not prove a result is correct.",
                      "Result visibility before submission is not evidence that it changed the decision.",
                      "Explicit prior-round file reuse is a lower bound, not an internal file access audit."]}
