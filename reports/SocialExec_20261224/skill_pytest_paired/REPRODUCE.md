# 核验说明

本目录保存当批汇总及脱敏统计。模型调用已经结束，账本已核销封存。以下命令均在项目根目录使用既有虚拟环境执行，无需外部模型、网络或 API 密钥。所有路径按本批日期 UTC 归档。

## 只使用公开表格

```powershell
$report = 'reports/SocialExec_20261224/skill_pytest_paired'
.venv/Scripts/python.exe -B -X utf8 "$report/tools/check.py"
```

[核验程序](tools/check.py)使用 Python 标准库，从计费明细、逐局和逐手表重新计算配对数、平均得分、去掉一个底局后的变化、实际安装次数和花火误出归因，并逐文件核对 [SHA-256 清单](integrity.json)。[结果页](index.html)由 [view.py](tools/view.py) 读取同一批表格生成，无需联网。

| 文件 | 内容和分母 |
|---|---|
| [summary.json](data/summary.json) | 运行指纹、余额差、计费回执和配对统计 |
| [games.csv](data/games.csv) | 72 条路径。没有终分的路径保留计费和失败状态 |
| [pairs.csv](data/pairs.csv) | 33 个同开局、同角色、同对手的完整配对。按开局等权 |
| [actions.csv](data/actions.csv) | 69 条有终分路径的 2,062 个本席决策，报告按配对表筛出 2,022 个。程序实际改变动作指自动执行的动作与初始程序不同。手动操作单列 |
| [pytest.csv](data/pytest.csv) | 模型在 V 组实际收到的 11 份回执。试跑成功不保证所有代码分支都执行过 |
| [installed.csv](data/installed.csv) | 两组实际安装的 31 版函数事后在相同用例上的结果。B 组没有在线收到这些测试结果 |
| [plays.csv](data/plays.csv) | 有终分路径的 236 次本席出牌，完整配对中 227 次。记录程序与手动归因、单张线索判定和公开牌数复核 |
| [play_checks.csv](data/play_checks.csv) | 13 次可以事先排除成功的出牌，以及一次由新程序改为出牌的动作。只保留当时公开信息和事后是否误出的标记 |
| [billing.csv](data/billing.csv) · [failures.csv](data/failures.csv) | 502 条回执和 3 条无终分路径。计费包含失败局、未配对局和重试 |

## 持有原始账本时

`$run` 指向已封存的本批私有运行目录。`$out` 须为全新目录。重放和程序审计使用本机已固定摘要的 Docker 镜像。请勿将原始账本拷入报告。

```powershell
$mod = 'socialrsi.experiments.socialexec_skill.checked'
.venv/Scripts/python.exe -B -X utf8 -m $mod replay $run
.venv/Scripts/python.exe -B -X utf8 "$report/tools/extract.py" $run --out $out
.venv/Scripts/python.exe -B -X utf8 "$report/tools/audit.py" $run $out
.venv/Scripts/python.exe -B -X utf8 "$report/tools/details.py" $run $out
```

- [提取](tools/extract.py)只读校验运行指纹、封账、重放、请求、模型答复和函数哈希之间的对应关系。沿用上一批的[逐手归因函数](../skill_paired/tools/extract.py)。不导出模型原文、便签、源码、密钥、局面全量数据或评分端标签。
- [离线审计](tools/audit.py)将安装的函数逐一交给相同断网容器中的 pytest。只使用固定合成输入，V 组核对结果是否与在线回执一致。另从本地环境重建花火的每个出牌前视图，核对逐手摘要和终分。对照组不接收额外反馈。
- [出牌依据](tools/details.py)按点数与各可能颜色的进度做差。没有零差值时，任何相容牌都不能成功。另用[公开剩余牌计数](../../../src/socialrsi/experiments/socialexec_loop_hanabi/guest/cards.py)排除已打出的、弃掉的和搭档手中可见的牌，按相容的物理牌分配等权计数。该权重未建模搭档意图。两套判定仅用于离线核验，不影响实际行动。
- 本批的试跑合成例子与[上批花火回归检查](../hanabi_toy_pytest/README.md)同源。预制用例属于人工提供的规则辅助，不能当作独立盲测。脚本的通过、未覆盖和警告状态详见[工作区接口](../../../src/socialrsi/experiments/socialexec_skill/checked/README.md)。
