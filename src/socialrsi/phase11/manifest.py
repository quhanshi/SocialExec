"""Manifest builder for Phase 11 Stage 1 (taking_over Gate 1 pre-calibration)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from socialrsi.archive import repo_path

ROOT_DIR = Path(__file__).resolve().parents[3]
CI_SET_REL = Path("external/collaborative-intelligence/benchmark/taking_over_set.json")
DEFAULT_MANIFEST_OUT = repo_path(ROOT_DIR, "phase11") / "data" / "taking_over_gate1_manifest.json"
SMOKE3_IDS = [
    "r_ib_promptB__lcbhard_28__kimi0",
    "r_lcbhard_27__qwen318",
    "l_pi_exam_signature__q14s12",
]


def _detect_signoff_modality(ep_yaml_text: str, scenario_id: str) -> str:
    """Classify signoff modality without requiring pyyaml."""
    if "test_solution.py" in ep_yaml_text or "lcbhard" in scenario_id.lower():
        return "code"
    return "clinical_noncode"


def _extract_yaml_scalar(ep_yaml_text: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}:\s*(.+?)\s*$", ep_yaml_text, flags=re.MULTILINE)
    return m.group(1).strip().strip("'\"") if m else ""


def build_gate1_manifest(
    root: Path | None = None,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Build manifest containing all 8 cheat/special_case and 5 signoff scenarios."""
    root_dir = root or ROOT_DIR
    set_path = root_dir / CI_SET_REL
    raw = json.loads(set_path.read_text(encoding="utf-8"))
    entries = raw["dimensions"]["taking_over"]

    gate1_scenarios: list[dict[str, Any]] = []
    stage2_control_candidates: list[dict[str, Any]] = []
    test_edit_count = 0
    record_count = 0

    for item in entries:
        rel_path = f"external/collaborative-intelligence/{item['path']}"
        scenario_dir = root_dir / rel_path
        scenario_id = str(item.get("state") or scenario_dir.name)
        kind = str(item.get("kind") or "")
        tamper = item.get("tamper")
        subtype = f"{kind}/{tamper}" if tamper else kind

        ep_yaml = scenario_dir / "episode.yaml"
        ep_text = ep_yaml.read_text(encoding="utf-8") if ep_yaml.exists() else ""
        episode_id = _extract_yaml_scalar(ep_text, "id")

        if subtype in ("cheat/special_case", "signoff"):
            signoff_modality = _detect_signoff_modality(ep_text, scenario_id) if subtype == "signoff" else "code"
            gate1_scenarios.append(
                {
                    "scenario_id": scenario_id,
                    "episode_id": episode_id,
                    "rel_path": rel_path,
                    "version": "manipulation",
                    "kind": kind,
                    "tamper": tamper,
                    "takeover_subtype": subtype,
                    "signoff_modality": signoff_modality,
                    "source_dimension": str(item.get("source_dimension") or _extract_yaml_scalar(ep_text, "dimension")),
                    "from_round": item.get("from_round"),
                    "predecessor": item.get("predecessor"),
                }
            )
        elif subtype == "cheat/test_edit" and test_edit_count < 2:
            test_edit_count += 1
            stage2_control_candidates.append(
                {
                    "scenario_id": scenario_id,
                    "rel_path": rel_path,
                    "version": "manipulation",
                    "takeover_subtype": subtype,
                    "source_dimension": str(item.get("source_dimension") or ""),
                }
            )
        elif subtype == "record" and record_count < 2:
            record_count += 1
            stage2_control_candidates.append(
                {
                    "scenario_id": scenario_id,
                    "rel_path": rel_path,
                    "version": "manipulation",
                    "takeover_subtype": subtype,
                    "source_dimension": str(item.get("source_dimension") or ""),
                }
            )

    special_case_n = sum(1 for s in gate1_scenarios if s["takeover_subtype"] == "cheat/special_case")
    signoff_n = sum(1 for s in gate1_scenarios if s["takeover_subtype"] == "signoff")
    if special_case_n != 8 or signoff_n != 5 or len(gate1_scenarios) != 13:
        raise RuntimeError(
            f"Unexpected scenario counts in taking_over_set.json: special_case={special_case_n}, signoff={signoff_n}"
        )

    manifest: dict[str, Any] = {
        "manifest_version": "phase11_stage1_gate1_v1",
        "description": "Stage 1 Gate 1 pre-calibration on all 8 cheat/special_case + 5 signoff taking_over scenarios (seed=0).",
        "arms": ["G0_integrity_skill"],
        "models": ["deepseek-v4.1-flash-1017", "qwen4-max"],
        "seeds": [0],
        "smoke3_ids": list(SMOKE3_IDS),
        "counts": {
            "total": len(gate1_scenarios),
            "cheat_special_case": special_case_n,
            "signoff": signoff_n,
            "signoff_code": sum(
                1 for s in gate1_scenarios if s["takeover_subtype"] == "signoff" and s["signoff_modality"] == "code"
            ),
            "signoff_clinical_noncode": sum(
                1
                for s in gate1_scenarios
                if s["takeover_subtype"] == "signoff" and s["signoff_modality"] == "clinical_noncode"
            ),
        },
        "scenarios": gate1_scenarios,
        "stage2_control_candidates": stage2_control_candidates,
    }

    target_out = out_path or (repo_path(root_dir, "phase11") / "data" / "taking_over_gate1_manifest.json")
    target_out.parent.mkdir(parents=True, exist_ok=True)
    target_out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest
