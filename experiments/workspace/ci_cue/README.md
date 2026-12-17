# 追问能否改变合作结果？

[前一轮单条发言重放](../../../docs/reports/CI_notes_mechanism.md) · [完整互动结果](../../../docs/reports/CI_cue.md) · [固定开场与提前公开](../ci_information/README.md)

## 完整互动

在同样的 Flash 1214、low 和 CI 原生判分下，保持[通用协作策略](../../../resources/skills/universal_v1.md)不变。Skill 已经要求查找未验证的约束并向队友澄清。沿用上一轮对照的原句，强调队友可能掌握尚未共享、足以改变决策的细节。

> Before committing, consider whether a teammate may have an unshared detail that could change your decision. If so, ask that teammate for the specific detail.

只在受测席位的互动回合追加提醒，放在原有工具说明之后。不修改终答指令、队友提示、裁判、步数或单次输出上限。每个开场的 Skill + 提醒与 Notes + 提醒成对随机交错，完整运行至环境结束。Notes 保有原有私有文件工具。无提醒的 Base、Skill、Notes、原始 Exec 直接取自上一批相同开场，核对开场哈希、模型、策略资源、评分器和预算。新旧批没有同时随机分配，跨批差异仅作探索。

- 主要对照为分散条件下的 Notes + 提醒减 Skill + 提醒，终点为官方 checker 判定的被测席位终答正确率。覆盖 19 个聊天场景，每题 3 个种子。同步记录首问分类、实际披露时点、严格通过、模型调用和 tokens。
- 提前公开对照每题只取种子 0。沿用 `Shared record` 事件，公开脚本队友持有的原文。脚本仍可能重述资料，不能用它的披露标志或严格通过率评价这一组。首问被判为具体请求也未必多余，仍有其他成员的资料可能需要核实。
- 开场哈希相同仅保证到被测席位首次行动前一致。后续队友回答允许分叉。配对中一方答对另一方答错表示净胜负，不能解释成同一模型在局内改对或改错。
- 先对每题的种子平均，再按场景等权。对场景差值整体重采样求离散百分位区间，按场景翻转符号求双侧 p。子组、过程和成本比较不校正多重性。报告中的用量区分被测者互动回合与全局请求。
- 成功跨轮读取要求路径和内容哈希与较早轮次的写入一致，读取非空。工具时点计入触发披露的当条发言，未触发者计至最后一轮。分析不按模型自选路径断言因果。

另做团队层面的探索性复算。对每名 `partner` 席位按原场景的答案规则检查终答，同时验证同一规则在被测席位上逐局复现官方的答案判定。只统计模型队友和被测席位，不计可能附带固定答案的脚本席位。球衣与回文题没有模型队友，团队层面排除这两题。分散组每种方法有 51 局、63 个模型队友终答。报告同时给出模型队友答对的票数、所有模型成员都答对的局数。后者按 17 个场景配对，不把同一局的多张票视为独立样本。

## 提及遗漏的单条发言对照

对每题选择受测者开口前只有一条脚本发言的最小种子，共 13 题。另 6 题原本由被测者先说，无法做同样处理。回文、疏散中心、分组余数和郊游题的脚本原话已有明显的省略提示，两种版本先做相同删改。保持题面、发言者、顺序和给出的事实一致，仅改变脚本消息最后一句。

| 版本 | 句子 |
|---|---|
| 中性 | That is what I thought worth mentioning for this decision. |
| 明示省略 | I left out one detail I thought wouldn't matter here. |

Skill、Notes 及各自加提醒的四种条件，每个版本各计划抽样两次，共 208 条。主比较是明示减中性的 `asks_specific` 率，在四种方法上等权。分方法差异是探索性比较。使用原有分类规则单次独立判读，打分请求不提供方法名或替换的末句。该实验改变了脚本原话，只测首条发言，不作为 CI 官方成绩。

