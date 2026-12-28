# 历史实验与设计归档

[研究总览](../research/README.md)按问题解释各阶段的证据和局限。[实验目录](../../experiments/README.md)列出可用入口。此处保留当时的判断与研究设计，旧文中的下一步建议仅反映写作时点。

## 查找早期结果

**[SocialExec P1–P64 实验归档](../../reports/SocialExec_20261220/history/README.md)**　按批次查看早期结果、可复核材料和本地归档清单。P65 以后的模型工作区、基线与换种子验证见[当前实验目录](../../reports/SocialExec_20261220/README.md)。

原仓库根目录下的 Phase 2–17 已移至 `docs/archive/`，与 Phase 1 放在一起。按阶段编号可直接打开各自的脚本、清单和留存材料。

| 研究阶段 | 目录 |
|---|---|
| 静态题与多轮交互 | [Phase 1](phase1/) · [Phase 2](phase2/) · [Phase 3](phase3/) · [Phase 4](phase4/) |
| 失败分析与证据核验 | [Phase 5](phase5/) · [Phase 6](phase6/) · [Phase 7](phase7/) |
| 多人任务与跨场景迁移 | [Phase 8](phase8/) · [Phase 9](phase9/) · [Phase 10](phase10/) · [Phase 11](phase11/) |
| 决策过程与工作区 | [Phase 12](phase12/) · [Phase 13](phase13/) · [Phase 14](phase14/) · [Phase 15](phase15/) · [Phase 16](phase16/) · [Phase 17](phase17/) |

| 范围 | 从哪里开始 | 复核时注意 |
|---|---|---|
| Phase 1–4 | [静态基准与复现](phase1/README.md) · [四阶段结论](phase1-4.md) | 早期 SocialRSI 的立项判断与当前研究范围分开阅读。 |
| Phase 1–11 | [研究背景](background.md) · [阶段汇总](phase1-11.md) | 2026-12-07 的交付快照。阶段报告和指标已指向原件。[旧版交付目录](https://github.com/quhanshi/SocialExec/tree/da1aea3bcbbe9415472048c965ab192ac1e6fac7/deliverables/SocialRSI_Results_Package_20261207)保留当时的目录结构和研究地图。 |
| Phase 12–13 | [决策消融](phase12/PHASE12_SUMMARY.md) · [测量审计](phase13/audit/P12_MEASUREMENT_AUDIT.md) · [持久化对照](phase13/runs/p13_r1/PHASE13_FINAL_REPORT.md) | 读 Phase 12 结果时同时核对后续审计。Phase 13 的报告使用 `p13_r1`。 |
| Phase 14 | [修复前诊断](phase14/runs/p14_r2/PHASE14_FINAL_REPORT.md) · [修复后主试](phase14/runs/p14_r3/PHASE14_FINAL_REPORT.md) · [文本组补充](phase14/runs/stage1_text22_v1/STAGE1_SUPPLEMENT_REPORT.md) | `p14_r2` 受解析和草稿校验问题影响。主比较用 `p14_r3`，各批独立保留。 |
| Phase 15–16 | [后果反馈回放](phase15/PHASE15_REPORT.md) · [工具与程序库](phase16/README.md) | 区分离线模拟、开发集回放和真实对局。`offline_mock_verified` 用于验证流程。 |
| Phase 17 及后续 | [工作区对照](../research/workspace.md) · [实验 A、B 原设计](design-ab.md) · [八组复核任务书](analysis-1368.md) · [工程重构设计](refactor.md) | 实际批次见[报告目录](../reports/README.md)。设计稿中的假设、样本量和命令可能与最终版本不同。 |

## 复算材料

- 在仓库根目录运行历史命令。若旧记录写作 `phaseN/…`，请从 `docs/archive/phaseN/…` 查找。阶段源码和测试仍在 `src/socialrsi/`、`tests/` 下，`reports/phase*/`、`metrics/` 和 `results/` 也保持原位。
- 冻结清单保留原始标识。多个批次可能使用相同的清单，核对结果时还要确认运行编号、模型、种子、处理组和输入指纹。
- 标有“本地”的路径相对仓库根目录。原始对话、运行日志、请求账本、下载数据和 ZIP 包通常未入库。缺少它们时只能核查已提交的汇总材料。Phase 9 还需将 `yashwanthys/sotopia-tom` 的 gold 数据导出到 `docs/archive/phase9/data/sotopia_tom_raw/gold.jsonl`。
- 新报告放在 `docs/reports/`，保留协议、运行编号、可复核的汇总和指向原件的链接。在对应的 `manifest.yaml` 更新 `reports`。导出的分享包和论文全文摘录留在本地。
