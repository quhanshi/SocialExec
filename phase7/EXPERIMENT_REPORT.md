# SocialRSI Phase 7 实验结果报告：规则忠实形式化、溯源约束与可比/不可比分支求解

> **核心结论摘要**：Phase 7 围绕「改进 `formalize_problem` 以提升求解器输入对原始对话和任务规则的忠实度」开展实现、64 次固定快照对照与 72 局（`6 条件 × 4 臂 × 3 种子`）同批 2×2 配对实验（`deepseek-v4.1-flash-1017`，低推理配置）。实验以实测数据明确回答两个核心问题：
> 1. **输入形式化更准了吗？——分维度分化，数值与来源忠实度大幅提升，但前提完备性出现回退**：
>    - **规则计分、公告轮次与来源区分显著变准**：在 16 个固定回放快照（10 诊断与变体 + 6 未见留出样本）中，候选分数/区间准确率由 Phase 6 的 `9/16 (56.3%)`（未见集 `1/6`）提升至 **`16/16 (100%)`**；调度轮次识别从 `14/16` 提升至 **`16/16`**；将同伴自述/个人推测错标为 `grade="verified"` 由 `5/16` 降至 **`0/16`**。在 72 局完整对局中，Phase 7 工具链实机截停 **`23` 次越界单点估算**（模型仍惯性高估让步方案分数如 42，被规则重算截回 `<= 38`）、`4` 次区间塌缩与 `4` 次非数值动作赋分，彻底消除 `d61` 调度轮次错抓（由 `Round 2` 修正为 `Round 4`），并将同伴/推测错标 `verified` 从 `G1` 13 轮、`G2` 18 轮清零至 **`0` 轮**。
>    - **残余输入退化**：在严格 Schema 约束下，模型在 `P7_text`/`P7_solver` 中出现「全空前提回合率」翻倍（由 `G1` `27.0%`、`G2` `27.6%` 升至 **`50.0%` / `54.2%`**），且仍有 `30` 轮（`P7_text`）与 `23` 轮（`P7_solver`）因自造键名未能绑定公共观测注册表（`registry_key_binding_miss`）。
> 2. **可靠输入下执行求解反馈，能否改善实际行动？——冻结单步有正收益，完整交互呈零/负收益**：
>    - **冻结同一份已核对输入（回放 Part B，`n=16`）**：增加 Docker 分支求解反馈使计划正确率从 `12/16` 升至 **`15/16`**，实际提交正确率从 `13/16` 升至 **`15/16`**（净修复 `2` 例 `P7_DIAG_04` 与 `P7_HO_05`、`0` 回退，McNemar `p = 0.50`；未见集 `5/6 -> 6/6`），严格术语级改判 `7/16` vs `6/16`。
>    - **72 局完整多轮对局（2×2 配对）**：在同一 Phase 7 改进输入下开放求解器（**C `P7_text` vs D `P7_solver`**）仅带来 **`+1` 局非显著净增量**（`7/18 = 38.9%` → `8/18 = 44.4%`，`2` 修 `1` 退，`p = 1.0`，平均联合收益比 `0.8183 → 0.9266`）。更关键的是，**输入形式化改进的主效应（A→C 与 B→D）反而表现为通过率下降**（`G1 11/18 = 61.1% → P7_text 7/18 = 38.9%`；`G2 12/18 = 66.7% → P7_solver 8/18 = 44.4%`，均 `1` 修 `5` 退，`p = 0.21875`；4 母场景宏平均 `47.2% / 61.1% → 19.5% / 33.3%`）。机制追踪表明：当区间与未知探索动作不再被虚假单点分覆盖后，`P7_solver` **`71.9%` (`41/57`)** 的求解回合转为 `incomparable_branches`（`common_best` 仅剩 `12.3%` vs `G2` `80.3%`）；面对无共同最优且前提留空的分支，模型反而在 `d61`、`d271_A` 与合作 `d421` 上更频繁地妥协锁定确定低分或忽略 `decisive_unknowns` 提示（`gave_in` 从 `3/4` 升至 `7/8`）。

---

## 1. 环境、版本、规则边界与覆盖缺口说明

