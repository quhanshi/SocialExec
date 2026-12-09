# SocialRSI Phase 7 产物与结论总览

> **主结论一句话**：规则重算与溯源校验在离线回放把规则计分准确率从 `9/16` 拉升至 **`16/16`**、把同伴/推测错标 `verified` 降至 **`0`** 并消除了 `d61` 调度轮次错抓，但在 72 局完整多轮交互（`deepseek-v4.1-flash-1017`，低推理）中，由于严格约束后全空前提回合翻倍（`50%–54%`）且区间/未知动作使 `common_best` 降至 `12.3%`，反而导致通过率低于 Phase 6 基线（`P7_text 7/18 = 38.9%` vs `G1_record 11/18 = 61.1%`；`P7_solver 8/18 = 44.4%` vs `G2_solver 12/18 = 66.7%`）；在可靠 Phase 7 输入下加 Docker 求解器在冻结快照上带来 `+2` 净修复（`13/16 -> 15/16`），在完整对局带来 `+1` 非显著净增量（`7/18 -> 8/18`, `p = 1.0`）。

## 1. 报告与核心文档
- [EXPERIMENT_REPORT.md](file:///d:/Work/5/SocialRSI/phase7/EXPERIMENT_REPORT.md) — 完整实验设计、规则适配范围、64 次固定回放、72 局 2×2 正式对照与结论限定。
- [ERROR_ANALYSIS_REPORT.md](file:///d:/Work/5/SocialRSI/phase7/ERROR_ANALYSIS_REPORT.md) — 34 例失败对局六阶段归因与 4 个历史回归错例逐案核查。
- [SKILL.md](file:///d:/Work/5/SocialRSI/phase7/SKILL.md) — `P7_text` 与 `P7_solver` 共用协议与通用虚构示例。

## 2. 核心实现与测试代码
- [domain_adapter.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/domain_adapter.py) — 通用可复算公开规则适配器（守恒检查、区间/profile 枚举、未覆盖领域退回）。
- [ci_observations_v7.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/ci_observations_v7.py) — 剥离 Skill 文本的严格可见环境调度观测适配器。
- [branch_solver_v7.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/branch_solver_v7.py) — 冻结纯标准库离线分支求解器（支持 `exact`、profile 占优 `interval` 与 `unknown` 不可比）。
- [evidence_tools_v7.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase7/evidence_tools_v7.py) — Phase 7 类型化 `formalize_problem` 与工作区工具。
- [test_phase7_formalization.py](file:///d:/Work/5/SocialRSI/tests/phase7/test_phase7_formalization.py) — Phase 7 离线回归与变体测试（与 Phase 5/6 共 `24/24` 通过）。

## 3. 实验配置、原始数据与可视化
- 配置文件：[scenarios_manifest_p7.json](file:///d:/Work/5/SocialRSI/phase7/data/scenarios_manifest_p7.json)、[replay_snapshots_p7.json](file:///d:/Work/5/SocialRSI/phase7/data/replay_snapshots_p7.json)
- 原始日志：[replay_p7_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/replay_p7_deepseek.jsonl) (`64` 条)、[p7_smoke.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/p7_smoke.jsonl) (`8` 条)、[p7_unsupported_domain_probe.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/p7_unsupported_domain_probe.jsonl) (`2` 条)、[full_episodes_p7_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/full_episodes_p7_deepseek.jsonl) (`72` 条)
- 探针与聚合统计：[phase7_acceptance.json](file:///d:/Work/5/SocialRSI/phase7/results/probes/phase7_acceptance.json)、[replay_p7_summary.json](file:///d:/Work/5/SocialRSI/phase7/results/probes/replay_p7_summary.json)、[analysis_summary_p7.json](file:///d:/Work/5/SocialRSI/phase7/results/analysis_summary_p7.json)、[error_analysis_p7.json](file:///d:/Work/5/SocialRSI/phase7/results/error_analysis_p7.json)
- 四张分析图：[fig1_replay_p7_formalization_and_feedback.png](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig1_replay_p7_formalization_and_feedback.png)、[fig2_factorial_2x2_arms.png](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig2_factorial_2x2_arms.png)、[fig3_scenario_and_source_matrix_p7.png](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig3_scenario_and_source_matrix_p7.png)、[fig4_process_telemetry_and_errors_p7.png](file:///d:/Work/5/SocialRSI/phase7/results/figures/fig4_process_telemetry_and_errors_p7.png)

## 4. 思考强度与强模型交叉复核（`deepseek-high` & `qwen4-max`）
- [MODEL_AND_REASONING_CHECK.md](file:///d:/Work/5/SocialRSI/phase7/MODEL_AND_REASONING_CHECK.md) — `deepseek-low` vs `deepseek-high` vs `qwen4-max` 各 64 次固定回放 + 24 局配对完整对局交叉复核报告。
- 数据与探针：[analysis_p7_model_reasoning_check.json](file:///d:/Work/5/SocialRSI/phase7/results/analysis_p7_model_reasoning_check.json)、[model_reasoning_probe.json](file:///d:/Work/5/SocialRSI/phase7/results/probes/model_reasoning_probe.json)、[replay_p7_deepseek_high.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/replay_p7_deepseek_high.jsonl)、[replay_p7_qwen4_max.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/replay_p7_qwen4_max.jsonl)、[full_episodes_p7_deepseek_high.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/full_episodes_p7_deepseek_high.jsonl)、[full_episodes_p7_qwen4_max.jsonl](file:///d:/Work/5/SocialRSI/phase7/results/raw/full_episodes_p7_qwen4_max.jsonl)
