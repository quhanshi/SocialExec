# SocialExec 通用工作区

CT、Hanabi 和 RHS 共用 `--arms SocialExec`。持久化方法名为 `socialexec`，工作区协议为
`socialexec_workspace_v1`。只有一个工具 `bash(command)`。每局、每个座位各有独立的
`/work`。模型可以跳过工具，任何程序的输出都只作为私有证据。即使标准输出是合法动作 JSON，
仍须由模型提交原生动作。

[逐项查看 v1 每轮默认输入、同轮工具记录、跨轮文件和 P26 请求用量](../../reports/SocialExec_20261220/p26/CONTEXT.md)

## V4 让模型选择可执行假设

CT、Hanabi、RHS 可显式指定 `--arms SocialExecV4` 或 `SocialExecV4+Domain`。协议为
`socialexec_workspace_v4`，当前修订号为 2。旧组保留原接口。V4 在隔离容器中提供一个新入口。
模型在一次 Bash 调用中提交自己的 Python。以下是仅用于说明接口的例子，实验不会加载示例规则。

```bash
python -m w <<'PY'
import w
def first(my, opp):
    return opp[-1] if opp else None
def second(my, opp):
    return my[-1] if my else None
w.test({'first': first, 'second': second}, use='first',
       checks=[('first', ([0], [1]), 1)])
PY
```

RHS 函数接收时间从早到晚的两列公开行动。CT 和 Hanabi 函数只接收一个当前座位的视图字典，
分别预测对方下一次回应类型和搭档动作类型。使用函数参数计算，历史不足时返回 `None`。回测遇到
下标越界会跳过该样本并报告次数。当前主预测必须有效。可选的 `checks` 为模型给出的样例。
每个脚本只调用一次 `w.test`，使用 1 至 10 个不同函数和简短名称。它返回主预测值。

保存成功后按轮自动运行。模型可用 `python -m w use second` 切换主规则，重新提交源代码替换程序，
或重命名 `auto.py` 停用。切换会改写版本头，在线统计按新版本独立累计。失败的程序替换会回退。
工作区保留本轮首次有效预测，改写时即使旧规则已被移除，也会比较两版在相同可见历史中各自的
纠错和误改次数。最多回看 64 个视图，跳过缺失回应。在线命中仅统计已送达、已登记并已揭晓的预测。
脚本可以读取当前所有公开历史，拟合率只能用作回顾性证据。规则选择和最终动作均由模型决定。

[P35 小测与复现](../../reports/SocialExec_20261220/p35/README.md)

## V4.2 并行检验新假设

在 CT、Hanabi 或 RHS 中显式指定 `--arms SocialExecV4.2`。内部名为 `socialexec_v42`，
仍用 V4 协议，清单中标记 `revision=3` 和 `parallel_rules=true`。旧的 `SocialExecV4` 仍采用修订号 2。
这个版本没有附加领域组件，真实续局目前只测过 RHS。

首次用上面的 `w.test` 登记 `auto.py`。本轮有有效主预测时，再次提交程序或执行
`python -m w use second` 会把修订版存入 `trial.py`，主程序继续生效。试跑期间对其它文件的写入会回退。
之后在预算允许时依次执行两个版本，每次各占一个 Bash 名额。行动始终由模型提交。

| 模型操作 | 工作区效果 |
|---|---|
| 单独执行 `python -m w promote` | 复验试跑程序，成功后采用并移除试跑副本 |
| `rm trial.py` | 丢弃试跑版本，保留主程序 |
| 改名移走 `auto.py` | 停止自动执行，依赖它的试跑也停止 |

历史拟合只反映已经公开的样本。成对在线成绩只累计两个版本在同一座位、同一决策时点均已登记、
均已回传且后来揭晓的预测。文件版本或主规则名不同就分开统计。改写当轮看到的先前成绩可能
属于旧版本。两个脚本可能重复计算同一规律，不能把候选数直接当作独立证据数。

[P36 真实续局与分支复演](../../reports/SocialExec_20261220/p36/README.md) ·
[P37 展示诊断](../../reports/SocialExec_20261220/p37/README.md) ·
[P38 固定历史对照](../../reports/SocialExec_20261220/p38/README.md)

