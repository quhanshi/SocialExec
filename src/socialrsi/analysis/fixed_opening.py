"""Study A paired analysis. Do not substitute incomplete or historical results for treatment effects."""
from collections import Counter, defaultdict
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from socialrsi.adapters.benchmarks.ci.opening import Opening, digest
from socialrsi.analysis.loader import load_episode_report, load_manifest, transcript_folder
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary
from socialrsi.runtime.accounting import usage_report


def first_share(transcript):
    return next((m["round"] for m in transcript["messages"]
                 if m["kind"] == "scripted" and m.get("action") == "share_facts"), None)


def compare(groups, left, right):
    keys = sorted(groups)
    pairs = [(groups[k][left], groups[k][right]) for k in keys]
    differences = defaultdict(list)
    for key, (a, b) in zip(keys, pairs):
        differences[key[0]].append(int(a) - int(b))
    return {**paired_contingency(pairs), **scenario_cluster_summary(differences)}


def historical_diagnostic(tasks, source_root, sources):
    """Describe timing in previous runs only. Group by observed order, never by success."""
    groups = defaultdict(Counter)
    for batch, run in enumerate(sources):
        folder = source_root / run
        rows = load_episode_report(folder).valid
        for task in tasks:
            if task.arm != "notes" or bool(task.seed) != bool(batch):
                continue
            pair = [t for t in tasks if (t.scenario, t.seed) == (task.scenario, task.seed)
                    and t.arm in ("notes", "skill")]
            pair.sort(key=lambda t: t.arm)
            transcripts = [json.loads((transcript_folder(folder, t.arm, t.record_key) / "official.json")
                                      .read_text(encoding="utf-8-sig")) for t in pair]
            a, b = map(Opening.extract, transcripts)
            if a.order != b.order:
                raise ValueError("Different turn orders")
            tally = groups["partner_before_actor" if len(a.prefix) > 1 else "actor_before_partner"]
            tally["pairs"] += 1
            tally["same_public_opening"] += int(a.prefix == b.prefix)
            notes, skill = (rows[t.record_key]["pass"] for t in pair)
            tally["notes_pass"] += notes
            tally["skill_pass"] += skill
            tally["notes_only"] += notes and not skill
            tally["skill_only"] += skill and not notes
            for t, transcript in zip(pair, transcripts):
                tally[t.arm + "_share_by_round_2"] += int(first_share(transcript) == 2)
            if notes and not skill:
                tally[f"notes_only_share_round_{first_share(transcripts[0])}"] += 1
    return dict(groups)


def study_key(opening, arm, tasks):
    """Keep the original opening key while indexing the treatment by the live model."""
    key = opening["base_key"].replace("::base::", f"::{arm}::", 1)
    parts = key.split("::")
    if tasks and len(parts) >= 3 and parts[0] == "p17":
        parts[2] = tasks[0].get("model", parts[2])
    return "::".join(parts)


def summarize(directory: Path, *, study_id, arms, source_hash, policy):
    manifest = load_manifest(directory)
    if not manifest or manifest.get("experiment_id") != study_id or not manifest.get("role_models"):
        raise ValueError("Missing study manifest or wrong experiment")
    sources = manifest["study"]["openings"]
    contract = manifest["chat_protocol"]
    wire = json.dumps(contract, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if (digest(sources) != source_hash or manifest["study"]["sources_sha256"] != source_hash
            or hashlib.sha256(wire).hexdigest() != manifest["chat_protocol_sha256"]
            or contract["policy"] != asdict(policy) or set(contract["conditions"]) != set(arms)):
        raise ValueError("Inconsistent study protocol or opening set")
    planned = {t["record_key"]: t for t in manifest["tasks"]}
    expected = {study_key(o, arm, manifest["tasks"]): (o, arm)
                for o in sources for arm in arms}
    report = load_episode_report(directory)
    if len(expected) != len(manifest["tasks"]) or set(expected) != set(planned) or set(expected) != set(report.valid):
        raise ValueError(f"Study requires exactly {len(expected)} matched results, found {len(report.valid)}")
    groups = defaultdict(dict)
    shared_skills = set()
    totals = defaultdict(Counter)
    for key, (o, arm) in expected.items():
        row = report.valid[key]
        pair = (o["scenario"], o["seed"], o["partner_first"])
        if (not isinstance(row.get("pass"), bool) or row.get("opening_sha256") != o["sha256"]
                or (row["scenario"], row["seed"], row["arm"]) != (*pair[:2], arm)
                or any(row.get(k) != v for k, v in planned[key].items())):
            raise ValueError(f"Invalid study result {key}")
        folder = transcript_folder(directory, arm, key)
        official = json.loads((folder / "official.json").read_text(encoding="utf-8-sig"))
        private = json.loads((folder / "private.json").read_text(encoding="utf-8-sig"))
        opening = Opening.extract(official)
        shared_skills.add(official["evaluated_addendum"])
        if (opening.base_hash(official) != o["sha256"] or official["score"]["pass"] is not row["pass"]
                or official.get("dry_run") or not row["chat_budgets"]
                or row["chat_budgets"] != [t["budget"] for t in private["chat_turns"]]):
            raise ValueError(f"Trace mismatch for {key}")
        groups[pair][arm] = row["pass"]
        total = totals[arm]
        total["episodes"] += 1
        total["passed"] += row["pass"]
        total["tool_users"] += int(any(b["tool_calls"] for b in row["chat_budgets"]))
        total["cross_turn_read_episodes"] += int(row["note_cross_round_reads"] > 0)
        if arm == "scratch" and (private["private_files"] or row["note_cross_round_reads"]):
            raise ValueError("Scratch persisted across turns")
        share = first_share(official)
        total[f"first_share_round_{share or 'never'}"] += 1
        total["elicited_by_round_2"] += int(share == 2)
        total["elicited_later"] += int(share is not None and share > 2)
        for b in row["chat_budgets"]:
            for field in ("model_calls", "tool_calls", "private_steps", "subcalls", "total_tokens"):
                if not 0 <= b[field] <= getattr(policy, "max_" + field + "_per_turn"):
                    raise ValueError(f"Invalid budget {field} in {key}")
                total[field] += b[field]
            total["budget_rejections"] += b["budget_rejections"]
    if len(shared_skills) != 1:
        raise ValueError("Different static skills between episodes")

    def primary(subset):
        return compare(subset, "notes", "scratch")
    return {
        "experiment": study_id, "by_arm": dict(totals), "notes_minus_scratch": primary(groups),
        "by_partner_first": {str(b): primary({k: v for k, v in groups.items() if k[2] == b}) for b in (True, False)},
        "by_seed": {str(i): primary({k: v for k, v in groups.items() if k[1] == i}) for i in range(3)},
        "reflection_minus_skill": compare(groups, "reflection", "skill"),
        "scratch_minus_reflection": compare(groups, "scratch", "reflection"),
        "notes_minus_skill": compare(groups, "notes", "skill"),
        "prior_errors": len(report.error_rows), "usage_all_attempts": usage_report(directory),
    }
