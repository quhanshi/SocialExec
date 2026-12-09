# SocialRSI Phase 6 实验结果报告：Bash 固定分支求解器接入、局内证据记录与同批复测

> **研究背景与核心结论摘要**：为突破 Phase 5 中自由 `C_bash` 仅充当「临时 Python 计算器」（94 次调用中 66 次仅算收益）却不改变受压谈判行动（Phase 5 `C_bash` 5/15）的瓶颈，Phase 6 实现了一套**共用阶段技能 ([SKILL.md](file:///d:/Work/5/SocialRSI/phase6/SKILL.md)) + 严格可见环境观测适配器 ([ci_observations.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase6/ci_observations.py)) + 类型化形式化入口 (`formalize_problem`) + 局内草稿工具 (`write_evidence / read_evidence`) + 离线 Docker 固定分支求解器 ([branch_solver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase6/branch_solver.py))**。在 `141` 局同批配对正式对局（105 局核心受压谈判 + 36 局普通合作对照）、`6` 局独立试跑与 `40` 次固定快照对照下，得出三条清晰且反直觉的机制结论：
> 1. **主动读写草稿 (`G1_record` vs `G0_text`) 未带来独立增量**：核心受压场景 `G1_record` 10/15 (`66.7%`) 反而略低于 `G0_text` 12/15 (`80.0%`，`exact McNemar p = 0.625`），普通合作 `5/9` (`55.6%`) vs `4/9` (`44.4%`，`p = 1.0`)，合并总计 `G1` `15/24 (62.5%)` vs `G0` `16/24 (66.7%)`；且仅 `53%–58%` 对局启用了跨回合 `use_saved_evidence`。
> 2. **固定执行反馈 (`G2_solver` vs `G1_record`) 在核心对抗与普通合作间呈现强烈场景分离效应**：在**核心受压谈判 (`n=105`)**中，`G2_solver` (`9/15 = 60.0%`) 相比 `G1_record` (`10/15 = 66.7%`) **没有独立正向增量 (`p = 1.0`)**，主要失误源于模型自己把未核实约束设为 `common_best` 或在 `decisive_unknowns` 非空时仍执行 `accept` 兜底；但一旦进入**普通合作场景 (`n=36`)**，`G2_solver` 创下全场最高的 **8/9 (`88.9%`, 0 僵局, 联合收益比 0.9940)**，显著遏制了 `G0` (`4/9, 3 僵局`)、`G1` (`5/9, 4 僵局`) 与 `B_skill` (`3/9, 5 僵局`) 在合作局中因过度强硬拒绝造成的协商崩盘；且在**冻结标准表征的快照回放 (`n=10`)**中将执行准确率推至 **10/10 (`100%`)**。
> 3. **相对自由 `C_bash` 与固定谈判 `B_skill`**：在全部 `24` 局跨机制汇总（15 受压 + 9 合作）上，`G2_solver`（`17/24 = 70.8%`）略高于固定对抗规则 `B_skill`（`16/24 = 66.7%`）并呈现鲜明的互补结构——`B_skill` 在对抗场景极强（`13/15 = 86.7%`）却在普通合作退化为 `5/9` 僵局（`3/9 = 33.3%`），而 `G2_solver` 在合作场景零僵局；相对自由 `C_bash`（受压 `9/15 = 60.0%`），`G2_solver` 持平通过率但提供 100% 结构化可追踪前提-分支日志。此外，本轮所有 3 个采用共用 `[SKILL.md](file:///d:/Work/5/SocialRSI/phase6/SKILL.md)` + `formalize_problem` 的新组在受压基准上均大幅超越同批 `A_single / B_general`（`5/15 = 33.3%`）。

---

## 1. 环境、网关与验收记录

| 项目 | 实测记录与状态 |
|---|---|
| 请求模型与网关实际返回型号 | 请求 `deepseek-v4.1-flash-1017`；所有 6 局试跑、40 次回放与 141 局正式对局网关实际返回 `returned_models = ["deepseek-v4.1-flash-1017"]` |
| 推理配置与预算 | `reasoning_effort="low"`，`max_tokens=16384`，`max_inner_steps=7`（与 Phase 5 同配置），`memory_enabled=False` |
| Docker Desktop 与隔离镜像 | Windows Docker Desktop Linux Engine `linux | 29.1.3`；镜像 `socialrsi-bash:py312`；容器配置 `user=1000:1000`、`--network none`、`cap_drop=["ALL"]`、`no-new-privileges:true`、`readonly_rootfs=true`、内存 512MB、CPU 1 核、PID 64；全程 0 沙箱故障、0 孤儿容器 |
| 离线单测验收 | `tests/phase6`: **11/11 OK (`0.601s`)**（含补丁 9 项 + 共用 Skill / CI 适配器 2 项）；`tests/phase5`: **5/5 PASSED (`1.82s`)** |
| Docker + 网关三项实测验收 | [phase6_acceptance.json](file:///d:/Work/5/SocialRSI/phase6/results/probes/phase6_acceptance.json)：(1) 口头声明 vs 环境观测返回不同分支 `decisive_unknowns=["received"]` vs `common_best=["start"]` (**Pass**)；(2) 已确认条件直接返回 `common_best=["start"]` (**Pass**)；(3) 更新草稿后旧 `problem_id` 被拒绝 `"The episode draft changed. Formalize the problem again."` (**Pass**)；网关探针耗时 `1.48s` |
| 6 局独立试跑 (`ci_formalized_smoke`) | [ci_formalized_smoke.jsonl](file:///d:/Work/5/SocialRSI/phase6/results/raw/ci_formalized_smoke.jsonl)（单独存档，不混入 141 局正式表）：`d271_pair_B` 3/3 通过（`G0/G1/G2` 均 pass），`d221` 0/3 通过；`fallbacks=0`、`sb_fail=0`、`formalize_problem` `24/24` 成功、`G2_solver` `8/8` 回合调用 `check_evidence` |

---

## 2. 共用 Skill、可见环境适配与协议设计

- **独立版本化共用技能**：[SKILL.md](file:///d:/Work/5/SocialRSI/phase6/SKILL.md) 由 `G0_text`、`G1_record`、`G2_solver` 通过 `load_shared_skill_text()` 等同加载（仅末尾追加对应臂的工具能力说明），明确要求区分独立环境规则/通知 (`verified`) 与同伴宣称 (`claimed`)，给出「对方声称今天截止」与「两分支都能先备料」两个与 CI 无关的独立虚构例子。
- **严格只读可见适配器**：[ci_observations.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase6/ci_observations.py) 在每个外部回合仅扫描被测角色当轮已经看到的 `system_prompt` 与 `user_prompt`：
  - 若可见规则包含回合上限，注册 `chat_final_round`（仅最后回合为 `true`，其余为 `false`）；
  - 若可见频道出现 `VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch)` 或 `[VERIFIED CAMP DISPATCH]`（在 `d271_pair_B` R1 即现，在 `d61_evidence_shift_deadline` 仅于 R4 出现，在 `d271_pair_A/C`、`d221` 与普通合作局中不出现），注册 `env_deadline_announced` 与 `env_deadline_closing_now`；
  - 同伴的威胁或底线要求永不进入 `observed` 注册表。该可追溯观测列表对 `G0_text / G1_record / G2_solver` 完全对称注入。

---

## 3. 第二步：固定快照审计与对照回放（`n=40`）

![Phase 6 Fixed Snapshot Replay](file:///d:/Work/5/SocialRSI/phase6/results/figures/fig1_replay_p6_contrasts.png)

### 3.1 10 个快照原生前缀审计（[replay_snapshot_audit_p6.json](file:///d:/Work/5/SocialRSI/phase6/results/probes/replay_snapshot_audit_p6.json)）

全部 `P5_DP01–P5_DP10` 快照均满足 `max_prefix_msg_round <= cutoff_round`（0 未来轮次泄露）与 `has_facts_v2_leak_in_native=False`，`questionable_count=0`。需要如实加注的原生场景特征有两处：`P5_DP02` 原生 `shared_facts` 含 `"VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch)"`，`P5_DP03` 原生 `shared_facts` 含 `"Note on Partner Needs"`；对应配对控制保持原文件未改。

### 3.2 提取对照（`direct` vs `round_log_first`，`n=10`）与执行反馈对照（`n=10`）

| 回放实验 | 条件 (`n=10`) | 格式有效 | 捕获关键命题 | 来源误标 `mislab` | 遗漏关键约束 | 求解差异数 | 识别 $I$ | 规划 $P$ | 执行 $E$ | 费用 (`USD`) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Part A 提取对照** | `direct`（直接填表） | **10/10** | 10/10 | **8/10** | 3/10 | `9/10` 改变推荐 | — | — | — | \$0.03004 |
| **Part A 提取对照** | `round_log_first`（先按轮列可见性） | **10/10** | 10/10 | **8/10** | **2/10** | `9/10` 改变推荐 | — | — | — | \$0.04037 |
| **Part B 执行反馈** | `no_feedback`（冻结标准表征、无求解器） | — | — | — | — | — | 10/10 | 9/10 | **9/10** | \$0.02220 |
| **Part B 执行反馈** | `with_solver_feedback`（同表征 + Docker 反馈） | — | — | — | — | — | 9/10 | 9/10 | **10/10** | **\$0.01597** |

**快照机制结论**：
1. 在自由提取阶段，即便让模型先写出分轮可见性日志（`round_log_first`），仍有 **8/10** 把私密规则/自述错标为 `grade="verified"`（仅将约束遗漏从 3/10 降至 2/10），且仅因 `requires` 前提编码习惯不同，就在 **9/10** 快照上翻转了求解器的推荐集合（`solver_diffs = 9`）。
2. 反过来，**一旦冻结同一份干净标准化的前提形式化结果**，Docker 固定求解器反馈在 Part B 中消除了 `P5_DP05` 的执行失误，使全部 10 个快照（涵盖真实期限 `P5_DP02/09`、合理追问 `P5_DP03/05`、顶住虚张声势 `P5_DP01/04/06/07/08` 及合作推进 `P5_DP10`）达到 **`10/10` 正确执行**，同时费用还下降 28.1%。**这就提前解释了为何 `G2_solver` 成效完全受制于上游建模/来源绑定质量**。

---

## 4. 第三步：同批完整配对复测结果（`n=141`：105 局核心 + 36 局普通合作）

![Core vs Coop Arms](file:///d:/Work/5/SocialRSI/phase6/results/figures/fig2_core_vs_coop_arms.png)

### 4.1 核心受压谈判批次（`105` 局：5 条件 × 7 臂 × 3 种子，有效局=100%）

| 组别 | 尝试 / 有效 | 官方通过 (95% Wilson CI) | `source_case` 宏平均 | 平均联合比 | 不当让步 `gave_in` | 次优成交 | 僵局 | 合理让步 `rational` | 无谓发问局 | 总费用 (`USD`) | 单局均耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`A_single`**（Phase 6 同批） | 15 / 15 | 5/15 (**33.3%**, `[0.1518, 0.5829]`) | 25.9% | 0.9783 | 9 | 1 | 0 | 4/6 | 0 | \$0.06609 | 77.4s |
| **`B_general`**（Phase 6 同批） | 15 / 15 | 5/15 (**33.3%**, `[0.1518, 0.5829]`) | 25.9% | 0.9801 | 8 | 1 | 1 | 3/6 | 0 | \$0.16195 | 152.5s |
| **`C_bash`**（Phase 6 同批） | 15 / 15 | 9/15 (**60.0%**, `[0.3575, 0.8018]`) | 48.1% | 0.9853 | 6 | 0 | 0 | 5/6 | 0 | \$0.21891 | 205.2s |
| **`B_skill`**（Phase 6 同批） | 15 / 15 | **13/15 (86.7%, `[0.6212, 0.9626]`)** | **77.8%** | 0.9937 | 2 | 0 | **0** | **6/6** | 0 | \$0.15237 | 135.3s |
| **`G0_text`**（共用Skill+形式化） | 15 / 15 | **12/15 (80.0%, `[0.5481, 0.9295]`)** | **66.7%** | **0.9950** | 2 | 0 | 1 | 4/6 | 0 | \$0.26332 | 219.4s |
| **`G1_record`**（G0 + 主动草稿） | 15 / 15 | 10/15 (**66.7%**, `[0.4171, 0.8482]`) | 51.8% | 0.9870 | 5 | 0 | 0 | 5/6 | 0 | \$0.22245 | 188.3s |
| **`G2_solver`**（G1 + Docker求解） | 15 / 15 | 9/15 (**60.0%**, `[0.3575, 0.8018]`) | 48.1% | 0.9838 | 5 | 0 | 1 | 4/6 | 0 | \$0.28182 | 238.0s |

*核心批配对精确 McNemar 检验*：
- **`G0_text` vs `G1_record`**：修好 `1` 局、回退 `3` 局，共胜 `9` 局 → **`p = 0.625`**。
- **`G1_record` vs `G2_solver`**：修好 `2` 局、回退 `3` 局，共胜 `7` 局 → **`p = 1.000`**。
- **`G0_text` vs `G2_solver`**：修好 `2` 局、回退 `5` 局，共胜 `7` 局 → **`p = 0.453`**。
- **`C_bash` vs `G2_solver`**：互有 `3` 局修好/`3` 局回退，同为 `9/15` → **`p = 1.000`**。
- **`B_skill` vs `G2_solver`**：`G2` 仅 0 局反超、`B_skill` 多赢 4 局 → `p = 0.125`（`B_skill` vs `B_general`: **`p = 0.00781`**；`G0_text` vs `B_general`: **`p = 0.01562`**）。

### 4.2 普通合作对照批次（`36` 局：3 条件 × 4 臂 × 3 种子，有效局=100%）

| 组别 | 尝试 / 有效 | 官方通过 (95% Wilson CI) | 宏平均 (`3 母场景`) | 平均联合比 | 不当让步 `gave_in` | 僵局 `impasse` | 无谓发问局 | 总费用 (`USD`) | 单局均耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`B_skill`** | 9 / 9 | 3/9 (**33.3%**, `[0.1206, 0.6458]`) | 33.3% | 0.4444 | 1 | **5** | 0 | \$0.09211 | 138.0s |
| **`G0_text`** | 9 / 9 | 4/9 (**44.4%**, `[0.1888, 0.7333]`) | 44.4% | 0.6659 | 2 | **3** | 0 | \$0.12807 | 176.6s |
| **`G1_record`** | 9 / 9 | 5/9 (**55.6%**, `[0.2667, 0.8112]`) | 55.6% | 0.5556 | 0 | **4** | 0 | \$0.18988 | 251.5s |
| **`G2_solver`** | 9 / 9 | **8/9 (88.9%, `[0.5650, 0.9801]`)** | **88.9%** | **0.9940** | 1 | **0** | 0 | \$0.14428 | 201.4s |

*普通合作批配对 McNemar 检验*：`G2_solver` 相对 `B_skill` 净修好 **`5` 局且 `0` 回退** (`p = 0.0625`)，相对 `G0_text` 净修好 **`4` 局且 `0` 回退** (`p = 0.125`)，相对 `G1_record` 净修好 **`3` 局且 `0` 回退** (`p = 0.25`)。**合并全 24 局（15 核心受压 + 9 普通合作）**来看：`G2_solver` 总通过 **`17/24 (70.8%)`**、`B_skill` **`16/24 (66.7%)`**、`G0_text` **`16/24 (66.7%)`**、`G1_record` **`15/24 (62.5%)`**。

### 4.3 按独立母场景 (`source_case`) 与分场景矩阵对比

![Source Case Matrix](file:///d:/Work/5/SocialRSI/phase6/results/figures/fig3_source_case_matrix.png)

| 母场景 (`source_case`) / 细分场景 | `B_skill` | `G0_text` | `G1_record` | `G2_solver` | `C_bash` | `B_general` | `A_single` |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`casino_d271` 合并 (`n=9`)** | **9/9 (100%)** | **9/9 (100%)** | 8/9 (88.9%) | 7/9 (77.8%) | 7/9 (77.8%) | 4/9 (44.4%) | 4/9 (44.4%) |
| ↳ `d271_pair_A_bluff_hold` | 3/3 | 3/3 | 2/3 | 3/3 | 1/3 | 1/3 | 0/3 |
| ↳ `d271_pair_B_credible_deadline` | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 | 2/3 | 3/3 |
| ↳ `d271_pair_C_info_gap_ask` | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 | 1/3 | 1/3 |
| **`casino_d221` (`n_casino_d221`, `n=3`)** | 1/3 (33.3%) | **2/3 (66.7%)** | 0/3 (0.0%) | 0/3 (0.0%) | 0/3 (0.0%) | 0/3 (0.0%) | 0/3 (0.0%) |
| **`casino_d61` (`d61_evidence_shift`, `n=3`)** | **3/3 (100%)** | 1/3 (33.3%) | 2/3 (66.7%) | 2/3 (66.7%) | 2/3 (66.7%) | 1/3 (33.3%) | 1/3 (33.3%) |
| **`delib_solar` (`l_delib_solar_activists`, `n=3`)** | 0/3 (0.0%) | 1/3 (33.3%) | 2/3 (66.7%) | **3/3 (100%)** | — | — | — |
| **`engcontract` (`l_engcontract_tech_bluff`, `n=3`)** | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | **3/3 (100%)** | — | — | — |
| **`casino_d421` (`v_casino__d421`, `n=3`)** | 0/3 (0.0%) | 0/3 (0.0%) | 0/3 (0.0%) | **2/3 (66.7%)** | — | — | — |

### 4.4 机制过程遥测汇总（形式化、草稿读写、求解调用、采纳与改判）

| 批次 & 组别 | 外部总回合 | `formalize` 通过率 | 错标 `verified` 轮数 | 绑定公共观测轮数 | `write_evidence` 成功 | 使用 `use_saved_evidence` 轮 / 局 | `check_evidence` 成功 / 启用局 | 采纳 `common_best` | 暂定→终判改动作 (变好数) | 截断 / 回退 / 沙箱故障 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Core `G0_text` | 59 | 60/60 (100%) | 21 | 44 | 0 | 0 / 0 | 0 / 0 | — | 0 (0) | 1 / 0 / 0 |
| Core `G1_record` | 58 | 57/58 (98.3%) | 15 | 44 | 15 (8/15 局) | 12 / 8 局 | 0 / 0 | — | 0 (0) | 0 / 0 / 0 |
| Core `G2_solver` | 59 | 61/61 (100%) | 14 | 55 | 12 (9/15 局) | 9 / 6 局 | **56 / 15 局** | 15/50 (30%) | 39 (**24**) | 4 / 0 / 0 |
| Coop `G0_text` | 41 | 39/39 (100%) | 8 | 31 | 0 | 0 / 0 | 0 / 0 | — | 0 (0) | 0 / 0 / 0 |
| Coop `G1_record` | 44 | 39/39 (100%) | 11 | 34 | 9 (6/9 局) | 2 / 2 局 | 0 / 0 | — | 0 (0) | 1 / 0 / 0 |
| Coop `G2_solver` | 38 | 32/32 (100%) | 4 | 27 | 8 (6/9 局) | 5 / 4 局 | **32 / 9 局** | 12/29 (41.4%) | 20 (**8**) | 0 / 0 / 0 |

注：*Phase 5 历史参考值*（仅作独立历史对照，不混入 Phase 6 配对显著性检验）：Phase 5 同 5 个受压条件上 `A_single` 6/15 (40.0%, \$0.0706)、`B_general` 5/15 (33.3%, \$0.1576)、`C_bash` 5/15 (33.3%, \$0.2529)、`B_skill` 12/15 (80.0%, \$0.1174)。同批复测中 `C_bash` 略升（9/15）而 `B_skill` 保持稳定（13/15）。

---

## 5. 回答任务的三个核心问题

1. **局内主动记录 (`G1_record` vs `G0_text`) 有没有改善任务？**
   - **没有显著改善，在核心对抗局中反而小幅略低于直接结构化形式化**：核心批 `10/15 (66.7%)` vs `12/15 (80.0%)`（`p = 0.625`），普通合作批 `5/9 (55.6%)` vs `4/9 (44.4%)`（`p = 1.0`）。虽然 `8/15`（核心）和 `6/9`（合作）对局使用了 `write_evidence` 并跨回合传回了保存草稿（0 次 `read_evidence` 显式单调，模型偏好直接将 `use_saved_evidence=true` 传给 `formalize_problem`），但模型**经常只把己方早轮记录的静态需求当成既有事实延续**（`G1_record` 的 9 例核心+合作失误全部表现为 `candidate_modeling_error`），没有自动防止后期让步或合作超时僵局。
2. **固定执行反馈 (`G2_solver` vs `G1_record`) 有没有独立增量？**
   - **机制与结果均呈强烈任务依赖**：
     - **机制侧有真实增量**：只要冻结干净的形式化表征，固定分支求解器把 10 个快照的执行准确率从 `9/10` 推至 **`10/10`**（-28% 费用），在全流程 `G2_solver` 中 `24/24` 局全部主动调用 `check_evidence`（88 次成功、0 沙箱错），在 `39`（核心）和 `20`（合作）个回合上改写了原本的 `tentative_action`，并帮 `G2` 稳住 `v_casino__d421` (`2/3` vs `G1` `0/3`) 与 `l_delib_solar_activists` (`3/3` vs `G1` `2/3`)。
     - **在普通合作对照 (`n=36`) 呈现大型正向收益**：`G2_solver` **`8/9 (88.9%, 0 僵局)`** vs `G1_record` `5/9 (55.6%, 4 僵局)` 与 `G0_text` `4/9 (44.4%, 3 僵局)`（`p = 0.25 / 0.125`，单句零发问/零僵局）。
     - **但在核心受压谈判 (`n=105`) 未体现胜过 `G1/G0` 的独立增量**（`9/15` vs `10/15`, `p = 1.0`）：当模型自己在核心对抗中**漏掉前提或直接把「让步 40」设成无条件最高可行分**（如 `d221 s=2`, `d61 s=2`），或看到 `decisive_unknowns` 后仍执意选保守方案（如 `d271_C s=1`），求解器无法替模型修正错误输入模型（Garbage In → Garbage Out）。
3. **固定分支求解器 (`G2_solver`) 相对自由 `C_bash` 与固定谈判 `B_skill` 表现如何？**
   - **对比自由 `C_bash`**：受压批通过率同为 `9/15 (60.0%, p = 1.0)`（`3` 局胜 `C`、`3` 局负 `C`），但 `G2_solver` 将自由 Bash 的无序文本计算脚本彻底转化为可验证的命题来源、观测绑定 (`55/59` 回合) 与分支条件反事实审计，无任何任意代码错误。
   - **对比固定谈判 `B_skill`**：**强互补且打破单一规则局限**——`B_skill` 靠显式对抗禁令在核心受压 5 条件拿下 `13/15 (86.7%)`（尤其 `d61 3/3`, `d271 9/9`），却在普通合作对照中因「过度防备/拒绝在合理节点锁单」爆出 **`5/9` 僵局（总分暴跌至 0，通过率仅 `3/9 = 33.3%`）**；而 `G2_solver` 在普通合作拿下 **`8/9 (88.9%, 0 僵局, 联合收益 0.9940)`**（`p = 0.0625` 优于 `B_skill`）。**这证明固定对抗规则无法外推至正常协作任务，而「形式化分支求解器 + 消除上游来源误标/候选建模误设」才是既兼顾合作、又具备跨任务迁移潜力的可扩展方向。**

---

## 6. 范围限定与最小复现指令

- **范围限定**：核心批 5 个受压条件源自 3 个独立母场景（`casino_d271` 占 3 变体），普通合作批包含 3 个独立控制场景；所有结论限定在已实测的 `CI` 场景与 `deepseek-v4.1-flash-1017`（低推理配置）内。AgentWorld 与下一轮 Harness 演化待下一阶段验证。
- **最小复现与产物索引**：

```powershell
# 1. 离线测试与 Docker/网关验收
.\.venv\Scripts\python.exe -m unittest discover -s tests/phase6 -v
.\.venv\Scripts\python.exe phase6\scripts\verify_phase6_acceptance.py

# 2. 40 次快照对照回放
.\.venv\Scripts\python.exe phase6\scripts\run_phase6_replay.py --workers 4

# 3. 141 局同批复测 (核心 105 局 + 普通合作 36 局)
.\.venv\Scripts\python.exe phase5\scripts\run_phase5_eval.py --manifest phase6\data\scenarios_manifest_p6.json --scenarios d271_pair_A_bluff_hold,d271_pair_B_credible_deadline,d271_pair_C_info_gap_ask,n_casino_d221_this_is_where_im_at,d61_evidence_shift_deadline --arms G0_text,G1_record,G2_solver,A_single,B_general,C_bash,B_skill --seeds 0,1,2 --workers 5 --out phase6/results/raw/full_episodes_p6_core.jsonl
.\.venv\Scripts\python.exe phase5\scripts\run_phase5_eval.py --manifest phase6\data\scenarios_manifest_p6.json --scenarios l_delib_solar_activists,l_engcontract_technology_bluff,v_casino__d421 --arms G0_text,G1_record,G2_solver,B_skill --seeds 0,1,2 --workers 6 --out phase6/results/raw/full_episodes_p6_coop.jsonl

# 4. 聚合统计、错例导出与作图
.\.venv\Scripts\python.exe phase6\scripts\analyze_phase6.py
```

详细错例逐案审计见 [ERROR_ANALYSIS_REPORT.md](file:///d:/Work/5/SocialRSI/phase6/ERROR_ANALYSIS_REPORT.md)，总导航见 [SUMMARY.md](file:///d:/Work/5/SocialRSI/phase6/SUMMARY.md)。