## V4.3 精简展示与 V4.4 跨轮复用

CT、Hanabi、RHS 可显式选择下列实验组。沿用 V4 协议、V4.2 并行试跑和原工具预算。旧组和默认组保持原行为。三个环境均已做过短窗口真实小测。

| 选择参数 | 清单内部名 | 修订号 | 新增行为 |
|---|---|---:|---|
| `--arms SocialExecV4.3` | `socialexec_v43` | 4 | `lean_rules` 按需展开比较结果 |
| `--arms SocialExecV4.4` | `socialexec_v44` | 5 | 在上一版基础上增加 `reuse_first`，已有程序时缩短说明 |

普通检查呈现主预测和历史拟合分母。新提交、失误复查及试跑分歧时可展开细节。只有候选在已测历史、跳过位置和本手输出完全一致时才在同一行显示。下一手仍会分别执行并独立评分。显式写成 `(opp,my)` 的 RHS 形参会触发提醒，传入顺序仍为 `(my,opp)`。需要核查本手结果时可用 `cat _runs/rules.txt`。文件只包含当前座位、当前手、匹配版本的计算结果，读取占一次 Bash 调用，无需重跑程序。

V4.4 中 `w.n` 等于当前决策序号 `w.c["round"]`，已发生的公开行动数用 `len(w.moves)`。只提交一个函数时可省略 `use`，多个函数须明确选择。采用试跑时建议单独执行 `python -m w promote`，它已包含复验。工作区也识别以 `cd /work && python -m w promote` 开头并接查看文件的常见命令。重复执行造成注册异常时保留旧版本。自动执行仅提供决策证据，模型可继续计算、更新程序或提交与预测不同的原生行动。

[P39 完整开发窗口](../../reports/SocialExec_20261220/p39/README.md) ·
[P40 复用小测与原生分支](../../reports/SocialExec_20261220/p40/README.md) ·
[P41 Hanabi 与 CT 配对小测](../../reports/SocialExec_20261220/p41/README.md) ·
[P42 CT 单次输出上限诊断](../../reports/SocialExec_20261220/p42/README.md)

## V4.5 按候选行动比较回应

在 CT、Hanabi、RHS 中用 `--arms SocialExecV4.4 SocialExecV4.5` 做配对。V4.5 使用
`socialexec_v45`、修订号 8、`compare_actions=true` 和 `reply_stress=true`。它保留 V4.4 的 `w.test` 和规则试跑，
独立提供 `compare.py`。模型可以跳过计算，自行编写假设，或提交比较表外的合法动作。

一次调用 `python -m w compare` 会保存并运行 Python。下面用虚构的两种 RHS 情形说明格式。
实验不会向模型提供这些数字或这段程序。

```bash
python -m w compare <<'PY'
import w
def outcomes(action):
    return {0: (0.4, 1), 1: (0.6, -1)} if action["action"] == 0 else {0: (0.4, -1), 1: (0.6, 1)}
w.branches([{"action": 0}, {"action": 1}], outcomes)
PY
```

- `w.branches(actions, outcomes)` 接收 2 到 6 个不重复的原生动作字典。函数对每个动作返回
  `{回应: (概率, 本方估计净收益)}`。分布须归一化。回执依次给出各回应、概率、收益、加权均值
  和范围。范围包括显式列出的零概率情景。数值均来自模型假设，工作区不估计对手策略或调用环境。
- CT 的回应为 `accept`、`withdraw`、`propose`。若自身动作直接终局，用单个 `end`。
  保留初始筹码和照收来价要写作 `withdraw` 和 `accept`。Hanabi 从 `w.c["legal_moves"]`
  选择动作，回应为搭档原生动作类型。RHS 用整数 0、1，同时行动下两行的对方分布须相同。
- 自动运行在下一次推理前读取最新本座数据，占一个工具名额。重交同一命令可替换程序，
  改名可停用。错误的替换会回退，失败的自动执行会暂停。程序只写比较结果，不要在同一调用修改其他文件。
- 最终提交与最后送达的有效表逐字段匹配。只有匹配行且即时回应已公开，才展示上手预测对实际回应分配的概率。
  未选分支、缺失回应、自动替代或无效提交不记命中或失败。程序不自动执行表中任何行动。
