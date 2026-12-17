# 模型构建假设，工作区检查假设

[程序化验证的备选提示与对照设计](decision_check.md)仅供下一轮实验使用，尚未启用。

[结果与证据边界](../../../docs/reports/Workspace_library.md) · [组件源码](../../../src/socialrsi/workspace/components.py) · [注入与接口说明](../../../src/socialrsi/workspace/library.py) · [CI](../../../scripts/ci_library.py) · [HiddenBench](../../../scripts/hb_library.py) · [Avalon](../../../scripts/avalon_library.py)

在原始 Exec 上选择性地把一个可读的 Python 模块注入本次执行的 `/work/workspace.py`。仅被测席位的指定实验组启用。每次执行重新加载，模型的自定义版本仍可另存到 private/。没有新增原生工具、全局提示、固定事实库或自动检查步骤。三个函数可以单独使用。

| 函数 | 输入由模型定义 | 输出和限制 |
|---|---|---|
| `distinguish(worlds, actions, observe, decide)` | 潜在状态、候选动作、可能的观察标签和每种状态需要的决定 | 只比较决策不同的状态对。若可能回复有交集，返回冲突数量和具体反例。None 或空列表记为未知。用独立标签表示沉默。按标签精确相等判断，覆盖范围由建模者决定。 |
| `sensitivity(items, decide, replacements=None)` | 按时间排列的原始证据、从头计算决策的函数、按下标替换的证据 | 返回原决定、逐项删除和逐项替换后的决定。保留旧记录才能检查新记录失效的后果。 |
| `compare(candidates, assumptions, evaluate)` | 可哈希的候选与假设标签、评价函数 | 返回各组合的计算值，不预设方向、权重或胜者。 |
| `coverage(table)` | distinguish 的返回值 | 检查是否只有一种决定、候选计数相同或回复未覆盖。不会猜缺失的事实。 |

在新的实验条件中，给原有 Exec 席位安装一次即可。下面的示例在 CI 的 configure_scope 中使用，仅改变被测席位。focus 只选择展示的接口说明，库内其余函数仍可调用。

```python
from socialrsi.workspace import library

scope.chat_reminder = library.install(scope.workspace, focus="distinguish")
```

也可传 `focus="sensitivity"` 或 `focus="compare"`。省略 focus 返回完整菜单文本。安装函数本身不要求执行。对 WorkspaceSeatAgent，同样在首次 respond 前对 agent.workspace 安装，将返回文本附到该席位提示即可。已启用的工作区别重复安装。

实测后增加了单函数说明入口、字典证据支持、回调参数错误提示，以及在沙箱直接调用 coverage 的方式。传入证据字典时，删除与替换均按键进行，decide 收到独立的字典副本。传入可能情形的字典时，回调默认接收键，需要记录本身请传 worlds.values()。这些接口修订只做了本地和 Docker 校验。付费批次的覆盖提示是在固定程序回放时加入，原始库代码保存在本地 `runs/workspace_library/library_as_tested_v1.zip`。

例如两种状态需要不同的行动。问进度时两人都可能回答“已受理”，这句话无法确认已经完成。更具体的问题也可能遇到对方不知道的情况。

```python
import workspace as w

def observe(state, question):
    if question == "progress":
        return ["received", state]
    return [state]  # 假设对方能核实并会明确答复，改变这个假设再试

print(w.distinguish(["pending", "done"], ["progress", "receipt"], observe, str))
```

只在模型实际提供的可能回复中寻找冲突。没有冲突也可能源自模型漏掉了一个状态、不同表达没有归为同一标签、只考虑了理想回复，或者所有状态本来就要求同一决定。把缺失当作未知，保留原始判断和任务目标。工具执行成功、结果被看到、导致改动、改善结果要分开记录。

## 实验设计

