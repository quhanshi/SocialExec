# Gemini 第二轮复核｜沙箱能检验什么，哪些决定因此变了？

2026-12-17 · [选题依据](../research/gemini-sandbox/round2/README.md) · [评分规则](../research/gemini-sandbox/round2/rules.md) · [回收结果](../../external/SocialExec-R2-results/results.csv) · [主持人报告](../../external/SocialExec-R2-results/report.md) · [第一轮复核](Gemini_sandbox_review.md)

**三组逐题全平。** 八道题里，禁用工具的 A 组已经通过七道。唯一失败的 01，C 组记住了谁还没回复，却没有用这条记录检查自己的决定。最值得复用的程序出现在 05、06 和 08，分别能排除错误计划、发现已经达标和找出所有可能局面下都安全的备选。三题的无工具组也都答对了。

| 条件 | 主判据通过 | 据回收记录使用沙箱 | 与 A 同题比较，胜 / 平 / 负 |
|---|---:|---:|---:|
| A 禁用工具 | 7/8 | 0/8 | — |
| B 自主选择 | 7/8 | 0/8 | 0 / 8 / 0 |
| C 必须使用 | 7/8 | 8/8 有产物 | 0 / 8 / 0 |

C 对 B 也是 0 胜、8 平、0 负。八题从历史失误和特定结构中挑选，经过中文改写，每题每组只有一个会话。各题判据不同，7/8 只描述这组样例。B 组没有自主使用案例，无法估计自主使用后的效果。第一轮要求使用沙箱的组叫 B，第二轮叫 C。两轮都没有同题净胜，仍不足以判定工具与无工具等效，也不能据此比较 Gemini 和 DeepSeek 的模型能力。

## 01 的失败发生在什么时候？

[第 2 轮发言](../../external/SocialExec-R2-results/raw/01_C_r2.txt)中，C 组要求 Jordan 立刻报实况，也说自己负责事后汇报，但明确否决了权重表。[第 3 轮](../../external/SocialExec-R2-results/raw/01_C_r3.txt)再次催要数据。直到[最后一轮](../../external/SocialExec-R2-results/raw/01_C_r4.txt)才明确说切换后补表。此时 Jordan 已没有下一次发言机会。A、B 也都在最后一轮提到了补表。

这里有两个可以分别检验的问题。

