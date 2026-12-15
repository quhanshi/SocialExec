# NCP-ExploreToM Action Benchmark (SocialExec)

在仓库根目录运行。默认模型为 `deepseek-v4.1-flash-1017`（`low`），复用根目录 `llm.toml` 凭据、账户余额监测与 `socialexec-ci:py312` Docker 沙箱。

## 上游锁定与协议

- 上游仓库：`https://github.com/benaslater/NCP-ExploreToM`（提交 `db2fe26a5c88dd11426e82d1c497a49d3d67c3dd`）。
- 冻结题库：`resources/benchmarks/ncp_exploretom/dataset_v1.json`（由官方 `seed=1234` 生成器导出，分出互不重叠的 `smoke` 2 题、`screen` 60 题与 `holdout` 留出集）。
- 协议版本：`ncp_action_bridge_v1`。外层通过受约束 JSON 动作桥接 6 个原生环境动作（`enter_room`、`leave_room`、`leave_container`、`move_object_container`、`move_object_room`、`update_object_state`）与 `finish`；初始化不计调用数，原生调用上限为参考解步数的 2 倍，并保留 `2 * max_native_calls + 1` 消息数兜底。
- 计分口径：仅终局全部子目标同时成立记为 `pass=true`（`score=1.0`）；离线另外统计子目标 `never_satisfied`、`satisfied_then_lost`、`satisfied_at_end` 分类，不回传给模型。

## 常用 PowerShell 命令

```powershell
# 1. 无费用预览与导出 240 局筛查清单
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom preview --export-manifest runs/ncp_exploretom/screen240_preview_manifest.json

# 2. 离线真实引擎 + Docker Exec 四组冒烟（0 模型费用）
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom smoke --run-id ncp_offline_smoke8

# 3. 真实模型 8 局冒烟（使用 smoke 集，排除在 60 题筛查外；会产生模型费用）
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom run --run-id ncp_live_smoke8 --split smoke --max-balance-drop 2

# 4. 首轮 240 局筛查（60 题 × 4 组；会产生模型费用）
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom run --run-id ncp_screen240 --split screen --max-balance-drop 15

# 5. 状态、暂停、续跑与离线汇总
uv run --no-sync python -X utf8 -m socialrsi status runs/ncp_exploretom/ncp_screen240
uv run --no-sync python -X utf8 -m socialrsi pause runs/ncp_exploretom/ncp_screen240
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom summary --run-id ncp_screen240
```