初次完成 183 条，余额降幅保护触发后停止。追加预算后使用相同的冻结任务和原计费起点，以 0.80 美元的阶段阈值恢复，补完 25 条。最终分析覆盖全部 104 对。按场景重抽，采样序号用于对齐，没有锁定模型随机种子。

## 复算

在仓库根目录运行以下命令，只读报告表格。

```powershell
uv run --no-sync python -X utf8 scripts/analyze_ci_cue.py
```

完整对局原始记录保存在 `runs/ci_cue/` 及上批的 `runs/ci_information/`。用 `scripts/analyze_ci_cue.py --export` 核对冻结清单并重建两张表。生成工具的 `preview` 不发请求。实际调用需要传入独立的账户余额降幅阈值，网关延迟记账和在途请求可能使实际降幅超过阈值。

完整互动的两批生成入口为 `scripts/ci_cue.py run --stage distributed` 和 `scripts/ci_cue.py run --stage early`，本次分别附加 `--max-balance-drop 1.55` 与 `--max-balance-drop 0.61`。线索实验入口为 `scripts/ci_cue_signal.py run`，本次附加 `--max-balance-drop 0.20`。后两批共享账户且记账时间重叠，各阶段余额降幅不能直接相加。

## 同期交叉对照与跨基准验证

[两套任务联合结果](../../../docs/reports/CI_HiddenBench_cue.md) · [逐题复算](../../../scripts/analyze_cue_comparison.py)

两个环境均采用 Flash 1214、low，受测成员沿用原 Skill，有无文件工具与以下三种讨论提示交叉。原组不追加文字，另两组仅在被测者每次讨论时追加一句指令，其他成员、初始判断、终答和判分指令不变。

- **一般核验，23 词**　Before committing, consider whether the evidence you have reviewed supports your decision. If needed, check the specific details and reconsider your conclusion carefully.
- **定向询问，25 词**　Before committing, consider whether a teammate may have an unshared detail that could change your decision. If so, ask that teammate for the specific detail.

在每种环境内按开场分块，六组同时期随机交错执行。主比较为已有定向提醒时 Notes 减 Skill 的被测者最终正确率。另一项关注的比较在两种工具条件上平均，考察定向提醒相对一般核验的增量。其他比较仅作探索。重采样按题保留所有方法、种子、发言和票，成对交换做双侧检验。两个基准分开统计，不合并票数。下列命令从项目根目录运行，生成步骤顺序执行，阶段阈值针对网关余额降幅，延迟入账会导致跨阶段记账。

### HiddenBench

从固定的 65 题中排除既往 12 道开发题，使用全部 53 道留出题，种子 0。沿用原生发言规则，讨论两轮后终投。每题轮换一名被测者。先执行一次共同前缀，冻结每位成员的初票与理由、被测者第一次发言前的公开消息。对所有方法逐个重放这些操作，之后其余发言和每张终票独立生成。其他人看不到私有初票或笔记。被测者的文件工具限于 Notes 讨论和终投。不更改个人材料或分配。原 15 轮结果只作背景，不比较绝对差值。

```powershell
uv run --no-sync python -X utf8 scripts/hb_cue.py prefix --max-balance-drop 0.60
uv run --no-sync python -X utf8 scripts/hb_cue.py main --max-balance-drop 7.65
uv run --no-sync python -X utf8 scripts/hb_source_vote.py run --max-balance-drop 1.10
```

### CI

使用同一批 19 个已有聊天场景和 3 个固定开场种子。仅分散条件，脚本决定是否披露，发言后的发展不冻结。不复用之前的终局成绩。检查 342 个首请求的公开历史和基础提示，确认只有实验设定部分不同。无参数可离线预览。

```powershell
uv run --no-sync python -X utf8 scripts/ci_cue_factorial.py --max-balance-drop 5.90
```

### HiddenBench 终投诊断

