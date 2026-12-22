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

## V4.6 在 CT 中提供本座报价和计分证据

仅在 CT 中显式选用 `SocialExecV4.6` 或 `socialexec_v46`。例如 `--arms A SocialExecV4.5 SocialExecV4.6`。
这是领域增强条件，保留 V4.5 的私有 Bash 和模型最终行动权。其他方法的默认设置不变。

- 每手开始时，从当前座位所见的棋盘、目标、筹码和公开谈判历史计算所有提案。按当前来价或初始持有量计算各色筹码差的绝对值之和。自动预览只列出若下一步成交可获正净分、且变化最少的一层，最多 8 项。若发生还价，另列本座最近被还价的原提案及计数。
- `w.offers` 中每行是 `[本座持有量, 若立即成交的净分, 变动筹码数, 该提案曾被还价次数]`。按本座持有量的字典序排列。另列直接接受或退出。计分包含从开局至终局的费用。最后一步没有可等待回复的提案。
- `w.branches(actions, outcomes)` 中第二个参数必须是函数。自身接受或退出用 `end`，提案的对方回应使用 `accept`、`withdraw`、`propose`。工作区按规则重算确定性分数，保留模型给出的概率及未终局的后续价值。程序可以重跑、改写或停用。模型可直接提交表外合法行动。
- 审计字段 `ct_offer_evidence` 记录自动计算的内容与耗时。`comparison.ct_checks` 记录终局计分修正、重复提案和未更新的概率。继续协商期间只能看到历史还价，不能从还价次数推断完整的接受率。对手目标、策略、将来的回应和真实分数都不进入报价表。

一次性查看报价可在 Bash 使用如下形式。向量仅表达本座持有的筹码，净分以对方接受为条件。

```bash
python - <<'PY'
import w
print(len(w.offers), w.offers[:3])
PY
```

### 单次 Bash 输出预览

修订号 12 在 V4.6 开启通用工作区选项 `adjustable_preview`。模型可以在 Bash 工具的 JSON 参数中
指定一次性的 `preview_chars`。例如需要查看上次输出的更多内容时，可以调用

```json
{"command":"cat _runs/last.out","preview_chars":3000}
```

- `preview_chars` 必须是 256 到 4096 之间的整数。越界或类型错误会占用一次调用机会，命令不会执行。
- 省略时，普通成功调用通常预览 900 字符，最后一次普通工具调用和含错误的调用沿用 2000 字符预算。默认预算容纳不下完整输出时，原有规则最多摘取 1600 字符。显式指定时按本次预算保留首尾，省略中段。
- 预算包含普通回执的退出状态、提示和标准输出及错误流。剩余调用次数提示单独附加。自动执行、有效比较表和规则回执继续使用原有展示规则。参数不写入脚本或环境，不增加容器输出上限、模型调用次数或整轮 token 预算。
- 同一轮重复读取不可变输入时，如果前次预览被截短，可以提高预算重新读取。已完整返回的相同字面读取仍会去重。
- 在 `bash_audit` 中，`preview_chars` 记录手动请求值，省略时为空。普通回执另记 `preview_limit`、`preview_clipped`、`preview_compact` 和 `preview_notice`。原始输出仍按容器捕获上限保留。
- 启用该选项的工作区代理记录 `receipt_chars` 和 `receipt_sha256`，覆盖附加剩余调用提示之前的工作区回执。[P54 回放脚本](../../reports/SocialExec_20261220/p55/preview.py) 先核对实际回执的长度与哈希，再把同一份标准输出和错误流按默认预算渲染。比较表、自动检查与普通输出分别统计。

修订号 9 引入 `ct_offers`。修订号 10 加入 `ct_reply_guide`，解释回应格式和错误行。
修订号 11 的 `ct_call_guide` 仅改变部分失败回执。P53 的 5 对真实单步采样均使用该版本，未涉及修订号 12 的参数。
在 `ShellWorkspace` 构造参数中关闭 `adjustable_preview` 可复原修订号 11 的工具接口。继续关闭 `ct_call_guide` 可复原修订号 10 的行为，
再关闭 `ct_reply_guide` 可复原修订号 9。复现实验须核对原始清单与源码哈希。
额外展示最少持有量的内容仅用于 P52、P53 的固定输入诊断，默认关闭。

[P50 单步](../../reports/SocialExec_20261220/p50/README.md) ·
[P51 整局与覆盖](../../reports/SocialExec_20261220/p51/README.md) ·
[P52 输入与失败回放](../../reports/SocialExec_20261220/p52/README.md) ·
[P53 修订号 11 同一还价后的五组配对](../../reports/SocialExec_20261220/p53/README.md)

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

