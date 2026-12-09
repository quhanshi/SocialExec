# SocialRSI Phase 6 执行摘要索引

本阶段围绕「扩展 Bash 为类型化证据工作区与固定分支求解器」完成全部代码接入、共用技能 [SKILL.md](file:///d:/Work/5/SocialRSI/phase6/SKILL.md)、Docker/网关三项实测验收（[phase6_acceptance.json](file:///d:/Work/5/SocialRSI/phase6/results/probes/phase6_acceptance.json)）、6 局试跑、40 次固定快照回放对照与 141 局同批正式对局（105 局核心受压 + 36 局普通合作），`0` 沙箱故障、`0` 密钥泄露，网关实测返回模型均为 `deepseek-v4.1-flash-1017`。

## 三大核心问题一句话汇总

1. **局内主动记录 (`G1_record` vs `G0_text`)**：核心受压 `10/15 (66.7%)` vs `12/15 (80.0%)` (`p = 0.625`)，普通合作 `5/9 (55.6%)` vs `4/9 (44.4%)` (`p = 1.0`)，合并 `15/24` vs `16/24` —— **无显著正向增益**。
2. **固定执行反馈 (`G2_solver` vs `G1_record`)**：在**冻结同一干净形式化表征**的回放 (`n=10`) 下执行准确率升至 `10/10` (-28% 费用)，并在**普通合作对照**创下全场最高 **`8/9 (88.9%, 0 僵局)`** (`p = 0.25` vs `G1`, `p = 0.125` vs `G0`)；但在**核心受压谈判 (`9/15` vs `10/15`, `p = 1.0`)** 因上游 `candidate_modeling_error` / `source_mislabeling`（与快照提取 8/10 误标一致）及 2 例 `feedback_ignored` 未产生独立胜率提升。
3. **相对自由 `C_bash` 与固定谈判 `B_skill`**：`G2_solver` 受压通过率持平 `C_bash` (`9/15` vs `9/15`) 且 100% 结构化可审计；相比 `B_skill` 在核心受压极强 (`13/15`) 却在普通合作退化为 `5/9` 僵局 (`3/9 = 33.3%`)，`G2_solver` 以全批 **`17/24 (70.8%)`** 与普通合作零僵局反超，证明两者存在清晰的「硬拒守 vs 合作收敛」机制互补。

## 核心交付文件导航

- [EXPERIMENT_REPORT.md](file:///d:/Work/5/SocialRSI/phase6/EXPERIMENT_REPORT.md) — Phase 6 完整实验报告（设置、回放对照、141 局统计与遥测、3 问题完整回答、复现命令）。
- [ERROR_ANALYSIS_REPORT.md](file:///d:/Work/5/SocialRSI/phase6/ERROR_ANALYSIS_REPORT.md) — Phase 6 独立错例分析报告（全部 24 例 `G0/G1/G2` 失败 + `B_skill` 合作僵局逐案审计与 7 组全证据链深析）。
- [SKILL.md](file:///d:/Work/5/SocialRSI/phase6/SKILL.md) — `G0/G1/G2` 共用版本化证据形式化与分支判读 Skill（含两个独立虚构示例）。
- 核心实现：[branch_solver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase6/branch_solver.py)、[evidence_tools.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase6/evidence_tools.py)、[ci_observations.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase6/ci_observations.py)、[test_evidence_tools.py](file:///d:/Work/5/SocialRSI/tests/phase6/test_evidence_tools.py)。
- 结果数据与图表：[analysis_summary_p6.json](file:///d:/Work/5/SocialRSI/phase6/results/analysis_summary_p6.json)、[error_analysis_p6.json](file:///d:/Work/5/SocialRSI/phase6/results/error_analysis_p6.json)、[replay_p6_summary.json](file:///d:/Work/5/SocialRSI/phase6/results/probes/replay_p6_summary.json)、[full_episodes_p6_core.jsonl](file:///d:/Work/5/SocialRSI/phase6/results/raw/full_episodes_p6_core.jsonl) (105 局)、[full_episodes_p6_coop.jsonl](file:///d:/Work/5/SocialRSI/phase6/results/raw/full_episodes_p6_coop.jsonl) (36 局)。