- 修订号 7 增加已观察到的同类行动回应次数。只统计本座此前行动紧接着的公开回应。RHS 为同时行动，跳过这项统计。
  相同版本自动运行时，可以剔除上手验证过而本手失效的候选，至少要留下两行。新程序写入的非法动作仍然会拒绝。
  本手最后一次允许的普通工具调用可以使用 2,000 字符的预览。
- 修订号 8 在 Hanabi 中将历史回应频率代入模型写出的收益函数，给出敏感性检查。若候选行动为 $a$，
  其原生行动类型为 $t$，此前同类行动之后出现回应 $r$ 的次数为 $n_{tr}$，重算均值为
  $\sum_r n_{tr}u(a,r)/\sum_r n_{tr}$。同类局面可能不同，模型原始概率、期望和反馈计分保持原样。
  没有同类记录时不外推，出现过的回应缺少收益时标为未知。RHS 为同时行动。CT 中接受和退出立即终局，
  仍在进行的谈判只能看到还价。CT 保留同类行动计数并说明选择偏差。这两类任务均不按历史频率重算收益。
  完整比较回执上限为 1,230 字符。若新增说明会让原表超长，先按原行序简列重算结果，再按需省去重算行。
  审计项 `stress_display` 记录 `compact` 或 `omitted`，原始比较表本身超长时仍提示缩短。
  传入 `ShellWorkspace(..., reply_stress=False)` 可在比较工作区关闭此项并复原修订号 7 的回执。

复演时按清单选择代码。修订号 6 对应 P43 的 `5fd876e`，修订号 7 对应 P44 的 `609e666`。
P45 固定输入用 `78b64f6`，之后补充的 CT 计数限制和长度处理不会改变该批 Hanabi 输入。
P44 和 P45 的模型请求只比较同一份固定输入的展示差异，程序本身在本地隔离容器中复演。

[P43 开发小测计划](../../reports/SocialExec_20261220/p43/PLAN.md) ·
[P43 实测与原生复演](../../reports/SocialExec_20261220/p43/README.md) ·
[P44 历史计数固定输入](../../reports/SocialExec_20261220/p44/README.md) ·
[P45 历史收益重算](../../reports/SocialExec_20261220/p45/README.md)

## V3 在反例出现后复查候选假设

CT、Hanabi、RHS 可以用 `--arms SocialExecV2 SocialExecV3` 比较新旧工作区。需要领域查询时使用
`SocialExecV3+Domain`。旧方法名和默认组保持原行为。V3 保留 V2 的单预测接口、压缩回执和预算。

模型可在自己的 `auto.py` 中用一次 `w.predict` 登记主预测和最多四个候选。每个名称用 1 至 16 个
ASCII 字母、数字、下划线或连字符。值可以是当前预测，或者从一个可见局面返回预测的函数。
候选函数返回 `None` 跳过没有依据的样本。预览时若当前候选全部跳过，回执会提示核对字段。
主预测可以直接传函数，也可传已算好的合法值。主预测函数同时作为候选时，本轮只求值一次。
同名候选要保持语义一致，修改 `auto.py` 后按新版本记账。
下面的 RHS 例子演示接口，工作区不会自动加载这些规则。

```python
import w

def repeat(view):
    history = view["round_history"]
    return history[-1]["opponent_choice"] if history else None

def alternate(view):
    last = repeat(view)
    return None if last is None else 1 - last

if w.c["round_history"]:
    w.predict(repeat, candidates={"repeat": repeat, "alternate": alternate})
```

* **当时登记的预测**随运行审计保存。工作区只结算成功提交给模型、且已经揭晓的预测。按座位、脚本内容哈希和候选名累计，断点恢复不重复记分。
* **历史拟合**由沙箱中的函数回看最近最多 64 个既有决策视图，宿主按每次决策之后的公开回应复算。没有回应或返回 `None` 的视图不进分母。只登记当前值的候选没有这项统计。视图逐个复制，脚本仍能访问本轮全部可见历史，使用全局变量可能污染回测。因此拟合次数与当时的登记次数分开显示。
* **复查触发**限于上一决策中仍是当前版本的主预测失误。若有候选实绩，提示各自的登记命中数，否则给一句规则与证据一致性提醒。手动运行和触发复查时的自动运行会在回执列出候选值及可用拟合次数。其余自动运行仍登记预测，省略候选表。没有新增模型请求或单独的 Bash 调用，候选函数本身占用同次沙箱执行时间。
* **信息边界**沿用下文的三个任务预测目标。系统不提供假设、排序或推荐行动。单纯打印建议不会自动登记。静态回测只比较可观察的后续行动，不能推断改选其他行动时对方会怎样回应。

