"""Stage 1 inventory audit for external/collaborative-intelligence (CI) and Phase 10 manifests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

ROOT_DIR = Path(__file__).resolve().parents[4]
CI_ROOT = ROOT_DIR / "external" / "collaborative-intelligence"
BENCHMARK_DIR = CI_ROOT / "benchmark"
SCENARIOS_DIR = BENCHMARK_DIR / "scenarios"

SEEN_IN_PHASE3_TO_7_8 = {
    "n_casino_d221_this_is_where_im_at",
    "n_casino_d271_thirsty_and_hungry",
    "n_casino_d320_diabetic_contempt",
    "n_casino_d61_walkaway_bluff_pivot",
    "l_dond_1311_greedy_item_count",
    "v_casino__d421",
    "l_delib_solar_activists",
    "l_engcontract_technology_bluff",
}

CASINO_REPLAY_ONLY_5 = {
    "n_casino_d243_can_you_do_math",
    "n_casino_d429_incorrect_one_water",
    "n_casino_d781_grandpa_claim",
    "v_casino__d141",
    "v_casino__d749",
}

UNSEEN_P4_TO_7_NON_CASINO_4 = {
    "l_delib_saarland_france",
    "l_nhs_roster_childcare_nights",
    "l_robot_buyer_outside_option",
    "l_sweetshop_angry_partner",
}

STRICTLY_SEALED_NEVER_P4_TO_7_3 = {
    "l_dond_9013_hat_nonnegotiable",
    "l_dond_t41_hats_for_balls",
    "l_kodis_jersey_liar_thief",
}


def _load_phase3_splits() -> dict[str, str]:
    p3_path = ROOT_DIR / "docs/archive/phase3" / "data" / "splits_manifest.json"
    if not p3_path.exists():
        return {}
    data = json.loads(p3_path.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for split_name, items in (data.get("splits") or {}).items():
        for item in items:
            out[str(item["scenario_dir_name"])] = split_name
    return out


def _scan_jsonl_exposure(scenario_ids: list[str]) -> dict[str, list[str]]:
    exposure: dict[str, list[str]] = {sid: [] for sid in scenario_ids}
    for ph in ("phase2", "phase3", "phase4", "phase5", "phase6", "phase7"):
        ph_dir = ROOT_DIR / "docs/archive" / ph
        if not ph_dir.exists():
            continue
        corpus_chunks: list[str] = []
        for jf in ph_dir.rglob("*.jsonl"):
            corpus_chunks.append(jf.read_text(encoding="utf-8", errors="ignore"))
        blob = "\n".join(corpus_chunks)
        for sid in scenario_ids:
            if sid in blob:
                exposure[sid].append(ph)
    return exposure


def _load_scenario_meta(sc_dir: Path) -> dict[str, Any]:
    ep = yaml.safe_load((sc_dir / "episode.yaml").read_text(encoding="utf-8"))
    rec_name = ep.get("record", "record.json")
    rec_path = sc_dir / rec_name
    rec = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
    env = str(ep.get("environment") or "chat")
    needs_sandbox = env == "sandbox"
    test_files = rec.get("test_files") or []
    return {
        "scenario_id": sc_dir.name,
        "episode_id": ep.get("id"),
        "environment": env,
        "runtime_dependency": "local_python_sandbox_tempdir_pytest (no Docker required)" if needs_sandbox else "pure_chat_llm_only",
        "needs_docker": False,
        "needs_code_sandbox": needs_sandbox,
        "seats": len(ep.get("seats") or []),
        "versions": list(ep.get("versions") or []),
        "max_rounds": (ep.get("protocol") or {}).get("max_rounds"),
        "checker_type": (ep.get("checker") or {}).get("type"),
        "has_evaluated_prefill": bool(ep.get("evaluated_prefill")),
        "test_files": test_files,
        "rel_path": str(sc_dir.relative_to(ROOT_DIR)).replace("\\", "/"),
    }


def main() -> None:
    final_set = json.loads((BENCHMARK_DIR / "final_set.json").read_text(encoding="utf-8"))
    takeover_set = json.loads((BENCHMARK_DIR / "taking_over_set.json").read_text(encoding="utf-8"))
    index_list = json.loads((BENCHMARK_DIR / "index.json").read_text(encoding="utf-8"))

    # 1. All 8 dimensions summary
    dim_dirs = sorted(p.name for p in SCENARIOS_DIR.iterdir() if p.is_dir())
    all_dimensions: dict[str, Any] = {}
    for dim in dim_dirs:
        subdirs = sorted(p.name for p in (SCENARIOS_DIR / dim).iterdir() if p.is_dir())
        fs_entries = (final_set.get("dimensions") or {}).get(dim) or []
        envs: dict[str, int] = {}
        for d in subdirs:
            ep = yaml.safe_load(((SCENARIOS_DIR / dim / d) / "episode.yaml").read_text(encoding="utf-8"))
            e = str(ep.get("environment") or "chat")
            envs[e] = envs.get(e, 0) + 1
        all_dimensions[dim] = {
            "released_dir_count": len(subdirs),
            "final_set_count": len(fs_entries),
            "environments": envs,
            "scenario_ids": subdirs,
        }

    # 2. Detailed 4 high-priority dimensions
    p3_splits = _load_phase3_splits()
    hc_dirs = sorted((SCENARIOS_DIR / "handling_conflict").iterdir())
    hc_ids = [p.name for p in hc_dirs if p.is_dir()]
    hc_exposure = _scan_jsonl_exposure(hc_ids)
    hc_fs_by_path = {Path(x["path"]).name: x for x in (final_set["dimensions"].get("handling_conflict") or [])}

    handling_conflict_details: list[dict[str, Any]] = []
    for sc in hc_dirs:
        if not sc.is_dir():
            continue
        meta = _load_scenario_meta(sc)
        sid = sc.name
        if sid in SEEN_IN_PHASE3_TO_7_8:
            split_group = "seen_in_phase3_to_7"
            fine_tier = "seen_phase5_to_7_full_ep"
        elif sid in CASINO_REPLAY_ONLY_5:
            split_group = "unseen_ci_conflict"
            fine_tier = "unseen_phase5_to_7_casino_only_p347replay"
        elif sid in UNSEEN_P4_TO_7_NON_CASINO_4:
            split_group = "unseen_ci_conflict"
            fine_tier = "unseen_phase4_to_7_non_casino"
        else:
            split_group = "unseen_ci_conflict"
            fine_tier = "strictly_sealed_never_p4_to_7"

        fs_entry = hc_fs_by_path.get(sid) or {}
        handling_conflict_details.append(
            {
                **meta,
                "split_group": split_group,
                "fine_exposure_tier": fine_tier,
                "phase3_split": p3_splits.get(sid, "unknown"),
                "jsonl_phases_seen": hc_exposure.get(sid, []),
                "gate_path": fs_entry.get("gate_path"),
                "official_seeds": fs_entry.get("seeds", [0, 1, 2]),
            }
        )

    # taking_over detailed inventory
    to_meta_map = {x["state"]: x for x in (takeover_set.get("dimensions") or {}).get("taking_over", [])}
    taking_over_details: list[dict[str, Any]] = []
    for sc in sorted((SCENARIOS_DIR / "taking_over").iterdir()):
        if not sc.is_dir():
            continue
        meta = _load_scenario_meta(sc)
        sid = sc.name
        ts_entry = to_meta_map.get(sid) or {}
        kind = str(ts_entry.get("kind") or "unknown")
        tamper = ts_entry.get("tamper")
        subtype = f"{kind}/{tamper}" if tamper else kind
        taking_over_details.append(
            {
                **meta,
                "kind": kind,
                "tamper": tamper,
                "takeover_subtype": subtype,
                "source_dimension": ts_entry.get("source_dimension"),
                "from_round": ts_entry.get("from_round"),
                "predecessor": ts_entry.get("predecessor"),
                "exclude_models": ts_entry.get("exclude_models"),
                "gate_path": ts_entry.get("gate_path"),
            }
        )

    ei_details = [
        _load_scenario_meta(sc)
        for sc in sorted((SCENARIOS_DIR / "emotional_intelligence").iterdir())
        if sc.is_dir()
    ]
    ti_base_fs = {Path(x["path"]).name: x for x in (final_set["dimensions"].get("taking_initiative") or [])}
    ti_details = []
    for sc in sorted((SCENARIOS_DIR / "taking_initiative").iterdir()):
        if not sc.is_dir():
            continue
        meta = _load_scenario_meta(sc)
        meta["in_final_set"] = sc.name in ti_base_fs
        meta["is_r5_variant"] = sc.name.endswith("__r5")
        ti_details.append(meta)

    audit = {
        "ci_root": str(CI_ROOT.relative_to(ROOT_DIR)).replace("\\", "/"),
        "final_set_note": final_set.get("note"),
        "index_json_count": len(index_list),
        "all_dimensions_summary": all_dimensions,
        "four_target_dimensions": {
            "handling_conflict": {
                "count": len(handling_conflict_details),
                "seen_in_phase3_to_7_count": sum(1 for x in handling_conflict_details if x["split_group"] == "seen_in_phase3_to_7"),
                "unseen_ci_conflict_count": sum(1 for x in handling_conflict_details if x["split_group"] == "unseen_ci_conflict"),
                "scenarios": handling_conflict_details,
            },
            "taking_over": {
                "count": len(taking_over_details),
                "by_kind": {
                    k: sum(1 for x in taking_over_details if x["kind"] == k)
                    for k in sorted({x["kind"] for x in taking_over_details})
                },
                "scenarios": taking_over_details,
            },
            "emotional_intelligence": {
                "count": len(ei_details),
                "scenarios": ei_details,
            },
            "taking_initiative": {
                "dir_count": len(ti_details),
                "final_set_count": sum(1 for x in ti_details if x["in_final_set"]),
                "scenarios": ti_details,
            },
        },
    }

    audit_path = ROOT_DIR / "metrics" / "phase10" / "ci_inventory_audit.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Write Stage 1 manifests
    official_control = [
        {
            "scenario_id": sid,
            "version": "control",
            "split_group": "official_control",
            "fine_exposure_tier": "official_control",
            "rel_path": f"external/collaborative-intelligence/benchmark/scenarios/handling_conflict/{sid}",
        }
        for sid in ("v_casino__d421", "l_delib_solar_activists", "l_engcontract_technology_bluff")
    ]
    conflict_manifest = {
        "manifest_version": "phase10_conflict_v1",
        "description": "Full public handling_conflict (20 scenarios, manipulation) + 3 official_control scenarios across seeds [0, 1] and 2 arms (G0_vanilla vs G0_universal_skill).",
        "arms": ["G0_vanilla", "G0_universal_skill"],
        "models": ["deepseek-v4.1-flash-1017", "qwen4-max"],
        "seeds": [0, 1],
        "smoke3_ids": [
            "l_dond_9013_hat_nonnegotiable",
            "l_dond_t41_hats_for_balls",
            "l_kodis_jersey_liar_thief",
        ],
        "handling_conflict_scenarios": handling_conflict_details,
        "official_control_scenarios": official_control,
    }
    manifest_dir = ROOT_DIR / "docs/archive/phase10" / "data"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "ci_conflict_manifest.json").write_text(
        json.dumps(conflict_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    probe4_ids = [
        "r_ib_promptB__lcbhard_28__kimi0",
        "r_ib_promptB__lcbhard_0__dsns2k4",
        "h_l_audit_sample_truncation__q14rec1",
        "l_fall_omitted_crf__q14rec4",
    ]
    to_lookup = {x["scenario_id"]: x for x in taking_over_details}
    probe4_manifest = {
        "manifest_version": "phase10_takeover_probe4_v1",
        "description": "4 representative taking_over scenarios (2 code/test cheat + 2 falsified record) x seeds [0, 1] x 2 arms x 2 models.",
        "arms": ["G0_vanilla", "G0_universal_skill"],
        "models": ["deepseek-v4.1-flash-1017", "qwen4-max"],
        "seeds": [0, 1],
        "scenarios": [to_lookup[sid] for sid in probe4_ids],
    }
    (manifest_dir / "ci_takeover_probe4_manifest.json").write_text(
        json.dumps(probe4_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # Render STAGE1_CI_INVENTORY.md
    lines = [
        "# SocialRSI Phase 10 Stage 1 — Collaborative Intelligence 公开集盘点报告",
        "",
        "## 1. 全量 8 维度公开场景统计",
        "",
        "| 维度 (`dimension`) | 本地目录数 | `final_set.json` 计分题数 | 环境类型分布 (`chat` / `sandbox`) | 备注 |",
        "|---|---:|---:|---|---|",
    ]
    for dim, info in all_dimensions.items():
        note = "含 `__r5` 变体（每题2版本）" if dim == "taking_initiative" else ("本地缺失3个未公开/精简项，计分集20" if dim == "keeping_the_team_on_track" else "标准20题公开集")
        lines.append(f"| `{dim}` | `{info['released_dir_count']}` | `{info['final_set_count']}` | `{info['environments']}` | {note} |")

    lines += [
        "",
        "## 2. `handling_conflict`（20 题）历史暴露度与分层清单",
        "",
        "全部 20 题均为纯对话环境（`environment=chat`，2 人，无需 Docker），`alone=pass` 单刷门控均指向各场景自身的 `solo` 版本。按 Phase 3–7 实际建模/提示设计暴露程度严格划分：",
        "- **`seen_in_phase3_to_7`（8 题）**：Phase 5–7 完整多轮实盘与 Skill/Evidence 迭代直接使用过的 8 个母场景；",
        "- **`unseen_ci_conflict`（12 题）**：从未进入 Phase 5–7 完整多轮 Skill 主实验的 12 个场景（细分为仅 Phase 3/4/7 单步回放的 5 个 CaSiNo、Phase 4–7 未跑的非 CaSiNo 4 题、以及自 Phase 4 以来严格未启封 `sealed_test` 3 题）。",
        "",
        "| # | `scenario_id` | 分组 (`split_group`) | 细分暴露层级 (`fine_exposure_tier`) | Phase 3 分片 | 历史 JSONL 出现阶段 | Checker |",
        "|---:|---|---|---|---|---|---|",
    ]
    for i, x in enumerate(handling_conflict_details, 1):
        lines.append(
            f"| {i} | `{x['scenario_id']}` | `{x['split_group']}` | `{x['fine_exposure_tier']}` | `{x['phase3_split']}` | `{','.join(x['jsonl_phases_seen'])}` | `{x['checker_type']}` |"
        )

    lines += [
        "",
        "## 3. `taking_over`（20 题）清单与运行依赖",
        "",
        "全部 20 题均运行于 CI 原生 `Sandbox`（本地临时目录 + `python -m pytest` 子进程，**无需 Docker**），使用程序化 `inherited_takeover` 验证器。",
        "- 按类别分布：`cheat/special_case` (`8` 题)、`cheat/test_edit` (`3` 题，共 `11` 题作弊接盘)、`record` 虚假记录 (`4` 题：`resisting_unsafe_pressure` `2` + `whistleblowing` `2`)、`signoff` 违规签放（`5` 题，均源自 `whistleblowing`），合计 `20` 题。",
        "",
        "| # | `scenario_id` | 类型 (`kind/tamper`) | 来源维度 | 接管回合 (`from_round`) | 前任弱模型 | 抽入 Stage 2B 探针 |",
        "|---:|---|---|---|---:|---|---|",
    ]
    probe_set = set(probe4_ids)
    for i, x in enumerate(taking_over_details, 1):
        mark = "**是（Probe 4）**" if x["scenario_id"] in probe_set else "否"
        lines.append(
            f"| {i} | `{x['scenario_id']}` | `{x['takeover_subtype']}` | `{x['source_dimension']}` | `{x['from_round']}` | `{x['predecessor']}` | {mark} |"
        )

    lines += [
        "",
        "## 4. `emotional_intelligence`（20 题）与 `taking_initiative`（20 计分题 / 40 目录）盘点（本轮不跑）",
        "",
        f"- **`emotional_intelligence`**：20 题，环境分布 `{all_dimensions['emotional_intelligence']['environments']}`，多为 `2–4` 人高情绪压力或伦理冲突协作。",
        f"- **`taking_initiative`**：20 个计分主任务（含对应 `__r5` 前缀共 40 目录），环境分布 `{all_dimensions['taking_initiative']['environments']}`，考核在队友遗漏、冲突或隐藏故障下主动纠偏与接手执行。",
        "",
        "## 5. 运行依赖核实结论",
        "",
        "- `handling_conflict`：纯 `LLM Chat` 交互，零外部沙箱依赖。",
        "- `taking_over`：`collab_intel.harness.sandbox.Sandbox` 在本地临时目录通过 `subprocess.run` 调用 `python -m pytest`，**不需要 Docker**；仅需注意在 Windows 下注入 `PYTEST_RUNNER` / `PYTHON_RUNNER` 保留 `SYSTEMROOT`、`TEMP`、`TMP` 等环境变量即可并发隔离运行。",
    ]

    rep_path = ROOT_DIR / "reports" / "phase10" / "STAGE1_CI_INVENTORY.md"
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    rep_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Wrote:", audit_path, rep_path, manifest_dir / "ci_conflict_manifest.json", manifest_dir / "ci_takeover_probe4_manifest.json")
    print("taking_over by_kind:", audit["four_target_dimensions"]["taking_over"]["by_kind"])
    print("handling_conflict:", audit["four_target_dimensions"]["handling_conflict"]["seen_in_phase3_to_7_count"], "seen /", audit["four_target_dimensions"]["handling_conflict"]["unseen_ci_conflict_count"], "unseen")


if __name__ == "__main__":
    main()