## R18 开发实验

通过 `build_social_tom_agent(method_id="SocialExec+Domain", control_revision=18, ...)` 显式启用。
不传修订号时行为不变。R18 仅支持 CT、RHS 和 Hanabi。运行方案见[两批开发条件](../../reports/SocialExec_20261220/p63/PLAN.md)。

[可见决策建议](../../src/socialrsi/agents/social_tom/deliberation/decision_value.py)在每手决策前给出一项可以复核的候选动作。
CT 比较报价顺序和换筹码的收益，RHS 比较已识别的滞后关系与己方行为暴露，Hanabi 比较确定得分、线索效果和弃牌代价。
这些规则使用本席可见信息。模型负责提交最终动作，复核如需改稿仍须给出有效引文。

R18 包含手工设计的领域策略。解释结果时要同时查看[直接执行建议的对照和分支复核](../../reports/SocialExec_20261220/p63/METHOD.md)，
区分每手自动计算的证据、模型主动调用工具和模型改变建议三种情况。

[两批开发结果](../../reports/SocialExec_20261220/p63/README.md)均已通过原生回放。固定的 R18 v01 在六项比较中均高于纯文本。
直接执行领域建议的脚本也在六项中领先。模型相对脚本的额外收益集中在 RHS。正式留出条件未参与开发。

## 正式对照组

### R17 领域工具与后续影响

显式传入 `build_social_tom_agent(method_id="SocialExec+Domain", control_revision=17, ...)`。
只支持领域工作区。R17 沿用 R16 对草稿改动、推理上限和原生合法性的要求。
省略修订号时仍使用原始协议。

- [CT](../../src/socialrsi/agents/social_tom/deliberation/horizon.py) 在首次报价时，比较对方拒绝后退出或再谈一次两种情形。
  若对方再次坚持同一分配，系统提醒检查继续谈判的成本，暂停以潜在收益为由复核当前最好的确定选项。
- [RHS](../../src/socialrsi/agents/social_tom/deliberation/consequences.py) 根据上轮双方已公开的行动预测各自下一手。
  每轮先计算误差再更新频数，显示自身的可预测性。没有固定的自动出招规则。
- [Hanabi](../../src/socialrsi/agents/social_tom/deliberation/consequences.py) 对每个牌位估计损失最后副本会使可达分数上限下降多少，
  并列出线索及计数已排除成功的牌位。可达上限的变化与最终得分变化分开解释。

[R17 验证方案](../../reports/SocialExec_20261220/p61/SD2/PLAN.md)在固定 CT 条件过线后再验证另两项。
[开发结果](../../reports/SocialExec_20261220/p61/SD2/README.md)覆盖 22 个配对条件，已完成原生回放。
[后续配对复测](../../reports/SocialExec_20261220/p62/README.md)固定 R17 和原生纯文本，分开报告重复起局、换席和新增开发条件。
两个阶段均未使用正式留出集。

在仓库根目录用 `python -m reports.SocialExec_20261220.p61.horizon_run --batch ct --attempt N`
预检已登记的新批次。N 对应 `p61/SDN/PLAN.md` 的轮次，默认 2 已冻结。
已有实验使用[离线核验入口](../../reports/SocialExec_20261220/p61/README.md)。

### R16 选择性复核开发试验

使用 `build_social_tom_agent(..., control_revision=16)` 显式启用，适用于 CT、RHS 和 Hanabi
的 `socialexec` 与 `socialexec_domain`。保留 R15 的本席历史和工作区接口。通用组只开放 Bash，
领域组另有可见信息工具。纯文本参照使用 `text_base`，省略修订号和复核参数。

通用组的[选择性复核](../../src/socialrsi/agents/social_tom/deliberation/__init__.py)只在本手有效比较表
与草稿冲突，或本手送达的完整成功输出用 `CONFLICT <原生行动 JSON>` 指出该草稿有问题时触发。
模型可以维持原行动。改变行动时必须给出一段来自本手可见输入、工具回执或敏感性分析的原文，
并通过原生合法性检查。原文匹配仅核实引文出处，不能证明该引文支持改动。

[复用检查](../../src/socialrsi/agents/social_tom/deliberation/reuse.py)会暂停自动重跑疑似一次性
的 `compare.py`，以及近期重复失误的比较程序。RHS 还检查连续不变且近期 Brier 分数高于 0.25
的预测。文件仍留在工作区。模型可重写、移除或主动复查，首次提醒后若还有预算可追加一次带工具
的维护机会。暂停和修改分别记入 `audit.deliberation`，程序继续使用与否由模型决定。