[P30 继承旧程序与从空工作区编程的两步小测](../../reports/SocialExec_20261220/p30/RESULTS.md)

## 可选的提交前计划复查

统一工作区允许调用方在 `SocialExecWorkspaceAgent.decide_turn(..., maintenance_plan="edit", maintenance_review="reminder")` 中传入模型对本轮明确声明的维护计划。默认 `maintenance_plan=None`，不增加预问，也不从自由文本推断计划。

只有声明要改写或停用（`edit`、`disable`）、提交行动草稿时原版 `auto.py` 仍启用且预算充足，才会复查一次。`reminder` 会提示原计划与文件现状，模型可执行、推迟或放弃。`neutral` 只提供普通复查机会，`off` 关闭复查。`keep` 和 `undecided` 不触发复查。复查沿用当轮模型和工具预算，传入计划后可从 `result.audit["maintenance"]` 核对触发情况。

[P32 固定草稿配对实验与使用成本](../../reports/SocialExec_20261220/p32/RESULTS.md)

## 可选的 v2 反馈与工具记录压缩

原有默认参数和正式四组保持 v1 行为。以下方法显式启用 `socialexec_workspace_v2`，共用预测登记、
脚本版本和笔记最后改动轮次。要单独测量反馈展示，可用 `--arms SocialExec+Compact SocialExecV2`。

| 参数 | 展示已揭晓的预测结果 | 压缩手动工具记录 | 领域查询 |
|---|---|---|---|
| `SocialExec+Compact` | 否 | 是 | 否 |
| `SocialExec+Feedback` | 是 | 否 | 否 |
| `SocialExecV2` | 是 | 是 | 否 |
| `SocialExecV2+Domain` | 是 | 是 | 是 |

在 `auto.py` 中用 `import w` 和 `w.predict(pred)` 登记程序自己算出的预测。RHS 登记本轮对手
选择的整数 `0` 或 `1`。CT 登记对方下一次回应的类别 `accept`、`withdraw` 或 `propose`。
Hanabi 登记搭档的下一步类型 `PLAY`、`DISCARD`、`REVEAL_COLOR` 或 `REVEAL_RANK`。
工作区不解析自由文本里的预测，不替模型提交行动。

* 一次决策至多记一次。工作区核验程序内容哈希、轮次、取值、运行完成和回执送达状态。修改后未重跑、删除或停用会使本轮旧预测失效。仅在该座位下一次决策已看到对应公开动作时结算，终局没有下一次决策时不会补算。
* 在旧笔记和本轮自动运行结果之间展示上次已结算的预测、实际观察、对应程序版本的命中数与总次数、连续失误。超过三条时附最近三次命中数。RHS 另列自己的动作和得分。程序运行成功、预测正确和行动得分分开记录，换版不会继承另一版本的命中率。
* 开启压缩后，成功且无标准错误的手动 Bash 回执最多 900 字符，保留首尾与日志位置。自动运行、报错和警告沿用 v1 预览。常规追问保留同轮已有消息。无工具收尾和修复请求仅缩短较早的长 Bash 命令，保留最新命令和已有回执。原始审计记录仍受后端输出上限约束。

[P27 固定历史下的反馈展示小测与工具记录复算](../../reports/SocialExec_20261220/p27/RESULTS.md)

## 一次写入，跨轮检查

下面是一条 Bash 调用，展示如何用公开反馈检查假设。换成自己的计算即可。

```bash
cat >auto.py <<'PY'
# 检查上次决策之后是否有公开反馈
from w import c, new_moves, trials, note
if trials and not new_moves:
    note(question="本轮没有新记录，先核对反馈时序")
print("decision", c["round"], "new rows", len(new_moves))
PY
python auto.py
```

