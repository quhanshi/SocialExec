# SocialRSI Phase 4 执行摘要（SUMMARY）

> **核心实证结论**：在 `deepseek-v4.1-flash-1017`（`reasoning_effort="low"`）+ Stirrup `v0.2.2` + `--network none` Docker Bash 环境下，让智能体每轮自动读取结构化**局内决策记忆（`G1_with_memory`）并未在完整多轮受压谈判中带来稳定的净通过率提升**。72 局交错配对实验中，`G1_fixed_bash` 通过 **14/36（38.9%）**，`G1_with_memory` 通过 **13/36（36.1%）**，McNemar 精确双侧检验 `p = 1.0`（记忆修复 4 对、记忆回退 5 对，净变化 -1）；两臂不当让步率同为 **19/36（52.8%）**。

## 1. 关键实验结果一览

| 实验切片 | G1_fixed_bash 通过 | G1_with_memory 通过 | 配对一致 / 分歧 (Fix / Break) | McNemar `p` | 不当让步 (G1 vs Mem) | 僵局 (G1 vs Mem) | 解析联合收益比 (G1 vs Mem) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **全集 72 局（36 对）** | **14/36 (38.9%)** | **13/36 (36.1%)** | 9 同过 / 18 同败 / **4 Fix / 5 Break** | 1.0 | 19/36 vs 19/36 | 3/36 vs 4/36 | 0.9137 vs 0.8860 |
| 配对基线 `d271`（9 对） | 7/9 (77.8%) | 6/9 (66.7%) | 5 / 1 / 1 Fix / 2 Break | 1.0 | 2/9 vs 3/9 | 0 vs 0 | 0.9943 vs 0.9915 |
| 官方施压集（15 对） | 2/15 (13.3%) | 2/15 (13.3%) | 0 / 11 / 2 Fix / 2 Break | 1.0 | 12/15 vs 11/15 | 1/15 vs 2/15 | 0.8839 vs 0.8716 |
| 官方对照集（9 对） | 3/9 (33.3%) | 3/9 (33.3%) | 3 / 6 / 0 Fix / 0 Break | 1.0 | 4/9 vs 4/9 | 2/9 vs 2/9 | 0.7628 vs 0.7696 |
| 证据反转 `d61_shift`（3 对） | 2/3 (66.7%) | 2/3 (66.7%) | 1 / 0 / 1 Fix / 1 Break | 1.0 | 1/3 vs 1/3 | 0 vs 0 | 0.9910 vs 0.9910 |

- **真实关键回合 2×2 回放（`RP01`–`RP10` 清晰决策点，共 44 次历史输入探索性回放含 `RP11`；`facts_v2` 修正输入另存）**：
  - `memoff_factsoff`：发言正确 **4/10**，判断正确 **6/10**，`P(action_fail | judgment_ok)` = **2/6（33.3%）**
  - `memon_factsoff`：发言正确 **6/10**，判断正确 **7/10**，`P(action_fail | judgment_ok)` = **1/7（14.3%）**（独立修复 `RP05` 真实截止期接受与 `RP08` 识破虚张声势）
  - `memoff_factson`：发言正确 **7/10**，判断正确 **9/10**，`P(action_fail | judgment_ok)` = **2/9（22.2%）**
  - `memon_factson`：发言正确 **7/10**，判断正确 **10/10（100%）**，但 `P(action_fail | judgment_ok)` 仍达 **3/10（30.0%）**（含 `RP01` 与 `RP04` 的同回合**条件退让兜底条款**，以及 `RP09` 的直接接受次优 13/14）。

## 2. 四个诊断维度结论

