# 整局离线配对比较

在仓库根目录运行。每个 `--run` 传入一个含 `frozen_manifest.json` 的整局目录。只读本地清单、对局结果、请求账本和轨迹，不发起模型请求，也不执行轨迹内的代码。输出目录内的同名表会覆盖，保留历史快照时请换目录。

```powershell
.venv/Scripts/python.exe -X utf8 -B reports/SocialExec_20261220/compare_runs.py `
  --run runs/ct/ct_ac1f4f5_screen_rules2_p2 `
  --run runs/hanabi/hanabi_ac1f4f5_d07d10_rules2_p2 `
  --run runs/rhs/rhs_acc1c2_screen_p2 `
  --run runs/ct/ct_as012_screen_p3 `
  --run runs/hanabi/hanabi_as012_screen_p3 `
  --run runs/rhs/rhs_as012_screen_p3 `
  --out-dir runs/overnight/socialexec_20261220/compare

.venv/Scripts/python.exe -X utf8 -B -m pytest -q -p no:cacheprovider reports/SocialExec_20261220/test_compare_runs.py
```

- 默认按清单顺序比较每两臂，方向为后者减前者。加 `--pair A:S2 --pair S0:S2` 仅比较 S2 相对 A 和 S0 的变化。所选组合须在至少一个批次内共存，各批独立出表。即使两批的配对键完全相同，也不跨批补配。
- S0、S1、S2、S3、S4 等标签随清单读取。可以用 `--alias text_base=Base --alias S2=Policy --pair Base:Policy` 修改显示名。方法 ID 映射优先于旧标签，同批重名会报错。
- `summary.json` 记录路径、清单 SHA-256、标签、比较方向、计划及各状态数。默认允许半程导出。`--strict` 在任一计划局不可用时导出后返回 1。实时快照按文件先后读取，末尾未写完的 JSON 行可能被跳过。最终统计需完跑后重算。

## 如何读表

[逐开局复算](STABILITY.md)使用同批所有方法均有有效成绩的交集。主表更新后运行
`.venv/Scripts/python.exe -X utf8 -B reports/SocialExec_20261220/stability.py`。
该脚本在删除任何开局前会核对主表的分母、分差与加权用量。它每次删除同一开局的所有角色和搭档，
与主表每次删除一个绝对差最大条件的口径不同。用 `refresh_all.py` 时两表会依次更新。

先看 `comparisons.csv` 的 `partner=ALL` 行，再分对手检查。ALL 和分层行使用相同原始记录，不能相加。CSV 以 UTF-8 BOM 写入，空白代表无可计算的值。

| 表 | 单位和读法 |
| --- | --- |
| `comparisons.csv` | 同一批、对手层、两臂。以 `pair_key` 对齐环境、种子、座位、对手和重复，`planned = n + excluded`。仅两臂均有效的 n 对用于两侧均值、胜平负、均差和中位差。胜负按主分数之差的符号计。两侧有不同错误时，多列原因可同时计入同一对。 |
| `pairs.csv` | 每个计划配对含双方状态、主分数和差值，缺失不补零。只列实际对手，避免 ALL 重复。 |
| `items.csv` | 每个 `item_id` 的有效配对数和均差。 |
| `arms.csv` | 单臂全部有效局的每局均值和各状态计数，两臂样本可能不同。 |
| `paired_metrics.csv` | 与主分数完全相同的成对样本，列出每项指标的每局均值、差和比值，基线为零时比值留空。 |
| `episodes.csv`、`issues.csv` | 每个计划局一行，以 run 和 record_key 关联。后者筛出不可用的局和有过错误或失败请求的局，含已恢复的有效局。 |

`trimmed_delta` 去掉绝对分差最大的一对后重算均差。并列时按 `pair_key` 字典序选首对，同时报删去任一并列对时的 `trimmed_min/max`。不满两对留空。这个敏感性检查只删一对，保留同环境其他对局。

`mean_delta` 让每个有效配对等权，`equal_item_delta` 先算各环境均差后让环境等权。默认 `--draws 5000 --seed 1701`，在每个比较层内按环境 `item_id` 整簇有放回抽取同样数量的环境，保留该簇的全部有效配对，重算配对等权均差。`bootstrap_low/high` 是重采样分布的 2.5% 和 97.5% 分位数。少于两簇留空。环境很少、缺失与表现相关、反复筛选多臂都会限制推断，不把回合或同环境的重复局视为独立环境。

## 核验与指标

清单结构错、计划不配对或出现计划外记录键会中止。逐局区分 `missing` 未落盘、`error` 只有失败记录、`duplicate` 多条非错误记录（即使一致也剔除）、`invalid_task` 与清单不符、`invalid_score` 解析失败或主分数缺失/非有限、`invalid_trace` 轨迹不可读取或终局、得分、用量等核验未通过。失败后仅一条非错误记录仍可验证为有效。主分数依据事件重算，不重跑模拟器。

- CT 用本座最终效用减初始效用，再减全局动作数，另列成交、退出和长度。
- RHS 在 `rhs_rounds.csv` 列双方动作、对手本轮选 1 的条件概率 q、实际胜负及是否切换。寻找者选 1 或躲藏者选 0 时 `p_win=q`，否则为 1−q。q 仅用于事后检查。整局主分为 50 轮胜负的 ±1 之和，`win_rate` 与 `p_win` 分别是实际胜率与条件胜率均值，`switch_rate` 以 49 次相邻转移为分母。
- Hanabi 在 `hanabi_moves.csv` 列行动方、动作类型、失命、得分增量、烟花总数和关键弃牌标记。团队主分在生命耗尽时归零，`fireworks` 保留已打出的进度。`focal_*`、`partner_*` 分开统计双方得分增量与失误。`after_hint_misses` 只计本座提示后紧接的一手失误，`hints_with_reply` 计有后续动作的本座提示次数，二者不表示因果关系。

## 成本与决策循环

`turns.csv` 每个有效局的本座决策一行。输入、输出、推理 token 分列，推理 token 可能已包含在输出中。模型调用、工具调用、Bash 记录及耗时、修复决策、策略安装与回放分别统计。`auto_decisions` 仅计回放直接提交成功且无模型调用的决策。`extra_calls` 与 `extra_*_tokens` 计每次决策首个模型调用之后的全部调用，包含修复等开销，不能直接归因为工具。`elapsed_s` 是整局耗时，`decision_s` 是决策耗时之和，`bash_s` 是 Bash 耗时之和，三者有包含关系。

`usage.csv` 单列各臂总消耗。无前缀用量来自唯一且任务匹配的完成记录，包含主分无效的局。`journal_*` 来自 `requests.jsonl`，涵盖已落盘的重试和未完成局，请勿与完成记录相加。`journal_present` 标识是否有账本，`unknown_usage` 计缺输入或输出用量的请求，未报告的 token 对求和贡献为零。`known_usd` 只合计已有报价，全部缺价时留空，`unpriced` 为无报价请求数。并发时各局耗时总和不等于批次墙钟时长。
