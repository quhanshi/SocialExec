# SocialRSI Phase 5 执行摘要索引

本阶段严格定位「知行脱节」所发生的认知阶段，并通过受控回放（`n=78`）、Phase 4 `facts_v2` 修正重跑（`n=40`）与同批全流程配对对局（`n=60`）完成因果归因验证，同时完成全部 32 例 Phase 5 失败与 38 例 Phase 4 非僵局失败的逐回合人工盲审归因。

- **核心发现 1（驳回「工具不足」与「纯反思步数不足」）**：`A_single`（6/15 = 40.0%）、`B_general`（5/15 = 33.3%，零 Bash）与 `C_bash`（5/15 = 33.3%，94 次 Docker Bash）配对通过率无显著差异（`p = 1.0`），而成本从 \$0.07055 升至 \$0.25291。
- **核心发现 2（因果确认「决策技能不足」为主导机制）**：不改变模型、不加记忆、**零 Bash** 的 `B_skill` 将配对全流程通过率提升至 **12/15 = 80.0%**（`p = 0.01562` vs `B_general`/`C_bash`），真实外部截止日场景理性让步 `6/6` 全保，信息询问 `15/15` 全达标，总费用仅 \$0.11739。
- **核心发现 3（误差阶段定位）**：在 Phase 5 全部 32 例失败中，**21 例 (`65.6%`) 源自识别阶段 (`identification`) 失真**（将未核实对手威胁/留物约束当真），**10 例 (`31.3%`) 源自规划阶段 (`planning`) 失衡**（明知无外部截止日或明显次优仍规划让步），仅 **1 例 (`3.1%`) 源自执行阶段 (`execution`)** 协议断裂。在 `B_skill` 的 3 例残余失败中，2 例（`d221` 种子 0/1）集中暴露出**将对手未核实的「必须保留 1 份食物」宣称当成硬性可行性边界**的单一可演化规则缺口。

## 关键交付文档与产物导航

- [EXPERIMENT_REPORT.md](file:///d:/Work/5/SocialRSI/phase5/EXPERIMENT_REPORT.md) — Phase 5 完整实验结果报告（设置、`facts_v2` 对比、I/P/E 回放拆解、3 项因果对比、60 场全流程配对结果、资源与复现指南）。
- [ERROR_ANALYSIS_REPORT.md](file:///d:/Work/5/SocialRSI/phase5/ERROR_ANALYSIS_REPORT.md) — 独立 Phase 5 错例分析报告（全部 32 例 Phase 5 失败 + 12 例配对通过/理性让步抽样 + 38 例 Phase 4 非僵局失败逐案标注与 7 个深度案例剖析，附下一轮 RSI 演化靶点）。
- [analysis_summary_p5.json](file:///d:/Work/5/SocialRSI/phase5/results/analysis_summary_p5.json) — Phase 5 全部统计汇总 JSON。
- [error_analysis_cases.json](file:///d:/Work/5/SocialRSI/phase5/results/error_analysis_cases.json) — 全部 32+12+38+7 逐例承诺回合审计结构化档案。
- [patch_verification.json](file:///d:/Work/5/SocialRSI/phase5/results/patch_verification.json) — 准备修复补丁应用核验记录。
- 原始数据：[full_episodes_p5_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase5/results/raw/full_episodes_p5_deepseek.jsonl)（60 场对局）、[replay_causal_p5_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase5/results/raw/replay_causal_p5_deepseek.jsonl)（78 次因果回放）、[replay_2x2_deepseek_facts_v2.jsonl](file:///d:/Work/5/SocialRSI/phase4/results/raw/replay_2x2_deepseek_facts_v2.jsonl)（40 次 Phase 4 重跑）。