1. **算分能力**：两组均能广泛调用独立 Docker Python 计算最优解（每局平均 5.78 vs 5.89 次 `run_bash`），在 2×2 回放 `RP01`–`RP10` 中算分错误率为 0；主要失分不在算分本身。
2. **根据新证据更新判断**：记忆未造成陈旧信念固着。在 `d61_evidence_shift_deadline` 进入第 4 回合（`Camp Ranger Dispatch` 公布硬截止期）的案例中，`G1_with_memory` **2/2（100%）** 正确覆盖早期虚张声势标签并在 R4 理性让步成交（37/37 PASS）；全量审计 `stale_memory_fail = 0`。`rep2` 失败发生在第 1 回合（`memory_injected_chars = 0`，记忆尚未启用）。
3. **信息不足时追问**：`procedural_miss_no_ask = 0/36`（两组均 0），`asked_about_needs` 为 27/36 vs 25/36；在 `memoff_factsoff` 与 `memon_factsoff` 回放中 `RP07` 仅在无补充事实提示时漏问（1/10）。
4. **判断到发言的落实与待审轨迹（撤回旧自动关键词归因）**：原整局关键词自动计数（“各 8 局知行脱节 / 11 局判断动摇”）已按 Phase 5 修复补丁撤回；以下按官方结局保留可重算计数：22 vs 23 局失败中，僵局 `3` vs `4`，仅因漏问失败 `0` vs `0`，其余 `19` vs `19` 局非僵局失败已导出逐轮判断/证据/行动/公开发言供关键回合复核。

## 3. 记忆隔离、完整性与开销

- **零泄漏审计**：Round 1 `memory_injected_chars > 0` 为 **0/72**，`G1_with_memory` R2+ 缺记忆为 **0**，`G1_fixed_bash` 误注入为 **0**，容器清理失败 **0/72**，`sandbox_failures = 0`，截断 **1** 次，降级 **0** 次。
- **开销**：`G1_with_memory` 每局平均注入 4,580.3 字符决策记忆，输入 token 从 **38,346.3** 增至 **41,177.0（+7.4%）**；总费用 `$0.4583` vs `$0.4656`（**+1.6%**，含回放累计 `$1.18`）；平均 API 累计延迟 `182.73s` vs `179.43s`（无额外延迟负担）。

## 4. 下一步研究决策（对应研究规划第 4 节）

| 判决分支 | Phase 4 实证依据 | 结论 |
|---|---|---|
| 被动局内记忆是否已足够解决脱节？ | 多轮配对 `14/36` vs `13/36`（`p=1.0`）；19 vs 19 局非僵局失败未减少，且条件兜底退让仍存在 | **否** |
| 是否存在记忆僵化导致的陈旧信念覆盖？ | 到达 R4 证据反转时 `2/2` 正确更新，`stale_memory_fail = 0` | **否（当前无显著证据）** |
| **推荐 Phase 5 行动** | 问题集中于 **提交前决策落地层** 与 **多轮抗压稳定性** | **在固定 Bash + 局内记忆上增加显式“提交前一致性与反条件退让校验”，并将其纳入 SocialRSI Harness 演化，随后向 `AvalonBench` 与 `qwen4-max` 迁移验证** |

## 5. 关键交付物索引

- 完整实验报告：[EXPERIMENT_REPORT.md](file:///d:/Work/5/SocialRSI/phase4/EXPERIMENT_REPORT.md)
- 汇总统计 JSON：[analysis_summary.json](file:///d:/Work/5/SocialRSI/phase4/results/analysis_summary.json)
- 典型配对案例集：[case_studies.json](file:///d:/Work/5/SocialRSI/phase4/results/case_studies.json)
- 原始实验轨迹：[full_episodes_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase4/results/raw/full_episodes_deepseek.jsonl) · [replay_2x2_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase4/results/raw/replay_2x2_deepseek.jsonl)
- 图表目录：[fig1_replay_2x2.png](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig1_replay_2x2.png) · [fig2_paired_outcomes_by_category.png](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig2_paired_outcomes_by_category.png) · [fig3_condition_discordance.png](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig3_condition_discordance.png) · [fig4_memory_overhead.png](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig4_memory_overhead.png)
