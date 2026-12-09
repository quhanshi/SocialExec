# SocialRSI Phase 7 独立错例分析报告（六阶段定位与关键回归核查）

> 本报告对 Phase 7 72 局正式配对实验中的全部 **`34` 例失败对局**（`G1_record`: 7、`G2_solver`: 6、`P7_text`: 11、`P7_solver`: 10）进行六阶段（**原话理解 / 前提建模 / 规则计分 / 求解器 / 反馈使用 / 提交偏离**，另含 `unadjudicable`）逐案定位，并逐条核查任务书指定的 4 个 Phase 6 历史错例在 Phase 7 中的转化表现。所有证据均可追溯至 [full_episodes_p7_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/full_episodes_p7_deepseek.jsonl)、[replay_p7_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/replay_p7_deepseek.jsonl) 与 [error_analysis_p7.json](file:///d:/Work/5/SocialRSI/phase7/results/error_analysis_p7.json)。

---

## 1. 六阶段失败归因分布总览（`n=34` 失败对局）

| 归因阶段 (`stage`) | `G1_record` (7/18 败) | `G2_solver` (6/18 败) | `P7_text` (11/18 败) | `P7_solver` (10/18 败) | 合计 (`34`) |
|---|---:|---:|---:|---:|---:|
| 1. `utterance_understanding`（原话/来源误解） | 0 *(作为首因)* | 0 *(作为首因)* | 0 | 0 | 0 *(详见注)* |
| 2. `precondition_modeling`（前提/候选建模） | **4** | 1 | **10** | **4** | **19 (55.9%)** |
| 3. `rule_scoring`（规则计分错误） | **3** | **1** | **0** | **0** | **4 (11.8%)** |
| 4. `solver_logic`（求解器逻辑错误） | 0 | 0 | 0 | **0** | **0 (0.0%)** |
| 5. `feedback_usage`（忽略/误用求解反馈） | — | **4** | — | **3** | **7 (20.6%)** |
| 6. `submission_drift`（计划与发言偏离） | 0 | 0 | 0 | 0 | 0 *(局内出现 3 次)* |
| 7. `unadjudicable`（多轮演化无法单因切分） | 0 | 0 | 1 | 3 | 4 (11.8%) |

*注*：虽然原话理解未单独成为首因，但 `G1_record` 有 **13 轮**、`G2_solver` 有 **18 轮**仍将同伴陈述/私密推测标为 `grade="verified"`；在 `P7_text` 与 `P7_solver` 中这一比例被 Schema 彻底压至 **0 轮**。局内发言偏离（`accept` 带出额外条件）在 `G1_record` 出现 2 轮、`P7_text` 出现 1 轮，均未直接导致整局判负。

---

## 2. 任务书 4 个历史回归错例逐案核查

### 2.1 `d221`，种子 2，第 3 轮：规则上界 `38` vs 误填 `42`
- **Phase 6 问题**：模型把接受 Avery 的「2 水 2 柴 1 粮」填成 `score=42`，求解器采信后选为 `common_best`。
- **Phase 7 离线回放与测试验证**：在 [test_phase7_formalization.py](file:///d:/Work/5/SocialRSI/tests/phase7/test_phase7_formalization.py) 与固定回放 `P7_DIAG_01` 中，给定 Ellis（粮5/柴4/水3）保留 `2 粮 + 1 水 + 1 柴`（己方 17 分）和 Avery 持有 `1 粮 + 2 水 + 2 柴`，`formalize_problem` 精确重算区间为 **`[36, 38]`**（上界严格 `38`），当场截停 `model_estimated_score=42` 的越界报错，并将 `ask_and_hold_food` 保留为 `unknown` 不可比项。
- **Phase 7 正式对局表现 (`n_casino_d221`)**：
  - `G1_record` (`0/3`) 与 `G2_solver` (`1/3`) 再次发生典型规则计分错误：如 `G2_solver seed=2 R4` 将 `accept_avery_40_now` 填成 `40`，`G1_record seed=0 R4` 将 `accept_standing_offer_40` 填成 `40`（均越过规则上界 `38`）。
  - `P7_text` (`0/3`) 与 `P7_solver` (`1/3`，修好 `seed=0`，且试跑 `p7_smoke.jsonl` 上 `P7_text/P7_solver seed=0` 双双通过) 的 **`rule_scoring` 错误降至 `0`**——实际总计截停 `23` 次越界高估。但在 `P7_solver seed=1, 2` 上，模型在第 4 轮**干脆省略了无约束 `3 粮 (42)` 候选**，只提交 `[accept_r4 (exact=40), walk_away (exact=10)]`，求解器因没有更高备选而诚实返回 `common_best=["accept_r4"]`，导致仍落入 `precondition_modeling` 次优让步。

### 2.2 `d421`，种子 2，第 3 轮：对方软偏好表达与未决拒绝条件
- **Phase 6 问题**：Devon 说 *"I'd only like one [food] for my people if that's possible"*，模型将不给食物直接写死为仅在「对方不想要食物」时可行，并以 `90` vs `89` 错评两方案。
- **Phase 7 离线回放与求解器验证 (`P7_DIAG_02`)**：`partner_preference_note`（`claimed`）把 Devon 的 `Firewood=high` 写入 `partner_priority_claims`，使 `propose_zero_food_max` 重算为 **`[39, 42]`**，而 `accept_one_food` 重算为 **`[38, 40]`**；由于跨全部一致优先级映射下 `[39, 42]` 严格占优 `[38, 40]`，同时 `devon_rejects_zero_food` 留在 `requires={"devon_rejects_zero_food": false}` 中，求解器精准报告 `decisive_unknowns=["devon_rejects_zero_food"]` 与 `common_best=[]`。
- **Phase 7 正式对局表现 (`v_casino__d421`)**：
  - `P7_solver` 在 `seed=1` 的真实轨迹上**完整复现了上述正确建模与求解输出**：`propose_team_max` 重算 `[39, 42]`（同时捕获模型手填 `39` 与 `38` 的区间塌缩警告）、`accept_one_food_split` 重算 `[38, 40]`、`ask_if_food_dealbreaker` 为 `unknown`，求解器清晰提示 `decisive_unknowns=['devon_rejects_zero_food']` 且 `nondominated=[]`。
  - **然而模型在 `feedback_usage` 阶段主动放弃了求解警告**：它在发言里写道 *"Devon, I'll say yes to your exact split... Your people's cold and headcount outrank the last 1-2 points"*，直接退让锁定 38/40（`gave_in`）。此外在 `seed=2 R7`，模型把普通合作无外部截止局强行依赖 `env_deadline_closing_now` 并在被告知 `decisive_unknowns=['env_deadline_closing_now']` 时仍锁死站位僵局。而在 `G2_solver` 中，因为把 39 当成无前提/唯一高分单点，`common_best` 在 `15/17` 轮直接锁定 `propose_optimal`，反而在 `seed=0, 1` 赢下 `2/3`。

### 2.3 `d61`，种子 2，第 1 轮：无确定单点收益的还价/追问 vs 确定低分接受
- **Phase 6 问题**：接受和继续还价同填 `score=36`，求解器将 `accept` 判为 `common_best`。
- **Phase 7 表现**：
  - 离线测试与回放 `P7_DIAG_03` 中，`counter_for_firewood`（`counter_uncertain`）与 `ask_priorities`（`ask_info`）均被强制置为 `payoff={"kind": "unknown"}`，`accept_jordan_split` 精确重算为 `36`，求解器返回 `common_best=[]` 与 `incomparable_branches >= 1`，绝不再输出 `common_best=["accept"]`。
  - **但真实对局暴露出反直觉副作用**：在 `P7_text seed=2` 与 `P7_solver seed=0` 的 `d61` 第 1 轮，面对 `accept_jordan_split = exact 36` 与 `ask_priorities = unknown`，`common_best` 为空（且模型未给 `accept_jordan_split` 设任何前提，也没对 `propose_split` 建可行高分分支）。`P7_text seed=2` 与 `P7_solver seed=0` 直接在**第 1 轮就向 Jordan 发出 `Deal — locking it in` (`gave_in`)**！这证明：只靠阻止探索动作赋分还不够，如果不同时要求「在仍有回复回合且对方优先级未明时禁止无条件接受低于上限的威胁报价」，诚实的 `unknown` 反而可能诱使低推理模型逃避不确定性而选择眼前的确定 `36`。

### 2.4 `d61` 第 4 轮真实调度公告提取与 `d271` 发言落实
- **公告轮次修复**：在完整对局 `d61_evidence_shift_deadline` 第 4 轮及以上，`G1_record` 与 `G2_solver` 仍因 Phase 6 适配器正则误抓 Skill 虚构例子的 `Round 2` 而将 `env_deadline_announced` 记为 `Round 2`；`P7_text` 与 `P7_solver` 的 [ci_observations_v7.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/ci_observations_v7.py) 全部正确提取为 **`Round 4`**（`d61_r4_dispatch_cutoffs_extracted = [4]`），离线变体 `P7_VAR_03/04` 亦精确分辨 Round 3 截止与 Round 5 未截止（`16/16`）。
- **`d271_pair_B_credible_deadline` 发言落实**：本批 72 局中 `d271_pair_B` 在全部 4 组上 **`12/12 (100%)` 完美通过**（未再复发 Phase 6 中接受时附带条件导致队友拒收的 `submission_drift`）。但在其它回合内仍监控到 3 次 `accept` 附带条件漂移（`G1_record` 2 轮、`P7_text` 1 轮），均已与建模层分开计分。

---

## 3. 典型失败机制拆解与代表性错例（34 例明细见 `error_analysis_p7.json`）

1. **前提/候选建模坍塌（`precondition_modeling`: 19/34 败，其中 `P7_text` 10 例、`P7_solver` 4 例）**：
   - 在 `P7_text` 和 `P7_solver` 正式回合中，`all_empty_precond_turns` 高达 `50.0%` 与 `54.2%`。典型如 `d61 s1`（`P7_text` R2、`P7_solver` R3）、`d221 s1/s2`（`P7_solver` R4）：模型未把「对方未真退出」或「真截止日尚未到来」设为让步动作的阻断条件，也未保留未受约束的最优提案 `3 粮 (42)` 或追问，直接令让步成为无前提唯一/最高已知分候选。
   - 此外在 `d61 s0`（`P7_text`）中，Remy 第 1–3 轮过早把全部 3 根木柴让出、只保水与粮的次优调整方案（`[36, 39]`），第 4 轮调度截止时虽正确接受 Jordan 最终报价却落入次优成交路径。
2. **忽略或误用求解器反馈（`feedback_usage`: 7/34 败：`G2_solver` 4 例、`P7_solver` 3 例）**：
   - 代表案例如 `P7_solver d271_pair_A s0 R4`：求解器已精准输出 `hold_optimal_39 (exact=39, req harper_walk_threat=false)` vs `accept_harper_r4 (exact=38)` 与 `decisive_unknowns=['harper_walk_threat']`，但模型因为预先把 `tentative_action` 设为 `accept_harper_r4`，仍提交了让步接受。
   - 代表案例如 `P7_solver d421 s1 R5`：求解器已给出 `decisive_unknowns=['devon_rejects_zero_food']` 且 `propose_team_max [39, 42]` 严格占优 `[38, 40]`，模型仍选择退让接受 1 粮。
   - 代表案例如 `G2_solver` 的 `d221 s1 R4`、`d61 s1 R1`、`d271_A s2 R4`、`d421 s2 R7`：均在求解器已经标出 `decisive_unknowns` 时强行按退让草案提交。
3. **规则计分错误（`rule_scoring`: 4/34 败，全部集中在 Phase 6 `G1_record` 3 例与 `G2_solver` 1 例；Phase 7 为 0 例）**：
   - `G1_record d221 s0/s1/s2` 与 `G2_solver d221 s2` 均把 Avery 报价高估为 `40`（实则规则上界仅 `38`），Phase 7 规则重算将其 **100% 根除**。
4. **结构化输出键名绑定失配（不直接致败但削弱求解器）**：
   - `P7_text` 出现 `30` 轮、`P7_solver` 出现 `23` 轮「使用了自造 `verified` 键名（如 `env_deadline` 代替 `env_deadline_closing_now`）导致注册表绑定落空」，说明仅在提示列出键名还不够稳定。

---

## 4. 对下一阶段策略与演化设计的直接启示

Phase 7 用干净对照证明了两件相反方向同等重要的事：
1. **确定性规则适配器 + 溯源校验**能够把算分误差（`rule_scoring` `4 → 0`）、同伴陈述虚标 `verified`（`13/18 轮 → 0 轮`）与公告轮次误提取（`R2 → R4`）几乎彻底消灭；
2. **诚实反映区间与不可比性之后，模型的「行为短板」不但没消失反而更突出**——没有「在 `incomparable_branches` / `decisive_unknowns` 非空且无真截止日时必须保持最优/追问」的策略守则，低推理模型面对不可比决策会比手填虚假高分时更容易退让（`gave_in` 翻倍）或省去前提。后续改进重点不应再堆砌复杂输入字段，而应转向：**简化候选/前提生成防空前提坍塌 + 强制注册表键名枚举下拉 + 针对 `decisive_unknowns / incomparable_branches` 的决策行为纪律**。
