"""Phase 17 descriptive paired outcomes and explicit private note use."""
from __future__ import annotations

from collections import defaultdict
from random import Random
from statistics import fmean


# The principal comparison is the entire private workspace against the same
# SKILL without private tools. Intermediate arms are component ablations.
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
    "note_metrics_episodes", "note_writes", "note_reads", "note_cross_round_reads",
    "note_files_reused", "episodes_with_note_writes", "episodes_with_note_reads",
    "episodes_with_note_reuse", "note_unverified_cross_round_reads",
    "private_script_writes", "task_snapshot_reads", "python_private_changes",
)


def note_metrics(events):
    """Count successful private tool operations, not model intentions.

    Only an explicit non-script write followed by a later-round explicit
    read of that version counts as reuse. A program's access to mounted
    files is not observable merely because it ran.
    """
    counts = dict.fromkeys(NOTE_COUNTERS, 0)
    counts["note_metrics_episodes"] = 1
    written = {}
    reused = set()
    for event in events:
        kind = event["kind"]
        path = event.get("path", "")
        if kind == "python_private_change":
            # Program-created artifacts are separate from explicit notes.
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
                    # Older read events did not include the returned content hash.
                    counts["note_unverified_cross_round_reads"] += 1
    counts["note_files_reused"] = len(reused)
    counts["episodes_with_note_writes"] = int(counts["note_writes"] > 0)
    counts["episodes_with_note_reads"] = int(counts["note_reads"] > 0)
    counts["episodes_with_note_reuse"] = int(bool(reused))
    return counts


def initiative_type(row):
    """Group child __r5 scenarios and their solo gates by official family."""
    if row["dimension"] != "taking_initiative":
        return None
    code = row["scenario"].split("_", 1)[0]
    return {"b": "backup", "s": "opportunity", "u": "urgent"}.get(code)


def _scenario_summary(differences):
    # Seeds in the same scenario are repeated measurements, not independent
    # tasks. Compute sensitivity and a descriptive cluster interval over means.
    means = [fmean(differences[k]) * 100 for k in sorted(differences)]
    result = {"scenarios": len(means), "scenario_mean_delta_pp": round(fmean(means), 3),
              "leave_one_out_range_pp": None, "cluster_bootstrap_95_pp": None}
    if len(means) >= 2:
        n = len(means)
        leave_one = [(sum(means) - v) / (n - 1) for v in means]
        result["leave_one_out_range_pp"] = [round(min(leave_one), 3), round(max(leave_one), 3)]
        rng = Random(1701)
        draws = sorted(fmean(rng.choices(means, k=n)) for _ in range(2000))
        result["cluster_bootstrap_95_pp"] = [round(draws[49], 3), round(draws[1949], 3)]
    return result


def _pair_stats(rows, eligible):
    stats = {"pairs": len(rows), "left_only": 0, "right_only": 0,
             "both_pass": 0, "both_fail": 0, "gate_pairs": 0,
             "gate_left_only": 0, "gate_right_only": 0,
             "gate_both_pass": 0, "gate_both_fail": 0}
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
    stats.update(_scenario_summary(differences))
    if rows[0][0]["arm"] in ("exec", "exec_observed"):
        # Preserve the original summary fields for existing readers.
        for prefix in ("", "gate_"):
            stats[prefix + "exec_only"] = stats[prefix + "left_only"]
            stats[prefix + "other_only"] = stats[prefix + "right_only"]
        live = [(a, b) for a, b in rows if a["dimension"] == "taking_over" and
                all((r.get("takeover_opportunity") or {}).get("has_action_opportunity") for r in (a, b))]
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
                comparisons.extend((left, right) for right in arms
                                   if left != right and (left, right) != ("exec", "exec_observed"))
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
                **_scenario_summary(differences),
            }
    return out
