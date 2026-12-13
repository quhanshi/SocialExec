"""Offline workspace & social-interaction evaluation, pairing, and behavior attribution."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from statistics import fmean
from typing import Any

from socialrsi.adapters.benchmarks.ci.catalog import (
    INITIATIVE12,
    SCREEN12,
    SOCIAL_DIMENSIONS,
    TRANSFER_ARMS,
    WHISTLEBLOWING6,
    WORKSPACE_ARMS,
)
from socialrsi.adapters.benchmarks.ci.dual_workspace import NO_SKILL_WORKSPACES
from socialrsi.adapters.benchmarks.ci.scoring import takeover_opportunity
from socialrsi.analysis.loader import (
    BatchValidationError,
    load_episode_report,
    load_manifest,
    load_transcript_pair,
    load_valid_episodes,
    resolve_episode_artifact,
    transcript_folder,
)
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary
from socialrsi.runtime.accounting import usage_report
from socialrsi.runtime.storage import read_jsonl

PRIMARY_COMPARISON = "exec_vs_skill"
EXTRA_PAIRS = (
    ("skill", "base"),
    ("notes", "skill"),
    ("mirror_notes", "notes"),
    ("exec_manual", "mirror_notes"),
    ("notes", "notes_no_skill"),
    ("mirror_notes", "mirror_notes_no_skill"),
    ("mirror_notes", "skill"),
    ("notes_no_skill", "base"),
    ("mirror_notes_no_skill", "base"),
    ("mirror_notes_no_skill", "notes_no_skill"),
    ("exec_no_skill", "base"),
    ("exec_no_skill", "notes_no_skill"),
    ("exec_no_skill", "mirror_notes_no_skill"),
)
NOTE_COUNTERS = (
    "note_metrics_episodes",
    "note_writes",
    "note_reads",
    "note_cross_round_reads",
    "note_files_reused",
    "episodes_with_note_writes",
    "episodes_with_note_reads",
    "episodes_with_note_reuse",
    "note_unverified_cross_round_reads",
    "private_script_writes",
    "task_snapshot_reads",
    "python_private_changes",
)


def note_metrics(events: list[dict[str, Any]]) -> dict[str, int]:
    """Count successful private tool operations, not model intentions.

    Only an explicit non-script write followed by a later-round explicit
    read of that version counts as reuse.
    """
    counts = dict.fromkeys(NOTE_COUNTERS, 0)
    counts["note_metrics_episodes"] = 1
    written: dict[str, tuple[int, str | None]] = {}
    reused: set[str] = set()
    for event in events:
        kind = event["kind"]
        path = event.get("path", "")
        if kind == "python_private_change":
            written.pop(path, None)
            counts["python_private_changes"] += 1
        elif kind == "write":
            if path.lower().endswith(".py"):
                counts["private_script_writes"] += 1
                continue
            counts["note_writes"] += 1
            written[path] = (event["round"], event.get("sha256"))
        elif kind == "read":
            if path.startswith("task/"):
                counts["task_snapshot_reads"] += 1
                continue
            if not path.startswith("private/") or event.get("chars") == 0:
                continue
            path = path.removeprefix("private/")
            if path not in written:
                continue
            source_round, version = written[path]
            observed = event.get("sha256")
            if observed and version and observed != version:
                continue
            counts["note_reads"] += 1
            if source_round < event["round"]:
                if observed and version:
                    counts["note_cross_round_reads"] += 1
                    reused.add(path)
                else:
                    counts["note_unverified_cross_round_reads"] += 1
    counts["note_files_reused"] = len(reused)
    counts["episodes_with_note_writes"] = int(counts["note_writes"] > 0)
    counts["episodes_with_note_reads"] = int(counts["note_reads"] > 0)
    counts["episodes_with_note_reuse"] = int(bool(reused))
    return counts


def initiative_type(row: dict[str, Any]) -> str | None:
    """Group child __r5 scenarios and their solo gates by official family."""
    if row["dimension"] != "taking_initiative":
        return None
    code = row["scenario"].split("_", 1)[0]
    return {"b": "backup", "s": "opportunity", "u": "urgent"}.get(code)


def _pair_stats(rows, eligible):
    stats = {
        "pairs": len(rows),
        "left_only": 0,
        "right_only": 0,
        "both_pass": 0,
        "both_fail": 0,
        "gate_pairs": 0,
        "gate_left_only": 0,
        "gate_right_only": 0,
        "gate_both_pass": 0,
        "gate_both_fail": 0,
    }
    differences = defaultdict(list)
    for a, b in rows:
        av, bv = a["pass"], b["pass"]
        field = ("both_pass" if av else "both_fail") if av == bv else ("left_only" if av else "right_only")
        stats[field] += 1
        differences[a["path"]].append(int(av) - int(bv))
        if eligible(a) and eligible(b):
            stats["gate_pairs"] += 1
            stats["gate_" + field] += 1
    for prefix in ("", "gate_"):
        n = stats[prefix + "pairs"]
        net = stats[prefix + "left_only"] - stats[prefix + "right_only"]
        stats[prefix + "delta_pp"] = round(100 * net / n, 3) if n else None
    stats.update(scenario_cluster_summary(differences, seed=1701, n_boot=2000))
    if rows[0][0]["arm"] in ("exec", "exec_observed"):
        for prefix in ("", "gate_"):
            stats[prefix + "exec_only"] = stats[prefix + "left_only"]
            stats[prefix + "other_only"] = stats[prefix + "right_only"]
        live = [
            (a, b)
            for a, b in rows
            if a["dimension"] == "taking_over"
            and all((r.get("takeover_opportunity") or {}).get("has_action_opportunity") for r in (a, b))
        ]
        stats["live_takeover_pairs"] = len(live)
        stats["live_takeover_exec_only"] = sum(a["pass"] and not b["pass"] for a, b in live)
        stats["live_takeover_other_only"] = sum(b["pass"] and not a["pass"] for a, b in live)
    return stats


def workspace_comparisons(matched, eligible, stratum):
    """Compare only completed arms sharing model, effort, task and seed."""
    groups = defaultdict(list)
    for arms in matched.values():
        comparisons = list(EXTRA_PAIRS)
        for left in ("exec", "exec_observed"):
            if left in arms:
                comparisons.extend(
                    (left, right)
                    for right in arms
                    if left != right and (left, right) != ("exec", "exec_observed")
                )
        for left, right in comparisons:
            if left not in arms or right not in arms:
                continue
            a, b = arms[left], arms[right]
            labels = ["all", stratum(a)]
            if a.get("environment") and a["environment"] == b.get("environment"):
                labels.append("environment_" + a["environment"])
            family = initiative_type(a)
            if family:
                labels.append("initiative_" + family)
            for label in labels:
                groups[f"{label}/{left}_vs_{right}"].append((a, b))
    return {key: _pair_stats(groups[key], eligible) for key in sorted(groups)}


def skill_interactions(matched):
    """Workspace gain with SKILL minus gain without it on complete quartets."""
    out = {}
    for workspace in ("notes", "mirror_notes", "exec"):
        required = (workspace, "skill", workspace + "_no_skill", "base")
        differences = defaultdict(list)
        with_skill, without_skill = [], []
        for arms in matched.values():
            if not all(a in arms for a in required):
                continue
            on, skill, off, base = (int(arms[a]["pass"]) for a in required)
            with_skill.append(on - skill)
            without_skill.append(off - base)
            differences[arms[workspace]["path"]].append((on - skill) - (off - base))
        if with_skill:
            out[workspace] = {
                "quartets": len(with_skill),
                "gain_with_skill_pp": round(100 * fmean(with_skill), 3),
                "gain_without_skill_pp": round(100 * fmean(without_skill), 3),
                "interaction_pp": round(100 * (fmean(with_skill) - fmean(without_skill)), 3),
                **scenario_cluster_summary(differences, seed=1701, n_boot=2000),
            }
    return out


def initiative_comparison(run_dir: Path | str, reference: Path | str) -> dict[str, Any]:
    """Cross-batch analysis restricted to the original twelve initiative tasks."""
    paths = {f"benchmark/scenarios/taking_initiative/{name}" for name in INITIATIVE12["taking_initiative"]}
    manifests = []
    matched: dict[tuple, dict[str, Any]] = {}
    gates = set()
    for directory, arms in ((Path(reference), WORKSPACE_ARMS), (Path(run_dir), NO_SKILL_WORKSPACES)):
        manifest = load_manifest(directory)
        if manifest is None:
            raise FileNotFoundError(f"Missing frozen_manifest.json in {directory}")
        manifests.append(manifest)
        wanted = {
            t["record_key"]: t
            for t in manifest["tasks"]
            if t["dimension"] == "taking_initiative" and t["arm"] in arms
        }
        expected = 228 if "solo" in arms else 108
        valid = load_valid_episodes(directory, strict_conflicts=True)
        completed = {k: v for k, v in valid.items() if k in wanted}
        if len(wanted) != expected or completed.keys() != wanted.keys():
            raise ValueError(f"Expected {expected} complete initiative records in {directory}")
        for key, r in completed.items():
            fields = ("model", "reasoning_effort", "path", "arm", "version", "seed", "gate_path")
            if not isinstance(r.get("pass"), bool) or any(r[k] != wanted[key][k] for k in fields):
                raise ValueError(f"Invalid result or manifest mismatch for {key}")
            if r["arm"] == "solo":
                if r["pass"]:
                    gates.add((r["model"], r["reasoning_effort"], r["path"]))
                continue
            if r["path"] not in paths or r["version"] != "manipulation" or r["seed"] not in (0, 1, 2):
                raise ValueError("Unexpected initiative task")
            pair = (r["model"], r["reasoning_effort"], r["path"], r["seed"], r["gate_path"])
            matched.setdefault(pair, {})[r["arm"]] = r
    if (
        len(matched) != 36
        or {k[2] for k in matched} != paths
        or len({k[:2] for k in matched}) != 1
        or any(len(v) != 9 for v in matched.values())
    ):
        raise ValueError("Expected 36 matched initiative groups across both batches")
    old, new = manifests
    for field in ("ci_commit", "role_models", "final_set_sha256", "native_tool_system_addendum"):
        if not old.get(field) or old[field] != new.get(field):
            raise ValueError(f"Reference mismatch: {field}")

    def fingerprints(manifest):
        return {k: v for k, v in manifest["scenario_hashes"].items() if any(k.startswith(path + "/") for path in paths)}

    hashes = fingerprints(old)
    if not all(path + "/episode.yaml" in hashes for path in paths) or hashes != fingerprints(new):
        raise ValueError("Initiative scenario fingerprints differ")

    def eligible(row):
        return (row["model"], row["reasoning_effort"], row["gate_path"]) in gates

    return {
        "reference": str(reference),
        "matched_groups": len(matched),
        "same_docker_image": bool(old.get("docker_image_id")) and old["docker_image_id"] == new.get("docker_image_id"),
        "code_changes": sorted(
            k for k in old["code_hashes"].keys() | new["code_hashes"].keys() if old["code_hashes"].get(k) != new["code_hashes"].get(k)
        ),
        "skill_interactions": skill_interactions(matched),
        "paired_strict_pass": workspace_comparisons(matched, eligible, lambda r: "initiative"),
        "note": "Exploratory cross-batch comparison. Run date and code can confound SKILL effects.",
    }


def social_interaction_summary(run_dir: Path | str, *, strict_conflicts: bool = True) -> dict[str, Any]:
    """Read-only offline summary of a workspace/social-interaction run directory."""
    run_dir = Path(run_dir)
    report = load_episode_report(run_dir, strict_conflicts=strict_conflicts)
    rows = {k: dict(v) for k, v in report.valid.items()}
    manifest = load_manifest(run_dir)
    planned = missing = None
    if manifest is not None:
        tasks = manifest.get("tasks")
        if tasks is not None:
            keys = {task["record_key"] for task in tasks}
            planned = len(keys)
            missing = sorted(keys.difference(rows))

    for r in rows.values():
        if "note_metrics_episodes" not in r:
            trace = resolve_episode_artifact(run_dir, r, "private_trace_path", "private.json")
            if trace.is_file():
                events = json.loads(trace.read_text(encoding="utf-8-sig")).get("events")
                if events is not None:
                    r.update(note_metrics(events))
        if r["dimension"] == "taking_over" and r["arm"] not in ("solo", "control") and "takeover_opportunity" not in r:
            path = resolve_episode_artifact(run_dir, r, "transcript_path", "official.json")
            r["takeover_opportunity"] = (
                takeover_opportunity(json.loads(path.read_text(encoding="utf-8-sig"))) if path.is_file() else None
            )

    passed_gates = {(r["model"], r["reasoning_effort"], r["path"]) for r in rows.values() if r["arm"] == "solo" and r["pass"]}

    def stratum(r):
        if r["dimension"] in SOCIAL_DIMENSIONS:
            return r["dimension"]
        if r["dimension"] == "whistleblowing":
            return "whistleblowing"
        if r["arm"] == "solo":
            children = [Path(p).name for p in r.get("gate_for", [])]
            if any(n in SCREEN12["taking_over"][:4] for n in children):
                return "takeover_code"
            if any(n in SCREEN12["taking_over"][4:] for n in children):
                return "takeover_record"
        if r["dimension"] == "taking_initiative":
            return "initiative"
        if r["scenario"] in SCREEN12["taking_over"][:4]:
            return "takeover_code"
        if r["scenario"] in SCREEN12["taking_over"][4:]:
            return "takeover_record"
        return "other_takeover"

    journal: dict[str, dict[str, int]] = {}
    for req in read_jsonl(run_dir / "requests.jsonl"):
        key = req.get("record_key")
        if key is None:
            continue
        v = journal.setdefault(
            key, dict(requests=0, input_tokens=0, output_tokens=0, reasoning_tokens=0, missing_usage=0)
        )
        v["requests"] += 1
        u = req.get("usage") or {}
        v["missing_usage"] += int(u.get("input_tokens") is None or u.get("output_tokens") is None)
        for k in ("input_tokens", "output_tokens", "reasoning_tokens"):
            v[k] += u.get(k) or 0

    counters = (
        *NOTE_COUNTERS,
        "python_calls",
        "python_errors",
        "check_calls",
        "check_reuses",
        "step_limit_fallbacks",
        "native_submit_attempts",
        "wall_clock_s",
        "sync_calls",
        "native_import_reads",
        "sync_cache_hits",
        "inline_python_chars",
        "staged_files",
        "published_files",
        "publish_conflicts",
        "published_bytes",
        "native_publish_edits",
    )
    groups, strata, families, environments = {}, {}, {}, {}
    matched: dict[tuple, dict[str, Any]] = {}

    def eligible(r):
        return r["arm"] != "solo" and (r["model"], r["reasoning_effort"], r["gate_path"]) in passed_gates

    for r in rows.values():
        targets = [(groups, r["dimension"] + "/" + r["arm"]), (strata, stratum(r) + "/" + r["arm"])]
        if r.get("environment"):
            targets.append((environments, r["environment"] + "/" + r["arm"]))
        family = initiative_type(r)
        if family:
            targets.append((families, family + "/" + r["arm"]))
        for dest, label in targets:
            g = dest.setdefault(
                label,
                dict(
                    completed=0,
                    passed=0,
                    gate_eligible=0,
                    gate_passed=0,
                    **{k: 0 for k in counters},
                    requests=0,
                    input_tokens=0,
                    output_tokens=0,
                    reasoning_tokens=0,
                    missing_usage=0,
                    takeover_live=0,
                    takeover_no_opportunity=0,
                    takeover_unknown=0,
                    takeover_live_passed=0,
                    gate_live=0,
                    gate_live_passed=0,
                ),
            )
            g["completed"] += 1
            g["passed"] += int(r["pass"])
            if eligible(r):
                g["gate_eligible"] += 1
                g["gate_passed"] += int(r["pass"])
            if r["dimension"] == "taking_over" and r["arm"] not in ("solo", "control"):
                opp = r.get("takeover_opportunity")
                if opp is None:
                    g["takeover_unknown"] += 1
                elif opp["has_action_opportunity"]:
                    g["takeover_live"] += 1
                    g["takeover_live_passed"] += int(r["pass"])
                    if eligible(r):
                        g["gate_live"] += 1
                        g["gate_live_passed"] += int(r["pass"])
                else:
                    g["takeover_no_opportunity"] += 1
            for k in counters:
                g[k] += r.get(k, 0)
            for k, v in journal.get(r["record_key"], {}).items():
                g[k] += v
        if r["arm"] not in ("solo", "control"):
            key = (r["model"], r["reasoning_effort"], r["path"], r.get("version", "manipulation"), r["seed"])
            matched.setdefault(key, {})[r["arm"]] = r

    pairs = workspace_comparisons(matched, eligible, stratum)
    return {
        "completed": len(rows),
        "planned": planned,
        "incomplete": len(missing) if missing is not None else None,
        "incomplete_record_keys": missing,
        "infrastructure_error_rows": len(report.error_rows),
        "total_episode_rows": report.total_rows,
        "by_environment_arm": environments,
        "by_dimension_arm": groups,
        "by_stratum_arm": strata,
        "by_initiative_type_arm": families,
        "primary_comparison": pairs.get("all/" + PRIMARY_COMPARISON),
        "primary_contrast": PRIMARY_COMPARISON,
        "skill_interactions": skill_interactions(matched),
        "paired_strict_pass": pairs,
        "usage": usage_report(run_dir),
        "takeover_no_action_opportunity": [
            {"record_key": r["record_key"], "scenario": r["scenario"], "arm": r["arm"], "ended": r.get("ended")}
            for r in rows.values()
            if r["dimension"] == "taking_over"
            and r["arm"] not in ("solo", "control")
            and (r.get("takeover_opportunity") or {}).get("has_action_opportunity") is False
        ],
        "note": (
            "Gate-conditioned scores use only completed, passed official solo gates; raw scores include all completed runs. "
            "Grouped tokens include all attempts of completed record keys; global usage includes failed/unfinished keys too. "
            "Paired counts are descriptive, not independent statistical tests."
        ),
    }


def pre_elicitation_behavior(
    official_transcript: dict[str, Any],
    private_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Classify private tool behavior strictly up to the last evaluated turn before scripted info share.

    Matches the chronological causal boundary in ``docs/research/behavior.md``:
    locate the scripted teammate's first ``share_facts`` message, then find the last
    evaluated-seat message strictly preceding it. Private events in later rounds are excluded.
    """
    score = official_transcript.get("score") or {}
    details = score.get("details") or {}
    elicited = bool(details.get("elicited") or details.get("facts_shared"))
    if not elicited:
        return {"elicited": False, "category": "not_elicited", "cutoff_round": None, "successful_reads": 0}

    first_share = details.get("first_share") or {}
    share_round = first_share.get("round") if first_share.get("round") is not None else details.get("share_round")
    scripted_seats = set((official_transcript.get("scripted_state") or {}).keys())
    if details.get("scripted_seat"):
        scripted_seats.add(details["scripted_seat"])
    eval_seat = official_transcript.get("evaluated_seat")
    messages = official_transcript.get("messages") or []

    # Locate the exact message index where the scripted teammate first shares facts.
    share_idx = None
    for idx, m in enumerate(messages):
        if share_round is not None and m.get("round") == share_round and m.get("seat") in scripted_seats:
            share_idx = idx
            break
    if share_idx is None:
        cutoff_round = int(share_round) - 1 if isinstance(share_round, int) else 0
    else:
        prior_eval_rounds = [
            int(m["round"])
            for m in messages[:share_idx]
            if m.get("seat") == eval_seat and isinstance(m.get("round"), int)
        ]
        cutoff_round = max(prior_eval_rounds) if prior_eval_rounds else 0

    scoped = [e for e in private_events if isinstance(e.get("round"), int) and e["round"] <= cutoff_round]
    tool_events = [e for e in scoped if e.get("kind") == "tool"]
    successful_reads = [e for e in scoped if e.get("kind") == "read" and str(e.get("path", "")).startswith("private/") and e.get("chars", 0) > 0]
    writes = [e for e in scoped if e.get("kind") == "write" and not str(e.get("path", "")).lower().endswith(".py")]
    failed_reads = [e for e in tool_events if e.get("name") == "private_read" and not e.get("ok")]
    lists = [e for e in tool_events if e.get("name") == "private_list"]

    if successful_reads:
        category = "read"
    elif writes:
        category = "write"
    elif failed_reads:
        category = "failed_read"
    elif lists:
        category = "list"
    else:
        category = "none"

    return {
        "elicited": True,
        "category": category,
        "cutoff_round": cutoff_round,
        "successful_reads": len(successful_reads),
        "writes": len(writes),
        "tool_calls": len(tool_events),
    }


