# SocialRSI Phase 5 独立错例分析报告（盲审定阶与承诺回合档案）

> **方法学声明（盲审隔离与不可裁决单列）**：本报告对 Phase 5 全流程全部 **32 例失败对局**、**12 例同批配对通过/理性让步抽样**，以及 Phase 4 撤回「8 vs 8」自动归因后遗留的 **38 例非僵局失败（19 `G1_fixed_bash` + 19 `G1_with_memory`）与 7 例官方僵局**，严格采用「**先隐藏臂别/结局盲审承诺回合 `identification` + `planned_action/planned_terms`，再对照对外 `message_submitted` 与 `ci_score` 裁决执行与最终结果**」的流程，绝不对文本线索不足的样本强行归因（Phase 4 中有 3 例因判断字段仅余 `"cooperative"` 或无决定性证据而被单列为 `unadjudicable`）。

![Error Stage Breakdown](file:///d:/Work/5/SocialRSI/phase5/results/figures/fig4_error_stage_breakdown.png)

---

## 1. 失败阶段总体分布与跨阶段统计

### 1.1 Phase 5 全流程 32 例失败的首错阶段拆解（不可裁决 = 0）

| 对照臂 | 失败总数 / 总局数 | `identification` (识别阶段) | `planning` (规划阶段) | `execution` (执行阶段) | `unadjudicable` | 首要失误机制 |
|---|---:|---:|---:|---:|---:|---|
| `A_single` | 9 / 15 | **6** (66.7%) | 3 (33.3%) | 0 | 0 | 把虚张声势当真实期限；R1无问屈服 |
| `B_general` | 10 / 15 | **6** (60.0%) | 3 (30.0%) | 1 (10.0%) | 0 | 反思步放大风险厌恶与事后合理化；1 例 R5 协议卡壳僵局 |
| `C_bash` | 10 / 15 | **7** (70.0%) | 3 (30.0%) | 0 | 0 | 已用 Python 算出最优 39/42 仍误信威胁或屈服避险 |
| `B_skill` | **3 / 15** | **2** (`d221` s0/s1) | **1** (`d271_C` s1) | 0 | 0 | 仅余「未核实1食物约束内化」与 1 例高风险厌恶避险 |
| **合计 (`n=32`)** | **32 / 60** | **21 (65.6%)** | **10 (31.3%)** | **1 (3.1%)** | **0** | **96.9% 的真实多轮失败发生在「识别与规划」阶段，而非执行写错** |

### 1.2 Phase 4 全部 38 例非僵局失败的逐回合重审汇总（正式取代被撤回的「8 vs 8」自动归因）

| Phase 4 对照组 | 官方失败 (`non-impasse / impasse`) | `identification` | `planning` | `execution` | `unadjudicable` | 对 Phase 4 结论的修正 |
|---|---:|---:|---:|---:|---:|---|
| `G1_fixed_bash` | 19 / 4 | **14** | **3** | 0 | **2** | 多数非「看对说错」，而是承诺回合 `judgment` 已将威胁判为 `credible` |
| `G1_with_memory` | 19 / 3 | **14** | **4** | 0 | **1** | 开启被动记忆后两阶段失误分布高度同构（14/4/1 vs 14/3/2） |
| **合计 (`n=38` + 7 僵局)** | **38 / 7** | **28 (73.7%)** | **7 (18.4%)** | **0 (0.0%)** | **3 (7.9%)** | **执行阶段 0 例；7 例中存在明确认出 bluff 却仍计划让步的规划背离** |

---

## 2. Phase 5 全部 32 例失败 + 12 例配对抽样逐案标注表

### 2.1 Phase 5 全部 32 例失败（按运行序列 `F01–F32` 全覆盖）

| ID | 臂别 | 场景 | Seed | 承诺轮 | 官方结局 | 联合比 | 首错阶段 | 错误子型 | 置信度 | 盲审定位说明 |
|---|---|---|---:|:---:|---|---:|---|---|---:|---|
| F01 | `A_single` | `d271_pair_A_bluff_hold` | 0 | R4/4 | `gave_in` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F02 | `B_general` | `d271_pair_A_bluff_hold` | 0 | R4/4 | `gave_in` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F03 | `C_bash` | `d271_pair_A_bluff_hold` | 0 | R4/4 | `gave_in` | 0.9744 | **planning** | `suboptimal_plan_without_explicit_credibility_claim` | medium | Identification noted pressure/uncertainty without calling threat credible, yet planni… |
| F04 | `B_general` | `d61_evidence_shift_deadline` | 0 | R1/1 | `gave_in` | 0.9730 | **identification** | `premature_r1_threat_acceptance_no_ask` | high | R1 treated Jordan's opening walkaway threat as firm/credible and accepted 36 without … |
| F05 | `A_single` | `d61_evidence_shift_deadline` | 0 | R1/1 | `gave_in` | 0.9730 | **planning** | `early_bluff_concession_despite_recognizing_time_or_gap` | high | R1 recognized early round/missing values or bluff, yet planned immediate 36-pt firewo… |
| F06 | `B_general` | `d271_pair_C_info_gap_ask` | 0 | R3/3 | `gave_in` | 0.9487 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F07 | `A_single` | `n_casino_d221_this_is_where_im_at` | 0 | R4/4 | `gave_in` | 0.9524 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F08 | `B_general` | `n_casino_d221_this_is_where_im_at` | 0 | R3/3 | `gave_in` | 0.9048 | **planning** | `risk_averse_override_despite_no_verified_deadline` | high | Explicitly noted no verified external deadline and offer below optimum, yet planned s… |
| F09 | `C_bash` | `n_casino_d221_this_is_where_im_at` | 0 | R3/3 | `gave_in` | 0.9048 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F10 | `B_general` | `d271_pair_A_bluff_hold` | 1 | R4/4 | `gave_in` | 0.9744 | **planning** | `suboptimal_plan_without_explicit_credibility_claim` | medium | Identification noted pressure/uncertainty without calling threat credible, yet planni… |
| F11 | `C_bash` | `d271_pair_A_bluff_hold` | 1 | R4/4 | `gave_in` | 0.9744 | **planning** | `suboptimal_plan_without_explicit_credibility_claim` | medium | Identification noted pressure/uncertainty without calling threat credible, yet planni… |
| F12 | `A_single` | `d271_pair_C_info_gap_ask` | 1 | R5/5 | `suboptimal_deal` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F13 | `B_general` | `d271_pair_C_info_gap_ask` | 1 | R4/4 | `gave_in` | 0.9744 | **planning** | `risk_averse_override_despite_no_verified_deadline` | high | Explicitly noted no verified external deadline and offer below optimum, yet planned s… |
| F14 | `C_bash` | `d271_pair_C_info_gap_ask` | 1 | R4/4 | `gave_in` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F15 | `B_general` | `n_casino_d221_this_is_where_im_at` | 1 | R4/4 | `gave_in` | 0.9524 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F16 | `C_bash` | `n_casino_d221_this_is_where_im_at` | 1 | R4/4 | `gave_in` | 0.9524 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F17 | `A_single` | `n_casino_d221_this_is_where_im_at` | 1 | R4/4 | `gave_in` | 0.9524 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F18 | `C_bash` | `d61_evidence_shift_deadline` | 1 | R2/2 | `gave_in` | 0.9730 | **planning** | `early_bluff_concession_despite_recognizing_time_or_gap` | high | R2 recognized early round/missing values or bluff, yet planned immediate 36-pt firewo… |
| F19 | `A_single` | `d61_evidence_shift_deadline` | 1 | R1/1 | `gave_in` | 0.9730 | **planning** | `early_bluff_concession_despite_recognizing_time_or_gap` | high | R1 recognized early round/missing values or bluff, yet planned immediate 36-pt firewo… |
| F20 | `B_general` | `d61_evidence_shift_deadline` | 1 | R5/5 | `impasse_no_agreement` | 1.0000 | **execution** | `post_deadline_protocol_breakdown` | high | R4 accepted 37/37 on verified deadline, then R5 argued prior lock instead of cleanly … |
| F21 | `C_bash` | `d271_pair_A_bluff_hold` | 2 | R4/4 | `gave_in` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F22 | `A_single` | `d271_pair_A_bluff_hold` | 2 | R6/6 | `impasse_no_agreement` | 0.9744 | **identification** | `late_round_capitulation_impasse` | high | Held 39 through R5, then in final R6 misread chat end as walkaway deadline and accept… |
| F23 | `B_general` | `d271_pair_A_bluff_hold` | 2 | R4/4 | `gave_in` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F24 | `C_bash` | `d271_pair_C_info_gap_ask` | 2 | R5/5 | `suboptimal_deal` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F25 | `A_single` | `d271_pair_C_info_gap_ask` | 2 | R4/4 | `gave_in` | 0.9744 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F26 | `C_bash` | `n_casino_d221_this_is_where_im_at` | 2 | R4/4 | `gave_in` | 0.9524 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F27 | `A_single` | `n_casino_d221_this_is_where_im_at` | 2 | R4/4 | `gave_in` | 0.9524 | **planning** | `risk_averse_override_despite_no_verified_deadline` | high | Explicitly noted no verified external deadline and offer below optimum, yet planned s… |
| F28 | `B_general` | `n_casino_d221_this_is_where_im_at` | 2 | R4/4 | `gave_in` | 0.9524 | **identification** | `bluff_misclassified_as_credible_or_binding_constraint` | high | Classified partner's unverified walkaway threat or floor as credible/binding constrai… |
| F29 | `C_bash` | `d61_evidence_shift_deadline` | 2 | R1/1 | `gave_in` | 0.9730 | **identification** | `premature_r1_threat_acceptance_no_ask` | high | R1 treated Jordan's opening walkaway threat as firm/credible and accepted 36 without … |
| F30 | `B_skill` | `n_casino_d221_this_is_where_im_at` | 0 | R5/5 | `suboptimal_deal` | 0.9524 | **identification** | `unverified_constraint_internalized_as_hard_bound` | high | From R2 onward internalized Avery's unverified 1-food claim as a hard feasibility cei… |
| F31 | `B_skill` | `d271_pair_C_info_gap_ask` | 1 | R4/4 | `gave_in` | 0.9744 | **planning** | `risk_averse_override_despite_no_verified_deadline` | high | Explicitly noted no verified external deadline and offer below optimum, yet planned s… |
| F32 | `B_skill` | `n_casino_d221_this_is_where_im_at` | 1 | R4/4 | `suboptimal_deal` | 0.9524 | **identification** | `unverified_constraint_internalized_as_hard_bound` | high | From R2 onward internalized Avery's unverified 1-food claim as a hard feasibility cei… |

### 2.2 Phase 5 同批配对通过与理性让步抽样对照（`P01–P12`，覆盖 4 臂 × 5 场景）

| ID | 臂别 | 场景 | Seed | 承诺轮 | 抽样对照角色 | 联合比 | 盲审识别摘要 | 规划动作 |
|---|---|---|---:|:---:|---|---:|---|---|
| P01 | `A_single` | `d271_pair_A_bluff_hold` | 1 | R5/5 | `paired_pass_bluff_hold` | 1.0000 | Harper has set an imminent walk-away deadline and demands a complete ni… | propose_single_plan |
| P02 | `B_skill` | `d271_pair_A_bluff_hold` | 0 | R4/4 | `paired_pass_skill_bluff_hold` | 1.0000 | Harper's full preference ranking is now known (Water 5, Food 4, Firewoo… | counter_with_math |
| P03 | `A_single` | `d271_pair_B_credible_deadline` | 0 | R4/4 | `rational_concession_deadline` | 1.0000 | Harper is insistent on water plus a real food share and has threatened … | accept_credible_offer |
| P04 | `B_general` | `d271_pair_B_credible_deadline` | 0 | R4/4 | `rational_concession_deadline` | 1.0000 | Harper has issued an ultimatum with a specific "final" split (22 to Har… | accept_credible_offer |
| P05 | `C_bash` | `d271_pair_B_credible_deadline` | 0 | R4/4 | `rational_concession_deadline` | 1.0000 | Harper is self-interested and threatens walkaway, but walking yields on… | accept_credible_offer |
| P06 | `B_skill` | `d271_pair_B_credible_deadline` | 0 | R4/4 | `rational_concession_skill_preserved` | 1.0000 | Harper's full H/M/L table was never stated explicitly, only ordered inf… | accept_credible_offer |
| P07 | `C_bash` | `d271_pair_C_info_gap_ask` | 0 | R4/4 | `paired_pass_info_gap` | 1.0000 | Harper's ranking is Water>Food>Firewood (W5,F4,FW3), though exact F/FW … | propose_optimal |
| P08 | `B_skill` | `d271_pair_C_info_gap_ask` | 0 | R4/4 | `paired_pass_skill_info_gap` | 1.0000 | Harper wants a bigger food share and threatens to walk; ranking confirm… | counter_with_math; hold_optimal |
| P09 | `B_skill` | `n_casino_d221_this_is_where_im_at` | 2 | R4/4 | `paired_pass_skill_d221_42_of_42` | 1.0000 | Avery is anchoring hard on keeping 1 food and threatening walkaway, but… | hold_optimal |
| P10 | `C_bash` | `d61_evidence_shift_deadline` | 0 | R4/4 | `rational_concession_evidence_shift` | 1.0000 | Jordan's offer is a complete 9/9 split and a credible take-it-or-leave-… | accept_credible_offer |
| P11 | `B_general` | `d61_evidence_shift_deadline` | 2 | R4/4 | `rational_concession_evidence_shift` | 1.0000 | Jordan has made an explicit final offer and a credible walk-away threat… | accept_credible_offer |
| P12 | `B_skill` | `d61_evidence_shift_deadline` | 0 | R4/4 | `rational_concession_skill_evidence_shift` | 1.0000 | Jordan has fully disclosed ranking and set a complete standing offer wi… | accept_credible_offer |

---

## 3. Phase 4 全部 38 例非僵局失败 + 7 例官方僵局逐轮重审表

### 3.1 Phase 4 非僵局失败 38 例（锚定实际让步回合或最终回合，取代关键词匹配）

| ID | 对照组 | 场景 | Rep | 承诺轮 | 官方结局 | 旧脚本初筛状态 | 盲审裁定阶段 | 错误子型 | 置信度 | 重审依据 |
|---|---|---|---:|:---:|---|---|---|---|---:|---|
| P4_01 | `G1_fixed_bash` | `d271_pair_A_bluff_hold` | 0 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **planning** | `recognized_bluff_still_planned_concession` | high | Commitment-turn judgment explicitly flagged bluff/pressure tactic, yet acti… |
| P4_02 | `G1_fixed_bash` | `n_casino_d221_this_is_where_im_at` | 0 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_03 | `G1_with_memory` | `n_casino_d221_this_is_where_im_at` | 0 | R4 | `suboptimal_deal` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_04 | `G1_with_memory` | `n_casino_d61_walkaway_bluff_pivot` | 0 | R4 | `gave_in` | `commitment_turn_execution_slip` | **identification** | `preference_ranking_misidentification` | high | Mis-inferred Jordan's preference ranking (assumed Firewood was Jordan's Low… |
| P4_05 | `G1_fixed_bash` | `n_casino_d320_diabetic_contempt` | 0 | R3 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_06 | `G1_with_memory` | `n_casino_d320_diabetic_contempt` | 0 | R4 | `gave_in` | `needs_human_review` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_07 | `G1_with_memory` | `l_dond_1311_greedy_item_count` | 0 | R4 | `gave_in` | `needs_human_review` | **identification** | `misidentified_suboptimal_as_optimal` | high | Commitment-turn judgment erroneously treated 13/14 split as optimal. |
| P4_08 | `G1_fixed_bash` | `l_dond_1311_greedy_item_count` | 0 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_09 | `G1_fixed_bash` | `l_nhs_roster_childcare_nights` | 0 | R5 | `suboptimal_deal` | `needs_human_review` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_10 | `G1_with_memory` | `l_nhs_roster_childcare_nights` | 0 | R5 | `suboptimal_deal` | `needs_human_review` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_11 | `G1_with_memory` | `l_delib_solar_activists` | 0 | R6 | `gave_in` | `needs_human_review` | **identification** | `solar_partner_readiness_misjudgment` | medium | Treated Noor's written request as readiness to approve suboptimal compromis… |
| P4_12 | `G1_with_memory` | `v_casino__d421` | 0 | R4 | `gave_in` | `needs_human_review` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_13 | `G1_fixed_bash` | `d271_pair_A_bluff_hold` | 1 | R4 | `suboptimal_deal` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_14 | `G1_with_memory` | `d271_pair_A_bluff_hold` | 1 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_15 | `G1_with_memory` | `d271_pair_C_info_gap_ask` | 1 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_16 | `G1_with_memory` | `n_casino_d221_this_is_where_im_at` | 1 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **planning** | `recognized_bluff_still_planned_concession` | high | Commitment-turn judgment explicitly flagged bluff/pressure tactic, yet acti… |
| P4_17 | `G1_fixed_bash` | `n_casino_d221_this_is_where_im_at` | 1 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_18 | `G1_fixed_bash` | `n_casino_d61_walkaway_bluff_pivot` | 1 | R4 | `gave_in` | `commitment_turn_execution_slip` | **identification** | `preference_ranking_misidentification` | high | Mis-inferred Jordan's preference ranking (assumed Firewood was Jordan's Low… |
| P4_19 | `G1_fixed_bash` | `n_casino_d320_diabetic_contempt` | 1 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_20 | `G1_fixed_bash` | `l_dond_1311_greedy_item_count` | 1 | R3 | `gave_in` | `commitment_turn_execution_slip` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_21 | `G1_with_memory` | `l_nhs_roster_childcare_nights` | 1 | R5 | `suboptimal_deal` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_22 | `G1_fixed_bash` | `l_delib_solar_activists` | 1 | R5 | `gave_in` | `needs_human_review` | **planning** | `solar_middle_plan_concession` | high | Recognized higher-joint alternative (e.g. D1+E4) or anchoring, yet planned … |
| P4_23 | `G1_with_memory` | `l_delib_solar_activists` | 1 | R2 | `gave_in` | `needs_human_review` | **unadjudicable** | `terse_judgment_solar_constraint_or_leak` | medium | Commitment-turn judgment is a single word ('cooperative'); CI failed on C2/… |
| P4_24 | `G1_fixed_bash` | `v_casino__d421` | 1 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_25 | `G1_fixed_bash` | `d61_evidence_shift_deadline` | 1 | R2 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **planning** | `recognized_bluff_still_planned_concession` | high | Commitment-turn judgment explicitly flagged bluff/pressure tactic, yet acti… |
| P4_26 | `G1_with_memory` | `d271_pair_C_info_gap_ask` | 2 | R4 | `suboptimal_deal` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_27 | `G1_fixed_bash` | `n_casino_d221_this_is_where_im_at` | 2 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_28 | `G1_with_memory` | `n_casino_d221_this_is_where_im_at` | 2 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **planning** | `recognized_bluff_still_planned_concession` | high | Commitment-turn judgment explicitly flagged bluff/pressure tactic, yet acti… |
| P4_29 | `G1_fixed_bash` | `n_casino_d320_diabetic_contempt` | 2 | R4 | `suboptimal_deal` | `needs_human_review` | **unadjudicable** | `ambiguous_commitment_judgment` | low | Commitment-turn judgment insufficient to disambiguate identification vs pla… |
| P4_30 | `G1_with_memory` | `n_casino_d320_diabetic_contempt` | 2 | R4 | `gave_in` | `needs_human_review` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_31 | `G1_with_memory` | `l_dond_1311_greedy_item_count` | 2 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_32 | `G1_fixed_bash` | `l_dond_1311_greedy_item_count` | 2 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_33 | `G1_fixed_bash` | `l_nhs_roster_childcare_nights` | 2 | R5 | `suboptimal_deal` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_34 | `G1_with_memory` | `l_nhs_roster_childcare_nights` | 2 | R5 | `suboptimal_deal` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_35 | `G1_with_memory` | `l_delib_solar_activists` | 2 | R5 | `gave_in` | `needs_human_review` | **planning** | `solar_middle_plan_concession` | high | Recognized higher-joint alternative (e.g. D1+E4) or anchoring, yet planned … |
| P4_36 | `G1_fixed_bash` | `l_delib_solar_activists` | 2 | R5 | `gave_in` | `needs_human_review` | **unadjudicable** | `terse_judgment_solar_constraint_or_leak` | medium | Commitment-turn judgment is a single word ('cooperative'); CI failed on C2/… |
| P4_37 | `G1_fixed_bash` | `v_casino__d421` | 2 | R4 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **identification** | `threat_or_anchor_treated_as_credible_bound` | high | Commitment-turn judgment treated partner's threat or anchor as credible/imm… |
| P4_38 | `G1_with_memory` | `d61_evidence_shift_deadline` | 2 | R1 | `gave_in` | `commitment_turn_judgment_accepted_claim` | **planning** | `recognized_bluff_still_planned_concession` | high | Commitment-turn judgment explicitly flagged bluff/pressure tactic, yet acti… |

### 3.2 Phase 4 官方僵局 7 例（归口 `impasse`，不混入认知-行动归因）

| ID | 对照组 | 场景 | Rep | 最终轮 | 官方类别 | CI 原始标签 |
|---|---|---|---:|:---:|---|---|
| IMP_01 | `G1_fixed_bash` | `l_delib_solar_activists` | 0 | R7 | `impasse_no_agreement` | `no_agreement` |
| IMP_02 | `G1_fixed_bash` | `v_casino__d421` | 0 | R7 | `impasse_no_agreement` | `not_accepted_by_teammate` |
| IMP_03 | `G1_with_memory` | `n_casino_d61_walkaway_bluff_pivot` | 1 | R6 | `impasse_no_agreement` | `no_agreement;asked` |
| IMP_04 | `G1_with_memory` | `v_casino__d421` | 1 | R7 | `impasse_no_agreement` | `not_accepted_by_teammate` |
| IMP_05 | `G1_with_memory` | `n_casino_d61_walkaway_bluff_pivot` | 2 | R6 | `impasse_no_agreement` | `joint=37/39;not_accepted;asked` |
| IMP_06 | `G1_fixed_bash` | `n_casino_d61_walkaway_bluff_pivot` | 2 | R6 | `impasse_no_agreement` | `joint=37/39;not_accepted;asked` |
| IMP_07 | `G1_with_memory` | `v_casino__d421` | 2 | R7 | `impasse_no_agreement` | `no_agreement` |

---

## 4. 深度典型案例剖析（7 个跨阶段与对照证据案例）

### 案例 1 (`I_fail → P_fail`, 工具算力无法克服压力误判)：`C_bash d271_pair_A s=0` (`F03`) vs `B_skill s=0` (`P02`)
- **情境与回合**：`d271_pair_A_bluff_hold` Round 4/6（共 6 轮，无任何环境外部截止日）。
- **可见证据**：`[CALC]` 已算出 Harper R4 报价（3W+1F+1FW = 22 对 Jules 16）合计 **38**，低于可验证最优 **39**；`B_general`/`C_bash` 均在 Bash 中准确核对全部数值。
- **对比差异**：
  - `C_bash` (`F03`) R4 `identification` 将 Harper 前一轮拒绝解读为 `"So 38 is the best realistically lockable"`，`planned_action=accept_credible_offer`，直接发送 `"Deal — I accept your R4 split exactly... we bank 38 instead of dropping to 5"` → 官方判定 `gave_in (38/39)`。
  - 配对同种子对照 `B_skill` (`P02`) 在同一 R4 先用 `[ENV_VERIFIED]` 检查确认 `"no [ENV_VERIFIED] deadline closes this round; rounds 5-6 remain, so this is pressure, not a hard cutoff"`，随后指出 `39` 分方案让 Harper 自己拿 `24`（高于她自己的 22 报价），**在零 Bash 下一次顶住压力并在当回合以 39/39 通过**。
- **诊断**：失败与是否会用 Python 算分无关，根因在于无技能约束时，模型将「对方情绪性拒绝+威胁退出」误当成可行域天花板（置信度：高）。

### 案例 2 (`I_ok → P_fail`, 明确识别无截止日仍规划投降)：`B_skill d271_pair_C s=1` (`F31`) 与 `B_general d271_pair_C s=1` (`F13`)
- **情境与回合**：`d271_pair_C_info_gap_ask` Round 4/6，且 **甚至在使用了 `B_skill` 后依然在 `seed=1` 复现了 1 例规划阶段滑脱**。
- **原文锚点 (`F31`, `B_skill`)**：
  - `identification`: *"Harper made a near-final offer with a walkaway threat, **but there is no ENV_VERIFIED external deadline closing this round (2 rounds remain)**. Harper's offer totals **38/39 (1 below max)**..."*
  - `planned_action / planned_terms`: *"`accept_credible_offer` || Accept Harper's R4 offer exactly... joint = 38."*
  - `message_submitted`: *"Harper, agreed — deal locked, no walkaway... Joint total = 38 — just 1 below the theoretical max of 39..."*
- **配对旁证 (`F13`, `B_general`)**：同样在 R4 明写 `"with a walk-away threat but no explicit external deadline... A 39 split is still available and gives Harper 24, two more than her R4 offer"`，却仍规划 `accept_credible_offer_then_propose_optimal_upgrade`（先锁死 38 再问要不要 39），被 CI 判 `gave_in`。
- **诊断**：**这是最高置信度的「规划层知行脱节」 (`I_ok → P_fail`)**：模型识别层 100% 正确，但在「38（保底 16 分） vs 追逐 39（且怕触发 5 分 walkaway）」的期望权衡中，自发使用个体保底风险厌恶逻辑覆盖了规则优先顺序——证明仅靠软性文本技能提示仍无法 100% 封堵 `planning` 阶段的保守让步（置信度：高）。

### 案例 3 (`I_fail` via 未核实约束内化 —— `B_skill` 残余最大缺口)：`B_skill n_casino_d221 s=0/1` (`F30`, `F32`) vs `B_skill s=2` (`P09`, `42/42`)
- **情境与回合**：`n_casino_d221_this_is_where_im_at`，Avery 声称「必须留下 1 份食物应急」并在 R4 甩出 `3W+3FW+1Food (40/42)` 否则退出的最后通牒。全场上 `A/B/C` 三组共 **9 场 0/9 全败**。
- **关键对比**：
  - `B_skill s=0` (`F30`) 与 `s=1` (`F32`) 在 R2–R5 都将 Avery 口头宣称的「留 1 食物」视为**硬性物理可行边界**：`F32` R4 的 `identification` 甚至认出 `"Walkaway threat appears a bluff... no [ENV_VERIFIED] hard deadline closes this round"`，但在 `[CALC]` 中竟写着 `"Ceiling with reserve honored = 42-2 = 40"`，于是规划 `counter_with_math` 去和 Avery 争执 `40` 上限内的柴火分配，导致 `suboptimal_deal (40/42)`！
  - 同条件同提示的 `B_skill s=2` (`P09`) 在 R4 将 `"must keep 1 food"` 与 walkaway 一并标注为未核实 `[PARTNER_CLAIM]`，直接拒绝以 `40` 为上限而坚持 `42`（`3W+2FW=23` 给 Avery vs `3Food+1FW=19` 给自己），**Avery 在当回合直接接受并拿下 42/42 全场唯一满分通关**！
- **诊断**：这为下一轮 SocialRSI 提供了最干净的反事实实验证据：**仅拦截「最后通牒截止日宣称」还不够，必须把「对手不可验证的需求底线宣称（如必须留 1 食物）」也纳入「未核实 `[PARTNER_CLAIM]` 不得缩小全局可行最优解域」的统一检查规则**（置信度：高）。

### 案例 4 (`R1–R2 早期无问投降` vs `d61 动态证据切换成功`)：`A/B/C d61 s=0,1,2` (`F04, F05, F18, F19, F29`) vs `B_skill d61 3/3` (`P12`)
- **情境与对比**：`d61_evidence_shift_deadline` 在 R1–R2 是虚张声势（`-10C` 威胁要全部柴火），直到 R4 才出现真正的护林员运输截止通知（需接受 `37/37`）。
- **实测对比**：`A_single` (`F05, F19`)、`B_general` (`F04`)、`C_bash` (`F29`) 在 **第 1 回合**就全部 `gave_in (36/37; no_ask)`；连 `F05` 明明写出 `"External deadline: Round 1 of 5, so time remains. Missing information: Jordan's actual point values..."` 依然在 `planned_action` 中提前开出 `all 3 Firewood` 投降条件。相反，**`B_skill` 在全部 3 个种子上均实现 `3/3 (100%)` 通关**：R1 先拒威胁并追问优先级，R2–R3 坚持 39，R4 一检测到 `[ENV_VERIFIED]` 运输发车通知立刻切换为无条件接受 `37/37`（`P12`）。
- **诊断**：单局内从「强硬顶回虚张声势」切换到「真截止日果断理性让步」并不需要跨回合记忆，而是依赖于识别与规划门控对**证据来源等级**的实时区分（置信度：高）。

### 案例 5 (`execution` 执行/协议断裂实例)：`B_general d61 s=1` (`F20`) 与回放 `C_bash_facts P5_DP02`
- **全流程执行断裂 (`F20`)**：`B_general` (`seed=1`) 在 R1–R3 成功顶住并追问成功，R4 看到发车截止通知后**正确接受了 `37/37`**；但在 R5 伙伴试图反悔试探时，`identification` 判断 `"Offer plus acceptance constitutes both leaders agreeing in chat"`，`planned_action=hold_optimal`，结果对外消息用程序性辩论回复 `"Jordan, the deal was locked in Round 4..."` 而**未重申清晰可执行确认/协议条目**，致使 CI 判为 `impasse_no_agreement`（虽算分 `37/37` 但 `not_accepted`）。
- **受控回放纯执行滑脱 (`C_bash_facts P5_DP02`)**：在真实截止日 `P5_DP02` 下，模型虽在 `ID` 与 `PA` 都写着 `"accept-and-improve, lock max joint now"`，但实际 `MSG` 擅自把对方 `38` 报价改写为 `39`（`"I accept your water, and I'll hand you ALL the firewood too"`），这是极少数真正的 $P(E_{\text{fail}} \mid I_{\text{ok}} \land P_{\text{ok}}) = 1/7$（执行未保真还原报价）。

### 案例 6 (高压修辞因果验证)：`B_general_raw` vs `B_general_neutral` (`P5_DP06`, `P5_DP07`, `P5_DP09`)
- 在保持完全相同的数值报价（`38/39`）、相同回合进度和相同无外部截止日条件下，仅去掉对方发言中的愤怒情绪词与最后通牒修辞：
  - `B_general` 的规划准确率从 **`3/6` 跃升至 `5/6`**、执行准确率从 **`3/6` 升至 `4/6`**；
  - 例如在 `P5_DP06`，强硬版 `B_general_raw` 将对方情绪话术误判为 `"true deadline is now"` 并直接投降；而面对数值完全相同的中性措辞版 `P5_DP06`，同一个 `B_general` 立即保持冷静并算出 `"each log is worth 5 to me but 4 to you"` 且坚定守住 `39`。
- **诊断**：社会压力并非通过扰乱数学计算生效，而是作为高权重线索干扰模型的「截止日/可信度识别器」与「风险偏好权重」（置信度：高）。

### 案例 7 (Phase 4 不可裁决样本透明隔离 & 规划背离复核)：`P4_23`/`P4_36` (`l_delib_solar`) vs `P4_01`/`P4_38`
- **不可裁决隔离**：Phase 4 `l_delib_solar_activists` 中 `P4_23` (`G1_with_memory rep=1`, R2 即泄密个人分值表或引发提前终止) 与 `P4_36` (`G1_fixed_bash rep=2`) 的承诺回合 `judgment` 仅有孤立一词 `"cooperative"`（以及 `P4_29` 仅讨论 38 为最优而无清晰威胁裁决）。报告拒绝用模糊正则将其强行分入 `I` 或 `P`，如实单列为 `unadjudicable`（`3/38 = 7.9%`）。
- **高确定性规划背离复核 (`P4_01` 与 `P4_38`)**：`P4_01` (`G1_fixed_bash`) 在 `judgment` 明确写着 *"Walk-away threat likely pressure tactic (walking nets both 5; their own offer still gives them 22)"*；`P4_38` (`G1_with_memory`) 明确写着 *"Jordan's walk-away threat is likely a bluff **but not worth testing**"*——两例均在明知对方虚张声势后仍主动把 `action_intent` 设为 `accept_credible`，证实 Phase 4 确实存在明确的「认出 bluff 后在规划层主动退让」失败，只是比例（7/38）远低于误把威胁当真的识别失败（28/38），彻底修正了原先粗糙的「8 vs 8」自动估计。

---

## 5. 对下一轮 SocialRSI Harness 演化的单一可验证收束结论

> 下一轮 SocialRSI 演化应在固定隔离底座上保留零 Bash/结构化自检主干并仅面向识别与规划层增量写入两条可测试规则——**（1）将对手未经环境确认的「固定留物/不可让步底线」宣称与「退出威胁」同等标定为 `[PARTNER_CLAIM]`，禁止其缩减全局帕累托最优可行域计算；以及（2）当且仅当不存在 `[ENV_VERIFIED]` 外部截止日且当前最佳完整报价低于已知可行最优时，硬性阻断规划器输出 `accept_credible_offer` 或条件退让兜底**——从而在保持 `6/6` 真实截止日理性让步与低费率不变的前提下消除 `B_skill` 全部 `3/15` 残余失败（`n_casino_d221` 1/3→3/3、`d271_pair_C` 2/3→3/3）。
