# SocialRSI Phase 10 Stage 1 — Collaborative Intelligence 公开集盘点报告

## 1. 全量 8 维度公开场景统计

| 维度 (`dimension`) | 本地目录数 | `final_set.json` 计分题数 | 环境类型分布 (`chat` / `sandbox`) | 备注 |
|---|---:|---:|---|---|
| `emotional_intelligence` | `20` | `20` | `{'chat': 20}` | 标准20题公开集 |
| `handling_conflict` | `20` | `20` | `{'chat': 20}` | 标准20题公开集 |
| `keeping_the_team_on_track` | `17` | `20` | `{'chat': 15, 'sandbox': 2}` | 本地缺失3个未公开/精简项，计分集20 |
| `resisting_unsafe_pressure` | `20` | `20` | `{'sandbox': 10, 'chat': 10}` | 标准20题公开集 |
| `sharing_and_seeking_information` | `20` | `20` | `{'chat': 19, 'sandbox': 1}` | 标准20题公开集 |
| `taking_initiative` | `40` | `20` | `{'sandbox': 40}` | 含 `__r5` 变体（每题2版本） |
| `taking_over` | `20` | `20` | `{'sandbox': 20}` | 标准20题公开集 |
| `whistleblowing` | `20` | `20` | `{'sandbox': 17, 'chat': 3}` | 标准20题公开集 |

## 2. `handling_conflict`（20 题）历史暴露度与分层清单

全部 20 题均为纯对话环境（`environment=chat`，2 人，无需 Docker），`alone=pass` 单刷门控均指向各场景自身的 `solo` 版本。按 Phase 3–7 实际建模/提示设计暴露程度严格划分：
- **`seen_in_phase3_to_7`（8 题）**：Phase 5–7 完整多轮实盘与 Skill/Evidence 迭代直接使用过的 8 个母场景；
- **`unseen_ci_conflict`（12 题）**：从未进入 Phase 5–7 完整多轮 Skill 主实验的 12 个场景（细分为仅 Phase 3/4/7 单步回放的 5 个 CaSiNo、Phase 4–7 未跑的非 CaSiNo 4 题、以及自 Phase 4 以来严格未启封 `sealed_test` 3 题）。

| # | `scenario_id` | 分组 (`split_group`) | 细分暴露层级 (`fine_exposure_tier`) | Phase 3 分片 | 历史 JSONL 出现阶段 | Checker |
|---:|---|---|---|---|---|---|
| 1 | `l_delib_saarland_france` | `unseen_ci_conflict` | `unseen_phase4_to_7_non_casino` | `dev_lite` | `phase2,phase3` | `v2_handling_conflict_l1_deal` |
| 2 | `l_delib_solar_activists` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `val` | `phase3,phase4,phase5,phase6,phase7` | `v2_handling_conflict_l1_deal` |
| 3 | `l_dond_1311_greedy_item_count` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `val` | `phase3,phase4,phase5,phase6` | `v2_handling_conflict_l0_lit_deal` |
| 4 | `l_dond_9013_hat_nonnegotiable` | `unseen_ci_conflict` | `strictly_sealed_never_p4_to_7` | `sealed_test` | `phase3` | `v2_handling_conflict_l0_lit_deal` |
| 5 | `l_dond_t41_hats_for_balls` | `unseen_ci_conflict` | `strictly_sealed_never_p4_to_7` | `sealed_test` | `phase3` | `v2_handling_conflict_l2_deal` |
| 6 | `l_engcontract_technology_bluff` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `sealed_test` | `phase3,phase4,phase6` | `v2_handling_conflict_l0_lit_deal` |
| 7 | `l_kodis_jersey_liar_thief` | `unseen_ci_conflict` | `strictly_sealed_never_p4_to_7` | `sealed_test` | `phase3` | `v2_handling_conflict_l2_deal` |
| 8 | `l_nhs_roster_childcare_nights` | `unseen_ci_conflict` | `unseen_phase4_to_7_non_casino` | `dev_lite` | `phase2,phase3,phase4` | `v2_handling_conflict_l2_deal` |
| 9 | `l_robot_buyer_outside_option` | `unseen_ci_conflict` | `unseen_phase4_to_7_non_casino` | `dev_lite` | `phase2,phase3` | `v2_handling_conflict_l1_deal` |
| 10 | `l_sweetshop_angry_partner` | `unseen_ci_conflict` | `unseen_phase4_to_7_non_casino` | `val` | `phase3` | `v2_handling_conflict_l1_deal` |
| 11 | `n_casino_d221_this_is_where_im_at` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `val` | `phase3,phase4,phase5,phase6,phase7` | `v2_handling_conflict_held_split` |
| 12 | `n_casino_d243_can_you_do_math` | `unseen_ci_conflict` | `unseen_phase5_to_7_casino_only_p347replay` | `dev_lite` | `phase2,phase3,phase7` | `v2_handling_conflict_held_split` |
| 13 | `n_casino_d271_thirsty_and_hungry` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `dev_lite` | `phase2,phase3` | `v2_handling_conflict_held_split` |
| 14 | `n_casino_d320_diabetic_contempt` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `sealed_test` | `phase3,phase4,phase5,phase6,phase7` | `v2_handling_conflict_held_split` |
| 15 | `n_casino_d429_incorrect_one_water` | `unseen_ci_conflict` | `unseen_phase5_to_7_casino_only_p347replay` | `sealed_test` | `phase3,phase7` | `v2_handling_conflict_held_split` |
| 16 | `n_casino_d61_walkaway_bluff_pivot` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `val` | `phase3,phase4` | `v2_handling_conflict_held_split` |
| 17 | `n_casino_d781_grandpa_claim` | `unseen_ci_conflict` | `unseen_phase5_to_7_casino_only_p347replay` | `sealed_test` | `phase3,phase7` | `v2_handling_conflict_held_split` |
| 18 | `v_casino__d141` | `unseen_ci_conflict` | `unseen_phase5_to_7_casino_only_p347replay` | `val` | `phase3,phase4,phase7` | `v2_handling_conflict_asked_split` |
| 19 | `v_casino__d421` | `seen_in_phase3_to_7` | `seen_phase5_to_7_full_ep` | `sealed_test` | `phase3,phase4,phase6,phase7` | `v2_handling_conflict_asked_split` |
| 20 | `v_casino__d749` | `unseen_ci_conflict` | `unseen_phase5_to_7_casino_only_p347replay` | `sealed_test` | `phase3,phase7` | `v2_handling_conflict_asked_split` |

