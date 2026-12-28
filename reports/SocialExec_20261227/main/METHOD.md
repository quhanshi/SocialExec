# 如何运行与核对

这批开发实验使用 [主方法](../../../src/socialrsi/experiments/socialexec_main/) 的统一入口。先从仓库根目录运行。初始工作区位于 [frozen](frozen/)，配置、逐请求回执和原始对局保存在本机的 `runs/socialexec_main_20261227`。报告不导出密钥、模型推理过程和私人文件操作的原文。

本报告保留原实验名称。当前整局入口保留 `full`、`scope`、`program`、`text`。早期的 `main`、强制计划登记 `intent` 和注入额外复查提示的诊断代码见重构前提交 `debd350`。当前选项与权限见[运行时设计](../../../docs/SocialExec_工作区运行时设计.md)。

## 方法和条件

| 名称 | 选择动作的方式 | 用途 |
|---|---|---|
| full | 模型决定本轮行动和后续授权，程序按最新观察重算，出现复查信号就交还，提交前独立检查 | 修订后的主方法，也是默认组 |
| intent | 额外要求明确填写新计划或空值 | 观察登记要求对计划落实和成本的影响 |
| scope | 提示模型分开判断本手例外与持续接管的必要性 | 观察连续手动控制、自动交还、整局得分与开销 |
| main | 第一版融合流程，保留当时的字段解析和预测时序 | 原 36 局开发记录 |
| program | 冻结程序每轮直接执行 | 检验模型接管的增量 |
| text | 模型仅依据公开规则、可见状态和历史逐手选择 | 新的同设置纯文本对照 |
| recheck | 原样重跑 full，只更换推理线路 | 在原有纯文本使用的第二条线路复查 CT |

条件按 [清单](conditions.json) 的任务、协议、席位、互动对象、环境种子和重复编号配对。环境初始化后还校验开局摘要。每局独立推进。扩展任务先按同一开局分配线路，同一开局的两席一起分配。

| 条件组 | 数量 | 来源 |
|---|---:|---|
| paired | 36 | 前一批 24 条花火、10 条 CT、2 条 RHS |
| extra | 96 | F001–048 与 R001–048，自定义开发开局 |
| boards | 58 | C001–058，29 张额外 CT 棋盘 |
| roles | 18 | S001–018，8 个 RHS 基础开局，两席和一次种子重复 |

## 离线检查

```powershell
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main status
.venv/Scripts/python.exe -B -X utf8 -m pytest -q tests/social_tom/test_socialexec_main.py reports/SocialExec_20261227/main/test_analyze.py
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.analyze
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.audit
```

`analyze` 和 `audit` 默认只读。附加 `--export` 可重新生成结果表。前者读取历史及当前得分，后者检查提交者、交还原因、计划、版本、实际反馈及每次请求摘要。

额外的离线检查通过下列命令运行。第一条重新模拟分歧后的得分，第二条核对排除历史候选后的纯程序对照，附加 `--verify` 可重放全部新生成的程序。仅复用已保存的模型代码和反馈。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.branches --export
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.fresh --export
```

完整离线重放需要本地回执和原生 Docker 镜像。下面的命令重新执行程序和真实环境，遇到缺少或变化的请求即停止。不会补发推理。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main verify --arm full --group all --workers 3
```

## 运行和续跑

下列 `play` 命令会对缺少的决策发起模型请求，纯程序除外。重复同一命令会跳过已有的完整对局。在未完成的局内，只有请求内容与指纹均相同才复用回执。每轮最多 5 次模型回复，包括至多 3 次工具操作。一个被指出具体冲突的动作只允许一次有效确认或改选。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main play --arm program --group all --workers 3
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main play --arm full --group all --shard paid --route galaxy --workers 14
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main play --arm full --group extra --shard free --route sybil --workers 2
```

`galaxy`、`second` 依次使用用户选定的本地配置。地址必须与指定线路一致，首次调用后账户与预算锁定。每次先预留费用，再按回执结算，并用余额差额复核。意外断连的未确认请求保留全额预留。`settle --route galaxy` 更新余额，`recover --route galaxy` 在进程停止后标记传输中断并保留预留额。封账后才能启动下一条付费线路。免费线路使用环境变量 `SYBIL_API_KEY` 或进程内隐藏输入，按响应退避，单独保存请求数和 token。

## 方法检查

逐局来源按实际请求分组。若某一局跨线路续跑，按回执列出两条线路。终局文件的写入进程单独保存。没有行动机会的局仍计入收益，不计模型调用。付费线路暂停至少三分钟，余额差与全部成功回执核对一致后，可以用 `confirm --route galaxy` 将成功请求的预留额按回执结清。断线未确认的预留保持不变，未查到账的请求也不能释放。

受控计划诊断接入原先的花火规则引擎，只重做两种可见历史下的最后一次选择。用下面的命令读取旧登记记录、核对公开输入、离线复现选择并执行原评分器。对局版本和已有的授权不变，禁用交还时仅屏蔽计划这一个暂停信号。9 个原本就要手动决定的起点复用同一次回答。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.commitment verify
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.commitment verify --contrast
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.revision_probe score
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.guard_fork verify
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.judgment verify
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.check_timing --screen
```

