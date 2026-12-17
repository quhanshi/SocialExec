# AvalonBench 5 人无讨论实盘评测 (SocialExec)

在仓库根目录运行。5 人标准局（1 名被测普通忠臣 Servant，其余 4 席为另一名 Servant、Merlin、Minion、Assassin 由官方规则智能体控制，关闭讨论）。默认模型为 `deepseek-v4.1-flash-1214`（`low`），复用根目录 `llm.toml`、余额监测与 `socialexec-ci:py312` Docker 沙箱。

## 上游锁定与扩展协议说明

- 上游仓库：`https://github.com/jonathanmli/Avalon-LLM`（提交 `2439c6b50df7b45bae4cfcaa67e1d973e4dd8fa5`）。
- 固化开局：`resources/benchmarks/avalon/openings_v1.json`（`smoke` 2 个、`screen` 60 个覆盖全部 60 种身份排列并均衡轮换座次与首任队长、`holdout` 60 个完全不相交开局）。
- **扩展观测协议**（`avalon_nodiscussion_public_votes_v1`，不可与原论文 §5.1 仅公布任务结果基线直接比较）：每轮公开回执包含队长提名、组队审批结果及收齐全部 5 票后的每位玩家公开投票（Approve/Reject），以及任务成败（Succeeded/Failed）。不公布任务内失败票数、秘密任务票、他人身份或未来状态；第 5 次连续组队按引擎规则自动通过，忠臣执行任务按规则自动投 Pass 并单独标记，不计入有效决策。
- 可选 `--belief-probe`：在终局刺杀揭晓前冻结的公开视角上独立提问一次（默认关闭时记录 `status: "not_measured"`，不记为 0）。

主局、格式修复和独立阵营探针共享 [configs/workspace.yaml](../../../configs/workspace.yaml) 中的单次输出上限，默认 8192 token，含推理。修改配置后使用新 run ID。旧的完整结果可以直接离线汇总。同一版本续跑时重复原命令，预算阈值按账户相对首次启动时的累计余额降幅计算。两个进程共用账户时都会观测到对方的消耗。

运行评测使用仓库内的引擎。若要运行与上游逐步对照的测试，需在 `external/Avalon-LLM` 准备上述提交的源码。启用 `--belief-probe` 时，探针准确率只统计有效回答，费用和 token 统计所有已返回的探针请求。全部解析失败时状态为 `invalid_response`，准确率为 `null`。

## 常用 PowerShell 命令

```powershell
# 1. 无费用预览与导出 240 局筛查清单
uv run --no-sync python -X utf8 -m socialrsi avalon preview --belief-probe --export-manifest runs/avalon/screen240_8k_preview_manifest.json

# 2. 离线真实引擎 + Docker Exec 四组冒烟（0 模型费用）
uv run --no-sync python -X utf8 -m socialrsi avalon smoke --run-id avalon_offline_smoke8_8k --belief-probe

# 3. 真实模型 8 局冒烟（使用 smoke 集，排除在 60 局筛查外；会产生模型费用）
uv run --no-sync python -X utf8 -m socialrsi avalon run --run-id avalon_live_smoke8_8k --split smoke --belief-probe --max-balance-drop 2

# 4. 240 局筛查（60 开局 × 4 组，启用独立阵营探针，会产生模型费用）
uv run --no-sync python -X utf8 -m socialrsi avalon run --run-id avalon_screen240_8k --split screen --belief-probe --max-balance-drop 15

# 5. 状态、暂停、续跑与离线汇总
uv run --no-sync python -X utf8 -m socialrsi status runs/avalon/avalon_screen240_8k
uv run --no-sync python -X utf8 -m socialrsi pause runs/avalon/avalon_screen240_8k
uv run --no-sync python -X utf8 -m socialrsi avalon summary --run-id avalon_screen240_8k
```