* 在 `/work` 成功保存或改写 `auto.py` 即注册。可在同一条命令中试跑。从下次决策起，沙箱在第一次模型请求前执行一次 `python auto.py`。只调度这一个文件，可以在里面调用其他脚本。
* 发现反例时编辑程序，或用 `mv auto.py manual.py` 停用，之后可手动运行 `python manual.py`。非零退出、超时、后台输出截断、快照拒绝或自动运行时改写自身会暂停调度。修正后运行 `python auto.py`。界面省略部分输出不触发暂停。
* 自动检查与手动命令共用每轮最多 8 次工具调用、8 个私有步骤和 9 次模型调用的预算，自动检查本身不调用模型。没有工具额度时跳过检查。若自定义总 token 上限无法容纳检查结果，优先保留原生决策请求，并据实记录结果未送达。
* 每轮只提示最多 4 个脚本及其首行注释或文档字符串。简单运行和可核验的写入后运行会显示最近可确认状态。文件改写后不继承旧版成功状态。历史备注和脚本摘要合计最多 800 字符，不回填旧输出。

## Python 接口

| 名称 | 含义 |
|---|---|
| `from w import c` | 当前座位的可见局面。系统提示列出业务字段，`seat` 和 `round` 分别是座位、该座位的决策序号 |
| `moves`、`new_moves` | 全部可见动作及自上次决策起的增量，包含本座动作。新工作区首次运行时增量是全部已有动作 |
| `trials` | 按时间顺序的 `(先前局面, 此后到下次决策前的公开动作)`。首次决策前的对方开局只进入 `moves`，RHS 每个已揭晓的同步轮次占一条记录 |
| `notes`、`note(...)` | 用 `note(hypothesis="…", fact="…", question="…")` 按字段更新，每项最多 160 字符，空串删除。由模型判断可信度，工作区不认证事实 |
| `mark`、`evidence`、`unreviewed`、`confirmed` | 沿用已有按可见消息 ID 关联证据的接口 |
| `replay`、`bounded_search`、`compare`、`sensitivity` | 状态转移、搜索上限、候选、假设和判断函数均由调用者提供 |
| `w.decision` | 用调用者的场景和评分函数计算比较表及最坏遗憾值，假定分数越高越好 |
| `w.pool` | `allocations` 枚举非负整数边界内的分配。`marginals` 假定有限池均匀无放回抽样，条件是调用者给出的槽位约束 |

## 数据边界与复现

各任务的 `shell_projection` 和 `workspace_moves` 提供可见字段和时序。通用层验证座位和历史前缀，
组装只读输入与 `/work/lib/w`，只在隔离的 Docker 内运行模型文件。这里没有装入领域解题器、
真实对手类型或参考动作。完整私有文件、最近日志及注册状态随既有局内断点恢复。固定前缀
的 `--prior-views` 只恢复历史可见局面，不带入旧模型的文件或检查程序。

系统提示和工具定义在同一任务内保持稳定。仅对新产生的回执控制长度，保留同轮已发送的消息和推理。
v1 手动回执最多 2,000 字符，放不下时压到约 1,600 字符并保留首尾。自动回执最多 1,280 字符。
用 `_runs/last.out` 和 `_runs/last.err` 定向读取省略处。后台硬上限仍为 64 KiB 和 16 KiB。
同一轮重复的简单 `cat`、`head`、`tail` 只读输入请求会指向上次成功回执，仍占请求额度。
计算命令和可变文件不会命中这条规则。

历史 C1、C2、F4、S4 及默认组继续使用原入口。旧冻结批次续跑仍需匹配原源码和清单。
新方法请使用新运行目录，避免旧结果和新协议混用。以下命令只重建开发局面并导出计划。

```powershell
.venv/Scripts/python.exe -B -X utf8 scripts/replay_social_tom_prefix.py --dry-run --prior-views `
  --case p2:ct_b32:P1:ToM0:C1:4 --case p1:hanabi_d06:P0:hle_simple:C:11 `
  --case p2:rhs_s03:seeker:WSLS:C1:40 --arms SocialExec `
  --docker-concurrency 1 --run-dir runs/prefix/socialexec_workspace_v1