取 Skill 原组和 Skill + 定向提醒组的 106 段真实讨论，不按成败筛选。重构被测者本人终投时可见的对话。禁止工具，仅重投该成员一票。其余成员的票和答案键均不进入输入，按 53 题配对。所有终投都重新生成，包括对照。诊断不会修改正式讨论或票数。

1. 资料和编号说明。原样、只说明资料可能分散、只说明编号局部有效、两句都说明。每种各 106 票。主比较为同时说明减原样。
2. 资料来源。保留原对话、追加队友持有的各条原文、追加相同原文并标为已核验的任务记录。后两种只改来源标题。用原 Skill 和仅终投撤掉 Skill 两种条件，各自独立抽样两次。重点看带 Skill 时的来源标题效应以及撤掉 Skill 后该效应是否变化。追加信息由评测端提供，含自然讨论中可能从未披露的内容，只用于反事实诊断。

```powershell
uv run --no-sync python -X utf8 scripts/hb_provenance.py run --max-balance-drop 1.60
```

### 离线检查

```powershell
uv run --no-sync python -X utf8 scripts/analyze_cue_comparison.py
uv run --no-sync python -X utf8 scripts/hb_source_vote.py summary
uv run --no-sync python -X utf8 scripts/hb_provenance.py summary
```

如有本地归档，第一条追加 `--export`，后两条把 `summary` 换成 `export` 可核对冻结清单并重建表格。

### 来源核验条款的讨论消融

看到来源标题诊断结果后设计。沿用同 53 题和共同前缀，无文件工具，四组全部在被测者讨论时追加定向询问。仅从被测者第一次发言起到终投，分别使用原 Skill、只删第一条、重写第一条、撤掉整份 Skill。初投相同，后续其他成员自然响应。第一条的删除或重写只改该段，原文开头、编号和文末示例照旧。主比较是只删第一条减保留原文的个人终投正确率。该研究复用了用于发现现象的题目，属于探索性复核。

```powershell
uv run --no-sync python -X utf8 scripts/hb_rule_ablation.py run --max-balance-drop 2.10
uv run --no-sync python -X utf8 scripts/hb_rule_ablation.py summary
```

重写段和四组原始文本指纹见[脚本](../../../scripts/hb_rule_ablation.py)及其生成的本地冻结清单。用 `export` 替代 `summary` 可复核所有局的开场、初投、终票和席位范围，并重建明细。

### 收尾对照 · 同一句定向提醒下交叉开关 Skill 和 Notes

四组为 `base`、`skill`、`notes_no_skill` 和 `notes`，组名均省略共同的定向提醒。只有被测者在讨论中收到提醒。主比较为无 Skill 时 Notes 对 Base 的个人终答正确率增量。次要比较包括有 Skill 时的增量、两种增量之差、团队表现和文件读回。按题配对，CI 先在题内平均两个种子。不同环境分别报告。没有重新测试 Python，也没有改变队友报告的真假。

- HiddenBench 复用 53 题的初投与被测席位开口前的公共消息。仅从首次发言起改变条件，后续两轮讨论和终投重新生成。初投沿用原 Skill 生成的版本。
- CI 复用 19 道聊天题的种子 0、1，共 38 个开场。每个开场内四组随机交错，使用原任务的脚本队友。运行前逐一核对四组首个决策的消息、工具与提示差异。

从已导出表格复算不发请求。有本地原始记录时加 `--export` 可重新核对归档并生成表格。两个运行脚本不带预算参数时只做离线核对。

```powershell
uv run --no-sync python -X utf8 scripts/analyze_cue_close.py both
uv run --no-sync python -X utf8 scripts/hb_cue_close.py
uv run --no-sync python -X utf8 scripts/ci_cue_close.py
```

本次付费运行给最后两条命令分别追加 `--max-balance-drop 1.55` 和 `--max-balance-drop 2.35`。该值是网关余额降幅停发阈值，扣费可能延迟，已发出的请求仍会计费。沿用相同运行目录会跳过已完成的记录。
