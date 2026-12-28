# SocialExec

**可执行工作区能改善多轮合作吗？** 当信息分散在队友手中、互动又不断改变局面时，模型能否借助私有笔记和程序验证，把线索用在下一次提问、决策或交付中？我们比较固定策略、跨轮笔记与可执行工作区，检验哪些任务受益、为什么受益。

**[研究地图 · 从私有工作区到公开行动](SocialRSI_研究地图.html)**　双击打开，可离线逐步播放球衣题与书页题，放大拖动或打印。[研究方法图](figures/SocialExec_method.png) · [按能力查看实测证据和研究优先级](docs/research/workspace-capabilities.md)

[研究总览](docs/research/README.md) · [知行脱节案例](docs/reports/knowing-doing-explained.md) · [实验目录](experiments/README.md) · [SocialExec 实验与复核](reports/SocialExec_20261220/README.md) · [历史归档](docs/archive/README.md)

## 已有证据

**[P80 模型生成的冻结工作区](reports/SocialExec_20261220/p80/README.md)**　三项前两批均领先纯文本。RHS 换成模型独立编写的 P03，首批和新环境种子分别领先 1、5 分，第三批参考落后 3 分。CT、Hanabi 复核沿用 C5、H22。[选定版本](reports/SocialExec_20261220/p80/selected.json) · [后续评估排除清单](reports/SocialExec_20261220/p80/holdout.json)

**[P79 分任务换种子验证](reports/SocialExec_20261220/p79/README.md)**　直接执行冻结工作区时，三项连续两批领先纯文本，第三批参考结果也都领先。[当时的版本](reports/SocialExec_20261220/p79/selected.json)中 CT 与 Hanabi 使用模型生成程序，RHS 加入人工应对规则。每批只有 5 块棋盘、1 个 RHS 基础种子和 3 副牌。

| 研究问题 | 实验与结果 |
|---|---|
| 开放执行能力能否提高通过率？ | [四组主对照](docs/research/workspace.md)含聊天和沙箱，Exec 83/180，比固定策略多通过 13 局，比 Notes 少 9 局（92/180）。[八组固定开场](docs/reports/socialexec-report-2.md)仅含聊天，Exec 75/171，Notes 60/171。两批差值方向相反，按场景计算的区间都包含零。 |
| 模型如何使用工作区？ | [实验 A](experiments/workspace/fixed_opening_v1/README.md)用 132 局检验跨轮保存。[实验 B](experiments/workspace/perspective_simulation_v1/README.md)用 360 局检验换位模拟。[八组复核](reports/SocialExec_Analysis_Internal/output/REPORT_SIMPLE.md)区分发现问题、采取行动和获得回应。 |
| 主动检查是否更有效？ | [v4 内部消融](docs/reports/SocialExec_v4_review.md)共 288 局。在 36 个相同开场上，原始 Exec 通过 20 局，普通自检 14 局，完整动态方案 18 局。[实验图](figures/SocialExec_v4_method.png) · [优先复核行动，暂缓 513 局验证](docs/research/plan.md)。 |
| 模型会主动复用计算吗？ | [CI 四组 32 局](docs/reports/CI_exec_actions32.md)中，34 次 Python 调用均直接传入代码，没有登记下轮执行或回读。 |
| 局内修订能改变后续决策吗？ | [P70](reports/SocialExec_20261220/p70/README.md) 的三条规则在后续 67 手都没有改变建议。[P71 在线复测](reports/SocialExec_20261220/p71/RESULTS.md)出现 11 次不同建议，4 次与最终动作一致，三项均分仍落后纯文本。[P72](reports/SocialExec_20261220/p72/README.md)将比较函数前移到每手决策前，检验直接切换的效果。 |
| 局部改进能提高终局得分吗？ | [P71 至 P78 的对照与复测](reports/SocialExec_20261220/ITERATION_P71_P78.md)区分程序改写、展示、采纳和得分。RHS 反馈加权改判当手合计多 30 分，整局合计少 4 分。Hanabi 避开关键弃牌的同时也会损失出牌机会。 |

[跨环境实验](experiments/README.md)包括 HiddenBench 的群体投票、NCP-ExploreToM 的行动规划和 AvalonBench 的五人实盘。当前聚焦冻结模型下的工作区与协作机制，暂缓 RSI。Python 包名沿用 `socialrsi`。

