# SocialExec 修订版复算说明

本版以[报告](REPORT.md)及以下两个脚本为准。提交中只含汇总表、图和方法说明。原始快照、对话、逐案证据和工作检查点留在本地。

## 从原始快照核验

在仓库根目录使用 Python 3.10+，脚本只需标准库。默认只读，逐项比对已提交的表，任何不一致均应先核查数据来源。使用 `--archive` 可指定其他本机路径。请勿用 `-O` 禁用断言。

```powershell
python -X utf8 reports/SocialExec_Analysis_Internal/output/scripts/verify_report.py
```

输入为 `runs/baselines_external_methods/formal_chat_8arms_v22.zip`，SHA-256 为 `fbe1d1be8293cd29bd93df35b66c9e104552978b9f9fbe380c6a5c70f9478974`。脚本直接读取 ZIP，既不执行轨迹代码，也不访问网络。

- 从 episodes.jsonl 筛选有判分的记录，确认 171 个开场各八组且哈希一致，按组和维度复算有效局、通过、模型调用、输入输出 token 和截断。对信息与情绪逐局校验协作事件及终答和官方判分的关系。
- 对配对表按左组减右组复核独赢、独输和净差。按场景名排序，使用 Python Random(1701).choices 抽取完整场景，取排序后第 2.5% 和第 97.5% 的样本值（从 1 起计）。验证 112 个 2,000 次区间及 60 个 20,000 次区间。符号检验与 BH 列沿用原表。
- 依据 official.json 的消息顺序定位首次指定事件之前的最近己方轮。无事件则不计入事件前分母。用 private.json 的写入与读取事件核对路径、版本和 SHA-256。只对读取路径移除一层 private/，保留嵌套目录。代码启动按 python_start 统计。
- 显式加 `--write` 可刷新 `tables/method_totals.csv`、`tables/social_outcomes.csv` 和 `figures/fig2_workspace_timing_data.csv`。脚本不会改写配对表。

## 仅用仓库汇总表重绘

安装 Matplotlib 和可用的中文字体后，在仓库根目录执行。修订时使用 Matplotlib 3.11.2。

```powershell
python -X utf8 reports/SocialExec_Analysis_Internal/output/scripts/plot_report.py
```

图 1 取自配对表中总体 20,000 次区间，图 2 取自复算时序表。工具分层、候选与修订三图来自随附冻结汇总 CSV。原分析按[复核协议](../../../docs/research/analysis-protocol.md)分阶段作 AI 语义标注，分歧和样本选择见主报告。只用仓库汇总表不能重新判断具体对话、复原二审或重新选取候选。修订未重跑语义标注，不将其视为独立人工验证。