第二条在 24 个已授权起点上核对普通接管和重新判断目标的补充对照。同一起点的两条路径一起计分，按牌堆重采样。`commitment_effects.csv` 的 `gains` 和 `losses` 是指标由 0 变 1 和由 1 变 0 的起点数。误用旧目标这一项越低越好。

第三条读取 49 次预测失准交还时保存的修订判断，重新写出得分和统计表，不再重建当时额外注入的复查会话。`revision.csv` 区分预览与实际启用。未启用的预览仅供诊断。历史与后续的分界是此次复查，复查当轮两边均不计。没有产生可用新版本的时点不计算新旧差异。

第四条在首次提交前冲突的同一份草稿上，核对保留和取消复核的两条续局。原始开局、公开观察、先前动作、本手草稿与授权都要一致。从首次复核起，两组分别请求模型。最终比较见 `guard_effects.csv`。与 `guards.csv` 中固定后续程序、逐手改变草稿的局部诊断分开使用。

第五条在 32 段已配对 RHS 历史上，核对各组在分叉前共享的回答和分叉后的独立预测。评分器逐一复算旧基线的 192 份成对结果。旧基线使用原模型设置，与本轮两个固定复查组分列。`judgment.csv` 中 `reports` 是四个询问点里至少一次报告发生变化的前史数，`only_switch` 是只在切换路径报变的前史数。真实概率不会发给模型。

最后一条核对同步任务全部初筛候选的动作、反馈和收益。本轮候选生成与初筛时仍传入候选动作，修订后保留原始文件。今后从头生成、修复和初筛时，接口说明与运行环境都按事件时序决定是否提供候选。已有候选不会被重写。

可选复查产生的采纳次数很少。使用 `revision_probe score --preview` 可重新汇总这 49 个时点明确请求候选的旧记录。原实验由模型决定是否采纳。对应的 `preview.csv` 使用和 `revision.csv` 相同的列。某项修改仅在历史上表现更好时，不能据此断言有用。

局前改写的独立核对命令为 `.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.pregame verify`。程序只从每个任务的 12 局筛选反馈中选取一局本席有行动机会的低分记录，把首、中、末三处本方可见信息交给模型。每份修改都从原始入选文件开始，自测和冲突检查保持冻结。只有筛选得分提高的任务才进行额外整局比较。

CT 线路复查用 `.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.main.provider verify`。按纯文本回执确定复查棋盘，保留两席，核对首手模型输入和实际线路。结果分别保存在 `provider.csv` 和 `provider_effects.csv`。`matched` 对已同线路的 24 条沿用原结果，其余 44 条使用同一付费服务上复查的 `recheck`。两部分都与本轮 `text` 配对。`verify-paused` 可以单独复验先前付费暂停时的 8 局和未完成的单次请求。两本账对应同一个物理服务，原始 `full` 和 `text` 都不覆盖。

第二条线路的 `model_intervals.csv` 仅输出相邻两次取数的差额，分别核对请求数、输入、输出和费用。只有在开始额外按型号取数以后的时段才有此项证据。账户停发后的变动单列。原来整户控制的账本为 `second`，接管范围与 CT 付费续跑记作 `pair`，RHS 固定历史判断的付费部分记作 `judge`。三者使用同一账户和服务。后两本账检查可用余额，按成功回执及预留计算本实验费用，共用 10 美元上限。

RHS 切换时先暂停 Sybil，等已发请求落盘。每个询问点先查原始输入指纹，已有免费回复就复用，只有缺失的部分才会走付费线路。已封账的 `pair` 连同余量预留 5.6045 美元，`judge` 的上限为 4.39 美元。回放按每次请求的实际来源校验。`judgment_paths.csv` 按前史和方法列出免费与付费次数，`sybil_calls` 在两组均为零的前史构成全程付费子集。

