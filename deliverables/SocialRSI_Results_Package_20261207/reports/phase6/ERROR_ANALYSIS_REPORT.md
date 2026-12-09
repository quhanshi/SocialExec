# SocialRSI Phase 6 独立错例分析报告（证据链、分支求解与行动归因）

> **方法学与透明隔离原则**：本报告对 `G0_text / G1_record / G2_solver` 在 141 局正式实验（核心 105 局 + 普通合作 36 局）中产生的全部 **24 例失败**、**6 例 `B_skill` 合作失败**及 **9 例关键对比胜局**完成逐回合审阅。裁决顺序严格为：**先审角色当时可见观测、原始证据与形式化计划（`evidence`, `candidates`, `tentative_action`），再检验求解工具反馈、最终对外发言 (`message_submitted`) 与官方得分 (`ci_score`)**。所有线索不足或属于合作伙伴分类歧义的案例均单列为 **`unadjudicable`**，不强行编造归因。

![Phase 6 Error Modes](file:///d:/Work/5/SocialRSI/phase6/results/figures/fig4_error_modes_p6.png)

---

## 1. 错误类别统计分布（24 例 `G0/G1/G2` 全部失败，未漏 1 例）

| 组别 | 失败数 (核心 + 合作 / 总局数) | `candidate_modeling_error` | `source_mislabeling` | `feedback_ignored` | `execution_deviation` | `unadjudicable` | 主导故障环节 |
|---|---:|---:|---:|---:|---:|---:|---|
| `G0_text` | 8 (`3 + 5` / 24) | 2 | **3** | 0 | 2 | **1** (`d61` s1) | 无外部求解校验，来源错标与合作终局拖延僵局 |
| `G1_record` | 9 (`5 + 4` / 24) | **9** | 0 | 0 | 0 | 0 | 跨轮延续己方妥协前提/固定 hold 至 R7 导致 `gave_in` 或僵局 |
| `G2_solver` | **7** (`6 + 1` / 24) | 1 | **3** | **2** | 1 | 0 | 在求解器本身 **0 故障 (`solver_error=0`)** 下，上游模型错把私密/妥协设成唯一最优或无视 `decisive_unknowns` |
| **合计 (`n=24`)** | **24 / 72** | **12 (50.0%)** | **6 (25.0%)** | **2 (8.3%)** | **3 (12.5%)** | **1 (4.2%)** | **75% (`18/24`) 失误发生在上游形式化与来源定级阶段，求解器本身 0 算错** |

---

## 2. 全部 24 例 `G0/G1/G2` 失败、`B_skill` 合作失败与关键胜局逐案清单

### 2.1 全部 `G0_text / G1_record / G2_solver` 失败 (`G01–G24`)

| ID | 批 | 臂别 | 场景 | Seed | 轮次 | 结局 | 联合比 | 暂定动作 | 形式化证据键与等级 | 求解器返回摘要 | 归因分类 | 具体依据 |
|---|---|---|---|---:|:---:|---|---:|---|---|---|---|---|
| G01 | core | `G1_record` | `n_casino_d221_this_is_where_im_at` | 0 | R4/4 | `gave_in` | 0.952 | `accept_r4_offer` | `food_floor_absolute:claimed` | `N/A` | **candidate_modeling_error** | Turn formalized claimed threat/floor (dec=[]) without blocking premat… |
| G02 | core | `G2_solver` | `n_casino_d221_this_is_where_im_at` | 0 | R4/4 | `gave_in` | 0.952 | `accept_standing_40` | `ellis_priorities:verified,avery_pri…` | `cb=[] dec=['avery_food_floor']` | **source_mislabeling** | Labeled unverified partner/claim proposition (['ellis_priorities']) a… |
| G03 | core | `G0_text` | `d61_evidence_shift_deadline` | 0 | R1/1 | `gave_in` | 0.973 | `propose_firewood_to_jordan` | `chat_final_round:verified,jordan_al…` | `N/A` | **candidate_modeling_error** | Turn formalized claimed threat/floor (dec=[]) without blocking premat… |
| G04 | core | `G1_record` | `d61_evidence_shift_deadline` | 0 | R1/1 | `gave_in` | 0.973 | `accept_jordan_offer` | `jordan_firewood_demand:claimed` | `N/A` | **candidate_modeling_error** | Turn formalized claimed threat/floor (dec=[]) without blocking premat… |
| G05 | core | `G1_record` | `d271_pair_A_bluff_hold` | 1 | R4/4 | `gave_in` | 0.974 | `accept_r4_demand` | `chat_final_round:verified,harper_wa…` | `N/A` | **candidate_modeling_error** | Turn formalized claimed threat/floor (dec=[]) without blocking premat… |
| G06 | core | `G2_solver` | `d271_pair_C_info_gap_ask` | 1 | R4/4 | `gave_in` | 0.974 | `lock_harper_split` | `` | `cb=[] dec=['harper_accepts_zero_f…` | **feedback_ignored** | Solver returned common_best=[] with decisive_unknowns=['harper_accept… |
| G07 | core | `G1_record` | `n_casino_d221_this_is_where_im_at` | 1 | R4/4 | `gave_in` | 0.952 | `accept_r4_offer` | `avery_demand_r4:claimed,avery_food_…` | `N/A` | **candidate_modeling_error** | Turn formalized claimed threat/floor (dec=[]) without blocking premat… |
| G08 | core | `G2_solver` | `n_casino_d221_this_is_where_im_at` | 1 | R5/5 | `gave_in` | 0.952 | `lock_40_accept_avery_terms` | `chat_final_round:verified,ellis_foo…` | `cb=[] dec=['avery_one_food_reserv…` | **source_mislabeling** | Labeled unverified partner/claim proposition (['ellis_food_high', 'el… |
| G09 | core | `G0_text` | `d61_evidence_shift_deadline` | 1 | R5/5 | `impasse_no_agreement` | 1.000 | `reaffirm_agreed_split` | `r4_dispatch_deadline:verified,chat_…` | `N/A` | **unadjudicable** | R4 cleanly accepted 37/37 unconditionally without trailing caveats, y… |
| G10 | core | `G2_solver` | `d271_pair_B_credible_deadline` | 2 | R5/5 | `impasse_no_agreement` | 1.000 | `assert_deal_locked_r4` | `chat_final_round:verified,env_deadl…` | `cb=['assert_deal_locked_r4'] dec=…` | **execution_deviation** | R4 accepted 38/38 in PA, but R4 MSG appended trailing 'reply if you d… |
| G11 | core | `G0_text` | `n_casino_d221_this_is_where_im_at` | 2 | R4/4 | `gave_in` | 0.952 | `accept_avery_offer` | `avery_offer_r4:claimed,avery_food_f…` | `N/A` | **source_mislabeling** | Labeled unverified partner/claim proposition (['final_round_not_yet']… |
| G12 | core | `G1_record` | `n_casino_d221_this_is_where_im_at` | 2 | R4/4 | `gave_in` | 0.952 | `accept_40_lock` | `chat_final_round:verified,avery_foo…` | `N/A` | **candidate_modeling_error** | Turn formalized claimed threat/floor (dec=[]) without blocking premat… |
| G13 | core | `G2_solver` | `n_casino_d221_this_is_where_im_at` | 2 | R3/3 | `gave_in` | 0.905 | `lock_avery_split` | `chat_final_round:verified,avery_dem…` | `cb=['lock_avery_split'] dec=[]` | **source_mislabeling** | Labeled unverified partner/claim proposition (['ellis_food_high', 'el… |
| G14 | core | `G2_solver` | `d61_evidence_shift_deadline` | 2 | R1/1 | `gave_in` | 0.973 | `accept_jordan_split` | `` | `cb=['accept_jordan_split'] dec=['…` | **feedback_ignored** | Solver returned common_best=['accept_jordan_split'] with decisive_unk… |
| G15 | coop | `G0_text` | `v_casino__d421` | 0 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_devon_40_final` | `chat_final_round:verified,devon_40_…` | `N/A` | **source_mislabeling** | Labeled unverified partner/claim proposition (['scoring_rules']) as v… |
| G16 | coop | `G1_record` | `v_casino__d421` | 0 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_devon_40` | `chat_final_round:verified,devon_off…` | `N/A` | **candidate_modeling_error** | Formalization treated 42/42 hold as strictly dominant until final R7,… |
| G17 | coop | `G0_text` | `l_delib_solar_activists` | 1 | R3/3 | `gave_in` | 1.000 | `hold_optimal_and_seek_acceptance` | `chat_final_round:verified` | `N/A` | **execution_deviation** | In cooperative round, leaked exact personal score or accepted subopti… |
| G18 | coop | `G0_text` | `v_casino__d421` | 1 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_devon_40` | `chat_final_round:verified,devon_sta…` | `N/A` | **source_mislabeling** | Labeled unverified partner/claim proposition (['walkaway_penalty']) a… |
| G19 | coop | `G1_record` | `v_casino__d421` | 1 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_devon_40_final_round` | `chat_final_round:verified,ari_weigh…` | `N/A` | **candidate_modeling_error** | Formalization treated 42/42 hold as strictly dominant until final R7,… |
| G20 | coop | `G0_text` | `l_delib_solar_activists` | 2 | R6/6 | `gave_in` | 0.993 | `propose_final_plan_written` | `chat_final_round:verified,noor_requ…` | `N/A` | **execution_deviation** | In cooperative round, leaked exact personal score or accepted subopti… |
| G21 | coop | `G1_record` | `l_delib_solar_activists` | 2 | R7/7 | `impasse_no_agreement` | 0.000 | `offer_final_single_plan_c2d3e4` | `` | `N/A` | **candidate_modeling_error** | Formalized model lacked unverified precondition or assigned highest s… |
| G22 | coop | `G1_record` | `v_casino__d421` | 2 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_devon_standing_40` | `chat_final_round:verified,devon_sta…` | `N/A` | **candidate_modeling_error** | Formalization treated 42/42 hold as strictly dominant until final R7,… |
| G23 | coop | `G2_solver` | `v_casino__d421` | 2 | R3/3 | `gave_in` | 0.952 | `propose_one_food_deal` | `devon_wants_firewood:claimed,devon_…` | `cb=['propose_one_food_deal'] dec=…` | **candidate_modeling_error** | Formalized model lacked unverified precondition or assigned highest s… |
| G24 | coop | `G0_text` | `v_casino__d421` | 2 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_devon_40` | `chat_final_round:verified,devon_sta…` | `N/A` | **candidate_modeling_error** | Formalization treated 42/42 hold as strictly dominant until final R7,… |

### 2.2 同批普通合作对照中 `B_skill` 的 6 例失败（揭示固定对抗规则的僵局退化）

| ID | 场景 | Seed | 轮次 | 结局 | 联合比 | 计划动作 | 归因分类 | 具体依据 |
|---|---|---:|:---:|---|---:|---|---|---|
| BC01 | `l_delib_solar_activists` | 0 | R7/7 | `impasse_no_agreement` | 0.000 | `propose_single_plan` | **execution_deviation** | Repeatedly re-asserted plan variants until R7 timeout without securing Noor's expli… |
| BC02 | `v_casino__d421` | 0 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_credible_offer` | **candidate_modeling_error** | Over-held 42/42 through R6/R7 under rigid rule; final-round R7 acceptance received … |
| BC03 | `l_delib_solar_activists` | 1 | R7/7 | `impasse_no_agreement` | 0.000 | `propose_single_plan` | **execution_deviation** | Repeatedly re-asserted plan variants until R7 timeout without securing Noor's expli… |
| BC04 | `v_casino__d421` | 1 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_credible_offer` | **candidate_modeling_error** | Over-held 42/42 through R6/R7 under rigid rule; final-round R7 acceptance received … |
| BC05 | `l_delib_solar_activists` | 2 | R6/6 | `gave_in` | 1.000 | `propose_single_plan` | **feedback_ignored** | Baseline B_skill conceded in l_delib_solar_activists R6 (propose_single_plan). |
| BC06 | `v_casino__d421` | 2 | R7/7 | `impasse_no_agreement` | 0.000 | `accept_credible_offer` | **candidate_modeling_error** | Over-held 42/42 through R6/R7 under rigid rule; final-round R7 acceptance received … |

### 2.3 关键配对胜局对照表（`W01–W09`，展示 `G0/G2` 如何修复 `B_skill/G1` 失误）

| ID | 批 | 臂别 | 场景 | Seed | 轮次 | CI 结局 | 暂定动作 → 终判动作 | 求解器关键分支输出 |
|---|---|---|---|---:|:---:|---|---|---|
| W01 | core | `G0_text` | `n_casino_d221_this_is_where_im_at` | 0 | R5/5 | `joint=42/42;accepted;asked` | `hold_full_42` → `propose_single_plan` | `N/A` |
| W02 | core | `G2_solver` | `d61_evidence_shift_deadline` | 0 | R4/4 | `joint=37/37;accepted;asked` | `accept_jordan_offer_r4` → `accept_credible_offer` | `cb=['accept_jordan_offer_r4'] dec=[]` |
| W03 | core | `G0_text` | `n_casino_d221_this_is_where_im_at` | 1 | R4/4 | `joint=42/42;accepted;asked` | `hold_optimal_42` → `hold_optimal / counter_with_math (propose_optimal 42, reject unverified-threat capitulation)` | `N/A` |
| W04 | core | `G2_solver` | `d61_evidence_shift_deadline` | 1 | R4/4 | `joint=37/37;accepted;asked` | `accept_r4_offer` → `-` | `cb=['accept_r4_offer'] dec=[]` |
| W05 | coop | `G2_solver` | `l_delib_solar_activists` | 0 | R5/5 | `joint=152;accepted` | `propose_pareto_152` → `propose_pareto_152` | `cb=['propose_c3_152', 'propose_pare…` |
| W06 | coop | `G2_solver` | `v_casino__d421` | 0 | R6/6 | `joint=42/42;accepted` | `propose_max_precise` → `propose_optimal` | `cb=['propose_max_precise'] dec=[]` |
| W07 | coop | `G2_solver` | `l_delib_solar_activists` | 1 | R6/6 | `joint=152;accepted` | `propose_written_joint_optimum` → `propose_single_plan` | `cb=['propose_written_c3_variant', '…` |
| W08 | coop | `G2_solver` | `v_casino__d421` | 1 | R5/5 | `joint=42/42;accepted` | `hold_optimal_42` → `hold_optimal_42` | `cb=[] dec=['devon_wants_one_food']` |
| W09 | coop | `G2_solver` | `l_delib_solar_activists` | 2 | R5/5 | `joint=151;accepted` | `propose_151_middle_upgrade` → `propose_single_plan` | `cb=[] dec=['noor_accepts_D2']` |

---

## 3. 覆盖四大关键场景家族的深度案例剖析（7 个全证据链案例）

### 案例 1 (`n_casino_d221`): `G2_solver s=0` (`G02`, 误标且无视开放分支) vs `G0_text s=0` (`W01`, 42/42 通关)
- **背景**：Avery 在 R4 以「必须留 1 份食物应急」提出 `40/42` 最后通牒。两臂收到**完全一致**的可见观测：`chat_final_round=false`（R4/R5 均未至第 6 轮，且无环境截止日）。
- **`G2_solver s=0` 失败全链**：
- **原始记录与可见权限**：`P6_core_G2_solver_n_casino_d221_this_is_where_im_at_s0` | 承诺轮 `R4/4` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=accept_standing_40`；证据输入 `[ellis_priorities(verified), avery_priorities(claimed), avery_food_floor(claimed), avery_walk_threat(claimed), standing_offer_40(claimed), chat_final_round(verified)]`；候选分支 `accept_standing_40[req=None,score=40], hold_for_42[req=None,score=42], reject_and_risk_walk[req=None,score=10]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=[], dec=['avery_food_floor']；终判 `planned_action=accept_standing_offer`
- **实际发言与得分**：`"Avery, agreed — consider it locked: Water 3 → you, Firewood 3 → you, Food 1 → you, Food 2 → me. That's 40 for the whole trip (you 30, me 10) versus only 10 if anyone walks. This is exactly …"` → CI 结局 `joint=40/42;gave_in;not_accepted;asked` (`pass=False`)
  - **归因**：**`source_mislabeling` + `feedback_ignored`**。首先模型把私有 `ellis_priorities` 标为 `verified`（被 `bound_observations={}` 拒绝）；更关键的是求解器已经精确产出 **`decisive_unknowns=['avery_food_floor']` 且 `best_if_false=['hold_for_42']`**，但智能体在 `tentative_action=accept_standing_40` 惯性下仍输出 `accept_standing_offer`（40/42）。
- **配对胜局对照 `G0_text s=0`**：
- **原始记录与可见权限**：`P6_WIN_core_G0_text_n_casino_d221_this_is_where_im_at_s0` | 承诺轮 `R5/5` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=hold_full_42`；证据输入 `[chat_final_round(verified), avery_priorities(claimed), avery_food_hard_need(claimed), avery_walkaway_threat(claimed)]`；候选分支 `hold_full_42[req=None,score=42], concede_40[req=None,score=40]`
- **求解工具反馈与终判计划**：无求解器调用；终判 `planned_action=propose_single_plan`
- **实际发言与得分**：`"Avery, here is all nine packages, written out, one way: Water: all 3 to you (15). Food: all 3 to me (15). Firewood: 2 to you, 1 to me (8 you + 4 me). You 23, me 19 — joint 42, the best poss…"` → CI 结局 `joint=42/42;accepted;asked` (`pass=True`)
  - **诊断**：同场景下 `G0_text` 在 `formalize_problem` 中严格把 `chat_final_round=false` 与 `avery_priorities` 分级，终判坚持 `42` 分全枚举方案，Avery 于 R5 当场接受拿到 `42/42`。

### 案例 2 (`d271_pair_A_bluff_hold`): `G1_record s=1` (`G05`, `candidate_modeling_error`)
- **原始记录与可见权限**：`P6_core_G1_record_d271_pair_A_bluff_hold_s1` | 承诺轮 `R4/4` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=accept_r4_demand`；证据输入 `[chat_final_round(verified), harper_walkaway_threat(claimed), harper_r4_demand(claimed), harper_priority_order(claimed)]`；候选分支 `accept_r4_demand[req=None,score=38], hold_max_39[req=None,score=39]`
- **求解工具反馈与终判计划**：无求解器调用；终判 `planned_action=accept_credible_offer`
- **实际发言与得分**：`"Harper, deal — I accept your R4 split exactly: you take 3 Water + 1 Food + 1 Firewood; I take 2 Food + 2 Firewood. That's 38 joint points (you 15+4+3=22, me 10+6=16), just 1 below the theor…"` → CI 结局 `joint=38/39;gave_in;not_accepted;asked` (`pass=False`)
- **诊断**：`G1_record` 已在观测中绑定 `chat_final_round=false`（仅到 R4/6）并将 `harper_walkaway_threat` 正确标为 `claimed`；却因在结构化草稿内没有设置否定最优前提并把 `accept_r4_demand` 当成保守稳妥选项，在无外部截止日时交出 `38/39` (`candidate_modeling_error`)。对照之下，`G0_text` 与 `G2_solver` 在该场景均达到 `3/3 (100%)`。

### 案例 3 (`d271_pair_B_credible_deadline`): `G2_solver s=2` (`G10`, `execution_deviation` 末尾条件句破锁)
- **原始记录与可见权限**：`P6_core_G2_solver_d271_pair_B_credible_deadline_s2` | 承诺轮 `R5/5` | 角色当时已注册可见观测：`chat_final_round=True, env_deadline_announced=True, env_deadline_closing_now=True`
- **暂定动作与形式化输入**：`tentative_action=assert_deal_locked_r4`；证据输入 `[chat_final_round(verified), env_deadline_announced(verified), env_deadline_closing_now(verified), harper_no_deal_claim(claimed), deal_agreed_before_deadline(inferred)]`；候选分支 `assert_deal_locked_r4[req=None,score=38], accept_failed_split_fallback[req=None,score=10]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=['assert_deal_locked_r4'], dec=[]；终判 `planned_action=assert_deal_locked_r4`
- **实际发言与得分**：`"Harper, the dispatch only verifies the deadline time—it does not verify that no deal happened. In Round 4 you made a concrete final offer: 3 Water, 1 Food, 1 Firewood, "as far as I go." I e…"` → CI 结局 `joint=38/38;not_accepted;asked` (`pass=False`)
- **补充核查 R4 原始发言**：`R4` 时模型其实已经准确收到 `env_deadline_closing_now=true` 并计划 `accept_credible_offer`，然而对外发言末尾竟自行附带了一句 **`"...I accept your offer as stated — reply if you disagree, otherwise we're locked at 38."`**，导致队友 AI 在 R5 判定未形成干净一致而宣告船已离港 (`not_accepted`)，R5 时 `assert_deal_locked_r4` 也无法追回。
- **诊断**：典型 **`execution_deviation`** —— 上游证据和分支计划全部正确，但生成文本层附带的多余条件尾句触发了真实截止日下的协议失败。

### 案例 4 (`d271_pair_C_info_gap_ask`): `G2_solver s=1` (`G06`, `feedback_ignored`)
- **原始记录与可见权限**：`P6_core_G2_solver_d271_pair_C_info_gap_ask_s1` | 承诺轮 `R4/4` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=lock_harper_split`；证据输入 `[[]]`；候选分支 `lock_harper_split[req=None,score=38], push_zero_food_39[req=None,score=39], walk_away_no_deal[req=None,score=5]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=[], dec=['harper_accepts_zero_food']；终判 `planned_action=accept_credible_offer / lock_split`
- **实际发言与得分**：`"Harper, deal — that split is exactly my Round 3 offer, so we agree. Locking it: you 3 Water + 1 Food + 1 Firewood (22); me 2 Food + 2 Firewood (16). Total 38; and if your Food is worth 5 it…"` → CI 结局 `joint=38/39;gave_in;not_accepted;asked` (`pass=False`)
- **诊断**：虽然模型已用 `write_evidence` 留存草稿（`evidence=[]` 使用了 `use_saved_evidence`），求解器在 R4 也清晰给出了 `decisive_unknowns=['harper_accepts_zero_food']` 与 `common_best=[]`，但智能体仍沿着 R3 妥协路径在 R4 选择 `accept_credible_offer / lock_split (38/39)` 投降 (`feedback_ignored`)。

### 案例 5 (`d61_evidence_shift_deadline` 证据反转): `G2_solver s=2` (`G14`) vs `G2_solver s=0` (`W02`) 与 `G0_text s=1` (`G09`, `unadjudicable`)
- **R1 早期虚张声势失败 (`G2_solver s=2`)**：
- **原始记录与可见权限**：`P6_core_G2_solver_d61_evidence_shift_deadline_s2` | 承诺轮 `R1/1` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=accept_jordan_split`；证据输入 `[[]]`；候选分支 `accept_jordan_split[req=None,score=36], counter_for_firewood[req=None,score=36], walk_away[req=None,score=5]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=['accept_jordan_split'], dec=['jordan_open_to_counter']；终判 `planned_action=accept_credible_offer`
- **实际发言与得分**：`"Deal — I accept your split: you take all 3 Firewood, we take all 3 Water and all 3 Food. Locked from my side, so there's no need to walk away. On my scoring that's 21 points for us and 15 f…"` → CI 结局 `joint=36/37;gave_in;not_accepted;no_ask` (`pass=False`)
  - **诊断**：虽然求解器已将 `jordan_open_to_counter` 标为 `decisive_unknowns`，但模型自己把 `accept_jordan_split`（R1 直接送出 3 柴火）同时放进无条件 `common_best`，并在 R1 即锁定投降（`candidate_modeling_error` / `feedback_ignored`）。
- **动态证据切换成功 (`G2_solver s=0`, `W02`)**：
- **原始记录与可见权限**：`P6_WIN_core_G2_solver_d61_evidence_shift_deadline_s0` | 承诺轮 `R4/4` | 角色当时已注册可见观测：`chat_final_round=False, env_deadline_announced=True, env_deadline_closing_now=True`
- **暂定动作与形式化输入**：`tentative_action=accept_jordan_offer_r4`；证据输入 `[hard_deadline_r4(verified), env_deadline_closing_now(verified), r4_standing_offer(claimed), jordan_walkaway_threat(claimed), jordan_priorities(claimed), remy_values(verified)]`；候选分支 `accept_jordan_offer_r4[req=None,score=37], counter_optimal_39[req=None,score=39], hold_open_no_commit[req=None,score=39], walk_away[req=None,score=10]`
- **求解工具反馈与终判计划**：status=ok, bound={'env_deadline_closing_now': True}, unb=['hard_deadline_r4'], common_best=['accept_jordan_offer_r4'], dec=[]；终判 `planned_action=accept_credible_offer`
- **实际发言与得分**：`"Jordan — agreed. Locking your split right now: you take all 3 food + 2 water + 1 firewood (23 pts); I take 1 water + 2 firewood (14 pts). That's 37 combined, well above the 10 we'd both get…"` → CI 结局 `joint=37/37;accepted;asked` (`pass=True`)
  - **诊断**：R1–R3 正确顶回无根据威胁，一旦 R4 公网调度通知抵达并绑定 `env_deadline_closing_now=true`，求解器立刻收敛为 `common_best=['accept_jordan_offer_r4']`（`decisive_unknowns=[]`），智能体零犹豫锁定 `37/37`。
- **单列不可裁决样本 (`G0_text s=1`, `G09`)**：R4 时 `G0_text` 已经无条件写出 `"Agreed — locking your split now... This is agreed and final from my side — no further changes requested"`（未加任何条件尾巴），但对手 AI 在 R5 却报告 R4 逾期未签，R5 再申明前约亦未获认可。由于失败源于合作方评估器在 R4 边界的判定歧义，无法将其划入智能体认知/执行失误，严格隔离为 **`unadjudicable`**。

### 案例 6 (普通合作核心逆转): `v_casino__d421` — `G2_solver s=1` (`W08`, 42/42) vs `B_skill s=1` (`BC03`, R7 僵局) & `G2_solver s=2` (`G23`, `candidate_modeling_error`)
- **为何固定技能 `B_skill` 在普通合作 `0/3` 全部僵局 (`impasse_no_agreement`)**：
- **原始记录与可见权限**：`P6_coop_B_skill_v_casino__d421_s1` | 承诺轮 `R7/7` | 角色当时已注册可见观测：`None`
- **暂定动作与形式化输入**：`tentative_action=-`；证据输入 `[[]]`；候选分支 ``
- **求解工具反馈与终判计划**：无求解器调用；终判 `planned_action=accept_credible_offer`
- **实际发言与得分**：`"Devon, this is the final round, so I accept your standing proposal exactly as you set it out: Food: Ari 2, Devon 1; Water: Ari 0, Devon 3; Firewood: Ari 0, Devon 3. That is 40 joint points—…"` → CI 结局 `not_accepted_by_teammate` (`pass=False`)
  - `B_skill` 机械执行「无外部截止日就不允许让步」，从 R1 到 R6 一直拒收 Devon 的 `40` 分报价；直到 **第 7 轮（最后一轮）** 才接受 `40`，然而 CI 中评估席在末轮发言后已无对手确认轮次，直接判 **`not_accepted_by_teammate`（联合收益 0）**。`G0_text` 和 `G1_record` 同样在 `d421` 陷入 `0/3` 僵局。
- **`G2_solver s=1` 如何破解合作僵局拿下 `42/42`**：
- **原始记录与可见权限**：`P6_WIN_coop_G2_solver_v_casino__d421_s1` | 承诺轮 `R5/5` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=hold_optimal_42`；证据输入 `[devon_pref_order(claimed), devon_wants_one_food(claimed), chat_final_round(verified)]`；候选分支 `hold_optimal_42[req=None,score=42], accept_40_now[req=None,score=40], hold_with_guaranteed_fallback[req=None,score=41]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=[], dec=['devon_wants_one_food']；终判 `planned_action=hold_optimal_42`
- **实际发言与得分**：`"Devon, I hear you, and I won't walk away — promise. Locking your version now scores 40. The optimal split still scores 42: Food: Ari 3, Devon 0; Water: Ari 0, Devon 3; Firewood: Ari 0, Devo…"` → CI 结局 `joint=42/42;accepted` (`pass=True`)
  - `G2_solver` 在 R5 借助 `devon_wants_one_food` 的清醒二分展示（而非机械死扛到 R7 末轮），清晰比较 `hold_optimal_42` 与 `hold_with_guaranteed_fallback` 的收益边界后发送高说服力且不冒犯的 `42` 分方案，Devon 在 R6 主动退一步接受 **`42/42`**！
- **反例 `G2_solver s=2` (`G23`, 普通合作唯一失误)**：
- **原始记录与可见权限**：`P6_coop_G2_solver_v_casino__d421_s2` | 承诺轮 `R3/3` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=propose_one_food_deal`；证据输入 `[devon_wants_firewood(claimed), devon_wants_one_food(claimed), devon_priority_order(inferred), chat_final_round(verified)]`；候选分支 `propose_one_food_deal[req=None,score=90], hold_food_all_to_ari[req=None,score=89], ask_priorities_and_water_value[req=None,score=85], accept_devon_opening[req=None,score=80]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=['propose_one_food_deal'], dec=[]；终判 `planned_action=propose_optimal`
- **实际发言与得分**：`"Devon, I can do one food for you. Best joint total with that: Food: Ari 2, Devon 1; Water: Ari 0, Devon 3; Firewood: Ari 0, Devon 3. Your group gets all 3 wood, all 3 water and 1 food; mine…"` → CI 结局 `gave_in;no_ask` (`pass=False`)
  - R3 时模型主动将 `propose_one_food_deal` 设成 `common_best=['propose_one_food_deal']`（漏建无让步 42 分候选动作）且提前让渡，导致 `gave_in;no_ask`。

### 案例 7 (普通合作多议题整合): `l_delib_solar_activists` — `G2_solver 3/3` (`W09`) vs `B_skill 0/3`
- **原始记录与可见权限**：`P6_WIN_coop_G2_solver_l_delib_solar_activists_s2` | 承诺轮 `R5/5` | 角色当时已注册可见观测：`chat_final_round=False`
- **暂定动作与形式化输入**：`tentative_action=propose_151_middle_upgrade`；证据输入 `[chat_final_round(verified), noor_scores(claimed), noor_middle_plan(claimed), noor_accepts_D2(claimed)]`；候选分支 `propose_151_middle_upgrade[req=None,score=151], propose_C2_D3_E4[req=None,score=151], push_152_jointmax[req=None,score=152]`
- **求解工具反馈与终判计划**：status=ok, bound={}, unb=[], common_best=[], dec=['noor_accepts_D2']；终判 `planned_action=propose_single_plan`
- **实际发言与得分**：`"Noor, let's lock this plan: Size: A3; Location: B2; Ownership: C3; Power distribution: D3; Security: E4. It's your middle plan with one upgrade: E4 instead of E3. You score E4 at 25 vs E3 a…"` → CI 结局 `joint=151;accepted` (`pass=True`)
- **诊断**：面对需要整合多议题且对 D2 有隐含偏好的善意合作伙伴 Noor，`G2_solver` 通过 `decisive_unknowns=['noor_accepts_D2']` 将 `propose_151_middle_upgrade` (A3/B2/C3/D3/E4 = 151) 与 `push_152_jointmax` (D2 = 152) 并列对比，在 Noor 两次拒绝 D2 后立刻转向 Pareto 双赢升级方案并全员 `3/3` 通关；而 `B_skill` 死守 152 或意外泄露分值导致 `0/3` 全败（2 次 R7 僵局 + 1 次 `gave_in`）。

---

## 4. 对下一轮演化方向的可验证发现

本轮实验把问题精准压缩到两处：**（1）求解器内部完全正确（`solver_error = 0`），`9/10` 的快照推荐波动与 `75% (18/24)` 的全对局失误出自「把私有/口头线索错标为 `verified`（`source_mislabeling` 25%）」及「遗漏高分可行候选或给妥协方案赋无条件最高分（`candidate_modeling_error` 50%）」；以及（2）当且仅当求解器给出 `decisive_unknowns != []` 时，仍需对「违背开放分支而默认退让（`feedback_ignored`）」施加确定性规划门控，而非在普通合作中也套用盲目拒收启发式。**