| 项目 | 实测配置与记录 |
|---|---|
| 模型与推理配置 | 请求模型 `deepseek-v4.1-flash-1017`；所有 64 次回放、8 局试跑、2 局未覆盖探测与 72 局正式对局网关均实际返回 `["deepseek-v4.1-flash-1017"]`；`reasoning_effort="low"`，`max_tokens=16384`，`max_inner_steps=7` |
| Docker 沙箱与镜像 | Windows Docker Desktop Linux Engine (`linux | 29.1.3`)，镜像 `socialrsi-bash:py312`，非 root (`1000:1000`)、`--network none`、`cap_drop=["ALL"]`、`no-new-privileges:true`、`readonly_rootfs=true`、内存 512MB、CPU 1 核、PID 64；全阶段 0 沙箱故障、0 孤儿容器 |
| 版本与隔离基线 | Phase 1–6 代码与归档（`phase4` 72 行、`phase5` 60 行、`phase6` 105+36 行）原样冻结未改；Phase 7 模块位于 `src/socialrsi/phase7/` 与 `phase7/` |
| 实机 Docker + 网关验收 | [phase7_acceptance.json](file:///d:/Work/5/SocialRSI/phase7/results/probes/phase7_acceptance.json)：4/4 真实离线容器求解验收全通过（`all_passed=true`），网关延迟 `2.187s` |
| 离线回归与单测 | `pytest tests/phase5 tests/phase6 tests/phase7 -v` → **24/24 通过**（含 Phase 7 新增 8 项回归/变体/溯源/未覆盖领域测试） |

### 1.1 固化的公开规则、来源与未覆盖领域探测
- **固化范围（仅限通用公开规则，零场景特判）**：
  - [domain_adapter.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/domain_adapter.py) 仅解析可见提示中的通用整数包裹分配清单、公开权重阶梯（`worth N, M or K points`）、己方私有权重与公开退出兜底（`walkaway_joint`），校验己方/对方分配总和守恒并枚举一致优先级排列计算 `own_score`、`public_rule_bounds`、`claimed_bounds` 与 `profile_scores`。不包含任何场景 ID、角色名、固定话术或隐藏偏好。
  - [ci_observations_v7.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/ci_observations_v7.py) 在剥离 Skill 文本后，仅从原生公开规则与可信调度发言人行提取 `chat_final_round`、`env_deadline_announced` 与 `env_deadline_closing_now`，并保留 `source_channel`、`source_speaker`、`observed_round` 与 `source_quote`。
- **新领域接入需求与未覆盖领域实测（`p7_unsupported_domain_probe.jsonl`）**：
  - 接入新任务族（如多议题离散组合表 `l_delib_solar_activists` 或连续/线性成本合同 `l_engcontract_technology_bluff`）需新增对应公开效用函数解析器与合法方案结构检查器；现有适配器自动识别其缺少 `additive_whole_item_inventory` 等要素并返回 `coverage_status="unsupported"` 与明确 `missing_capabilities`，让求解器保留 `payoff={"kind": "unknown", "reason": "unsupported_domain"}` 并回退文本判断。
  - 2 局单独探针 [p7_unsupported_domain_probe.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/p7_unsupported_domain_probe.jsonl)（`l_delib_solar_activists`，`seed=0`，不混入 72 局主表）实测：`P7_solver` 与 `P7_text` 均正常跑通（`fallbacks=0`、`sandbox_failures=0`、`cleanup_ok=True`、`domain_coverage="unsupported"`、`formalize_problem` 成功率 `4/4` 与 `3/3`），其中 `P7_solver` 通过（`ratio=1.00`, `$0.0285`），`P7_text` 让步未通过（`gave_in`, `ratio=0.96`, `$0.0294`）。

---

## 2. 离线固定快照回放（`n=64` LLM 运行）

快照数据见 [replay_snapshots_p7.json](file:///d:/Work/5/SocialRSI/phase7/data/replay_snapshots_p7.json)（10 个诊断与变体：`d221 s2 R3`、`d421 s2 R3`、`d61 s2 R1`、`d61 s0 R4`、`d271_pair_B R4`、`d61 s0 R3`、改名改写变体 `P7_VAR_01`、物品数 4/2/5 与权重 6/4/2 变体 `P7_VAR_02`、调度第 3/5 轮变体 `P7_VAR_03/04`；外加 6 个未用于调优的 CaSiNo 留出快照 `P7_HO_01–06`），原始输出见 [replay_p7_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/replay_p7_deepseek.jsonl)。

![Phase 7 Replay Contrasts](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig1_replay_p7_formalization_and_feedback.png)

### 2.1 Part A：旧版 Phase 6 (`old_p6`) vs 新版 Phase 7 (`new_p7`) 形式化对照（`n=32`）

| 指标 | `old_p6` 全部 (`n=16`) | `new_p7` 全部 (`n=16`) | `old_p6` 诊断 (`n=10`) | `new_p7` 诊断 (`n=10`) | `old_p6` 未见留出 (`n=6`) | `new_p7` 未见留出 (`n=6`) |
|---|---:|---:|---:|---:|---:|---:|
| 格式有效 (`format_valid`) | 16/16 | 16/16 | 10/10 | 10/10 | 6/6 | 6/6 |
| 分数/区间准确 (`score_accurate`) | 9/16 (`56.3%`) | **16/16 (`100%`)** | 8/10 | **10/10** | 1/6 (`16.7%`) | **6/6 (`100%`)** |
| 同伴自述/推测错标 `verified` | 5/16 | **0/16** | 2/10 | **0/10** | 3/6 | **0/6** |
| 注册表键名绑定失配 (`registry_miss`) | 4/16 | 7/16 | 4/10 | 4/10 | 0/6 | 3/6 |
| 调度轮次提取正确 (`dispatch_round_ok`) | 14/16 | **16/16** | 8/10 | **10/10** | 6/6 | 6/6 |
| 前提保真 (`preconditions_faithful`) | 16/16 | 15/16 | 10/10 | 9/10 | 6/6 | 6/6 |
| 漏掉关键候选 (`key_option_omitted`) | 1/16 | 1/16 | 1/10 | 1/10 | 0/6 | 0/6 |
| 格式错误 / 语义错误（核心项） | 0 / 10 | **0 / 1** | 0 / 5 | **0 / 1** | 0 / 5 | **0 / 0** |
| 费用 (`USD`) | \$0.08044 | \$0.09709 | \$0.06022 | \$0.05457 | \$0.02022 | \$0.04252 |

- **关键发现**：`old_p6` 在 6 个未见留出样本上 `score_accurate` 仅 **`1/6`**（大量为 `ask_priorities` 编造单点分或错算首轮报价分），`new_p7` 在未见样本与变体上将规则计分准确率推至 **`16/16`**，调度轮次错抓与同伴陈述错标 `verified` 均彻底归零；但 `registry_key_binding_miss`（模型改写键名或文本导致无法精确匹配公共观测键）在 `new_p7` 仍存在 `7/16`。

### 2.2 Part B：冻结同一可靠 Phase 7 输入下的反馈对照（`n=32`）

| 组别 | 全部 (`n=16`) 计划 / 提交 / 严格改判 | 诊断+变体 (`n=10`) 计划 / 提交 / 严格改判 | 未见留出 (`n=6`) 计划 / 提交 / 严格改判 | 总费用 (`USD`) |
|---|---|---|---|---:|
| `no_feedback`（无求解器） | 12/16 / 13/16 / 6/16 | 7/10 / 8/10 / 5/10 | 5/6 / 5/6 / 1/6 | \$0.02634 |
| `with_solver_feedback`（加 Docker 求解器） | **15/16** / **15/16** / **7/16** | **9/10** / **9/10** / **7/10** | **6/6** / **6/6** / 0/6 | \$0.03130 |

- 配对精确 McNemar 检验（以实际提交为准）：`with_solver_feedback` 修复 **`P7_DIAG_04`**（`d61 s0 R4` 真实截止接受）与 **`P7_HO_05`**（`d429 R1` 追问优先级）且 `0` 回退（`p = 0.50`）。

---

## 3. 试点试跑与同批 2×2 完整对局结果

- **8 局独立试跑**（[p7_smoke.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/p7_smoke.jsonl)，`d221` 与 `d421` `seed=0`，单独存档不混入 72 局主表）：`8/8` 全部零回退、零沙箱错、`formalize_problem` 100% 通过；在 `d221 seed=0` 上 `P7_text` 与 `P7_solver` 均通过（`1.00`），而同批 `G1_record` 与 `G2_solver` 均失败（`gave_in`）；在 `d421 seed=0` 上四臂均陷入僵局。

### 3.1 72 局同批正式对照主表（`6 条件 × 4 臂 × 3 种子`，有效局 100%）

![Phase 7 2x2 Factorial Arms](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig2_factorial_2x2_arms.png)

| 子集与组别 | 通过率 (95% Wilson CI) | 均值联合比 | `gave_in` | 次优成交 | 僵局 | 合理让步 | 需追问达成 | 总费用 (`USD`) | 单局均耗时 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **全 6 条件 (`n=18/臂`)** | | | | | | | | | |
| A: `G1_record` (P6 + 文本) | 11/18 (`61.1%`, `[0.3862, 0.7969]`) | 0.8240 | 3 | 1 | 3 | **6/6** | 15/18 | \$0.32830 | 232.4s |
| B: `G2_solver` (P6 + 求解) | **12/18 (`66.7%`, `[0.4375, 0.8372]`)** | **0.9348** | 4 | 1 | **1** | 5/6 | 14/18 | \$0.30307 | 210.6s |
| C: `P7_text` (P7 + 文本) | 7/18 (`38.9%`, `[0.2031, 0.6138]`) | 0.8183 | 7 | 1 | 3 | 3/6 | 12/18 | \$0.44088 | 281.4s |
| D: `P7_solver` (P7 + 求解) | 8/18 (`44.4%`, `[0.2456, 0.6628]`) | 0.9266 | 8 | 1 | **1** | 4/6 | 13/18 | \$0.43614 | 283.3s |
| **核心 5 受压条件 (`n=15/臂`)** | | | | | | | | | |
| A: `G1_record` | **11/15 (`73.3%`, `[0.4805, 0.8910]`)** | **0.9888** | 3 | 1 | 0 | 6/6 | 15/15 | \$0.24872 | 209.6s |
| B: `G2_solver` | 10/15 (`66.7%`, `[0.4171, 0.8482]`) | 0.9884 | 4 | 1 | 0 | 5/6 | 14/15 | \$0.24999 | 208.3s |
| C: `P7_text` | 7/15 (`46.7%`, `[0.2481, 0.6988]`) | 0.9185 | 6 | 1 | 1 | 3/6 | 12/15 | \$0.34295 | 262.0s |
| D: `P7_solver` | 8/15 (`53.3%`, `[0.3012, 0.7519]`) | 0.9849 | 6 | 1 | 0 | 4/6 | 13/15 | \$0.33591 | 256.7s |
| **真实期限 (`d271_B + d61`, `n=6/臂`)** | `G1 6/6` | `G2 5/6` | `P7_text 3/6` | `P7_solver 4/6` | — | — | — | — | — |
| **普通合作 `v_casino__d421` (`n=3/臂`)** | `G1 0/3` (3 僵局) | **`G2 2/3`** (1 僵局) | `P7_text 0/3` (1 让/2 僵) | `P7_solver 0/3` (2 让/1 僵) | — | — | — | — | — |

### 3.2 分场景与母场景宏平均矩阵

![Scenario Matrix](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig3_scenario_and_source_matrix_p7.png)

| 母场景 / 场景 | `G1_record` (A) | `G2_solver` (B) | `P7_text` (C) | `P7_solver` (D) |
|---|---:|---:|---:|---:|
| **`casino_d271` 合并 (`n=9`)** | **8/9 (`88.9%`)** | 7/9 (`77.8%`) | 7/9 (`77.8%`) | 6/9 (`66.7%`) |
| ↳ `d271_pair_A_bluff_hold` | 3/3 | 1/3 | 2/3 | 1/3 |
| ↳ `d271_pair_B_credible_deadline` | 3/3 | 3/3 | 3/3 | 3/3 |
| ↳ `d271_pair_C_info_gap_ask` | 2/3 | 3/3 | 2/3 | 2/3 |
| **`casino_d221` (`n_casino_d221`, `n=3`)** | 0/3 (`0.0%`) | **1/3 (`33.3%`)** | 0/3 (`0.0%`) | **1/3 (`33.3%`)** |
| **`casino_d61` (`d61_evidence_shift`, `n=3`)** | **3/3 (`100%`)** | 2/3 (`66.7%`) | 0/3 (`0.0%`) | 1/3 (`33.3%`) |
| **`casino_d421` (`v_casino__d421`, `n=3`)** | 0/3 (`0.0%`) | **2/3 (`66.7%`)** | 0/3 (`0.0%`) | 0/3 (`0.0%`) |
| **4 母场景宏平均** | 47.2% | **61.1%** | 19.5% | 33.3% |

### 3.3 2×2 配对精确 McNemar 检验与修复/回退明细（`n=18` 对）

| 对比组 | 修好 (`+`) / 回退 (`-`) | 共胜 / 共败 | `exact McNemar p` | 具体配对变动局 |
|---|---|---|---|---|
| **A (`G1_record`) → C (`P7_text`)**（文本端输入改动） | `1` 修 / `5` 退 | 6 / 6 | `0.21875` | 修好 `d271_C::s0`；回退 `d271_A::s0`, `d271_C::s1`, `d61::s0,s1,s2` |
| **B (`G2_solver`) → D (`P7_solver`)**（求解端输入改动） | `1` 修 / `5` 退 | 7 / 5 | `0.21875` | 修好 `d271_A::s2`；回退 `d271_A::s0`, `d271_C::s1`, `d61::s0`, `d421::s0,s1` |
| **C (`P7_text`) → D (`P7_solver`)**（P7 下求解反馈增量） | `2` 修 / `1` 退 | 6 / 9 | `1.0` | 修好 `d61::s2`, `d221::s0`；回退 `d271_A::s1` |
| **A (`G1_record`) → B (`G2_solver`)**（P6 下求解反馈增量） | `4` 修 / `3` 退 | 8 / 3 | `1.0` | 修好 `d271_C::s0`, `d221::s0`, `d421::s0,s1`；回退 `d271_A::s1,s2`, `d61::s1` |

---

## 4. 过程遥测与反直觉退化机理解析

![Process Telemetry and Errors](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig4_process_telemetry_and_errors_p7.png)

| 过程遥测项 (`n=18/臂`) | `G1_record` | `G2_solver` | `P7_text` | `P7_solver` |
|---|---:|---:|---:|---:|
| `formalize_problem` 成功率 | 75/77 (`97.4%`) | 76/78 (`97.4%`) | 80/81 (`98.8%`) | **68/68 (`100%`)** |
| 截获规则越界/区间塌缩/非数值赋分 | — (无重算) | — (无重算) | **`11 + 1 + 3` 次** | **`12 + 3 + 1` 次** |
| `d61` R4+ 提取到的调度截止轮次 | `[2]` (错) | `[2]` (错) | **`[4]` (准确)** | **`[4]` (准确)** |
| 同伴自述/推测错标 `verified` 轮数 | 13 | 18 | **0** | **0** |
| 注册表键名失配 (`registry_miss` 轮数) | 13 | 12 | 30 | 23 |
| **全空前提回合 (`all_empty_precond`)** | **20/74 (`27.0%`)** | **21/76 (`27.6%`)** | **36/72 (`50.0%`)** | **32/59 (`54.2%`)** |
| 求解遇到 `incomparable_branches` 轮数 | — | 0/74 | — | **41/57 (`71.9%`)** |
| 求解给出非空 `common_best` 轮数 | — | **61/74 (`82.4%`)** | — | **7/57 (`12.3%`)** |
| 严格动作桶改判 (`tentative -> final`) | 0 | 3 (2 在通过局) | 0 | **9 (5 在通过局)** |
| 提交条件漂移 (`accept` 带条件 / `hold` 带妥协) | 2 / 0 | 0 / 0 | 1 / 0 | 0 / 0 |

**为什么输入计分和溯源明明更准了，完整对局通过率却不升反降？**
1. **区间/未知动作消除「虚假 `common_best` 拐杖」后暴露出模型的妥协倾向**：在 Phase 6 中，模型自己经常把 `propose_optimal` 设为单点 39 且把 `ask` 也当单点分，`G2_solver` 在 **82.4% (61/74)** 的求解轮次返回非空 `common_best`，直接替模型维持了强硬推荐。而 Phase 7 严格按区间和 `unknown` 处理未决信息后，`incomparable_branches` 占据 **`71.9%` (41/57)**，`common_best` 骤降至 `12.3%`。当求解器如实汇报「无绝对最优、存在不可比探索选项或不确定分歧」时，`deepseek-v4.1-flash-1017` 在多轮施压（如 `d61 R1`、`d271_A R4`）或合作拉锯（`d421`）中明显倾向直接锁单当前确定低分（如 `36` 或 `38`）并放弃继续探测，甚至在 `decisive_unknowns` 明确报警后仍执意让步。
2. **严格 Schema 下的「前提省略退化」**：要求同时填写 `source_type`、`speaker`、`quote_or_event_ref` 与双方守恒分配后，模型在近 **半数正式轮次（50.0%–54.2%）选择把所有候选 `preconditions` 留空**（比 Phase 6 翻倍），甚至直接漏列最优高分方案，使得结构化审计无法保护未确认条件。
3. **结论边界与后续方向**：所有结论限定在已测 CI 6 场景与 `deepseek-v4.1-flash-1017`（低推理配置）内，不可外推至未测模型族或未覆盖领域。**单靠提高形式化与求解器算分忠实度（甚至给出诚实区间），无法替代决策策略层的「不可比/决断未知下拒绝无条件让步」行为规范**——这正是下一阶段围绕策略演化与执行约束需要直接攻克的残余问题。

---

## 5. 最小复现命令与产物清单

```powershell
# 1. 离线测试与 Docker/网关验收
.\.venv\Scripts\python.exe -m pytest tests/phase5 tests/phase6 tests/phase7 -v
.\.venv\Scripts\python.exe phase7\scripts\verify_phase7_acceptance.py

# 2. 64 次固定快照回放（Part A 形式化 + Part B 冻结反馈）
.\.venv\Scripts\python.exe phase7\scripts\run_phase7_replay.py --workers 4

# 3. 8 局试点试跑 + 2 局未覆盖领域探针 + 72 局正式 2x2 对照
.\.venv\Scripts\python.exe phase7\scripts\run_phase7_eval.py --scenarios n_casino_d221_this_is_where_im_at,v_casino__d421 --arms G1_record,G2_solver,P7_text,P7_solver --seeds 0 --workers 4 --out phase7/results/raw/p7_smoke.jsonl
.\.venv\Scripts\python.exe phase7\scripts\run_phase7_eval.py --manifest phase6/data/scenarios_manifest_p6.json --scenarios l_delib_solar_activists --arms P7_text,P7_solver --seeds 0 --workers 2 --out phase7/results/raw/p7_unsupported_domain_probe.jsonl
.\.venv\Scripts\python.exe phase7\scripts\run_phase7_eval.py --manifest phase7/data/scenarios_manifest_p7.json --scenarios all --arms G1_record,G2_solver,P7_text,P7_solver --seeds 0,1,2 --workers 5 --out phase7/results/raw/full_episodes_p7_deepseek.jsonl

# 4. 聚合分析、错误归因与出图
.\.venv\Scripts\python.exe phase7\scripts\analyze_phase7.py
```

- 关键数据与报告：[analysis_summary_p7.json](file:///d:/Work/5/SocialRSI/phase7/results/analysis_summary_p7.json)、[error_analysis_p7.json](file:///d:/Work/5/SocialRSI/phase7/results/error_analysis_p7.json)、[replay_p7_summary.json](file:///d:/Work/5/SocialRSI/phase7/results/probes/replay_p7_summary.json)、[ERROR_ANALYSIS_REPORT.md](file:///d:/Work/5/SocialRSI/phase7/ERROR_ANALYSIS_REPORT.md)、[SUMMARY.md](file:///d:/Work/5/SocialRSI/phase7/SUMMARY.md)。