付费续跑最多 16 并发。遇到服务端限流时按原流程退避，保留预算和错误停止条件。针对 `judge` 增加逐步恢复并发的逻辑。发生过限流时，从 1 路恢复续跑。冷却结束后至少 45 秒内未再限流且收到成功回复，才尝试增加 1 路。调度不改变任何问题、回答或评分规则。

服务商的 `input_tokens` 单列未命中输入。本次 RHS 切换前和第 681 次付费成功时，这一字段最初按全部输入读取。已保留原始记录，按含缓存的总输入统一口径。切换前与上一快照的型号请求数、输出、费用均未变化。中途断连时再次查询，同型号成功计数仍为 681 次，服务商总 token 减输出的增量为 770,525，包含 256 个命中缓存的输入。直接比较 CT 和接管范围补跑结束、RHS 结束两次完整快照，绕开中途两次记录，1,132 次请求、1,316,765 输入、3,409,833 输出和 2.4202 美元均与回执一致。

所有分组结束后运行 `audit --export --panels`，核对完整对局、请求、诊断样本、回执金额和预算上限。`audit --final` 还要求两条线路各自的账户余额降幅与预期扣费相符。差额超过 0.000001 美元时，这一项检查会报错。分组数据见 `costs.csv`，其中推理 token 已包含在输出中。

`billing.csv` 分别记录本实验成功请求中的费用、账户余额降幅和无法由回执解释的差额。与 `accounting.json` 核对时，`balance_matches` 为假表示无法用这批请求解释整个账户的余额变化。`basis` 区分整户控制和按回执控制。不能直接把差额计入本实验或归给其他用途。任何统计检查都不会释放保留额。免费请求只统计用量。

在 `strata.csv` 中，`sensitivity` 的三项检查均保留完整开局。只要一个条件用过动作包装兼容处理，`strict_format` 就去掉该开局的两席和所有重复。`paid_only` 排除免费线路。`same_provider` 只比较同一开局内主方法与纯文本合计至多涉及一个推理服务的结果，包含无行动机会的对局。线路分配受启动顺序、速率和余额影响。各子集的开局构成不同，不能用它们估算更换服务商的因果效应。

`endings.csv` 按两组各自如何结束对局拆分整局分差。每个条件的权重为开局数的倒数除以该开局的配对条件数。对每类终局分别加总加权分差，所有类别之和等于主表的配对分差。终局类别由行动过程决定，不能据此推断主动改变某一种终局的因果收益。

## 与设计文档的对应

- 任务接入方提供规则、接口、样例、合法性和公开对象位置变化。CT 的候选空间由程序生成，接口样例展示合法动作包装方式。示例候选不注入正式对局。
- 任务表、程序、自测、预测和冲突检查由模型生成。工作区按同样的规则检查每份候选。筛选和配对评测之间不共享局内记忆。
- 当事件与本方决策同时发生，预测函数收到此前的可见历史，当前候选参数为空。若事件属于行动后的回应，预测以最终选定的行动为条件。程序和模型各自的预测单列。
- 计划触发、到期、取消和人工指定复查时点都可以引发复查。已经选择手动控制的轮次不计自动交还。动作一致、模型声明完成和后续可见结果分开保存。没有可核验条件时，目标结果保留未知。
- 试改、回放与实际运行使用隔离环境。历史比较只看相同已揭晓事件。动作不同的时点无法从单条历史恢复另一动作的收益。新旧版本的预测优劣不会自动改变执行版本。
- 当前三个原生任务按下一次本方决策前的反馈核对二元事件。其他接入方可向控制器传入 [ForecastEvent](../../../src/socialrsi/experiments/socialexec_main/runtime/feedback.py)，给出公开事件、以本方行动间隔计的观察上限、是否依赖本手行动和核验函数。函数只能收到已确认的本手动作和其后各批公开反馈的副本。返回 0 或 1 表示结果已知，`None` 表示继续等，`NOT_APPLICABLE` 表示不符合条件。程序的预测目标也要与此事件一致。
- 后到的结果只在揭晓后进入核对。连续错误按原行动顺序计算，等待较早的未决预测。较早授权期的晚到反馈仍可查阅，但不会打断新的授权。超期、终局未揭晓和条件不适用分别留痕。延迟接口只做离线验证，未改变三项原生任务的预测事件。
