# Study B · 同模型换位模拟与 Python 工具（`workspace/perspective_simulation_v1`）

[最新六组结果](../../../docs/research/README.md#实验-b) 来自 `perspective_b360_v2`，360 局有效。默认四组为前四行，增加双反应后为两种入口 × 三种视角。

在 `emotional_intelligence` 全部 20 个聊天场景 × 3 个种子（60 个冻结 Base 开场，摘要 `c2c8376d9f789e543f594584998b5116b98a6e3abe2cf8991f0fdeaa5757c970`）上比较：

| arm | 额外能力入口 | 子模型视角 | 局数 |
|---|---|---|---:|
| `tool_review` | 原生 Tool Call (`self_review`) | 当前行动者自我复核 | 60 |
| `tool_sim` | 原生 Tool Call (`perspective_simulate`) | 目标队友可能反应 | 60 |
| `python_review` | 私有 Docker Python (`from social import consult`) | 当前行动者自我复核 | 60 |
| `python_sim` | 私有 Docker Python (`from social import consult`) | 目标队友可能反应 | 60 |
| `tool_sim_dual` | 原生工具 | 中性反应和最坏退缩反应 | 60 |
| `python_sim_dual` | 私有 Docker Python | 中性反应和最坏退缩反应 | 60 |

## 协议要点

- **冻结开场**：默认从 `docs/archive/phase17/runs/p17_next408_v1` 读取 Base seed 0、从 `docs/archive/phase17/runs/p17_social60_s12_v1` 读取 Base seed 1/2（可用 `--source-root` 覆盖）。完整保留 6 个首轮公共 `event` 消息（`h2_l_ctg_resigned_junior` 与 `h2_l_midazolam_error_guilt` 各 3 种子），前置模型伙伴分布为 `0: 22, 1: 22, 2: 16`。
- **首轮强制三步 + 后续自主调用（`strict_forced_first_v1`）**：
  1. 首轮第 ① 步采用各组完全相同的中性私有草稿提示，不暴露组别、接口或视角。
  2. 首轮第 ② 步对原样草稿执行真实工具或真实隔离 Docker Python 调用（目标为公开频道第一位发言的真实队友，排除系统事件与被测方），正常首轮共 3 次模型调用（含 1 次子调用）、1 次逻辑工具执行。
  3. 首轮第 ③ 步主模型看到原草稿与不透露底层接口的假设回执后给出唯一公开消息。
  4. 第 2 轮起开放完整对应接口与跨轮 Notes，允许自由决定是否使用工具或编写 Python 编排代码。
- **统一预算上限（每被测回合）**：模型调用 ≤ 5、私有步骤 ≤ 4、工具执行 ≤ 8（Python 含咨询合计 1 次复合工具执行）、子调用 ≤ 1、[单次输出上限](../../../configs/workspace.yaml)默认 8,192 tokens（含思考）、累计输入+输出 ≤ 65,536 tokens，始终预留公开收尾。

## 零付费验收命令

```powershell
uv run --no-sync python -X utf8 -m socialrsi perspective preview
uv run --no-sync python -X utf8 -m socialrsi perspective check
uv run --no-sync python -X utf8 -m socialrsi perspective smoke
uv run --no-sync python -X utf8 -m pytest tests/architecture tests/phase17 -q
```

## 正式运行、续跑与汇总命令（研究者执行）

`run` 在接纳任何付费请求前自动执行开场重放预检与 Docker 镜像校验。中断后以**完全相同的命令**直接续跑，已完成任务不会产生新增请求。

```powershell
# 研究地图对应的六组配置。中性反应和最坏退缩反应在同一次咨询中生成。
uv run --no-sync python -X utf8 -m socialrsi perspective run --arms tool_review,tool_sim,python_review,python_sim,tool_sim_dual,python_sim_dual --run-id perspective_b360_v2 --max-balance-drop 10 --concurrency 16 --max-concurrency 24 --docker-concurrency 6
uv run --no-sync python -X utf8 -m socialrsi perspective summary --run-id perspective_b360_v2
```

以下是默认四组示例。选择一种配置即可。六组逐局文件为 `episodes_360.csv`，位于对应运行目录中。

```powershell
# 启动或续跑默认 240 局（默认输出到 runs/perspective_b240_v1_1214/，可传 --runs-root 自定义）
uv run --no-sync python -X utf8 -m socialrsi perspective run --run-id perspective_b240_v1_1214 --max-balance-drop 10 --concurrency 16 --max-concurrency 24 --docker-concurrency 6

# 查询实时进度 / 暂停 / 查看账户余额
uv run --no-sync python -X utf8 -m socialrsi status runs/perspective_b240_v1_1214
uv run --no-sync python -X utf8 -m socialrsi pause runs/perspective_b240_v1_1214
uv run --no-sync python -X utf8 -m socialrsi balance

# 完成后执行严格配对汇总并导出 JSON / 60 行配对 CSV / 240 行逐局 CSV / 盲评校准集
uv run --no-sync python -X utf8 -m socialrsi perspective summary --run-id perspective_b240_v1_1214
```

输出文件（保存在 `runs/perspective_b240_v1_1214/`，不随代码提交）：
- `frozen_manifest.json`、`episodes.jsonl`、`requests.jsonl`、`balance.json`、`transcripts/`、`attempts/`
- `perspective_summary.json`、`paired_60.csv`、`episodes_240.csv`、`prediction_calibration_blind.jsonl`