**[HiddenBench 跨环境验证](experiments/workspace/hiddenbench/README.md)**　[首轮 96 局](docs/reports/HiddenBench_pilot96.md)和[两项补跑](docs/reports/HiddenBench_168.md)均已完成。12 道开发题中，全信息独立判断平均席位正确率 94.79%，分散信息下六组为 25.35% 至 42.71%。Base、Exec 和全队结构化讨论均有 8/24 局达到正确多数。

**[可执行工作区四组实验与运行命令](experiments/workspace/exec-actions.md)**　原始 Exec、模型指定回读、模型登记脚本、两者组合。CI 聊天、HiddenBench、NCP 和 Avalon 共用同一套工具。新组需显式选择。

**[CI 首条发言 · 190 条复核](docs/reports/CI_first_message190.md)**　19 个开场各采样 5 次。新增四次中，Exec 问到关键线索 26/76 次，Notes 20/76 次，差值 +7.9 个百分点，区间含零。[首批](docs/reports/CI_first_message38.md)的大幅领先没有稳定复现。

## 快速开始

后续四个基准默认使用 `deepseek-v4.1-flash-1214`。保留 `1017` 批次和开场来源，跨版本请使用新的运行编号，分开报告结果。

在仓库根目录执行。以下命令只读取实验定义和题库，无需密钥或 Docker，也不会调用模型。

```powershell
uv sync --frozen --python 3.12
uv run --no-sync python -X utf8 -m socialrsi list
uv run --no-sync python -X utf8 -m socialrsi info workspace/active_workspace
uv run --no-sync python -X utf8 -m socialrsi hiddenbench preview
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom preview
uv run --no-sync python -X utf8 -m socialrsi avalon preview
```

### Collaborative Intelligence

CI 使用固定上游版本。新克隆可能只带空目录。若 `external/collaborative-intelligence` 为空或不存在，在根目录执行以下两条命令。已有本地副本时，先核对版本并保留自己的修改。

```powershell
git clone https://github.com/zou-group/collaborative-intelligence.git external/collaborative-intelligence
git -C external/collaborative-intelligence checkout --detach 6b2689952d8b6412eac41fd09caf8342c43d923c
```

CI 将三个 GPQA 场景单独打包。首次使用固定版本时，先在本地解包，再预览 v4 的 288 局排程。不要提交解包后的题目或对话。

```powershell
uv run --no-sync python -X utf8 external/collaborative-intelligence/scripts/unpack_gpqa.py
uv run --no-sync python -X utf8 -m socialrsi active-workspace preview
```

部分实验另需历史开场、上游数据或 Linux 容器，详见[各实验运行说明](experiments/README.md)。

工作区实验的单次输出上限由 [configs/workspace.yaml](configs/workspace.yaml) 的 `max_tokens_per_call` 统一设置，默认 8192，包含推理和可见输出。适用于 HiddenBench、NCP-ExploreToM、Avalon（含阵营探针）及 CI 受控工作区实验。每轮累计预算仍生效。进程启动时读取配置，修改后请使用新 run ID，旧批次按原清单汇总。

### API 凭据管理

付费运行前，在根目录用 [llm.toml.example](llm.toml.example) 创建本地 `llm.toml`。已有配置可直接复用。`SOCIALRSI_BASE_URL`、`SOCIALRSI_API_KEY`、`SOCIALRSI_MODEL` 可分别覆盖默认值。请勿提交凭据或私有轨迹。

先核对实验规模、账户预算和运行编号。续跑沿用相同协议和编号。更改模型、工具或预算协议后使用新编号。离线复算需要相应的原始记录，仓库中的汇总表和清单无法还原全部对话。

## 进一步阅读

- [研究范围](docs/research_focus.md) · [接下来要验证的问题](docs/research/plan.md)
- [工具与基准扩展](docs/development.md) · [共享运行时、用量与恢复](docs/runtime.md) · [Phase 17 运行说明](docs/archive/phase17/README.md)
- [Phase 1 静态基准复现](docs/archive/phase1/README.md) · [历史批次与复算材料](docs/archive/README.md)