[P61 方案](../../reports/SocialExec_20261220/p61/PLAN.md)固定 22 个开发条件。
新批次的本机预检使用 `python -m reports.SocialExec_20261220.p61.run --arm S --batch ct --attempt N`，N 为新轮次。
只有显式加上 `--live` 才会使用已配置的计费网关。已启动的目录拒绝重新预检。

#### 领域版本 SD

第二个[开发候选 SD1](../../reports/SocialExec_20261220/p61/SD1/PLAN.md)从本席投影生成每手提示，
另保留可主动查询的领域工具。提示记入 `audit.deliberation.visible_checks`，主动查询单独记入
`audit.domain_audit`。通用组没有这两项输入。从这一版开始，识别一次性估计时会先去掉 Python 注释。

| 本席可见的信息 | 附加提示与复核 |
|---|---|
| CT 的棋盘、筹码和报价历史 | [按可能目标重算效用](../../src/socialrsi/agents/social_tom/deliberation/negotiation.py)，对照保底净收益、假设目标覆盖率和接受率阈值。阈值假设只接受或退出，真实对手还可以还价 |
| RHS 已揭晓的双方选择 | [逐步预测](../../src/socialrsi/agents/social_tom/deliberation/visible.py)只从先前转移计数，检查双方上一手与对方下一手的关系。统计规律可以触发复核，不能强制指定动作 |
| Hanabi 的烟花、弃牌、搭档手牌和线索 | 区分确定可出、已完成及前置牌已全部失去的情形。对已知不可能的出牌、危及最后生命或确定损失关键牌的草稿进行复核 |

复核失败时仍保留原合法草稿。对一项新的替代动作，系统可否决成功概率为零的出牌，
或明显劣于另一个确定收益的退出、接受决定。所有最终动作均来自模型，没有使用真实隐藏目标、
暗牌、对手身份或对手本轮选择概率。

### R15 开发试验

通过 `build_social_tom_agent(..., control_revision=15, review_options=ReviewOptions(...))`
在 CT、Hanabi 和 RHS 中显式启用。不传修订号时沿用下文的原始协议。R15 的 A 有额外复核机会，
比较时应标记为增强文本。D、S、SD 也有相同的复核机会。首次分支通过
`prime_history(agent, prefix.prior_views)` 给新代理装载过去的本席位观察，不装载任何原模型的私有文件。
四组都能看到按公开行动位置排列的历史变化，S 和 SD 还可读取对应的工作区视图。

| 开关 | 含义 |
|---|---|
| `ReviewOptions(mode="off")` | 保留合法行动，省去额外复核 |
| `mode="neutral"` | 最多一次普通复查 |
| `mode="challenge"` | 最多一次假设复核，检查另一合法动作及足以改变选择的回应。R15 默认使用此模式 |
| `mode="conditional"` | 仅在草稿不在比较表、排名冲突、估值随假设翻转或有新失效信号时复核 |
| `adaptation=False` | 移除 R15 新增的版本误差摘要与失效提醒。原有单次反馈仍保留 |
| `ct_preview`、`hanabi_evidence` | 两个领域组共同使用的[报价和牌面证据](DOMAIN_VARIANTS.md)。无领域工具的两组均不接收 |

[复核实现](../../src/socialrsi/agents/social_tom/review.py)保留首个合法草稿。仅在预算允许时追加一次无工具请求，
复核被截断、格式不合法或超出剩余额度时保留原行动。只有最后提交的行动可以与预测表绑定。
表中 `mix` 是将模型原分布与某一回复的点质量混合至两动作预期收益持平所需的权重。
RHS 同时改变两个动作的同一对手分布，顺序博弈一次只改变一个动作的条件分布。
这项分析只采用模型列出的情形，不估计缺失情形，也不自动提交排名第一的动作。

[跨轮检查](../../src/socialrsi/workspace/adaptation.py)使用当前程序版本已送达的比较表和真实提交后
已揭晓的回应，区分近期三次与全程误差。同一版本连续三次预测失误，或最近三次中有两次概率
至少 0.8 的高置信失误，且最新一次仍然失误，才建议检查是否保留、修改或暂停。
RHS 的离散预测另报命中数。CT 仍在谈判时，先前回复必然偏向继续谈判，关闭该失效提醒。
常数预测本身不触发提醒。没有跨轮可用的已登记程序时不伪造反馈。

