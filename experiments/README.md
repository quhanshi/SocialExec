# SocialExec 实验目录

[可执行工作区上限验证](workspace/bash/upper_protocol.md)分别检验主动追问、给出计算结果和程序直接决策的作用。[实测报告](../docs/reports/upper_bound_1218/README.md)

[研究总览](../docs/research/README.md) · [报告目录](../docs/reports/README.md) · [历史批次](../docs/archive/README.md) · [环境准备](../README.md#快速开始)

[Bash 工作区三基准实盘](workspace/bash/social_protocol.md)覆盖 HiddenBench、AvalonBench 和按目标结构抽样的 NCP-ExploreToM。[结果与决策诊断](../docs/reports/bash_social_1218/README.md) · [只用报告 CSV 复算](workspace/bash/summarize_social.py)

[Bash 工作区与 Gemini R4 试用包](workspace/bash/README.md)已完成 [DeepSeek 自选试验和复用提示对照](../docs/reports/workspace_bash_1214/README.md)、[v2 和 v3 复测](../docs/reports/workspace_bash_1214/retest.md)及 [v4 和排班专项](../docs/reports/workspace_bash_1214/v4/README.md)。独立脚本运行，尚未注册为正式实验。

每项实验由 `manifest.yaml` 登记。`runnable` 表示有运行入口，完成情况见对应报告。`archived_readable` 表示统一 CLI 提供历史信息，部分底层实现仍在复用。实验 ID 也可通过 `info` 查询，旧阶段号如 `phase14` 同样可用。

```powershell
uv run --no-sync python -X utf8 -m socialrsi list
uv run --no-sync python -X utf8 -m socialrsi info workspace/social_interaction
uv run --no-sync python -X utf8 -m socialrsi info phase14
```

## 可运行实验 · `runnable`

| 实验 ID 与入口 | 研究内容 | 数据与对照 |
|---|---|---|
| [workspace/first_message](workspace/first_message/README.md) | CI 工具返回后的首条公开发言 | [190 条已完成](../docs/reports/CI_first_message190.md)，19 个开场 × 2 组 × 5 次 |
| [workspace/decision_replay](workspace/decision_replay/README.md) | CI 首次行动与计算反馈 | [67 条已完成](../docs/reports/CI_decision_replay67.md)，19 个开场 × 3 组，另 5 个计算样本 × 2 组 |
| [workspace/social_interaction](workspace/social_interaction/README.md) | Phase 17，CI 聊天与原生沙箱 | [四组主对照](../docs/research/workspace.md)，每组 180 局 |
| [workspace/fixed_opening_v1](workspace/fixed_opening_v1/README.md) | 实验 A，区分反思、临时便笺与跨轮笔记 | 33 个固定开场 × 4 组，需要旧批次的 Base 轨迹 |
| [workspace/perspective_simulation_v1](workspace/perspective_simulation_v1/README.md) | 实验 B，同模型自检与换位模拟 | 默认四组 240 局，[已报告的六组扩展](../docs/research/README.md#实验-b)为 360 局 |
| [baselines/external_methods](baselines/external_methods/README.md) | 外部方法与统一对照 | [八组正式实验](../docs/reports/socialexec-report-2.md)，171 个开场 × 8 组 |
| [workspace/active_workspace](../docs/research/active-workspace.md) | 主动工作区内部消融 | [v4 复盘](../docs/reports/SocialExec_v4_review.md)，36 个开场 × 8 组，见[配置](active_workspace/manifest.yaml) |
| [workspace/hiddenbench](workspace/hiddenbench/README.md) | 群体讨论与投票 | 默认 12 题 × 2 种子 × 4 组 |
| [workspace/ncp_exploretom](workspace/ncp_exploretom/README.md) | 非对话心智规划 | 筛查 60 题 × 4 组，执行需固定上游源码 |
| [workspace/avalon](workspace/avalon/README.md) | 五人无讨论实盘，单个普通忠臣席位 | 筛查 60 个开局 × 4 组，公开组队投票 |

### CI 预览与旧批次复算

[准备上游](../README.md#collaborative-intelligence)后使用以下命令。两条 `summary` 需要恢复对应的本地运行包，默认严格校验配对和指纹。诊断用 `--non-strict` 的输出不作正式统计。

```powershell
uv run --no-sync python -X utf8 -m socialrsi preview --stage social60 --arms base skill notes exec --seeds 1 2
uv run --no-sync python -X utf8 -m socialrsi active-workspace preview
uv run --no-sync python -X utf8 -m socialrsi summary --social60 p17_next408_v1 p17_social60_s12_v1
uv run --no-sync python -X utf8 -m socialrsi summary --ablations p17_initiative12_workspace_v2 p17_next408_v1 p17_wb6_skill150_v1
```

### 可复现的预实验

| 旧阶段 | 实验 ID | 内容 |
|---|---|---|
| 1 | [preliminary/static](preliminary/static/README.md) | 静态题，先按[复现步骤](../docs/archive/phase1/README.md)准备数据 |
| 2 | [preliminary/interactive](preliminary/interactive/README.md) | 多轮扑克与谈判。谈判入口自动传 `--skip-ci` |
| 3 | [preliminary/tool_access](preliminary/tool_access/README.md) | 隔离 Bash 和工具可用性 |
| 4 | [preliminary/memory](preliminary/memory/README.md) | 固定工具和自动记忆注入 |

在各自数据就绪后可离线预览。`summary --input` 可指向单个结果文件或单批目录。目录会递归扫描 JSONL，核对 `ignored_records` 后再解读统计。

```powershell
foreach ($id in @('static', 'interactive', 'tool_access', 'memory')) {
    uv run --no-sync python -X utf8 -m socialrsi preview --experiment "preliminary/$id"
}
uv run --no-sync python -X utf8 -m socialrsi summary --experiment preliminary/memory --input phase4/results/raw
uv run --no-sync python -X utf8 -m socialrsi run --experiment preliminary/interactive --task negotiation -- --help
```

## 历史实验 · `archived_readable`

`archived_readonly` 保留报告与记录，`shared_capability` 表示有共用能力，`compat_entrypoint` 保留旧入口。原始运行目录继续按原路径解析。

| 旧阶段 | 实验 ID | 保留方式 | 研究内容 |
|---|---|---|---|
| 5 | [diagnostics/failure_modes](diagnostics/failure_modes/README.md) | `archived_readonly` | 失败类型、决策点回放与静态对照 |
| 6, 7 | [grounding/evidence_solver](grounding/evidence_solver/README.md) | `shared_capability` | 证据归属、候选提取、形式化与求解 |
| 8 | [screening/agentworld](screening/agentworld/README.md) | `archived_readonly` | AgentWorld 校准与早停 |
| 9 | [screening/sotopia_tom](screening/sotopia_tom/README.md) | `archived_readonly` | Sotopia-ToM 信息获取审计与早停 |
| 10 | [transfer/conflict](transfer/conflict/README.md) | `compat_entrypoint` | CI 冲突谈判的通用 SKILL 回测 |
| 11 | [transfer/takeover](transfer/takeover/README.md) | `archived_readonly` | CI 接手任务、签字和修复校准 |
| 12 | [decision/state_solver_guard](decision/state_solver_guard/README.md) | `archived_readonly` | 状态账本、求解与约束检查消融 |
| 13 | [workspace/persistence](workspace/persistence/README.md) | `compat_entrypoint` | 执行权限与跨轮持久化的 2×2 对照 |
| 14 | [workspace/structured_tools](workspace/structured_tools/README.md) | `shared_capability` | 预置账本、求解器、草稿检查与模拟器 |
| 15 | [diagnostics/feedback_replay](diagnostics/feedback_replay/README.md) | `archived_readonly` | 后果反馈、盲评与行动改变审计 |
| 16 | [workspace/tool_interfaces](workspace/tool_interfaces/README.md) | `compat_entrypoint` | 原生工具、CodeAct 程序库与思考预算 |
