# 三项交互任务的可选基线

要在 P67 的既有条件上补齐同模型基线，见 [P68 分批运行与续跑命令](../../reports/SocialExec_20261220/p68/README.md)。首批和全量共用同一份实验清单。

在 `ct`、`rhs` 和 `hanabi` 的 `preview`、`smoke`、`run` 中用 `--arms` 指定被测方。原有默认列表保留，`--opponents` 和 `--partners` 仍然只决定另一席。

[方法注册表](../../src/socialrsi/agents/social_tom/baseline_specs.py)新增 24 个可选方法。其中 7 个调用同一推理模型，17 个在对局中无需模型。跨游戏的同名方法只计一次。

## 同模型推理对照

沿用同一模型、推理档位、每步预算、信息边界和原生判分。对论文方法的实现都按本仓库的协议做了适配，报告结果时应标为 adapted，并列出适配内容。原有 A、T、H、CAC 仍可单独或混合使用。

| 方法 | 适用 | 本仓库的实现 |
|---|---|---|
| CodeAct | 三项 | [CodeAct](https://proceedings.mlr.press/v235/wang24h.html) 的交互式 Python 路径。模型可读 `obs`、打印、按反馈继续计算、用 `submit(action_dict)` 提交或直接答原生 JSON。每个决策重新建解释器，无领域库。 |
| CodeActMemory | 三项 | 本地消融。解释器和变量保留到单局结束，刷新本席观察。每手都可以查询先前定义，超时后清理会话。 |
| Notes | 三项 | 本地文本记忆对照。每手可输出私有 `_memory`，覆盖上次记录，最多 1,600 个字符。 |
| KR | CT | [K-Level Reasoning](https://aclanthology.org/2025.naacl-long.370/) 的两层适配。先给公开局面推测对方目标和回应，再加本席私有目标做决定。第一步看不到任一真实目标或本席初始效用。 |
| Structured | RHS | [Xie 等人的结构化对手建模](https://arxiv.org/abs/2610.17310)。四个字段保存模式、对手下一步、角色最佳回应、最终选择。提交最后一项，另记角色一致性和是否遵循预测。 |
| Sherlock | Hanabi | [Sherlock](https://proceedings.mlr.press/v306/ramesh26a.html) 的双人适配。给出提示排除后的候选集合，要求模型估计各槽可打概率与全部合法动作的评分。单独记录附加字段完成情况，概率由模型估计。 |
| Mycroft | Hanabi | [Mycroft](https://proceedings.mlr.press/v306/ramesh26a.html) 的双人适配。保留本局多轮对话、本席正向标记和最近公开动作，由模型在记忆中维护排除信息和槽位移动。 |

CodeAct 两组都允许直接作答。需要检验工具贡献时，应一起报告 Python 使用率、每局复用次数、模型调用和实际用量。KR 有两次推理，统一上限不保证实际计算量相同。适配实现见 [inference_baselines.py](../../src/socialrsi/agents/social_tom/inference_baselines.py)。

## 零局内推理对照

| 方法 | 适用 | 来源与用途 |
|---|---|---|
| Frozen | 三项 | 借鉴 [Code as Policies](https://arxiv.org/abs/2209.07753) 的本地控制组。评测前写一次程序，冻结后在相同任务中复用。单列生成、修复和执行开销。 |
| R18Script | 三项 | 直接采用 [R18 领域程序](../../src/socialrsi/agents/social_tom/deliberation/decision_value.py) 的建议。与包含模型判断和复核的完整 R18 分开报告。 |
| ToM0、ToM1、ToM2 | CT | [Colored Trails](https://arxiv.org/abs/2612.24649) 的上游 Agent_ct。由本席观察重建局面，对方目标用固定占位值，每局独立初始化。 |
| ToM0、ToM1、ToM2、WSLS | RHS | 独立 tomsup 1.4.1 进程控制被测席。首轮输入为空，后续只给上一轮对方动作。 |
| Random、FP | RHS | 均匀随机、根据已完成轮次的对方经验频率做最佳回应。平局随机。 |
| Alternate、BestLag、Conditional、Gated | RHS | 轮换、1–3 阶滞后关系、上一对联合动作的条件频率、带样本量和边际阈值的条件频率。用于解释规律利用。 |
| IGGI、Piers、Internal、Outer | Hanabi | [既有规则搭档](https://arxiv.org/abs/2004.13291) 的本地双人 HLE 移植，改为由被测席的可见信息驱动。 |
| SmartBot | Hanabi | 使用 [上游 C++ 策略和本地双人桥接](../../resources/benchmarks/hanabi/smartbot/README.md)。对方手牌可见，本席真实手牌不可见，动作发生后才获得公开揭示。 |

被测席随机种子由任务、题目、本席和重复编号决定，不携带搭档身份。纯本地批次不需要网关凭据。混合批次需要 `--max-balance-drop`，预览中的模型调用量只计算需要推理的席位。详见 [local_baselines.py](../../src/socialrsi/agents/social_tom/local_baselines.py)。

## 最小用例

以下命令在仓库根目录运行。前两条仅预览计划，第三条使用已有 RHS 首稿与两种脚本配对，限定一个条件。测试自动应答链路可用 `smoke`，它不会请求真实模型。

```powershell
.venv/Scripts/python.exe -m socialrsi ct preview --split offline_dev --items ct_b02 --seats P0 --opponents ToM0 --arms A T H KR CodeAct CodeActMemory Notes ToM0 ToM1 ToM2 R18Script
.venv/Scripts/python.exe -m socialrsi hanabi preview --split offline_dev --limit 1 --partners iggi --arms A T H CAC Sherlock Mycroft IGGI Piers Internal Outer SmartBot R18Script
.venv/Scripts/python.exe -m socialrsi rhs run --run-id rhs_frozen_demo --split screen --limit 1 --roles seeker --opponents WSLS --arms Frozen R18Script Alternate --program reports/SocialExec_20261220/p64/programs/rhs-01.json
```

依赖沿用 [五项任务指南](README.md)。另需为 Frozen 和两种 CodeAct 准备本地 Docker 镜像 `socialexec-ci:py312`。只有选择 SmartBot 时才需要按其说明编译 C++ 桥接程序。

## 冻结程序接口

`--program` 仅与 `--arms Frozen` 一起使用。输入为 UTF-8 JSON，含 `format="socialrsi.frozen.v1"`、`benchmark`、`source` 和 `sha256`。摘要取 Python 源码字符串的 UTF-8 字节，保留换行。一个批次接受一份程序，比较多稿时分别指定运行编号并按 `pair_key` 合并。

入口为 `decide(obs, memory)`，返回原生动作字典。`obs` 每手从本席可见的 JSON 数据重建。`memory` 及模块变量局内保留，每局清空。只在断网容器中执行，每次限时 3 秒。程序错误或动作非法时保留无分记录，不借模型修复。源码、局面、镜像和逐手动作可交叉核对。[冻结样例](../../reports/SocialExec_20261220/p64/programs/rhs-01.json) · [三项接口与提示](../../reports/SocialExec_20261220/p64/prompts.json)

## 结果解读

同模型主表适合比较 A、Notes、CodeAct、CodeActMemory、原有通用基线、各任务推理方法与完整 SocialExec。脚本参照和自主编程另表呈现。若要判断预制程序的边际贡献，优先比较同条件的 Frozen、R18Script 与完整 R18，并保持搭档、座位、起局和重复编号一致。

[P64 的单步核对](../../reports/SocialExec_20261220/p64/harness_checks.json)和[本地执行记录](../../reports/SocialExec_20261220/p64/local_checks.csv)只用来检查网关和动作接口。[程序分析](../../reports/SocialExec_20261220/p64/README.md)使用 18 个开发条件，不能替代独立留出评测。

## 给 SocialExec 预加载任务工作区

`ct`、`rhs`、`hanabi` 都支持在 `preview`、`smoke`、`run` 时用 `--initial-workspace` 传入 [P65 工作区快照](../../reports/SocialExec_20261220/p65/snapshots/)。这个选项只对标准 `SocialExec` 生效。同批次的文本组、其他工具组和脚本组都不会载入这份代码。省略该参数即可沿用空白起局。

```powershell
.venv/Scripts/python.exe -m socialrsi rhs preview --split screen --limit 1 --roles seeker --opponents WSLS --arms A SocialExec --initial-workspace reports/SocialExec_20261220/p65/snapshots/rhs-feedback.json
.venv/Scripts/python.exe -m socialrsi ct smoke --limit 1 --seats P0 --opponents ToM0 --arms SocialExec A --initial-workspace reports/SocialExec_20261220/p65/snapshots/ct-feedbackfixfix.json --run-dir runs/p65_smoke_example
```

`preview` 显示工作区指纹。`smoke` 使用脚本模型和本地隔离容器，可验证命令、文件与动作接口。`run` 会按常规设置计费。做空白与预加载的同模型对照时，分两个运行目录执行，保持起局、席位、搭档、重复号和预算相同，按 `pair_key` 核对。

每个新席位从同一快照复制五个文件。通用 [auto.py](../../src/socialrsi/workspace/shell_lib/starter/auto.py) 从 `w.c` 和 `w.moves` 取当前可见信息，调用 `strategy.advise(c, moves, memory)`。返回值是一个原生动作字典和一个简短的依据字典。模型可查看 `GUIDE.md`，修改 `strategy.py` 或 `signals.py`，运行 `python checks.py` 和 `python auto.py`，也可以选择其他合法动作。

首次决策前自动运行一次 `auto.py`。自动执行失败会暂停，修复后可用 `python auto.py` 重新启用。同一轮重跑会先回到本轮写入前的记忆，避免同一条观测重复计数。`memory.json`、局内编辑和工具日志只留在本席本局。实验清单、任务和逐轮审计都记录初始 `initial_workspace_sha256`。

构建自定义快照时，从 [starter](../../src/socialrsi/workspace/shell_lib/starter/) 读取五份文件，保留通用入口。用 [InitialWorkspace.build](../../src/socialrsi/workspace/initial.py) 生成经过路径、大小、任务和内容校验的对象，再把 `export()` 的结果按 JSON 保存。宿主机只处理源码数据。哈希用于追踪内容一致性，运行代码仍须使用隔离容器。

[P65 的程序独立成绩与真实单步验证](../../reports/SocialExec_20261220/p65/README.md)分别回答程序能否提供优质建议、模型是否能自主使用这些建议。

[P66](../../reports/SocialExec_20261220/p66/README.md) 选出了三份经过两批开发条件筛选的工作区。将 `--initial-workspace` 指向对应的 [RHS R4](../../reports/SocialExec_20261220/p66/snapshots/rhs-r4.json)、[CT C5](../../reports/SocialExec_20261220/p66/snapshots/ct-c5.json) 或 [Hanabi H22](../../reports/SocialExec_20261220/p66/snapshots/hanabi-h22.json) 即可复用。默认配置保持不变。P66 的分数衡量逐手采纳程序建议时的表现，真实模型可以另选动作。