- 使用项目的 Flash 1214、low、单次 8192 输出上限及各任务原预算。默认的通用 Skill 在各组都保留。“指导”仅指新增的假设检查提示。组件可用条件也展示接口，无法直接把该条件的变化归因于执行。
- CI 用正式多轮聊天与固定开场。19 个信息获取场景，pilot 种子 0，main 种子 1 和 2。每个开场交叉设置新增指导与组件可用性，得到 exec、guide、library、both。主指标为严格通过，另看实际披露和被测席位终答。按两种指导条件平均比较开放组件与未开放组件，分层同时报告。考察自然调用率。若罕用，不以扩大自然组样本来验证执行机制。
- HiddenBench 重放旧 `hb_cue_holdout318_v1` 的两套 Skill 历史，只重新生成被测席位终票。初始化私有工作区为空，提示不含后验答案、其他人的私有选票和未给该席位的事实。6 题开发，47 题留作下一批，按题拆分。guide 与 optional 比较自主采用。python 和 kit 都明确要求编程，kit 还展示接口并要求使用至少一个组件。主比较 kit − python 的官方选项命中率，保留未服从者，另记实际用量。后两组的差异包含提示与遵从成本。两个历史在题内平均，不当成独立题。没有重跑讨论或改变队友。
- 完成调用用 guest 发出的短标记核对，写入工作区事件，从模型可见输出移除。该标记来自沙箱自身，不能用于安全认证，也不能证明模型依据结果修正了行动。

### 第二版只干预首次公开发言

CI 首批运行到 34 局时，开放组件的 17 局中尚无组件调用。由此决定把种子 1、2 留给[第二版](../../../scripts/ci_library_check.py)，不再无条件扩大第一版。19 个相同场景的另外两个开场共 38 组。提示与试验组发生改变，两版结果不合并。新开场不能当成从未研究过的新场景。

| 组别 | 第一次发言前的要求 |
|---|---|
| exec | 原有 Exec |
| guide | 设想会导致不同决定的两种情况，比较两种消息能否区分它们，考虑如实但不完整的回复 |
| python | 在 guide 基础上要求用 Python 实测并查看结果，自行编程 |
| kit | 与 python 做相同检查，要求使用预置 distinguish 函数 |

这几条要求都由提示传达，不拦截直接发言，不强制重试。后续回合不再附加提示，kit 仍可使用组件。主比较 kit − python 的严格通过差，次看 guide − exec、首条消息后披露、总披露、提前锁定与终答。分组按原分配统计，不按是否服从筛选。全程只用参试席位可见信息生成行动。按场景整组重采样计算配对区间。

### HiddenBench 增加单函数示例

开发题的 kit 组中 11/12 次运行了 Python，只有 4/12 次成功调用模块。保留四个组和既定主比较，在剩余 47 题每题两套历史中另加 short 组。该组收到与 python 组相同的要求，额外只说明 sensitivity 的调用方式并给两行示例。库内容相同。比较 short 与 kit 的实际采用率、终票正确率，以及 short 与 python 的终票正确率。结果同时受说明长度、示例和检查类型影响。题目在本次开发和后续批次间不重合，以前的研究已用过这些题。

### 固定程序，只改首轮给出的材料

[反馈回放](../../../scripts/ci_library_feedback.py)读取第二版 kit 组第一次公开行动前的私人工具记录。仅选有成功组件标记、单次运行轨迹、可找到原代码及可解析打印表格的开场。每个开场取第一张符合条件的表格。程序从历史回执提取字面量，不执行对局生成的代码，不读官方终局、对方私有材料或后续行动来构造提示。

新对局使用相同原始开场。被测席位看到代码，或代码加原始输出，或两者再加[覆盖情况说明](../../../src/socialrsi/workspace/coverage.py)。保留普通 Exec 权限，提示不要重复执行。主比较 result − code，次比较 review − result。统计首轮披露、总披露和严格通过。仅第一轮改变输入，后续按原协议重新生成。这检验在相同代码上提供输出的作用，不复现模型当时构思代码的过程。review 同时含针对结果的提示，无法独立归因到哪一句。配对差先按场景内开场取平均，再对各场景等权；原始胜负对数按开场统计。

### 复跑并增加文字检查对照

第二版自由编程与组件组均通过 25/38，高于原始 Exec 的 18/38。为区分一次额外的私下分析和实际执行，在相同 19 个场景的全部 57 个开场上重新生成五组。保留第二版四组，新增 write。给它同样的区分性检查要求，但指定用 private_write 保存文字比较，保留 Exec 原权限。主比较 kit − write 的严格通过差，同时复核 kit − python、kit − exec，以及各组遵从情况。按原分配统计，额外检查是否有 write 组自行执行 Python。共用场景和开场，检验的是重新采样的稳定性，不能作为独立场景扩展。

