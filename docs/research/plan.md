# 接下来要验证的问题

2026-12-16 · [研究总览](README.md) · [报告目录](../reports/README.md) · [历史设计](../archive/design-ab.md)

## 工作区是否改变了实际行动

[八组固定开场的离线复核](../../reports/SocialExec_Analysis_Internal/output/REPORT.md)与[主动工作区 v4 的 288 局内部消融](../reports/SocialExec_v4_review.md)均已完成。完整方案对普通自检的优势没有延续到与原始 Exec 的比较。按 v4 复盘建议，暂缓 513 局扩展。

下一步优先复核 v4 中 U08 与 U01 胜负不同的 10 对开场，并抽取同胜、同败对照。先核对行动前模型已识别的条件，再看公开行动，最后看队友反馈和判分。把未采取行动、行动后未收到回应、技术异常分开记录。差异样本用于诊断，无法直接估计总体发生率。参见[案例](../reports/knowing-doing-explained.md)和[八组实验标注协议](analysis-protocol.md)。

## 怎样判断能否跨环境复现

三个实验已提供运行入口。仓库目前收录了协议和题库，尚无对应的正式结果报告。先核对本地批次与现行协议，避免重复运行或混合不同版本。

| 实验 | 复核重点 |
|---|---|
| [HiddenBench](../../experiments/workspace/hiddenbench/README.md) | 同一席位、同一事实分配下，讨论是否改变最终投票。单列全员干预和选项位置偏差。 |
| [NCP-ExploreToM](../../experiments/workspace/ncp_exploretom/README.md) | 区分从未达成、达成后丢失和终局仍成立的子目标。参考轨迹修正仅供离线检查。 |
| [AvalonBench](../../experiments/workspace/avalon/README.md) | 记录无讨论、公开投票的扩展协议。分开解释组队选择、终局胜负和可选信念探针。 |

各基准分别比较同开场的处理组，分别报告样本覆盖、失败与重试、用量和局限。已用于调试的场景与留出集分开。研究边界见[研究范围](../research_focus.md)。