以下命令默认只在本机执行开发集原生回放和 Docker 工具预检。使用新目录，
保持两次命令的模型、代码、起点、选项和环境一致。第二条命令会调用已计费网关。

```powershell
.venv/Scripts/python.exe -X utf8 -B -m socialrsi.experiments.social_review --run-dir runs/prefix/review_example
.venv/Scripts/python.exe -X utf8 -B -m socialrsi.experiments.social_review --run-dir runs/prefix/review_example --live
```

主决策、复核、格式修复及[独立预测](JUDGMENT.md)均继承 `llm.toml` 中 `[default].max_output_tokens`。
配置省略时使用项目默认值 32,768。实验不会另设每手 token 限制。`--batch-tokens` 只控制
全批累计输入和输出，默认 600,000。每手最多 5 次模型请求及 3 次工具，另在窗口首手
询问一次隔离预测。模型并发默认为 16，Docker 工具并发为 4。可用 `--case` 选择 1–8 条
已有开发历史，`--rhs-steps` 选择 1–4 轮，`--review` 切换复核方式，
`--no-adaptation`、`--ct-preview` 和 `--no-hanabi-evidence` 分别控制新增能力。
单步和短窗口的局部后果应与整局成绩分列。参见 [P59 设计](../../reports/SocialExec_20261220/p59/PLAN.md)。

### 原始四组入口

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

[P55 小测](../../reports/SocialExec_20261220/p55/README.md) 只在 CT 和 RHS 的四组构造入口显式传入
`control_revision=12`，清单记录 `visible_domain_r12`。两个可编程组同时开放
`preview_chars` 和候选比较。每手工具合计限 4 次，模型限 5 次。省略修订号仍沿用上面的原协议。
CT 两个领域组都看到相同的最近一层可盈利报价和同一份 `domain` 定义。
可单独传 `{"offers_from":0}` 读取最多 128 条按持有量排序的报价，每条给出己方持有量、
对方接受后的己方净分、变更的筹码数、此前被还价次数。后一项来自本座可见的公共历史。
组合组还可用 `w.offers` 读取这些行，提交比较表时按规则核对已确定的终局分。
对方会否接受和未终局的继续价值由模型自己估计。RHS 的领域接口沿用下表定义。

在 CT 和 RHS 上可用 `build_social_tom_agent(..., control_revision=13)` 试用
[固定接口文档](../../src/socialrsi/workspace/shell_lib/reference.md)。`SocialExec` 和
`SocialExec+Domain` 按任务和已开放的工具选取对应章节，替换原先随程序状态变化的接口说明。
每个决策上下文的系统消息含一份文档，沙箱内 `lib/README.md` 与其相同。程序反馈、局面和
工具回执仍随决策更新。清单和逐手审计记录 `api_reference_sha256`。Text、Domain Tools
和旧版构造方式保持原样。无状态请求仍需携带固定前缀，是否节省成本要结合缓存和后续调用实测。
见 [P55 的 43 手离线核验](../../reports/SocialExec_20261220/reference/README.md)。

[P56 配对小测](../../reports/SocialExec_20261220/p56/README.md) 在 6 对开发局面中观察到
R13 的接口查询和报告费用下降。RHS 多命中 1 手，CT 有 1 手丢失高价值成交。
两版的比较程序提交次数分别为 R12 的 10 次和 R13 的 0 次，尚不能据此推断程序编写能力提高。

`control_revision=14` 仅把 R13 文档里的占位模板换为[可直接运行的示例](../../src/socialrsi/workspace/shell_lib/comparisons.md)。
CT 从可见筹码池依次取两个合法报价，RHS 展示两个原生动作。示例中的均分概率和零效用只说明格式，
模型自行选择候选并填写估计值。使用领域工具时仍沿用原有确定性效用校验。模型可以直接行动、
临时计算或保存程序。默认版本和 R13 的接口保持不变。[P57 的 10 对复测](../../reports/SocialExec_20261220/p57/README.md)
仅覆盖 CT b32 无领域工具的 SocialExec。两版都未收到有效比较表，各有 5 手得 +595。可运行示例仍为可选项。

P57 之后，可调预览工作区通过逐手审计中的 `bash_rejections` 单独记录无效参数、预览长度越界及工作区拒绝。
每项包含调用序号、原因和标准比较命令标记。无法识别命令时标记为 `null`。拒绝记录不进入 `bash_audit`、
后续提示或已执行的脚本历史。原有的重复读取跳过统计仍在 `bash_summary` 中。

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