### Avalon 多假设比较

过去 240 局筛得 86 条第二次任务中由被测席位提名的历史，覆盖 30 个开场。每个开场从合格历史按固定种子 121423 抽一条。按原动作重建状态并逐条核对公开事件。四组只看到提名前的公开历史与被测席位自身角色。比较原 Exec、只提示多假设、要求自由编程、指定 compare 函数。评估事件为提名的三人全部属于好方，主比较 kit − python。按原协议至多修复一次，失败计错。止于提名，不模拟后续投票。选样条件限定了领导权和任务阶段，不能推到所有局面。

### 首次追问复核与跨维度迁移

[离线复核](../../../docs/reports/CI_first_check.md)对齐两批自由编程消息与可见的首轮输出。[迁移驱动](../../../scripts/ci_first_check_transfer.py)使用 18 个 keeping_the_team_on_track 聊天场景，每个 3 个固定开场。只对首次发言追加原提示，保留原始 Exec、guide、write、python，加入同提示的 masked。后者在首次发言前成功调用 Python 时显示成功状态与输出隐藏通知，保留程序错误、其他工具和后续回合权限。每组独立生成。主比较 python 减 exec 的严格通过，次比较 python 减 write、python 减 masked 和 guide 减 exec。按 18 个场景配对，每个场景内先平均三个种子。不用此前其他维度的披露标签判定迁移结果。

免费检查用 `uv run --no-sync python -X utf8 scripts/ci_first_check_transfer.py preview`。启动付费批次需明确指定 `run --max-balance-drop <美元阈值> --stop-at <含时区的ISO时间>`。时间限制停止接收新局，余额或 token 限制也会阻止在途对局发起后续请求。

[迁移报告](../../../docs/reports/CI_first_check_transfer.md)合并了 `runs/ci_first_check_transfer/` 下的主批 `team54_1214_v1` 和补跑 `team54_1214_v1_missing15`。原驱动的 `summary` 只读取主批。使用 `uv run --no-sync python -X utf8 scripts/analyze_ci_first_check_transfer.py` 从 CSV 复算完整配对结果。加 `--export` 可从本地日志重建明细，同时核对原批与补跑清单、场景脚本、开场与回执。两种复算均不请求模型。

## 运行

从根目录运行。先检查环境和协议，再按需运行付费批次。以下复现命令的停止时间按本次授权设置，后续另行指定。每个批次独立记账，余额可能延迟，避免并发运行付费批次。时间参数控制停止接收新局，已在途的对局仍会收尾。

```powershell
uv run --no-sync python -X utf8 scripts/ci_library.py preview
uv run --no-sync python -X utf8 scripts/ci_library.py smoke
uv run --no-sync python -X utf8 scripts/hb_library.py
uv run --no-sync python -X utf8 scripts/ci_library.py run --stage pilot --max-balance-drop 2 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/hb_library.py --stage pilot --max-balance-drop 1 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/ci_library_check.py
uv run --no-sync python -X utf8 scripts/ci_library_check.py --max-balance-drop 4 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/hb_library.py --stage main --max-balance-drop 3 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/ci_library_feedback.py
uv run --no-sync python -X utf8 scripts/ci_library_feedback.py --max-balance-drop 3 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/ci_library_check.py --repeat
uv run --no-sync python -X utf8 scripts/ci_library_check.py --repeat --max-balance-drop 6 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/avalon_library.py
uv run --no-sync python -X utf8 scripts/avalon_library.py --max-balance-drop 2 --stop-at 2026-12-17T08:30:00+08:00
uv run --no-sync python -X utf8 scripts/analyze_workspace_library.py --export
uv run --no-sync python -X utf8 scripts/analyze_workspace_library.py
```

输出在 `runs/workspace_library/`。续跑要求协议和源码指纹完全一致。开发过程中为后续批次扩展过驱动文件，已完成的旧批次直接读取结果。不覆盖原结果。复跑新版本时用新的批次标识，时间和费用限制按新的授权设置。分析脚本不调用模型。