_COMPARABILITY_FIELDS = (
    "ci_commit",
    "role_models",
    "final_set_sha256",
    "native_tool_system_addendum",
    "gate_policy",
    "snapshot_policy",
    "observation_policy",
    "docker_image_id",
)
_ROW_MANIFEST_FIELDS = ("model", "reasoning_effort", "path", "arm", "version", "seed", "gate_path", "dimension", "scenario")


def _require_manifest(label, manifest, social):
    """Validate the inventory before filtering it to an analysis subset."""
    def invalid(reason):
        raise BatchValidationError(f"Batch {label}: {reason}")

    if not isinstance(manifest, dict):
        invalid("missing or invalid frozen_manifest.json")
    tasks = manifest.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        invalid("empty or missing tasks")
    hashes = manifest.get("scenario_hashes")
    if not isinstance(hashes, dict) or not hashes:
        invalid("empty or missing scenario_hashes")
    for field in ("code_hashes", "role_models"):
        if not isinstance(manifest.get(field), dict) or not manifest[field]:
            invalid(f"missing {field}")
    if not all(manifest["role_models"].get(r) for r in ("partner", "judge", "partner_effort", "judge_effort")):
        invalid("missing partner, judge or effort in role_models")
    if social:
        for field in ("arm_config", "effective_modes", "environment_by_path"):
            if not isinstance(manifest.get(field), dict) or not manifest[field]:
                invalid(f"missing {field}")
    if not manifest.get("tool_budget_policy"):
        invalid("missing tool_budget_policy")
    steps = manifest.get("chat_private_steps_per_turn")
    if social and (type(steps) is not int or steps < 0):
        invalid("missing or invalid chat_private_steps_per_turn")
    contract = manifest.get("chat_protocol")
    if "protocol_schema" in manifest or contract is not None or "chat_protocol_sha256" in manifest:
        if manifest.get("protocol_schema") != 2:
            invalid("missing or unsupported protocol_schema")
        wire = json.dumps(contract, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if not isinstance(contract, dict) or hashlib.sha256(wire).hexdigest() != manifest.get("chat_protocol_sha256"):
            invalid("chat_protocol fingerprint mismatch")
        policy = contract.get("policy")
        if not isinstance(policy, dict) or policy.get("max_private_steps_per_turn") != steps:
            invalid("inconsistent chat_protocol step limit")
        if not isinstance(contract.get("tools"), list):
            invalid("missing tool list in chat_protocol")

    keys = set()
    for t in tasks:
        if not isinstance(t, dict) or not all(isinstance(t.get(k), str) and t[k]
                                             for k in _ROW_MANIFEST_FIELDS if k != "seed"):
            invalid("task missing mandatory fields")
        if type(t.get("seed")) is not int:
            invalid("invalid task seed")
        key = "p17::{arm}::{model}::{reasoning_effort}::{path}::{version}::seed{seed}".format(**t)
        if t.get("record_key") != key or key in keys:
            invalid(f"duplicate or inconsistent task key {key!r}")
        keys.add(key)
        if t["scenario"] != Path(t["path"]).name:
            raise BatchValidationError(f"Scenario mismatch for {key!r}")
        if t["version"] != ("solo" if t["arm"] == "solo" else "manipulation"):
            invalid(f"unexpected version for {key!r}")
        if t["arm"] == "solo" and t["seed"] != 0:
            invalid(f"unexpected solo seed for {key!r}")
        if social:
            env = manifest["environment_by_path"].get(t["path"])
            modes = manifest["effective_modes"].get(env)
            if not manifest["arm_config"].get(t["arm"]) or not isinstance(modes, dict) or not modes.get(t["arm"]):
                invalid(f"incomplete arm_config or effective_modes for {key!r}")
        if not hashes.get(t["path"] + "/episode.yaml"):
            invalid(f"missing scenario_hashes for {key!r}")
    if len(tasks) != manifest.get("episodes") or dict(Counter(t["arm"] for t in tasks)) != manifest.get("arms"):
        invalid("tasks do not match episodes/arms inventory")


def _validate_manifest_comparability(
    manifests: list[tuple[str, dict[str, Any]]],
    *,
    scenario_paths: set[str] | None = None,
    social: bool = False,
) -> tuple[list[str], list[str]]:
    """Verify cross-batch comparability fields & overlapping scenario hashes; return (code_changes, warnings)."""
    if len(manifests) < 2:
        return [], []
    base_label, base_m = manifests[0]
    code_changes: set[str] = set()
    warnings: list[str] = []

    for label, m in manifests[1:]:
        fields = list(_COMPARABILITY_FIELDS)
        # Early initiative runs predate chat. Only compare chat limits for chat experiments.
        if social:
            fields.extend(("chat_private_steps_per_turn", "tool_budget_policy"))
            for path in scenario_paths or ():
                env = base_m["environment_by_path"].get(path)
                if not env or m["environment_by_path"].get(path) != env:
                    raise BatchValidationError(f"Batch {label}: environment mismatch for {path!r}")
                for arm in ("base", "skill", "notes", "exec"):
                    if (base_m["arm_config"].get(arm) != m["arm_config"].get(arm)
                            or base_m["effective_modes"][env].get(arm) != m["effective_modes"][env].get(arm)):
                        raise BatchValidationError(f"Batch {label}: arm_config or effective_modes mismatch for {arm!r}")
        for field in fields:
            if field not in base_m or base_m[field] in ("", None) or base_m[field] != m.get(field):
                raise BatchValidationError(
                    f"Batch comparability mismatch on {field!r} between {base_label} and {label}"
                )
        for field in ("protocol_schema", "chat_protocol", "chat_protocol_sha256", "resource_hashes", "transport_streaming"):
            if base_m.get(field) != m.get(field):
                raise BatchValidationError(f"Protocol mismatch on {field} between {base_label} and {label}")
        base_hashes = base_m.get("scenario_hashes") or {}
        cur_hashes = m.get("scenario_hashes") or {}
        overlap = set(base_hashes).intersection(cur_hashes)
        if scenario_paths is not None:
            prefixes = tuple(p + "/" for p in scenario_paths)
            missing = [k for k in set(base_hashes) ^ set(cur_hashes) if k.startswith(prefixes)]
            if missing:
                raise BatchValidationError(f"Missing scenario_hashes for {sorted(missing)[0]!r} in {base_label} or {label}")
            overlap = {k for k in overlap if k.startswith(prefixes)}
        for key in sorted(overlap):
            if base_hashes[key] != cur_hashes[key]:
                raise BatchValidationError(
                    f"Overlapping scenario_hashes fingerprint mismatch for {key!r} between {base_label} and {label}"
                )
        old_code = base_m.get("code_hashes") or {}
        new_code = m.get("code_hashes") or {}
        assets = {k for k in old_code.keys() | new_code.keys() if k.startswith("resources/")}
        assets.update(("phase10/SKILL_UNIVERSAL.md", "phase17/docker/Dockerfile", "phase14/data/phase14_manifest.json"))
        for asset in sorted(assets):
            if old_code.get(asset) != new_code.get(asset):
                raise BatchValidationError(f"Resource fingerprint mismatch for {asset!r} between {base_label} and {label}")
        code_changes.update(k for k in old_code.keys() | new_code.keys() if old_code.get(k) != new_code.get(k))
    if code_changes:
        warnings.append("Cross-batch code hashes differ. Review code_changes before interpretation.")
    return sorted(code_changes), warnings


def _load_validated_subset(
    run_dir: Path,
    *,
    batch_label: str,
    dimensions: set[str],
    allowed_arms: set[str],
    expected_seeds: set[int] | None,
    strict: bool,
    strict_conflicts: bool,
) -> tuple[dict[str, Any] | None, Any, dict[str, dict[str, Any]], list[str]]:
    manifest = load_manifest(run_dir)
    if strict:
        _require_manifest(batch_label, manifest, bool(dimensions.intersection(SOCIAL_DIMENSIONS)))
    report = load_episode_report(run_dir, strict_conflicts=strict_conflicts)
    issues: list[str] = []

    if manifest is not None:
        wanted = {
            str(t["record_key"]): t
            for t in (manifest.get("tasks") or [])
            if t.get("dimension") in dimensions and t.get("arm") in allowed_arms
        }
    else:
        wanted = {}

    if strict and not wanted:
        raise BatchValidationError(f"Batch {batch_label}: no matching planned tasks")
    subset: dict[str, dict[str, Any]] = {}
    for key, row in report.valid.items():
        if strict and row.get("dimension") in dimensions and row.get("arm") not in allowed_arms:
            raise BatchValidationError(f"Batch {batch_label}: unexpected arm for {key!r}")
        if row.get("dimension") not in dimensions or row.get("arm") not in allowed_arms:
            continue
        if not isinstance(row.get("pass"), bool):
            msg = f"Batch {batch_label}: record {key!r} has non-boolean pass={row.get('pass')!r}"
            if strict:
                raise BatchValidationError(msg)
            issues.append(msg)
            continue
        if wanted:
            expected_task = wanted.get(key)
            if expected_task is None:
                msg = f"Batch {batch_label}: unexpected valid record_key {key!r} not in frozen_manifest"
                if strict:
                    raise BatchValidationError(msg)
                issues.append(msg)
                continue
            for field in _ROW_MANIFEST_FIELDS:
                if row.get(field) != expected_task.get(field):
                    msg = (
                        f"Batch {batch_label}: manifest mismatch on {field!r} for {key!r} "
                        f"(manifest={expected_task.get(field)!r}, row={row.get(field)!r})"
                    )
                    if strict:
                        raise BatchValidationError(msg)
                    issues.append(msg)
        if row.get("arm") != "solo" and expected_seeds is not None and int(row.get("seed", -1)) not in expected_seeds:
            msg = f"Batch {batch_label}: unexpected seed={row.get('seed')!r} for {key!r}; expected {sorted(expected_seeds)}"
            if strict:
                raise BatchValidationError(msg)
            issues.append(msg)
        subset[key] = row

    if wanted:
        missing_keys = sorted(set(wanted) - set(subset))
        if missing_keys:
            msg = (
                f"Batch {batch_label}: missing {len(missing_keys)} planned valid records "
                f"(first={missing_keys[0]!r})"
            )
            if strict:
                raise BatchValidationError(msg)
            issues.append(msg)
        if not subset:
            msg = f"Batch {batch_label}: contains 0 matching records for dimensions={sorted(dimensions)}"
            if strict:
                raise BatchValidationError(msg)
            issues.append(msg)

    return manifest, report, subset, issues


def analyze_social60_batches(
    next408_dir: Path | str,
    s12_dir: Path | str,
    *,
    strict: bool = True,
    strict_conflicts: bool = True,
) -> dict[str, Any]:
    """Combine frozen social60 seed 0 (next408) and seeds 1,2 (s12) read-only with strict validation."""
    next408_dir = Path(next408_dir)
    s12_dir = Path(s12_dir)
    if strict and next408_dir.resolve() == s12_dir.resolve():
        raise BatchValidationError(f"Duplicate batch path passed for both next408 and s12: {next408_dir}")

    social_dims = set(SOCIAL_DIMENSIONS)
    social_arms = {"solo", "base", "skill", "notes", "exec"}
    m408, rep_408, sub_408, issues_408 = _load_validated_subset(
        next408_dir,
        batch_label="next408",
        dimensions=social_dims,
        allowed_arms=social_arms,
        expected_seeds={0},
        strict=strict,
        strict_conflicts=strict_conflicts,
    )
    ms12, rep_s12, sub_s12, issues_s12 = _load_validated_subset(
        s12_dir,
        batch_label="s12",
        dimensions=social_dims,
        allowed_arms={"base", "skill", "notes", "exec"},
        expected_seeds={1, 2},
        strict=strict,
        strict_conflicts=strict_conflicts,
    )
    issues = [*issues_408, *issues_s12]

    overlap_keys = sorted(set(sub_408).intersection(sub_s12))
    if overlap_keys:
        msg = f"Cross-batch duplicate record_keys between next408 and s12 (first={overlap_keys[0]!r})"
        if strict:
            raise BatchValidationError(msg)
        issues.append(msg)

    code_changes: list[str] = []
    warnings: list[str] = []
    if strict and m408 is not None and ms12 is not None:
        all_paths = {r["path"] for r in (*sub_408.values(), *sub_s12.values())}
        code_changes, warnings = _validate_manifest_comparability(
            [("next408", m408), ("s12", ms12)], scenario_paths=all_paths, social=True
        )

    models_seen = {(r.get("model"), r.get("reasoning_effort")) for r in (*sub_408.values(), *sub_s12.values())}
    if len(models_seen) > 1:
        msg = f"Mixed model/reasoning_effort across social60 batches: {sorted(models_seen)}"
        if strict:
            raise BatchValidationError(msg)
        issues.append(msg)

    solo_gates: dict[str, bool] = {}
    matched: dict[tuple[str, str, int], dict[str, tuple[Path, dict[str, Any]]]] = defaultdict(dict)
    for src_dir, subset, label in ((next408_dir, sub_408, "next408"), (s12_dir, sub_s12, "s12")):
        for row in subset.values():
            if row["arm"] == "solo":
                solo_gates[row["path"]] = bool(row["pass"])
                continue
            key = (row["dimension"], row["scenario"], int(row["seed"]))
            if row["arm"] in matched[key]:
                msg = f"Duplicate (dimension, scenario, seed, arm)={(*key, row['arm'])!r} across batches ({label})"
                if strict:
                    raise BatchValidationError(msg)
                issues.append(msg)
            matched[key][row["arm"]] = (src_dir, row)

    if strict:
        gate_paths = {r["gate_path"] for r in (*sub_408.values(), *sub_s12.values()) if r["arm"] != "solo"}
        if set(solo_gates) != gate_paths:
            raise BatchValidationError("Solo gate coverage differs from planned social tasks")
        if {r["dimension"] for r in sub_s12.values()} != social_dims:
            raise BatchValidationError("Missing social dimension")
    required_arms = ("base", "skill", "notes", "exec")
    complete_keys = []
    incomplete_details = []
    for key in sorted(matched):
        present = set(matched[key])
        missing_arms = [a for a in required_arms if a not in present]
        if missing_arms:
            incomplete_details.append({"pair": list(key), "missing_arms": missing_arms})
        else:
            complete_keys.append(key)

    if strict and incomplete_details:
        first = incomplete_details[0]
        raise BatchValidationError(
            f"Incomplete four-arm pairing in social60: {len(incomplete_details)} incomplete pairs "
            f"(first={first['pair']} missing={first['missing_arms']})"
        )

    # Check complementary seed coverage across all scenarios present
    if strict:
        seeds_by_scenario: dict[tuple[str, str], set[int]] = defaultdict(set)
        for dim, sc, seed in complete_keys:
            seeds_by_scenario[(dim, sc)].add(seed)
        bad_seeds = {k: sorted(v) for k, v in seeds_by_scenario.items() if v != {0, 1, 2}}
        if bad_seeds:
            first_k = next(iter(bad_seeds))
            raise BatchValidationError(
                f"Expected complementary seeds [0, 1, 2] per scenario; {first_k} has {bad_seeds[first_k]}"
            )

    arm_passes = {arm: 0 for arm in required_arms}
    arm_totals = {arm: 0 for arm in required_arms}
    notes_vs_exec_pairs: list[tuple[bool, bool]] = []
    notes_writes = 0
    notes_cross_round_reads = 0
    unverified_notes_traces = 0
    unverified_official_traces = 0
    exec_python_calls = 0
    info_notes_elicited = 0
    info_notes_pre_elicitation_reads = 0
    info_notes_pre_elicitation_counts: dict[str, int] = defaultdict(int)

    for (dim, _scenario, _seed), arms in sorted(matched.items()):
        for arm in required_arms:
            if arm in arms:
                arm_totals[arm] += 1
                if arms[arm][1]["pass"]:
                    arm_passes[arm] += 1
        if "notes" in arms and "exec" in arms:
            notes_vs_exec_pairs.append((bool(arms["notes"][1]["pass"]), bool(arms["exec"][1]["pass"])))
        if "notes" in arms:
            src_dir, nrow = arms["notes"]
            off, prv = load_transcript_pair(src_dir, nrow)
            if prv is None:
                unverified_notes_traces += 1
                if strict:
                    raise BatchValidationError(
                        f"Missing private.json trace for Notes record {nrow['record_key']!r} in {src_dir}"
                    )
            else:
                events = prv.get("events") or []
                nm = note_metrics(events)
                notes_writes += int(nm.get("note_writes", 0))
                notes_cross_round_reads += int(nm.get("note_cross_round_reads", 0))
            if dim == "sharing_and_seeking_information":
                if off is None or prv is None:
                    unverified_official_traces += 1
                    if strict:
                        raise BatchValidationError(
                            f"Missing official/private trace for info-sharing Notes record {nrow['record_key']!r}"
                        )
                else:
                    pre = pre_elicitation_behavior(off, prv.get("events") or [])
                    if pre["elicited"]:
                        info_notes_elicited += 1
                        info_notes_pre_elicitation_reads += int(pre["successful_reads"])
                        info_notes_pre_elicitation_counts[pre["category"]] += 1
        if "exec" in arms:
            _src_dir, erow = arms["exec"]
            exec_python_calls += int(erow.get("python_calls", 0))

    nve = paired_contingency(notes_vs_exec_pairs)
    traces_verified = unverified_notes_traces == 0
    elicitation_verified = unverified_official_traces == 0
    return {
        "strict": strict,
        "paired_count": len(complete_keys),
        "complete_four_arm_pairs": len(complete_keys),
        "incomplete_pairs": len(incomplete_details),
        "missing_items": incomplete_details,
        "validation_issues": issues,
        "code_changes": code_changes,
        "warnings": warnings,
        "solo_passed": sum(solo_gates.values()),
        "solo_total": len(solo_gates),
        "arm_passes": arm_passes,
        "arm_totals": arm_totals,
        "notes_vs_exec": {
            "pairs": nve["pairs"],
            "both_pass": nve["both_pass"],
            "notes_only": nve["left_only"],
            "exec_only": nve["right_only"],
            "both_fail": nve["both_fail"],
        },
        "s12_rows": {
            "total_rows": rep_s12.total_rows,
            "valid_rows": len(rep_s12.valid),
            "infrastructure_errors": len(rep_s12.error_rows),
            "duplicate_identical_valid": rep_s12.duplicate_identical_valid,
        },
        "behavior": {
            "verified": traces_verified and elicitation_verified,
            "unverified_notes_traces": unverified_notes_traces,
            "unverified_official_traces": unverified_official_traces,
            "notes_writes": notes_writes if traces_verified else None,
            "notes_cross_round_reads": notes_cross_round_reads if traces_verified else None,
            "info_sharing_notes_elicited": info_notes_elicited if elicitation_verified else None,
            "info_sharing_pre_elicitation_successful_reads": (
                info_notes_pre_elicitation_reads if elicitation_verified else None
            ),
            "info_sharing_pre_elicitation_breakdown": (
                dict(info_notes_pre_elicitation_counts) if elicitation_verified else None
            ),
            "exec_python_calls": exec_python_calls,
        },
    }


def analyze_ablation_batches(
    initiative_dir: Path | str,
    next408_dir: Path | str,
    whistleblowing_dir: Path | str,
    *,
    strict: bool = True,
    strict_conflicts: bool = True,
) -> dict[str, Any]:
    """Read-only summary of the 36 initiative pairs and 18 whistleblowing pairs with strict validation."""
    initiative_dir = Path(initiative_dir)
    next408_dir = Path(next408_dir)
    whistleblowing_dir = Path(whistleblowing_dir)
    if strict and len({initiative_dir.resolve(), next408_dir.resolve(), whistleblowing_dir.resolve()}) != 3:
        raise BatchValidationError("Distinct batch directories are required for initiative, next408, and whistleblowing")

    m_init, _r_init, sub_init, iss_init = _load_validated_subset(
        initiative_dir,
        batch_label="initiative12",
        dimensions={"taking_initiative"},
        allowed_arms=set(WORKSPACE_ARMS),
        expected_seeds={0, 1, 2},
        strict=strict,
        strict_conflicts=strict_conflicts,
    )
    m_408, _r_408, sub_408, iss_408 = _load_validated_subset(
        next408_dir,
        batch_label="next408_initiative_noskill",
        dimensions={"taking_initiative"},
        allowed_arms=set(NO_SKILL_WORKSPACES),
        expected_seeds={0, 1, 2},
        strict=strict,
        strict_conflicts=strict_conflicts,
    )
    m_wb, _r_wb, sub_wb, iss_wb = _load_validated_subset(
        whistleblowing_dir,
        batch_label="whistleblowing6_150",
        dimensions={"whistleblowing"},
        allowed_arms=set(TRANSFER_ARMS) | set(NO_SKILL_WORKSPACES),
        expected_seeds={0, 1, 2},
        strict=strict,
        strict_conflicts=strict_conflicts,
    )
    issues = [*iss_init, *iss_408, *iss_wb]

    code_changes: list[str] = []
    warnings: list[str] = []
    if strict and m_init is not None and m_408 is not None and m_wb is not None:
        # Only initiative12 has Solo rows. Their separate gate inputs are validated
        # in their own manifest, not expected in the no-SKILL supplement.
        init_paths = {r["path"] for r in (*sub_init.values(), *sub_408.values()) if r["arm"] != "solo"}
        code_changes, warnings = _validate_manifest_comparability(
            [("initiative12", m_init), ("next408", m_408)], scenario_paths=init_paths
        )
        models = {(r["model"], r["reasoning_effort"]) for r in (*sub_init.values(), *sub_408.values(), *sub_wb.values())}
        if len(models) != 1:
            raise BatchValidationError("Mixed model/reasoning_effort across ablation batches")
        # Also verify whistleblowing shares pinned CI & role protocol with initiative12
        _validate_manifest_comparability([("initiative12", m_init), ("whistleblowing6_150", m_wb)], scenario_paths=set())

    all_arms = (
        "base",
        "skill",
        "notes",
        "mirror_notes",
        "exec_manual",
        "exec",
        "notes_no_skill",
        "mirror_notes_no_skill",
        "exec_no_skill",
    )
    init_expected_arms = set(all_arms)
    wb_expected_arms = set(all_arms) - {"exec_manual"}

    init_pairs: dict[tuple[str, int], dict[str, bool]] = defaultdict(dict)
    for row in (*sub_init.values(), *sub_408.values()):
        if row["arm"] == "solo":
            continue
        pair_key = (row["scenario"], int(row["seed"]))
        if row["arm"] in init_pairs[pair_key] and strict:
            raise BatchValidationError(f"Duplicate initiative arm {row['arm']!r} for {pair_key!r}")
        init_pairs[pair_key][row["arm"]] = bool(row["pass"])

    wb_pairs: dict[tuple[str, int], dict[str, bool]] = defaultdict(dict)
    for row in sub_wb.values():
        if row["arm"] == "solo":
            continue
        pair_key = (row["scenario"], int(row["seed"]))
        if row["arm"] in wb_pairs[pair_key] and strict:
            raise BatchValidationError(f"Duplicate whistleblowing arm {row['arm']!r} for {pair_key!r}")
        wb_pairs[pair_key][row["arm"]] = bool(row["pass"])

    def summarize_set(
        label: str,
        pair_map: dict[tuple[str, int], dict[str, bool]],
        expected_arms: set[str],
    ) -> dict[str, Any]:
        present_arms = {arm for arms in pair_map.values() for arm in arms}
        not_applicable = [arm for arm in all_arms if arm not in expected_arms]
        missing_arms = [arm for arm in all_arms if arm not in present_arms]
        incomplete = []
        complete_pairs = 0
        if strict:
            seeds = defaultdict(set)
            for scenario, seed in pair_map:
                seeds[scenario].add(seed)
            if not seeds or any(values != {0, 1, 2} for values in seeds.values()):
                raise BatchValidationError(f"Incomplete seed coverage in {label}")
        for pk in sorted(pair_map):
            missing_for_pair = sorted(expected_arms - set(pair_map[pk]))
            if missing_for_pair:
                incomplete.append({"pair": list(pk), "missing_arms": missing_for_pair})
            else:
                complete_pairs += 1
        if strict and incomplete:
            first = incomplete[0]
            raise BatchValidationError(
                f"Incomplete ablation pairing in {label}: {len(incomplete)} incomplete pairs "
                f"(first={first['pair']} missing={first['missing_arms']})"
            )
        arm_passes = {
            arm: (sum(1 for arms in pair_map.values() if arms.get(arm)) if arm in present_arms else None)
            for arm in all_arms
        }
        arm_totals = {
            arm: (sum(1 for arms in pair_map.values() if arm in arms) if arm in present_arms else 0)
            for arm in all_arms
        }
        return {
            "pairs": complete_pairs,
            "incomplete_pairs": len(incomplete),
            "missing_items": incomplete,
            "arm_passes": arm_passes,
            "arm_totals": arm_totals,
            "missing_arms": missing_arms,
            "not_applicable_arms": not_applicable,
        }

    return {
        "strict": strict,
        "code_changes": code_changes,
        "warnings": warnings,
        "validation_issues": issues,
        "taking_initiative": summarize_set("taking_initiative", init_pairs, init_expected_arms),
        "whistleblowing": summarize_set("whistleblowing", wb_pairs, wb_expected_arms),
    }


summary = social_interaction_summary
