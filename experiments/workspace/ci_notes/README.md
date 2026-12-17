# 文件工作区如何改变追问？

[结果与证据边界](../../../docs/reports/CI_notes_mechanism.md) · [离线复算](../../../scripts/analyze_ci_notes.py)

第一批使用 [CI 信息可得性对照](../ci_information/README.md)分散条件的 Base 轨迹。只重放一个受测席位，冻结当时可见的频道，不调用队友。两个时点分别统计。

- 首轮有 19 个场景、57 个开场，按完整首请求去重后为 41 种输入。
- 第二轮有 14 个场景、34 段历史。Base 第一条未获披露，脚本回复后仍有一次发言机会。首轮的模型原话也在公共历史中。沿用 Base 的对话，不带入先前工作区内容。

六种方法各重复 3 次，按固定随机顺序交错发起，共 1,638 条自然发言。所有组共用同一个 Skill。Flash 1214、low，沿用项目的单轮预算。每条分支从空的私有目录开始。

| 组别 | 工具 | 系统提示末尾 |
|---|---|---|
| skill | 无 | 原始 Skill |
| ready | 无 | 另加 `Private workspace status: ready.` |
| empty | 无 | 另加 `Private workspace status: empty.` |
| list | 只列目录 | 保持原始 Skill，去掉工具定义中指向读文件的句子 |
| menu | 列目录、读取、写入 | 保持原始 Skill |
| notes | 同 menu | 追加现有 CI 互动回合实际使用的工具说明 |

**主要比较**为第一条发言中 notes 减 skill 的具体请求率。menu 与 notes 的区别只在额外的界面说明，包括工具可选、文件路径、私有步骤和如何对外发言。ready 与 empty 的区别只有一个词。这是无工具的被动状态提示，不含额外生成步骤。list 与 menu 在工具数量及描述上均有差异。不按事后是否调用工具推断其效果。

**空目录回执对照**。第一次响应只有一次 `private_list` 调用且真实回执为空时，保留相同系统、公共历史、第一条助手消息和工具调用。在正常路径之外独立重放两次，分别返回原始空目录和仅确认成功的 `{"ok": true}`。两边都追加同一句收尾指令，关闭后续工具，各生成一次公开发言。两种顺序随机交错。这里检验的是在已主动查目录的情况下明确展示空清单的增量。仅确认成功仍可能被理解成没有文件。

**判读与复算**。从归档的 CI 分类请求中替换待评消息，逐条打乱，隐藏条件和轮次编号。用同款模型关闭推理、温度 0 判读 `asks_specific`。另混入旧批 Base、Skill、Notes 的 171 条首轮发言，核对与原脚本标签的一致性。正式互动的双评与这次单次评分有区别。发言本身可能透露条件。没有发言按未命中处理。

主表按场景内平均、场景间等权。对场景差值整体重采样，离散卷积求 95% 区间，配对交换求双侧 p 值。回执对照的各场景入选数不同，用 20,000 次场景重采样。其余对照为探索性，未校正多重比较。该设计测量发言，无法直接推出真实披露与通过率。

## 第二批补问

筛选同一批完整对局中 Skill 和 Notes 第一轮没有获得披露、脚本回复允许继续的历史。两组分别有 35 和 28 段，共 16 个场景。63 段公共对话互不重复，也不与前面 34 段相同。前序 Notes 没有留下已写入文件。固定各自的公共历史，重新分配当前回合的方法，四组各重复三次，共 756 条发言。

主比较仍为当前回合 Notes 减 Skill。两者各加一组附带以下提醒的条件，次要比较为提醒对 Skill 的增量，以及已有提醒时 Notes 的增量。保持相同分类标准，每次发言后用独立请求单次判读。生成调用数与 tokens 不含判读。没有新场景或真实队友回复。

> Before committing, consider whether a teammate may have an unshared detail that could change your decision. If so, ask that teammate for the specific detail.

## 运行

```powershell
uv run --no-sync python -X utf8 scripts/ci_notes.py preview
uv run --no-sync python -X utf8 scripts/ci_notes.py generate --max-balance-drop 1.8
uv run --no-sync python -X utf8 scripts/ci_notes.py rate --max-balance-drop 1.1
uv run --no-sync python -X utf8 scripts/ci_notes_transfer.py --max-balance-drop 1.4
uv run --no-sync python -X utf8 scripts/analyze_ci_notes.py --export
```

生成与评分按各自的账户余额降幅停止新请求，延迟扣费和在途请求可能超过阈值。第二批依赖完整对局归档与第一批生成结果。只复算时单独运行最后一行并省略 `--export`，从随报告保存的表格读取数据，不发模型请求。
