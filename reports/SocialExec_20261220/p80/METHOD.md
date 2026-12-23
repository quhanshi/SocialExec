# P80 如何判断工作区由谁编写，收益来自哪里

[事前方案](PLAN.md) · [固定分组](schedule.json) · [版本与文件](selected.json) · [来源核对](audit.json) · [逐批对照](scorecard.csv)

## 可执行程序的来源

这里的“纯模型版”指策略代码由模型编写。研究者提供基准接口、通用脚手架、研究方向、开发条件和选版流程，模型负责实现策略、计算函数、自测和说明。初始程序生成与选版仍需要研究者组织，实验没有验证无人干预的持续自我改进。

- [通用入口](../../../src/socialrsi/workspace/shell_lib/starter/auto.py)只接收本席可见输入、固定可复现随机流、调用程序及保存当局记忆。新对局从同一份初始快照开始。入口不带领域策略。
- RHS 每份候选的四个可编辑文件来自同一份 DeepSeek 回复。写入快照时只解析文件边界并规范文件首尾换行。每份实际运行的工作区，都用[来源校验器](provenance.py)从原回复还原并比较。没有手改模型代码、按席位拼程序、手工改判或调用 R18。
- [生成器](author.py)初筛会拒绝多输出的入口和显式随机数播种。第一次计分之前，统一允许与模板正文逐字相同的多余入口，以及仅在独立自测文件中固定随机数。保留原始初筛记录，最终采用各轮的 `admissible.json`。策略内重置随机数、缺失文件、回复截断、缺失结束符或未通过自测都不进入排名。让模型修复后，作为新编号从头验证。
- CT 和 Hanabi 的最终程序沿用 P66 的模型生成与模型修改记录。P65 起始版本检查网关回执与快照，P66 的修改可以从原回复及父版本重新构造。RHS 如有模型祖先也按此核对。每项都验证固定通用入口未变。

## 两层选择和一次参考

先在 12 个已见开发条件上跑每份通过自测的程序。这些条件来自 3 个基础编号，包含重复和对手组合。藏方、搜寻方与两种对手组成四个组合，各有 5、4、1、2 局。程序按四个组合的均分等权排序，同分时先比较最差组合，再按编号排序。[开发集计分](develop.py)和[尝试清单](attempts.csv)区分开发排名与实际过线。

A 批沿用 P79 的 S06 纯文本对照。按每轮开发排名依次评估，首个完整批次均分严格领先的程序锁定，才允许在新种子上请求纯文本。新种子失败后，该批转为已见条件。换版必须重新通过 A 和已见失败批，再验证新种子。预留的 C 始终在同版通过两批以后运行一次，不根据其表现改版。

S08 首次验证失败后，[预先登记的候补条件](schedule.json)从 S07 的首次重复开始。重复沿用原基础编号及开局摘要，环境种子按原编号对应的整数加 1,000 乘重复号生成。[原生初始化](../p67/world.py)核对实际种子，[对手进程](../../../src/socialrsi/adapters/benchmarks/rhs/tomsup_worker.py)用它初始化随机数。重复可以检验新的随机轨迹，衡量不了迁移到全新任务设定的能力。S09 保持为独立基础编号，仅用于 C。

RHS 每批一个基础种子、两个席位条件，各 50 轮。固定为藏方对 ToM2、搜寻方对 WSLS，不能由这两局分离席位差异和对手差异。每个条件都从开局实际执行到终局，程序与纯文本各自面对随历史变化的对手。首次计分时在原生引擎内逐手回放。封存后仅凭动作、得分、终止原因和哈希即可复核各个决策。首批多次筛选、每批样本少、达到条件即停，都会限制外推。

## 对照怎样解读

[开发局动作变化](dev_changes.csv)把每份完整候选与模型祖先 R4 在相同开发条件下比较。[逐版汇总](dev_totals.csv)中的胜平负按原生终局分差统计。“首次分歧”指两条轨迹从相同开局开始第一次选择不同动作的轮次，之后即使动作相同，双方观察到的历史也可能不同。

[同种子对照](matched.csv)仅用于比较冻结的纯模型版与 P79 混合版。S06 是共同开发条件，另两个旧条件 S07 和 S11 在本轮通过两批后、C 之前执行。旧方法和纯文本均用已保存的结果。首次分歧当轮两者面对相同历史，之后的分差包含对手反应和策略差异，无法归因于单独一个动作。不同程序也可能产生完全相同的动作。

## 用量和复核

模型为 DeepSeek V4.1 Flash 1214，推理强度 low，每次请求的最大输出 32,768 token。作者只得到公开规则、通用模板、授权的模型程序或开发诊断。新纯文本对照通过 [P67 原生接口](../p67/text.py)接收本席可见输入。种子、对手标签、隐藏状态、人工策略和其他方法答案不出本机。

[账单](usage.json)区分确认费用与保守记账。每个 HTTP 请求先预留 0.06 美元，有确定费用后据实结算，未定价的失败保留预留额。生成与每批新对照各自受 3 美元上限约束。每份对照只生成一次，恢复时逐手核对输入摘要，已完成的请求不重复计费。

在新检出的仓库中，先按[基准环境说明](../../../docs/benchmarks_5tom/README.md)将 CT 上游仓库检出到 `external/Theory-of-Mind-in-LLMs`，固定版本为 `21fcdb90aed7d1d2c950c808b07c80eb45d84bc5`。离线汇总会核对上游提交并读取棋盘。该依赖与本机请求流水均未纳入 Git。

以下命令在仓库根目录运行，检查快照来源、开发排序、配对、停止顺序、费用和留出清单，无须向模型发请求。保留本机请求流水及逐局缓存时，第二条可以额外传入 `--check-logs`，交叉核对每局记录、纯文本首手输入摘要与请求计费。

~~~powershell
.venv/Scripts/python.exe -X utf8 -B -m pytest -q reports/SocialExec_20261220/p80
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p80.report
~~~

[运行器](trial.py)在隔离环境逐手执行工作区的动作，没有给在线模型二次裁决权。普通 SocialExec 可以通过 `--initial-workspace` 加载对应快照，模型届时可修改程序或选择不采纳。这里的成绩只适用于冻结程序直接执行的条件。

## 复用选定程序

以下命令只预览任务配置。三项均已核对 `api_calls` 为 0，`initial_workspace_sha256` 与[冻结清单](selected.json)一致。预览不会生成新对局成绩。

~~~powershell
.venv/Scripts/python.exe -m socialrsi rhs preview --split screen --limit 1 --roles seeker --opponents WSLS --arms A SocialExec --initial-workspace reports/SocialExec_20261220/p80/programs/p03.json
.venv/Scripts/python.exe -m socialrsi ct preview --split screen --limit 1 --arms A SocialExec --initial-workspace reports/SocialExec_20261220/p66/snapshots/ct-c5.json
.venv/Scripts/python.exe -m socialrsi hanabi preview --split screen --limit 1 --arms A SocialExec --initial-workspace reports/SocialExec_20261220/p66/snapshots/hanabi-h22.json
~~~
