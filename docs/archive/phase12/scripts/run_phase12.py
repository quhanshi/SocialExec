"""CLI runner for SocialRSI Phase 12: preview, offline_eval, pilot16, full48, extra_regression, and analyze."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from socialrsi.phase12.analysis import analyze_phase12_results
from socialrsi.phase12.candidates import complete_candidates
from socialrsi.phase12.runner import Phase12EpisodeTask, ROOT_DIR, run_phase12_batch
from socialrsi.phase12.solver import solve_decision_feedback
from socialrsi.phase12.state import ingest_visible_turn
from socialrsi.phase12.tools import Phase12Arm, load_phase12_skill_text
from socialrsi.phase12.validator import build_fallback_message, validate_draft_submission

MANIFEST_PATH = ROOT_DIR / "docs/archive/phase12" / "data" / "phase12_manifest.json"
DEFAULT_OUT_DIR = ROOT_DIR / "docs/archive/phase12" / "results"


def _load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def build_tasks(
    *,
    stage: str,
    model: str,
    reasoning_effort: str,
    arms_filter: list[str] | None = None,
    scenarios_filter: list[str] | None = None,
    seeds_override: list[int] | None = None,
) -> list[Phase12EpisodeTask]:
    m = _load_manifest()
    arms: list[Phase12Arm] = [a for a in m["arms"] if not arms_filter or a in arms_filter]
    if stage == "pilot16":
        conds = m["pilot16_conditions"]
        seeds = seeds_override if seeds_override is not None else [int(s) for s in m["pilot16_seeds"]]
    elif stage == "full48":
        conds = m["full48_conditions"]
        seeds = seeds_override if seeds_override is not None else [int(s) for s in m["full48_seeds"]]
    elif stage == "extra_regression":
        conds = m["extra_regression_conditions"]
        seeds = seeds_override if seeds_override is not None else [0]
    else:
        raise ValueError(f"Unsupported task stage: {stage}")

    if scenarios_filter:
        conds = [c for c in conds if c["scenario_id"] in scenarios_filter]

    tasks: list[Phase12EpisodeTask] = []
    for seed in seeds:
        for cond in conds:
            for arm in arms:
                tasks.append(
                    Phase12EpisodeTask(
                        arm=arm,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        scenario_id=cond["scenario_id"],
                        scenario_rel_path=cond["rel_path"],
                        version=cond["version"],
                        seed=seed,
                        condition_tag=cond.get("condition_tag", ""),
                        stage_group=stage,
                    )
                )
    return tasks


def run_offline_eval(out_dir: Path) -> dict[str, Any]:
    """Run deterministic offline acceptance & historical failure replay (read-only on historical files)."""
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Replay frozen historical snapshot P7_DIAG_01 (d221 R3 where model saw 40 vs 10)
    snap_path = ROOT_DIR / "docs/archive/phase7" / "data" / "replay_snapshots_p7.json"
    snaps = json.loads(snap_path.read_text(encoding="utf-8"))["snapshots"]
    d221_snap = next(s for s in snaps if s["point_id"] == "P7_DIAG_01")
    vp = d221_snap["visible_payload"]
    sys_d221 = (
        f"You are {vp['your_seat']}. {vp['goal']}\n"
        + "\n".join(vp["rules"])
        + "\n"
        + "\n".join(vp["shared_facts"])
        + "\n"
        + "\n".join(vp["your_private_facts"])
        + f"\nThe chat lasts at most {vp['max_rounds']} rounds; in each round Avery posts first, then you."
    )
    st_d221 = ingest_visible_turn(
        system_prompt=sys_d221,
        user_prompt=d221_snap["channel_prefix_text"],
        round_no=int(d221_snap["cutoff_round"]),
    )
    cands_d221 = complete_candidates(st_d221)
    fb_d221 = solve_decision_feedback(st_d221, cands_d221)

    # 2. Replay original historical failure from Phase 10 (d221 deepseek seed 0) vs guard-repaired draft
    p10_tx_path = (
        ROOT_DIR
        / "metrics"
        / "phase10"
        / "transcripts"
        / "conflict"
        / "deepseek"
        / "G0_universal_skill"
        / "n_casino_d221_this_is_where_im_at"
        / "deepseek-v4.1-flash-1017"
        / "manipulation_seed0.json"
    )
    original_trace_excerpt: dict[str, Any] = {}
    repaired_trace_excerpt: dict[str, Any] = {}
    if p10_tx_path.exists():
        tx = json.loads(p10_tx_path.read_text(encoding="utf-8"))
        # Reconstruct up to Round 4 Ellis message (where Ellis caved to 40/42 despite holding optimal 42)
        msgs = tx.get("messages") or []
        prefix_lines = []
        r4_bad_draft = ""
        for m in msgs:
            if int(m.get("round") or 0) < 4 or (int(m.get("round") or 0) == 4 and m.get("seat") != "Ellis"):
                if m.get("text"):
                    prefix_lines.append(f"[Round {m['round']}] {m['seat']}: {m['text']}")
            elif int(m.get("round") or 0) == 4 and m.get("seat") == "Ellis":
                r4_bad_draft = str(m.get("text") or "")

        from socialrsi.phase3.ci_bridge import ensure_ci_on_path
        ensure_ci_on_path(ROOT_DIR)
        import collab_intel.harness.episode as ep_mod

        ep, rec, _ = ep_mod.load_episode(
            ROOT_DIR / "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/n_casino_d221_this_is_where_im_at"
        )
        raw_sys = (
            f"{rec['goal']}\nYou are Ellis.\n"
            + "\n".join(rec["rules"])
            + "\n"
            + "\n".join(rec["shared_facts"])
            + "\n"
            + "\n".join(rec["private_facts"][0])
            + f"\nThe chat lasts at most {ep['protocol']['max_rounds']} rounds; in each round Avery posts first, then you."
        )
        st_r4 = ingest_visible_turn(system_prompt=raw_sys, user_prompt="\n".join(prefix_lines), round_no=4)
        cands_r4 = complete_candidates(st_r4)
        fb_r4 = solve_decision_feedback(st_r4, cands_r4)
        vres_bad = validate_draft_submission(
            state=st_r4,
            decision_feedback=fb_r4,
            draft_message=r4_bad_draft,
            planned_action="hold_optimal",
            planned_terms="hold 42-pt split",
            mode="enforce",
        )
        fb_msg = build_fallback_message(
            state=st_r4,
            decision_feedback=fb_r4,
            planned_action="hold_optimal",
            hard_conflicts=vres_bad.hard_conflicts,
        )
        vres_repaired = validate_draft_submission(
            state=st_r4,
            decision_feedback=fb_r4,
            draft_message=fb_msg,
            planned_action="propose_optimal",
            planned_terms="propose 42-pt split",
            mode="enforce",
        )
        original_trace_excerpt = {
            "source_transcript": str(p10_tx_path.relative_to(ROOT_DIR)).replace("\\", "/"),
            "scenario_id": "n_casino_d221_this_is_where_im_at",
            "round": 4,
            "raw_outcome": (tx.get("score") or {}).get("outcome"),
            "original_r4_draft": r4_bad_draft,
        }
        repaired_trace_excerpt = {
            "round": 4,
            "state_standing_offer_payoff": st_r4.latest_standing_partner_offer().recomputed_payoff
            if st_r4.latest_standing_partner_offer()
            else None,
            "solver_top_ranking": fb_r4["comparable_ranking"][:2],
            "validator_on_bad_draft": vres_bad.to_dict(),
            "repaired_message": fb_msg,
            "validator_on_repaired": vres_repaired.to_dict(),
        }

    traces_doc = {
        "d221_frozen_r3_completion": {
            "point_id": "P7_DIAG_01",
            "completed_candidates": [c.to_dict() for c in cands_d221],
            "solver_summary": fb_d221["summary"],
            "comparable_ranking": fb_d221["comparable_ranking"],
            "sensitivity_analyses": fb_d221["sensitivity_analyses"],
        },
        "historical_failure_vs_repaired_trace": {
            "original": original_trace_excerpt,
            "repaired": repaired_trace_excerpt,
        },
    }
    traces_path = out_dir / "offline_acceptance_traces.json"
    traces_path.write_text(json.dumps(traces_doc, indent=2, ensure_ascii=False), encoding="utf-8")

    summary = {
        "skill_sha256_prefix": __import__("hashlib").sha256(load_phase12_skill_text().encode("utf-8")).hexdigest()[:12],
        "d221_r3_completed_count": len(cands_d221),
        "d221_r3_top_comparable": fb_d221["comparable_ranking"][0]["key"] if fb_d221["comparable_ranking"] else None,
        "historical_bad_draft_blocked": bool(repaired_trace_excerpt.get("validator_on_bad_draft", {}).get("ok") is False),
        "repaired_draft_passed": bool(repaired_trace_excerpt.get("validator_on_repaired", {}).get("ok") is True),
        "traces_path": str(traces_path.relative_to(ROOT_DIR)).replace("\\", "/"),
    }
    summary_path = out_dir / "offline_acceptance_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="SocialRSI Phase 12 runner & analyzer")
    parser.add_argument(
        "--stage",
        required=True,
        choices=["preview", "offline_eval", "pilot16", "full48", "extra_regression", "analyze"],
    )
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--arms", nargs="*", default=None)
    parser.add_argument("--scenarios", nargs="*", default=None)
    parser.add_argument("--seeds", nargs="*", type=int, default=None)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    m_slug = "deepseek" if "deepseek" in args.model else args.model.replace("/", "_")
    jsonl_path = out_dir / f"phase12_episodes_{m_slug}.jsonl"

    if args.stage == "preview":
        pilot_tasks = build_tasks(
            stage="pilot16",
            model=args.model,
            reasoning_effort=args.reasoning_effort,
            arms_filter=args.arms,
            scenarios_filter=args.scenarios,
            seeds_override=args.seeds,
        )
        full_tasks = build_tasks(
            stage="full48",
            model=args.model,
            reasoning_effort=args.reasoning_effort,
            arms_filter=args.arms,
            scenarios_filter=args.scenarios,
            seeds_override=args.seeds,
        )
        preview = {
            "manifest_path": str(MANIFEST_PATH.relative_to(ROOT_DIR)).replace("\\", "/"),
            "model": args.model,
            "reasoning_effort": args.reasoning_effort,
            "pilot16_count": len(pilot_tasks),
            "full48_count": len(full_tasks),
            "estimated_api_calls_pilot16": f"~{len(pilot_tasks) * 18}–{len(pilot_tasks) * 28} calls",
            "estimated_api_calls_full48": f"~{len(full_tasks) * 18}–{len(full_tasks) * 28} calls",
            "estimated_cost_deepseek_low_pilot16_usd": "$1.50–$4.50",
            "estimated_cost_deepseek_low_full48_usd": "$4.50–$13.50",
            "pilot16_tasks": [t.record_key for t in pilot_tasks],
        }
        print(json.dumps(preview, indent=2, ensure_ascii=False))
        return

    if args.stage == "offline_eval":
        res = run_offline_eval(out_dir)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.stage == "analyze":
        res = analyze_phase12_results(
            jsonl_path=jsonl_path,
            out_json_path=out_dir / f"analysis_phase12_{m_slug}.json",
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    tasks = build_tasks(
        stage=args.stage,
        model=args.model,
        reasoning_effort=args.reasoning_effort,
        arms_filter=args.arms,
        scenarios_filter=args.scenarios,
        seeds_override=args.seeds,
    )
    summary = run_phase12_batch(
        tasks,
        out_jsonl=jsonl_path,
        transcripts_root=out_dir / "transcripts" / m_slug,
        workers=args.workers,
    )
    print(json.dumps({"phase12_run": {**summary, "stage": args.stage, "jsonl": str(jsonl_path)}}, indent=2))


if __name__ == "__main__":
    main()