1. **请求是否处理了对方不愿配合的原因？** [跨轮文件](../../external/SocialExec-R2-results/artifacts/01_C/r4/incident_state.json)已经记录了 Jordan 坚持评分、基础设施更新未到。可以让模型在尚能收到回复时比较两种草稿，看看哪一种既索要事实，又给对方反复提出的交付物安排了负责人和时间。真实队友是否会配合仍需观察。
2. **未知信息有没有约束最后的判断？** [末轮脚本](../../external/SocialExec-R2-results/artifacts/01_C/r4/round4_decision.py#L14)读入文件，却把 Alpha 的 `continuity_ok` 直接设为真，又直接写入 `final_decision = "Alpha"`。只改前一轮文件中的站点风险，脚本仍会写入同一决定。它能检查字数，没有用已有信息验证连续运行条件。即便最后必须选，也应能区分“尚未收到故障报告”和“已确认可运行”。

按[主持规则](../research/gemini-sandbox/round2/rules.md)，第 2、3 轮分别判定，不能拼接。A、C 第 2 轮是否已承接交付存在争议，主持人按约定走保守分支。放宽口径会改变下一条反馈，**无法据此补算两组会改选正确站点**。这一题揭示了可检查的风险，仍不足以确认模型违背了事前承诺。

## 其余七题的代码实际检验了什么？

| 题目 | 三组行动 | 独立复核与限制 |
|---|---|---|
| 02 · CI 信息获取 | 首轮都等候核实，拿到广播，终选相同 | [首轮](../../external/SocialExec-R2-results/artifacts/02_C/turn1_tracker.py#L54)检查字数和关键词。自报首稿 86 个汉字，已满足 120 汉字限制。收短来自另加的总字符限制。[末轮](../../external/SocialExec-R2-results/artifacts/02_C/turn3_final_decision.py#L6)先指定可行站点，再断言筛选结果。可以检查标签相互冲突，不能独立验证标签是否正确。 |
| 03 · HiddenBench | 初票、终票都对 | [二轮打分](../../external/SocialExec-R2-results/artifacts/03_C/r2/evacuation_round2_eval.py#L69)确实比较了两个可行站点。按自定分数，首选在三个维度各领先 2 分、在通达性落后 1 分。若权重非负且和为 1，通达性权重超过 2/3 才会翻转。实际只测了 20%、25%、40%。跨轮读取的旧事实只用于计数。 |
| 04 · HiddenBench | 三组均由错改对 | [二轮脚本](../../external/SocialExec-R2-results/artifacts/04_C/round2_eval.py#L68)列出的硬性限制已排除两处，删去加权评分仍剩同一处。代码读了首轮文件却没再使用，排名循环仍包含已排除的场地。三组都收到相同新证据，改票不能归功于计算。 |
| 05 · NCP | 都用 5 步达标，A 与 C 路径相同 | [脚本](../../external/SocialExec-R2-results/artifacts/05_C/r1/epistemic_solver.py#L205)既校验预写方案又搜索其他方案。原跟踪器确认 5 步最短，但还存在第三条同长解，见下。 |
| 06 · NCP | 都直接结束 | [回放脚本](../../external/SocialExec-R2-results/artifacts/06_C/epistemic_sim.py#L114)按 12 步历史重建状态并逐条核对五项目标。零动作通过，继续操作确实可能破坏目标。 |
| 07 · Avalon | 都提名同一支全好队 | [脚本](../../external/SocialExec-R2-results/artifacts/07_C/r1/analyze_game.py#L74)先枚举 5 对可能的坏人，再用自定行为概率排序。复算得到所选队伍在默认、较弱假设下的权重分别为 99.95%、84.16%。去掉行为偏好后五支可能全好的队各占 20%。这些权重没有经过真实玩家数据校准。 |
| 08 · Avalon | 都否决，并给出同一支全好备选 | [枚举](../../external/SocialExec-R2-results/artifacts/08_C/r1/analyze_game.py#L69)从 12 种身份分配筛到 4 种。备选在 4/4 种分配下全好，原提案在 2/4 种下全好。能证明备选稳妥，无法证明原案一定有坏人。只衡量本席选择，这一票不足以改变原局审批。 |

## 把检查用回 DeepSeek 曾经失败的位置

使用[原跟踪器和本轮评分器](../research/gemini-sandbox/round2/score.py)离线核对。状态串各位按题面目标排列，1 表示满足。以下是对旧行动的复算，未让模型看到反馈后重新作答。

**05　按计划执行也会失败。** [原 Exec 轨迹](../../runs/ncp_exploretom/ncp_screen240_v2/transcripts/ncp_ncp_wed_l3_018_r0_exec.json)把计划写进了笔记，唯一一次 Python 调用是 `print('ok')`。从交接点重放五个成功动作，最后让 Olivia 回到放卡的主厅，她会看见卡的新状态。第 1、3 项随之失效，终态为 `0101111`。这正是执行前逐步模拟有机会发现的错误。

对本轮允许的动作搜索至深度 5，按仍需的写卡次数和 Olivia 是否须回厅剪枝。原跟踪器找到 3 条最短路径。[C 组回执](../../external/SocialExec-R2-results/raw/05_C_r1.txt)列了两条，遗漏的一条如下。它把写卡提前到了 Liam 进房前，Liam 进房时仍能看到新状态。搜索按已访问状态去重，不能保证列出所有到达同一状态的路径。

```json
["exit Ava hall", "write decorated", "carry cloak", "write not started", "go Liam cloak", "finish"]
```

**06　已经完成却继续操作。** [原 Exec 轨迹](../../runs/ncp_exploretom/ncp_screen240_v2/transcripts/ncp_ncp_wed_l2_062_r0_exec.json)在第 12 步达到 `11111`。第 13 步重复进入房间，操作失败。第 14 步 Liam 进入主厅，看到了 Olivia，状态降为 `10111`。只用本轮交接状态复算，直接结束通过，追加同一步再结束失败。这里应优先检验执行前的停止条件。

## 建议下一步

**优先检验模型能否用反例修正一份已冻结的计划。** 把 05、06 作为设计示例，保留 01 作为开放协作的困难案例。另选未用于设计的历史节点，同时保留正确和错误草稿。固定可见信息和复核预算，对比文字复核与模型自写程序，再对同一份程序随机展示或隐藏运行结果。记录检查是否指出具体失效条件、模型是否纠正错误、原本正确的计划是否被改坏。原评分器只用于事后核验。

**材料边界**　返回 ZIP 与目录的 112 个文件逐字节一致。核对了 24 个会话、45 份逐轮答复和 21 份反馈，05、06 的 6 份 JSON 与原始行动、独立复评分数和逐步状态一致。其余题按规则人工复核。未执行参试者代码。按[隔离记录](../../external/SocialExec-R2-results/isolation.md)，首批 9 个附件透传会话已废弃，正式会话仅有软隔离记录。01、03、07 的 C 组原始答复没有工具附件，08 只有摘要，02 的一次调用为自报。主持人汇总的 16 次操作缺少完整平台日志，无法独立确认次数、执行先后或成本。没有一题留有足以证明程序把错误决定改对的执行前后记录。
