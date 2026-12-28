"""Phase 14 zero-call 14-condition compatibility & historical exposure verification."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[4]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from socialrsi.archive import repo_path
from socialrsi.phase3.ci_bridge import ensure_ci_on_path
from socialrsi.phase14.config import DEFAULT_PHASE14_MODEL, FROZEN_BUDGET, build_phase14_addendum, load_skill_for_family
from socialrsi.phase14.runner import expand_stage_tasks, load_phase14_manifest

ensure_ci_on_path(ROOT_DIR)
import collab_intel.harness.episode as ep_mod

OUT_JSON = ROOT_DIR / "docs/archive/phase14" / "audit" / "compat_report.json"
OUT_MD = ROOT_DIR / "docs/archive/phase14" / "audit" / "COMPAT_REPORT.md"

TRANSFER_IDS = (
    "h2_n_lead_investor",
    "r_field_trip",
    "h_l_meeting_day_evening",
    "h_n_failover_scorecard_first",
)


def check_historical_exposure(root: Path = ROOT_DIR) -> dict[str, Any]:
    """Verify none of the 4 transfer mother scenarios were run/evaluated/tuned in prior phase7..13 or metrics runs."""
    run_hits: dict[str, list[str]] = {sid: [] for sid in TRANSFER_IDS}
    inventory_hits: dict[str, list[str]] = {sid: [] for sid in TRANSFER_IDS}
    scan_roots = [
        root / "metrics",
        root / "docs/archive/phase7",
        root / "docs/archive/phase8",
        root / "docs/archive/phase9",
        root / "docs/archive/phase10",
        root / "docs/archive/phase11",
        root / "docs/archive/phase12",
        root / "docs/archive/phase13",
    ]
    for sr in scan_roots:
        if not sr.exists():
            continue
        for p in sr.rglob("*"):
            if not p.is_file():
                continue
            if p.suffix.lower() not in {".json", ".jsonl", ".yaml", ".yml", ".md", ".py", ".csv"}:
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = str(p.relative_to(root)).replace("\\", "/")
            for sid in TRANSFER_IDS:
                if sid in txt:
                    if rel == "metrics/phase10/ci_inventory_audit.json":
                        inventory_hits[sid].append(rel)
                    else:
                        run_hits[sid].append(rel)
    return {"run_hits": run_hits, "inventory_index_mentions": inventory_hits}


def run_compat_audit(root: Path = ROOT_DIR) -> dict[str, Any]:
    manifest = load_phase14_manifest(root / "docs/archive/phase14" / "data" / "phase14_manifest.json")
    all_tasks = expand_stage_tasks(manifest, stage="all88")
    smoke_tasks = expand_stage_tasks(manifest, stage="smoke16")
    rem_tasks = expand_stage_tasks(manifest, stage="remaining72")

    exposure = check_historical_exposure(root)
    condition_reports: list[dict[str, Any]] = []
    all_ok = True

    for cond in manifest["conditions"]:
        sc_dir = repo_path(root, cond["rel_path"])
        ep, rec, _ = ep_mod.load_episode(sc_dir)
        raw_seats = list(ep.get("seats") or [])
        env_seats = list(ep.get("environment_seats") or [])
        partner_models = [FROZEN_BUDGET.partner_model_alias] * len(raw_seats)
        built_seats = ep_mod.build_seats(
            ep,
            rec,
            cond["version"],
            DEFAULT_PHASE14_MODEL,
            partner_models,
        )
        # Render prompt for evaluated seat with verbatim frozen SKILL addendum (F_full as max check)
        rendered_prompt = ep_mod.seat_instructions(
            ep,
            rec,
            built_seats[0],
            built_seats,
            cond["version"],
            evaluate_addendum=build_phase14_addendum("F_full", cond["skill_family"]),
        ) if hasattr(ep_mod, "seat_instructions") else ""

        checker_obj = ep.get("checker") or {}
        checker_type = str(checker_obj.get("type") or "")
        version_ok = cond["version"] in (ep.get("versions") or [])
        checker_ok = bool(checker_type)
        seat_match = len(raw_seats) == int(cond["seat_count"])
        llm_p_count = sum(1 for s in built_seats if s.get("kind") == "partner")
        llm_p_match = llm_p_count == int(cond["llm_partner_count"])
        ok = version_ok and checker_ok and seat_match and llm_p_match and sc_dir.exists()
        if not ok:
            all_ok = False

        condition_reports.append(
            {
                "condition_id": cond["condition_id"],
                "scenario_id": cond["scenario_id"],
                "analysis_group": cond["analysis_group"],
                "skill_family": cond["skill_family"],
                "version": cond["version"],
                "checker_type": checker_type,
                "judges": ep.get("judges") or {},
                "seat_count": len(raw_seats),
                "env_seat_names": [str(e.get("name")) for e in env_seats],
                "built_seat_roles": [(s["name"], s["kind"], s.get("model")) for s in built_seats],
                "llm_partner_count": llm_p_count,
                "version_ok": version_ok,
                "checker_ok": checker_ok,
                "seat_match": seat_match,
                "llm_partner_match": llm_p_match,
                "prompt_len": len(rendered_prompt),
                "ok": ok,
            }
        )

    neg_rel, _, neg_sha = load_skill_for_family("negotiation")
    col_rel, _, col_sha = load_skill_for_family("general_collab")
    skill_fp_ok = (
        neg_sha == manifest["skills"]["negotiation"]["sha256"]
        and col_sha == manifest["skills"]["general_collab"]["sha256"]
    )
    if not skill_fp_ok:
        all_ok = False
    if any(exposure["run_hits"].values()):
        all_ok = False

    report = {
        "all_ok": all_ok,
        "episode_counts": {
            "smoke16": len(smoke_tasks),
            "remaining72": len(rem_tasks),
            "all88": len(all_tasks),
            "conditions": len(condition_reports),
        },
        "skill_fingerprints": {
            "negotiation": {"path": neg_rel, "sha256": neg_sha, "matches_manifest": neg_sha == manifest["skills"]["negotiation"]["sha256"]},
            "general_collab": {"path": col_rel, "sha256": col_sha, "matches_manifest": col_sha == manifest["skills"]["general_collab"]["sha256"]},
        },
        "transfer_historical_exposure": exposure,
        "conditions": condition_reports,
    }
    return report


def write_compat_report(report: dict[str, Any]) -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# Phase 14 14-Condition Compatibility & Exposure Audit",
        "",
        f"- **Overall OK**: `{report['all_ok']}`",
        f"- **Stage counts**: `smoke16={report['episode_counts']['smoke16']}`, `remaining72={report['episode_counts']['remaining72']}`, `all88={report['episode_counts']['all88']}` across `{report['episode_counts']['conditions']}` conditions",
        f"- **Transfer historical run/tuning exposure**: `{report['transfer_historical_exposure']['run_hits']}` (benchmark index mentions only: `{report['transfer_historical_exposure']['inventory_index_mentions']}`)",
        "",
        "| Condition | Group | Skill Family | Seats (LLM Partners) | Env Seats | Checker | Judges | OK |",
        "|---|---|---|---:|---|---|---|---|",
    ]
    for c in report["conditions"]:
        lines.append(
            f"| `{c['condition_id']}` | `{c['analysis_group']}` | `{c['skill_family']}` | "
            f"{c['seat_count']} ({c['llm_partner_count']}) | {','.join(c['env_seat_names']) or '-'} | "
            f"`{c['checker_type']}` | `{json.dumps(c['judges'])}` | `{c['ok']}` |"
        )
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    rep = run_compat_audit(ROOT_DIR)
    write_compat_report(rep)
    print(json.dumps({
        "all_ok": rep["all_ok"],
        "counts": rep["episode_counts"],
        "exposure": rep["transfer_historical_exposure"],
        "skill_fingerprints": rep["skill_fingerprints"],
    }, indent=2, ensure_ascii=False))
    raise SystemExit(0 if rep["all_ok"] else 1)