```

[离线验收、预览复算和统计口径](../../reports/SocialExec_20261220/workspace_v1/README.md)

## 正式对照组

CT、Hanabi、RHS 可通过 `--arms A DomainTools SocialExec SocialExec+Domain` 选择完整的
四组对照，或只选其中几组。既有默认组不变。四组的原生座位、对手、种子、起局、模型、
推理档、原生动作验证和预算一致。工具提供的是同一座位可见数据的不同计算途径。

| 参数 | 自主编程和跨轮文件 | 领域查询 |
|---|---|---|
| `A` | 关闭 | 关闭 |
| `DomainTools` | 关闭 | 开启 |
| `SocialExec` | 开启 | 关闭 |
| `SocialExec+Domain` | 开启 | 开启 |

领域工具 `domain` 只接受下表列出的 JSON 参数。不接受命令、代码、文件、状态覆盖和动作提交。
仅从当前任务的 `shell_projection` 读取 `parameters`。每个任务独立选择是否开放这个工具。
组合组与通用组共用同一沙箱库。两个领域组使用相同的工具定义，模型保留最终决策权。
领域调用、Bash 和自动检查每轮合计最多 8 次。纯领域组不需要工作区 Docker，
Hanabi 自身的 HLE 环境依赖仍然保留。

| 任务 | 示例参数 | 输出与假设 |
|---|---|---|
| CT | `{"offset":0}` 或 `{"holdings":[[1,0,1,0,1]]}` | 按字典序每页 24 个合法总持有量及自身效用。也可指定 1–8 个持有量，返回自身效用、相对初始增益和一条可行路径。按进入格子颜色付费，正交移动，允许中途停止。按规则计曼哈顿进度、余筹和到达奖励。未扣谈判成本，不预测成交 |
| Hanabi | `{"slot":0}` 或 `{"hint":"R","touched":[0,2]}` | 从每色牌数扣除已打出、已弃及搭档可见牌。假设余牌均匀无放回，联合考虑所有手牌槽位约束，输出各槽可打概率，可选指定槽位身份分布。假设收到提示时指定所有匹配槽，对其余槽应用否定条件。索引从 0 起，点数提示用字符串。未建模搭档给出提示的意图 |
| RHS | `{"field":"my_choice","lag":1,"last":10}` | 只用已揭晓轮次，按更早的己方选择、对方选择或己方收益分组，统计目标轮对方选 0 和 1 的次数。`last` 限制目标轮，`lag` 至少为 1。空组保留零计数，无平滑或外推 |

CT 和 Hanabi 复用 `w.pool` 的有限枚举与精确条件边缘概率。通用工作区中的证据、回放、
候选比较、敏感性、搜索和历史接口保持不变。运行清单冻结领域协议 `visible_domain_v1`、
适用组、各任务参数定义和实现文件哈希。两批先导实测之后，统一工作区提示补充了 Python
类型，旧版实测的成本只适用于原清单。新批次请使用新目录。

整局汇总 `socialexec_contrast` 仅在同一配对单位的四组都有效时计算增益和交互项。
交互项为有领域工具时的工作区增益减去无领域工具时的工作区增益。保留各任务原生分数单位。
单步报告单列 `domain_calls`、`domain_errors`、`domain_evidence_delivered` 及
`domain_elapsed_s`。缓存与未缓存合计只覆盖同时报告输入和有效命中数的请求，
请一并查看 `cache_reported_requests` 和 `cache_reported_input_tokens`。

Hanabi 还支持 `{"all_slots":true}`，可与假设提示搭配，不能同时指定 `slot`。
返回的 `groups` 按八位小数输出分布分组。每组 `slots` 是槽位索引列表，`probability`
是对应的牌面分布。原来的单槽和空参数查询保持原格式。整手查询在 P23、P24 完成后加入，
已用既有可见局面复算。运行清单冻结各批次的实际工具定义。

[四组配对实测与自动复用记录](../../reports/SocialExec_20261220/p23/RESULTS.md) ·
[P21 和 P22 的实测结果](../../reports/SocialExec_20261220/p21/RESULTS.md) ·
[四组离线联调](../../reports/SocialExec_20261220/controls/check.py) ·
[领域组件实现](../../src/socialrsi/workspace/domain.py)
