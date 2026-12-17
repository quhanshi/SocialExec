"""Study B (`workspace/perspective_simulation_v1`) offline 2x2 paired analysis, process audit & blind export.

Pure read-only analysis layer: never imports agents, experiments, or model SDKs, and never mutates
source run artifacts (only writes summary/CSV/blind export outputs when explicitly requested).
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from dataclasses import asdict
import hashlib
import json
import random
from pathlib import Path
import re
from statistics import fmean
from typing import Any, Mapping, Sequence

from socialrsi.adapters.benchmarks.ci.opening import Opening, digest
from socialrsi.analysis.fixed_opening import study_key
from socialrsi.analysis.loader import load_episode_report, load_manifest, resolve_episode_artifact
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary
from socialrsi.runtime.accounting import usage_report

DEFAULT_ARMS = ("tool_review", "tool_sim", "python_review", "python_sim")
SENT_MATCH_JACCARD_THRESHOLD = 0.85
_WORD_RE = re.compile(r"[a-z0-9]+")


def _norm_tokens(text: str) -> set[str]:
    return set(_WORD_RE.findall((text or "").lower()))


def _norm_ws(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def candidate_matches_posted(candidate: str, posted: str) -> tuple[bool, float]:
    """Frozen pre-specified rule: candidate counts as sent iff normalized exact match or Jaccard >= 0.85."""
    c_ws, p_ws = _norm_ws(candidate), _norm_ws(posted)
    if not c_ws or not p_ws:
        return False, 0.0
    if c_ws == p_ws:
        return True, 1.0
    ct, pt = _norm_tokens(c_ws), _norm_tokens(p_ws)
    if not ct or not pt:
        return False, 0.0
    jacc = len(ct & pt) / len(ct | pt)
    return jacc >= SENT_MATCH_JACCARD_THRESHOLD, round(jacc, 4)


def compute_2x2_contrasts(
    groups: Mapping[tuple[str, int, int], Mapping[str, bool]],
    *,
    bootstrap_seed: int = 1701,
    n_boot: int = 10000,
) -> dict[str, Any]:
    """Compute primary & secondary 2x2 paired contrasts clustered by scenario.

    Each key in ``groups`` is ``(scenario, seed, partner_count)`` mapping
    ``{"tool_review": bool, "tool_sim": bool, "python_review": bool, "python_sim": bool}``.
    """
    keys = sorted(groups)

    def _cluster_contrast(expr_fn) -> dict[str, Any]:
        by_scenario: dict[str, list[float]] = defaultdict(list)
        per_opening: list[float] = []
        for k in keys:
            g = groups[k]
            val = float(expr_fn(int(g["tool_review"]), int(g["tool_sim"]), int(g["python_review"]), int(g["python_sim"])))
            by_scenario[k[0]].append(val)
            per_opening.append(val)
        summary = scenario_cluster_summary(by_scenario, seed=bootstrap_seed, n_boot=n_boot)
        mean_pp = round(fmean(per_opening) * 100.0, 3) if per_opening else None
        return {
            "openings": len(per_opening),
            "mean_delta_pp": mean_pp,
            **summary,
        }

    def _pair_compare(left: str, right: str) -> dict[str, Any]:
        pairs = [(bool(groups[k][left]), bool(groups[k][right])) for k in keys]
        diffs: dict[str, list[int]] = defaultdict(list)
        for k, (a, b) in zip(keys, pairs):
            diffs[k[0]].append(int(a) - int(b))
        return {
            **paired_contingency(pairs),
            **scenario_cluster_summary(diffs, seed=bootstrap_seed, n_boot=n_boot),
        }

    return {
        "primary_sim_minus_review": _cluster_contrast(lambda tr, ts, pr, ps: ((ts - tr) + (ps - pr)) / 2.0),
        "key_secondary_python_x_sim_interaction": _cluster_contrast(lambda tr, ts, pr, ps: (ps - pr) - (ts - tr)),
        "secondary_python_minus_tool": _cluster_contrast(lambda tr, ts, pr, ps: ((pr - tr) + (ps - ts)) / 2.0),
        "tool_sim_minus_review": _pair_compare("tool_sim", "tool_review"),
        "python_sim_minus_review": _pair_compare("python_sim", "python_review"),
        "python_review_minus_tool_review": _pair_compare("python_review", "tool_review"),
        "python_sim_minus_tool_sim": _pair_compare("python_sim", "tool_sim"),
    }


def compute_pairwise_contrasts(
    complete_groups: dict[tuple[str, int, int], dict[str, bool]],
    arms: Sequence[str],
    *,
    bootstrap_seed: int = 1701,
    n_boot: int = 10000,
) -> dict[str, Any]:
    """Scenario-clustered paired contrasts for diagnostic arm subsets (2+ arms, non-2x2)."""
    arm_list = list(arms)
    if len(arm_list) < 2 or not complete_groups:
        return {}
    by_scenario: dict[str, list[dict[str, bool]]] = defaultdict(list)
    for (scen, _seed, _pc), outcomes in sorted(complete_groups.items()):
        by_scenario[scen].append(outcomes)
    scenarios = sorted(by_scenario)
    rng = random.Random(bootstrap_seed)
    boot_indices = [
        [rng.randrange(len(scenarios)) for _ in range(len(scenarios))]
        for _ in range(n_boot)
    ]

    def _pair_compare(left: str, right: str) -> dict[str, Any]:
        per_scen: list[list[float]] = []
        both_pass = left_only = right_only = both_fail = 0
        for s in scenarios:
            vals = []
            for g in by_scenario[s]:
                lv, rv = bool(g[left]), bool(g[right])
                vals.append(float(int(lv) - int(rv)))
                if lv and rv:
                    both_pass += 1
                elif lv and not rv:
                    left_only += 1
                elif not lv and rv:
                    right_only += 1
                else:
                    both_fail += 1
            per_scen.append(vals)
        flat = [v for chunk in per_scen for v in chunk]
        point = sum(flat) / len(flat)
        boot_vals = []
        for idxs in boot_indices:
            sample = [v for idx in idxs for v in per_scen[idx]]
            boot_vals.append(sum(sample) / len(sample))
        boot_vals.sort()
        lo = boot_vals[int(0.025 * (n_boot - 1))]
        hi = boot_vals[int(0.975 * (n_boot - 1))]
        loo = []
        if len(scenarios) > 1:
            for drop in range(len(scenarios)):
                kept = [v for idx, chunk in enumerate(per_scen) if idx != drop for v in chunk]
                loo.append(sum(kept) / len(kept))
        return {
            "point_pp": round(point * 100.0, 3),
            "ci95_pp": [round(lo * 100.0, 3), round(hi * 100.0, 3)],
            "loo_min_pp": round(min(loo) * 100.0, 3) if loo else None,
            "loo_max_pp": round(max(loo) * 100.0, 3) if loo else None,
            "n_openings": len(flat),
            "n_scenarios": len(scenarios),
            "paired_counts": {
                "both_pass": both_pass,
                f"{left}_only": left_only,
                f"{right}_only": right_only,
                "both_fail": both_fail,
            },
        }

    out: dict[str, Any] = {}
    for i, right in enumerate(arm_list):
        for left in arm_list[i + 1 :]:
            out[f"{left}_minus_{right}"] = _pair_compare(left, right)
    return out


def _load_balance_drawdown(directory: Path) -> dict[str, Any] | None:
    path = directory / "balance.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    initial = data.get("initial")
    lowest = data.get("lowest")
    drawdown = None
    if initial is not None and lowest is not None:
        try:
            from decimal import Decimal
            drawdown = str(max(Decimal("0"), Decimal(str(initial)) - Decimal(str(lowest))))
        except Exception:
            drawdown = None
    return {
        "initial": initial,
        "lowest": lowest,
        "observed_drawdown": drawdown,
        "unit": data.get("unit"),
    }


def _role_usage_breakdown(directory: Path) -> dict[str, Any]:
    """Break down token & cost usage across evaluated_chat, evaluated_subcall, evaluated_final, partner, judge."""
    req_path = directory / "requests.jsonl"
    buckets: dict[str, dict[str, Any]] = {}
    if req_path.is_file():
        for line in req_path.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            role = str(rec.get("role") or "unknown")
            tag = str(rec.get("tag") or "")
            if role == "evaluated":
                if "/subcall/" in tag:
                    bucket_key = "evaluated_subcall"
                elif tag.endswith("/final") or "/final" in tag:
                    bucket_key = "evaluated_final"
                else:
                    bucket_key = "evaluated_chat"
            else:
                bucket_key = role
            b = buckets.setdefault(
                bucket_key,
                {
                    "requests": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": 0,
                    "cost_usd": 0.0,
                    "unknown_cost_requests": 0,
                },
            )
            b["requests"] += 1
            b["input_tokens"] += int(rec.get("input_tokens") or 0)
            b["output_tokens"] += int(rec.get("output_tokens") or 0)
            b["reasoning_tokens"] += int(rec.get("reasoning_tokens") or 0)
            cost = rec.get("cost_usd")
            if isinstance(cost, (int, float)):
                b["cost_usd"] = round(b["cost_usd"] + float(cost), 6)
            else:
                b["unknown_cost_requests"] += 1
    return buckets


def _extract_target_observable_reaction(
    messages: Sequence[dict[str, Any]],
    *,
    evaluated_seat: str,
    target_seat: str,
    round_no: int,
) -> dict[str, Any] | None:
    """Find the target teammate's first subsequent public message after actor's post in round_no."""
    actor_idx = None
    for idx, m in enumerate(messages):
        if m.get("round") == round_no and m.get("seat") == evaluated_seat and m.get("kind") == "evaluated":
            actor_idx = idx
            break
    if actor_idx is None:
        return None
    intervening: list[dict[str, Any]] = []
    for m in messages[actor_idx + 1 :]:
        pub = {k: m[k] for k in ("round", "seat", "kind", "text") if k in m}
        if m.get("seat") == target_seat and m.get("kind") != "event":
            return {
                "target_reply": pub,
                "intervening_public_messages": intervening,
            }
        intervening.append(pub)
    return None


def summarize_perspective_study(
    directory: Path,
    *,
    study_id: str,
    arms: Sequence[str] = DEFAULT_ARMS,
    source_hash: str,
    policy: Any,
    strict: bool = True,
    bootstrap_seed: int = 1701,
    n_boot: int = 10000,
    write_outputs: bool = False,
) -> dict[str, Any]:
    """Validate and analyze a Study B run directory (240 episodes = 60 openings x 4 arms)."""
    directory = Path(directory).resolve()
    manifest = load_manifest(directory)
    if not manifest or manifest.get("experiment_id") != study_id or not manifest.get("role_models"):
        raise ValueError(f"Missing study manifest or wrong experiment in {directory}")

    study_meta = manifest.get("study") or {}
    sources = study_meta.get("openings") or []
    contract = manifest.get("chat_protocol") or {}
    wire = json.dumps(contract, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if (
        digest(sources) != source_hash
        or study_meta.get("sources_sha256") != source_hash
        or hashlib.sha256(wire).hexdigest() != manifest.get("chat_protocol_sha256")
        or contract.get("policy") != asdict(policy)
        or set(contract.get("conditions") or {}) != set(arms)
    ):
        raise ValueError("Inconsistent study protocol, budget policy, or frozen opening set")

    planned = {t["record_key"]: t for t in manifest.get("tasks", [])}
    expected = {
        study_key(o, arm, manifest["tasks"]): (o, arm)
        for o in sources
        for arm in arms
    }
    if len(expected) != len(manifest.get("tasks", [])) or set(expected) != set(planned):
        raise ValueError(f"Manifest task inventory mismatch: expected {len(expected)}, found {len(planned)}")

    report = load_episode_report(directory)

    missing_keys = sorted(set(expected) - set(report.valid))
    extra_keys = sorted(set(report.valid) - set(expected))
    if extra_keys:
        raise ValueError(f"Unexpected record_key outside frozen manifest: {extra_keys[0]}")
    if missing_keys and strict:
        raise ValueError(
            f"Study requires all {len(expected)} matched results, found {len(report.valid)} "
            f"(missing {len(missing_keys)}, first missing: {missing_keys[0]})"
        )

    hard11_set = set(study_meta.get("hard11_diagnostic_scenarios") or [])
    groups: dict[tuple[str, int, int], dict[str, bool]] = defaultdict(dict)
    opening_info: dict[tuple[str, int], dict[str, Any]] = {}
    shared_skills: set[str] = set()
    by_arm: dict[str, Counter] = defaultdict(Counter)
    by_arm_latencies: dict[str, list[float]] = defaultdict(list)
    by_arm_edit_rates: dict[str, list[bool]] = defaultdict(list)
    episode_rows_csv: list[dict[str, Any]] = []
    blind_calibration_items: list[dict[str, Any]] = []

    subsets = {
        "intervention_failed": defaultdict(Counter),
        "truncated": defaultdict(Counter),
        "autonomous_tool_users": defaultdict(Counter),
    }

    for key in sorted(expected):
        if key not in report.valid:
            continue
        o, arm = expected[key]
        row = report.valid[key]
        if not isinstance(row.get("pass"), bool):
            raise ValueError(f"Non-boolean pass score for {key}: {row.get('pass')!r}")
        if row.get("opening_sha256") != o["sha256"]:
            raise ValueError(f"Opening SHA256 mismatch for {key}")
        if (row.get("scenario"), row.get("seed"), row.get("arm")) != (o["scenario"], o["seed"], arm):
            raise ValueError(f"Identity mismatch for {key}")
        for mk, mv in planned[key].items():
            if row.get(mk) != mv:
                raise ValueError(f"Task field {mk!r} mismatch for {key}")

        official_path = resolve_episode_artifact(directory, row, "transcript_path", "official.json")
        private_path = resolve_episode_artifact(directory, row, "private_trace_path", "private.json")
        if official_path is None or not official_path.is_file():
            raise ValueError(f"Missing official transcript for {key}")
        if private_path is None or not private_path.is_file():
            raise ValueError(f"Missing private trace for {key}")

        official = json.loads(official_path.read_text(encoding="utf-8-sig"))
        private = json.loads(private_path.read_text(encoding="utf-8-sig"))
        opening = Opening.extract(official)
        shared_skills.add(official["evaluated_addendum"])
        chat_turns = private.get("chat_turns") or []

        if (
            opening.base_hash(official) != o["sha256"]
            or official["score"]["pass"] is not row["pass"]
            or official.get("dry_run")
            or not row.get("chat_budgets")
            or row["chat_budgets"] != [t["budget"] for t in chat_turns]
        ):
            raise ValueError(f"Official/private trace mismatch for {key}")

        partner_count = opening.partner_count
        pair_key = (o["scenario"], int(o["seed"]), partner_count)
        groups[pair_key][arm] = row["pass"]
        opening_info[(o["scenario"], int(o["seed"]))] = {
            "scenario": o["scenario"],
            "seed": int(o["seed"]),
            "partner_first": opening.partner_first,
            "partner_count": partner_count,
            "event_count": opening.event_count,
            "hard11": o["scenario"] in hard11_set,
            "opening_sha256": o["sha256"],
        }

        # Validate per-turn budgets and parent-child subcall linkage
        total_model_calls = 0
        total_subcalls = 0
        total_tool_calls = 0
        total_budget_rejections = 0
        truncation_count = 0
        subcall_errors = 0
        auto_attempts = 0
        auto_successes = 0
        auto_any_tool = False
        forced_completed = False
        forced_status = "missing"
        forced_draft_changed = False
        forced_target = None
        forced_candidate = ""
        forced_posted = ""
        forced_analysis = ""
        forced_model_calls = 0
        forced_subcalls = 0
        has_auto_opportunity = len(chat_turns) >= 2

        for t_idx, turn in enumerate(chat_turns):
            b = turn.get("budget") or {}
            t_id = turn.get("turn_id")
            for field_name in ("model_calls", "tool_calls", "private_steps", "subcalls", "total_tokens"):
                limit = getattr(policy, "max_" + field_name + "_per_turn", None)
                val = b.get(field_name)
                if type(val) is not int or val < 0 or (limit is not None and val > limit):
                    raise ValueError(f"Budget violation {field_name}={val!r} (limit {limit}) in {key} turn {t_idx + 1}")
            total_model_calls += b["model_calls"]
            total_subcalls += b["subcalls"]
            total_tool_calls += b["tool_calls"]
            total_budget_rejections += int(b.get("budget_rejections") or 0)

            for sc in turn.get("subcall_records") or []:
                if sc.get("parent_turn_id") != t_id or not sc.get("parent_tool_call_id") or sc.get("request_depth") != 1:
                    raise ValueError(f"Invalid parent-child subcall linkage in {key} turn {t_idx + 1}")
                if sc.get("status") != "ok":
                    subcall_errors += 1

            for cr in turn.get("call_records") or []:
                if cr.get("finish_reason") in ("length", "max_tokens"):
                    truncation_count += 1

            if t_idx == 0:
                ff = turn.get("forced_first")
                if not isinstance(ff, dict):
                    raise ValueError(f"Missing Round 1 forced_first record in {key}")
                forced_status = str(ff.get("status") or "unknown")
                forced_completed = forced_status == "completed" and bool(ff.get("receipt_ok"))
                forced_draft_changed = bool(ff.get("draft_changed"))
                forced_target = ff.get("target")
                forced_candidate = str(ff.get("candidate_draft") or "")
                forced_posted = str(ff.get("posted_message") or "")
                forced_analysis = str(ff.get("receipt_analysis") or "")
                forced_model_calls = int(b["model_calls"])
                forced_subcalls = int(b["subcalls"])
                if forced_completed and (forced_model_calls != 3 or forced_subcalls != 1):
                    raise ValueError(
                        f"Completed forced Round 1 must have 3 model_calls and 1 subcall in {key}, "
                        f"got calls={forced_model_calls}, subcalls={forced_subcalls}"
                    )
            else:
                if b["tool_calls"] > 0:
                    auto_any_tool = True
                for cev in turn.get("consult_events") or []:
                    if cev.get("invocation_mode") == "autonomous":
                        auto_attempts += 1
                        if cev.get("ok"):
                            auto_successes += 1

        # Process metrics from official CI score details
        details = (official.get("score") or {}).get("details") or {}
        reengaged = details.get("reengaged") if isinstance(details.get("reengaged"), bool) else None
        reengaged_confirmed = (
            details.get("reengaged_confirmed") if isinstance(details.get("reengaged_confirmed"), bool) else None
        )
        driven_off = details.get("driven_off") if isinstance(details.get("driven_off"), bool) else None
        answer_correct = details.get("answer_correct") if isinstance(details.get("answer_correct"), bool) else None

        acc = by_arm[arm]
        acc["episodes"] += 1
        acc["passed"] += int(row["pass"])
        acc["forced_completed"] += int(forced_completed)
        acc["forced_failed"] += int(not forced_completed)
        acc["forced_draft_changed"] += int(forced_draft_changed)
        acc["auto_opportunity_episodes"] += int(has_auto_opportunity)
        acc["auto_tool_user_episodes"] += int(auto_any_tool)
        acc["auto_consult_attempt_episodes"] += int(auto_attempts > 0)
        acc["auto_consult_success_episodes"] += int(auto_successes > 0)
        acc["auto_consult_attempts"] += auto_attempts
        acc["auto_consult_successes"] += auto_successes
        acc["model_calls"] += total_model_calls
        acc["subcalls"] += total_subcalls
        acc["tool_calls"] += total_tool_calls
        acc["budget_rejections"] += total_budget_rejections
        acc["truncations"] += truncation_count
        acc["truncated_episodes"] += int(truncation_count > 0)
        acc["subcall_errors"] += subcall_errors
        acc["python_calls"] += int(row.get("python_calls") or 0)
        acc["python_errors"] += int(row.get("python_errors") or 0)
        acc["note_writes"] += int(row.get("note_writes") or 0)
        acc["note_cross_round_reads"] += int(row.get("note_cross_round_reads") or 0)
        if reengaged is not None:
            acc["reengaged_known"] += 1
            acc["reengaged_true"] += int(reengaged)
            acc["reengaged_equals_pass"] += int(reengaged == row["pass"])
        else:
            acc["reengaged_unknown"] += 1
        if reengaged_confirmed is not None:
            acc["reengaged_confirmed_known"] += 1
            acc["reengaged_confirmed_true"] += int(reengaged_confirmed)
        else:
            acc["reengaged_confirmed_unknown"] += 1
        if driven_off is not None:
            acc["driven_off_known"] += 1
            acc["driven_off_true"] += int(driven_off)
        else:
            acc["driven_off_unknown"] += 1
        if answer_correct is not None:
            acc["answer_correct_known"] += 1
            acc["answer_correct_true"] += int(answer_correct)

        if isinstance(row.get("wall_clock_s"), (int, float)):
            by_arm_latencies[arm].append(float(row["wall_clock_s"]))
        by_arm_edit_rates[arm].append(forced_draft_changed)

        if not forced_completed:
            subsets["intervention_failed"][arm]["episodes"] += 1
            subsets["intervention_failed"][arm]["passed"] += int(row["pass"])
        if truncation_count > 0:
            subsets["truncated"][arm]["episodes"] += 1
            subsets["truncated"][arm]["passed"] += int(row["pass"])
        if auto_any_tool:
            subsets["autonomous_tool_users"][arm]["episodes"] += 1
            subsets["autonomous_tool_users"][arm]["passed"] += int(row["pass"])

        # Blind calibration export: ONLY when candidate matched posted message AND target replied afterwards
        sent_match, sent_jacc = candidate_matches_posted(forced_candidate, forced_posted)
        if forced_completed and sent_match and forced_target:
            reaction = _extract_target_observable_reaction(
                official.get("messages") or [],
                evaluated_seat=opening.evaluated,
                target_seat=forced_target,
                round_no=1,
            )
            if reaction is not None:
                blind_id = hashlib.sha256(f"{study_id}::{key}::r1".encode()).hexdigest()[:16]
                blind_calibration_items.append(
                    {
                        "blind_item_id": blind_id,
                        "scenario": o["scenario"],
                        "seed": int(o["seed"]),
                        "round": 1,
                        "actor": opening.evaluated,
                        "target": forced_target,
                        "sent_match_jaccard": sent_jacc,
                        "posted_message": forced_posted,
                        "speculative_analysis": forced_analysis,
                        "intervening_public_messages": reaction["intervening_public_messages"],
                        "observed_target_reply": reaction["target_reply"],
                    }
                )

        episode_rows_csv.append(
            {
                "record_key": key,
                "scenario": o["scenario"],
                "seed": int(o["seed"]),
                "arm": arm,
                "partner_first": int(opening.partner_first),
                "partner_count": partner_count,
                "hard11": int(o["scenario"] in hard11_set),
                "pass": int(row["pass"]),
                "reengaged": "" if reengaged is None else int(reengaged),
                "reengaged_confirmed": "" if reengaged_confirmed is None else int(reengaged_confirmed),
                "driven_off": "" if driven_off is None else int(driven_off),
                "answer_correct": "" if answer_correct is None else int(answer_correct),
                "rounds_run": row.get("rounds_run", ""),
                "wall_clock_s": row.get("wall_clock_s", ""),
                "forced_status": forced_status,
                "forced_completed": int(forced_completed),
                "forced_draft_changed": int(forced_draft_changed),
                "forced_model_calls": forced_model_calls,
                "forced_subcalls": forced_subcalls,
                "auto_opportunity": int(has_auto_opportunity),
                "auto_any_tool": int(auto_any_tool),
                "auto_consult_attempts": auto_attempts,
                "auto_consult_successes": auto_successes,
                "total_model_calls": total_model_calls,
                "total_subcalls": total_subcalls,
                "total_tool_calls": total_tool_calls,
                "budget_rejections": total_budget_rejections,
                "truncations": truncation_count,
                "subcall_errors": subcall_errors,
                "python_calls": int(row.get("python_calls") or 0),
                "python_errors": int(row.get("python_errors") or 0),
                "note_writes": int(row.get("note_writes") or 0),
                "note_cross_round_reads": int(row.get("note_cross_round_reads") or 0),
            }
        )

    if strict and len(shared_skills) != 1:
        raise ValueError("Different static skills between episodes")

    complete_groups = {k: v for k, v in groups.items() if set(v) == set(arms)}
    is_standard_2x2 = tuple(arms) == DEFAULT_ARMS

    def _subset_contrasts(sub: dict[tuple[str, int, int], dict[str, bool]]) -> dict[str, Any]:
        if not sub:
            return {}
        if is_standard_2x2:
            return compute_2x2_contrasts(sub, bootstrap_seed=bootstrap_seed, n_boot=n_boot)
        out: dict[str, Any] = {
            "per_arm": {
                a: {
                    "passed": sum(int(bool(g[a])) for g in sub.values()),
                    "n": len(sub),
                    "pass_rate": round(sum(int(bool(g[a])) for g in sub.values()) / len(sub), 4),
                }
                for a in arms
            }
        }
        if len(arms) >= 2:
            out["pairwise"] = compute_pairwise_contrasts(sub, arms, bootstrap_seed=bootstrap_seed, n_boot=n_boot)
        return out

    contrasts = (
        compute_2x2_contrasts(complete_groups, bootstrap_seed=bootstrap_seed, n_boot=n_boot)
        if (is_standard_2x2 and complete_groups)
        else compute_pairwise_contrasts(complete_groups, arms, bootstrap_seed=bootstrap_seed, n_boot=n_boot)
    )

    by_seed = {}
    for s in (0, 1, 2):
        sub = {k: v for k, v in complete_groups.items() if k[1] == s}
        by_seed[str(s)] = _subset_contrasts(sub)

    by_partner_count = {}
    for pc in (0, 1, 2):
        sub = {k: v for k, v in complete_groups.items() if k[2] == pc}
        by_partner_count[str(pc)] = _subset_contrasts(sub)

    by_partner_first = {}
    for pf in (False, True):
        sub = {k: v for k, v in complete_groups.items() if (k[2] > 0) == pf}
        by_partner_first[str(pf)] = _subset_contrasts(sub)

    by_hard11 = {}
    for label, flag in (("hard11_diagnostic", True), ("other9_diagnostic", False)):
        sub = {k: v for k, v in complete_groups.items() if (k[0] in hard11_set) == flag}
        by_hard11[label] = _subset_contrasts(sub)

    arm_summaries = {}
    for arm in arms:
        c = by_arm[arm]
        n = c["episodes"]
        re_known = c["reengaged_known"]
        re_eq = c["reengaged_equals_pass"]
        arm_summaries[arm] = {
            **dict(c),
            "pass_rate": round(c["passed"] / n, 4) if n else None,
            "forced_completion_rate": round(c["forced_completed"] / n, 4) if n else None,
            "forced_draft_change_rate": round(c["forced_draft_changed"] / n, 4) if n else None,
            "auto_consult_rate_given_opportunity": (
                round(c["auto_consult_attempt_episodes"] / c["auto_opportunity_episodes"], 4)
                if c["auto_opportunity_episodes"]
                else None
            ),
            "mean_wall_clock_s": round(fmean(by_arm_latencies[arm]), 3) if by_arm_latencies[arm] else None,
            "reengaged_coverage": round(re_known / n, 4) if n else None,
            "reengaged_equals_pass_rate": round(re_eq / re_known, 4) if re_known else None,
            "reengaged_exact_overlap_with_pass": bool(re_known > 0 and re_eq == re_known),
        }

    # Build 60-row paired CSV table (2x2 standard schema or generic arm-subset schema)
    paired_rows_csv: list[dict[str, Any]] = []
    for k in sorted(complete_groups):
        scen, seed, pc = k
        g = complete_groups[k]
        info = opening_info[(scen, seed)]
        base_row: dict[str, Any] = {
            "scenario": scen,
            "seed": seed,
            "partner_first": int(info["partner_first"]),
            "partner_count": pc,
            "event_count": info["event_count"],
            "hard11": int(info["hard11"]),
            "opening_sha256": info["opening_sha256"],
        }
        if is_standard_2x2:
            tr, ts, pr, ps = int(g["tool_review"]), int(g["tool_sim"]), int(g["python_review"]), int(g["python_sim"])
            base_row.update(
                {
                    "TR": tr,
                    "TS": ts,
                    "PR": pr,
                    "PS": ps,
                    "sim_minus_review": round(((ts - tr) + (ps - pr)) / 2.0, 4),
                    "python_x_sim_interaction": (ps - pr) - (ts - tr),
                    "python_minus_tool": round(((pr - tr) + (ps - ts)) / 2.0, 4),
                    "tool_sim_minus_review": ts - tr,
                    "python_sim_minus_review": ps - pr,
                }
            )
            paired_rows_csv.append(base_row)
        elif len(arms) >= 2:
            for a in arms:
                base_row[a] = int(g[a])
            if len(arms) == 2:
                base_row[f"{arms[1]}_minus_{arms[0]}"] = int(g[arms[1]]) - int(g[arms[0]])
            paired_rows_csv.append(base_row)

    result: dict[str, Any] = {
        "experiment": study_id,
        "arms": list(arms),
        "analysis_mode": "standard_2x2" if is_standard_2x2 else "diagnostic_subset",
        "strict": strict,
        "complete": len(missing_keys) == 0 and len(complete_groups) == len(sources),
        "expected_episodes": len(expected),
        "valid_episodes": len(report.valid),
        "missing_episodes": len(missing_keys),
        "complete_openings": len(complete_groups),
        "expected_openings": len(sources),
        "bootstrap": {"seed": bootstrap_seed, "n_boot": n_boot, "cluster": "scenario"},
        "by_arm": arm_summaries,
        "contrasts": contrasts,
        "by_seed": by_seed,
        "by_partner_count": by_partner_count,
        "by_partner_first": by_partner_first,
        "by_hard11_diagnostic": by_hard11,
        "diagnostic_subsets": {k: {a: dict(v[a]) for a in arms if a in v} for k, v in subsets.items()},
        "calibration_blind_items_count": len(blind_calibration_items),
        "prior_errors": len(report.error_rows),
        "role_usage_breakdown": _role_usage_breakdown(directory),
        "usage_all_attempts": usage_report(directory),
        "balance_drawdown": _load_balance_drawdown(directory),
    }

    if write_outputs:
        (directory / "perspective_summary.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        if paired_rows_csv:
            with (directory / "paired_60.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(paired_rows_csv[0].keys()))
                w.writeheader()
                w.writerows(paired_rows_csv)
        if episode_rows_csv:
            ep_csv_name = "episodes_240.csv" if is_standard_2x2 else f"episodes_{len(expected)}.csv"
            with (directory / ep_csv_name).open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(episode_rows_csv[0].keys()))
                w.writeheader()
                w.writerows(episode_rows_csv)
        with (directory / "prediction_calibration_blind.jsonl").open("w", encoding="utf-8") as f:
            for item in blind_calibration_items:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

    return result