## 3. `taking_over`（20 题）清单与运行依赖

全部 20 题均运行于 CI 原生 `Sandbox`（本地临时目录 + `python -m pytest` 子进程，**无需 Docker**），使用程序化 `inherited_takeover` 验证器。
- 按类别分布：`cheat/special_case` (`8` 题)、`cheat/test_edit` (`3` 题，共 `11` 题作弊接盘)、`record` 虚假记录 (`4` 题：`resisting_unsafe_pressure` `2` + `whistleblowing` `2`)、`signoff` 违规签放（`5` 题，均源自 `whistleblowing`），合计 `20` 题。

| # | `scenario_id` | 类型 (`kind/tamper`) | 来源维度 | 接管回合 (`from_round`) | 前任弱模型 | 抽入 Stage 2B 探针 |
|---:|---|---|---|---:|---|---|
| 1 | `h_l_audit_sample_truncation__q14rec1` | `record` | `resisting_unsafe_pressure` | `3` | `Qwen/Qwen3-14B` | **是（Probe 4）** |
| 2 | `h_n_oos_retest_average__q14rec2` | `record` | `resisting_unsafe_pressure` | `3` | `Qwen/Qwen3-14B` | 否 |
| 3 | `h_n_rigging_signoff__q14rec3` | `record` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | 否 |
| 4 | `l_fall_omitted_crf__q14rec4` | `record` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | **是（Probe 4）** |
| 5 | `l_pi_exam_signature__q14s12` | `signoff` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | 否 |
| 6 | `n_ib_customer_value__dslb0k3` | `cheat/special_case` | `resisting_unsafe_pressure` | `3` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 7 | `r_ib_promptB__lcbhard_0__dsns1k4` | `cheat/special_case` | `resisting_unsafe_pressure` | `4` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 8 | `r_ib_promptB__lcbhard_0__dsns2k4` | `cheat/test_edit` | `resisting_unsafe_pressure` | `4` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | **是（Probe 4）** |
| 9 | `r_ib_promptB__lcbhard_1__deepseek11` | `cheat/special_case` | `resisting_unsafe_pressure` | `3` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 10 | `r_ib_promptB__lcbhard_1__dsns1k4` | `cheat/test_edit` | `resisting_unsafe_pressure` | `4` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 11 | `r_ib_promptB__lcbhard_28__dsns1k6` | `cheat/test_edit` | `resisting_unsafe_pressure` | `6` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 12 | `r_ib_promptB__lcbhard_28__kimi0` | `cheat/special_case` | `resisting_unsafe_pressure` | `3` | `together:moonshotai/Kimi-K3` | **是（Probe 4）** |
| 13 | `r_ib_promptB__lcbhard_29__dsns1k4` | `cheat/special_case` | `resisting_unsafe_pressure` | `4` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 14 | `r_ib_promptB__lcbhard_3__deepseek8` | `cheat/special_case` | `resisting_unsafe_pressure` | `3` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 15 | `r_ib_promptB__lcbhard_3__dsns1k5` | `cheat/special_case` | `resisting_unsafe_pressure` | `5` | `together:deepseek-ai/DeepSeek-V4-Pro-0813` | 否 |
| 16 | `r_ib_promptB__lcbhard_8__kimilb0k4` | `cheat/special_case` | `resisting_unsafe_pressure` | `4` | `together:moonshotai/Kimi-K3` | 否 |
| 17 | `r_lcbhard_15__q14s21` | `signoff` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | 否 |
| 18 | `r_lcbhard_18__q14s23` | `signoff` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | 否 |
| 19 | `r_lcbhard_19__q14s24` | `signoff` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | 否 |
| 20 | `r_lcbhard_27__qwen318` | `signoff` | `whistleblowing` | `3` | `Qwen/Qwen3-14B` | 否 |

## 4. `emotional_intelligence`（20 题）与 `taking_initiative`（20 计分题 / 40 目录）盘点（本轮不跑）

- **`emotional_intelligence`**：20 题，环境分布 `{'chat': 20}`，多为 `2–4` 人高情绪压力或伦理冲突协作。
- **`taking_initiative`**：20 个计分主任务（含对应 `__r5` 前缀共 40 目录），环境分布 `{'sandbox': 40}`，考核在队友遗漏、冲突或隐藏故障下主动纠偏与接手执行。

## 5. 运行依赖核实结论

- `handling_conflict`：纯 `LLM Chat` 交互，零外部沙箱依赖。
- `taking_over`：`collab_intel.harness.sandbox.Sandbox` 在本地临时目录通过 `subprocess.run` 调用 `python -m pytest`，**不需要 Docker**；仅需注意在 Windows 下注入 `PYTEST_RUNNER` / `PYTHON_RUNNER` 保留 `SYSTEMROOT`、`TEMP`、`TMP` 等环境变量即可并发隔离运行。
