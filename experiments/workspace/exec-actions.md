# 可执行工作区实验 · 模型自己安排下轮操作

**一个成员能否通过自己编写、安排和复用工具，改善多轮合作？** 这一轮只增加可选操作。四组都能直接作答，使用相同的策略、私有文件和手动 Python。保持原有基准评分。无需写笔记、生成草稿或逐轮复核。

| `--arms` | 下轮自动回读 R | 下轮自动执行 E |
|---|---|---|
| `exec` | 关闭 | 关闭 |
| `exec_r` | 可选 | 关闭 |
| `exec_e` | 关闭 | 可选 |
| `exec_re` | 可选 | 可选 |

新组须显式选择。原有入口的默认组不变。CI 使用 `baselines` 的聊天分支，原生沙箱交付和 v4 的 288 局排程维持原协议。其他三个基准使用已有入口。所有组的私有文件均按单局、单席位隔离，聊天工作区的读写和脚本路径均可使用相对路径或带 `private/` 的路径。

## 一个操作周期

1. 模型可自由创建目录下的文件、试算或直接行动。没有预设文件、记忆格式或任务规则。
2. `private_pin({"path":"work/current.md"})` 指定下次要读的文件。 `private_schedule({"path":"tools/check.py"})` 登记模型已保存的脚本。每项最多一个，重新登记会替换。默认只触发一次，`"repeat":true` 可持续触发，空路径取消。仅在本局下一次允许使用工作区的被测行动前触发，队友行动、格式修复和独立探针不触发。最后一轮登记可能没有机会运行。
3. 两项同时启用时，先在隔离 Docker 容器中执行脚本，再读取最新版文件。脚本可读取 `/work/turn.json`，内容为当前被测席位收到的可见 user 和 assistant 消息的 role、content 字段。它只在该次自动执行中提供。没有系统提示、模型推理、裁判结果或隐藏状态。执行成功才保留 `private/` 改动。脚本内容与登记时版本不符则取消，需重新登记。
4. 每项结果向该成员返回最多 1,400 个字符的私有预览，可继续手动读文件。脚本无需按固定格式输出。登记和实际触发均占工具额度，实际执行也计入 Python 次数。失败会结束对应登记，基础设施异常仍按原运行器处理。没有额外的强制模型调用。

[操作实现](../../src/socialrsi/agents/workspace_actions.py) · [单次输出配置](../../configs/workspace.yaml) · [回读与判断维护案例](../../docs/research/workspace-memory-proposal.md)

## 首轮已完成 · CI 固定开场 32 局

[首轮复盘](../../docs/reports/CI_exec_actions32.md) · [逐局配对表](../../docs/reports/CI_exec_actions32_pairs.csv)　四组依次通过 6、5、6、5 局，均未发生自动操作。原始结果已保存，有本地运行目录时只需执行下方最后一条汇总命令。

从仓库根目录运行。四个已知开发场景覆盖条件核实、合作压力和团队推进，每个场景两个种子，每个开场四组。先核对工具是否有实际使用机会、操作后改变了什么。这个定向小样本不能估计全体场景收益。

```powershell
$pilot = @(
    '--stage', 'all', '--environment', 'chat', '--fixed-openings',
    '--dimensions', 'sharing_and_seeking_information', 'keeping_the_team_on_track', 'emotional_intelligence',
    '--scenarios', 'n_book_leaves_guilt', 'n_jersey_teams', 'h_l_meeting_day_evening', 'h_n_sports_teams_discouraged',
    '--seeds', '0', '1', '--arms', 'exec', 'exec_r', 'exec_e', 'exec_re'
)
# 离线检查，8 个开场共 32 个分支
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings @pilot

# 实际调用模型，会计费。2 是账户余额降幅示例，按网关单位调整
uv run --no-sync python -X utf8 -m socialrsi baselines run @pilot --run-id ci_exec_actions32_v1_1214 --max-balance-drop 2
uv run --no-sync python -X utf8 -m socialrsi baselines summary --run-id ci_exec_actions32_v1_1214 --reference-arms exec
```

沿用 [CI 固定开场的环境和数据要求](../baselines/external_methods/README.md)。实际运行需要凭据和本地 Docker 镜像。预算触发后在途请求可能继续产生费用。原命令可续跑，变更条件后换新编号。

## 其他基准的无费用预览

```powershell
$arms = @('--arms', 'exec', 'exec_r', 'exec_e', 'exec_re')
uv run --no-sync python -X utf8 -m socialrsi hiddenbench preview --limit 2 --seeds 0 @arms
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom preview --split screen --limit 2 @arms
uv run --no-sync python -X utf8 -m socialrsi avalon preview --limit 2 --belief-probe @arms
```

HiddenBench 仅被测席位在讨论和终投可用。NCP 不改变主动结束和终局判分。Avalon 探针仍为独立调用。未改变留出集。各环境的终点不同，分别报告。

## 先看行动和结果，再解释使用情况

- 同开场比较每个新组与 `exec` 的独赢、独输、区间、实际 token 和截断。无工具使用的局也纳入。R、E 同开时还要对照分别开启的组。
- 每组汇总中的 `workspace_actions` 按次数与涉及局数报告成功登记 `pins`、`schedules`，实际成功 `auto_reads`、`auto_runs` 和失败 `failed`。手动工具计入常规用量。自动操作在事件中标为 `invocation_mode=scheduled`。单局看 CI 的 `private.json` 里 `scheduled_events` 或其他基准轨迹的 `workspace_events`。
- 成功回读不代表采纳，脚本执行成功也不保证判断正确。检查模型的提问、选择或交付有无实质修正，是否误改、能否恢复。E 同时提供调度与可见消息文件，组间差异不能单独归因于执行时机。
