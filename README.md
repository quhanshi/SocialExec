# SocialExec

SocialExec 研究多轮协作中的知行脱节。模型能在私有工作区里跨轮记笔记、用 Python 验证方案。知道哪些信息还缺失之后，它会追问队友、改变决定，还是照原计划交付？

[研究总览](docs/research/README.md) · [知行脱节案例](docs/reports/knowing-doing-explained.md) · [实验目录](experiments/README.md) · [历史归档](docs/archive/README.md)

## 已有证据

| 研究问题 | 实验与结果 |
|---|---|
| 开放执行能力能否提高通过率？ | [四组主对照](docs/research/workspace.md)含聊天和沙箱，Exec 83/180，Notes 92/180。[八组固定开场](docs/reports/socialexec-report-2.md)仅含聊天，Exec 75/171，Notes 60/171。两批差值方向相反，按场景计算的区间都包含零。 |
| 模型如何使用工作区？ | [实验 A](experiments/workspace/fixed_opening_v1/README.md)用 132 局检验跨轮保存。[实验 B](experiments/workspace/perspective_simulation_v1/README.md)用 360 局检验换位模拟。[八组复核](reports/SocialExec_Analysis_Internal/output/REPORT_SIMPLE.md)区分发现问题、采取行动和获得回应。 |
| 主动检查是否更有效？ | [v4 内部消融](docs/reports/SocialExec_v4_review.md)共 288 局。在 36 个同开场对照中，完整方案比普通自检多过 4 局，比原始 Exec 少过 2 局。还需核对行动前证据。 |

[跨环境实验](experiments/README.md)包括 HiddenBench 的群体投票、NCP-ExploreToM 的行动规划和 AvalonBench 的五人实盘。当前聚焦冻结模型下的工作区与协作机制，暂缓 RSI。Python 包名沿用 `socialrsi`。

## 快速开始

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

### API 凭据管理

付费运行前，在根目录用 [llm.toml.example](llm.toml.example) 创建本地 `llm.toml`。已有配置可直接复用。`SOCIALRSI_BASE_URL`、`SOCIALRSI_API_KEY`、`SOCIALRSI_MODEL` 可分别覆盖默认值。请勿提交凭据或私有轨迹。

先核对实验规模、账户预算和运行编号。续跑沿用相同协议和编号。更改模型、工具或预算协议后使用新编号。离线复算需要相应的原始记录，仓库中的汇总表和清单无法还原全部对话。

## 进一步阅读

- [研究范围](docs/research_focus.md) · [接下来要验证的问题](docs/research/plan.md) · [研究地图](SocialRSI_研究地图.html)（下载后离线打开，覆盖四组主对照和实验 A、B）
- [工具与基准扩展](docs/development.md) · [共享运行时、用量与恢复](docs/runtime.md) · [Phase 17 运行说明](phase17/README.md)
- [Phase 1 静态基准复现](docs/archive/phase1/README.md) · [历史批次与复算材料](docs/archive/README.md)
