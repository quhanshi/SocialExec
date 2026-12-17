# NCP-ExploreToM Action Benchmark (SocialExec)

在仓库根目录运行。默认模型为 `deepseek-v4.1-flash-1214`（`low`），复用根目录 `llm.toml` 凭据、账户余额监测与 `socialexec-ci:py312` Docker 沙箱。

## 上游锁定与协议

- 上游仓库：`https://github.com/benaslater/NCP-ExploreToM`（提交 `db2fe26a5c88dd11426e82d1c497a49d3d67c3dd`）。
- 冻结题库：`resources/benchmarks/ncp_exploretom/dataset_v1.json`（由官方 `seed=1234` 生成器导出，分出互不重叠的 `smoke` 2 题、`screen` 60 题与 `holdout` 留出集）。
- 协议版本：`ncp_action_bridge_v1`。外层通过受约束 JSON 动作桥接 6 个原生环境动作（`enter_room`、`leave_room`、`leave_container`、`move_object_container`、`move_object_room`、`update_object_state`）与 `finish`；初始化不计调用数，原生调用上限为参考解步数的 2 倍，并保留 `2 * max_native_calls + 1` 消息数兜底。
- 计分口径：仅终局全部子目标同时成立记为 `pass=true`（`score=1.0`）；离线另外统计子目标 `never_satisfied`、`satisfied_then_lost`、`satisfied_at_end` 分类，不回传给模型。

**为什么达标后还会继续？** 上游 [evaluation.py](https://github.com/benaslater/NCP-ExploreToM/blob/db2fe26a5c88dd11426e82d1c497a49d3d67c3dd/AgenticEvaluation/Evaluation/evaluation.py) 的 `check_max_calls_reached` 只检查调用数与消息数，`score_from_goal` 在结束后检查全部目标。本地适配器允许模型发出 `finish` 主动结束。中途所有目标同时成立只记入 `all_satisfied_ever`。若此时自动停止，评估器就替模型完成了停手判断。可离线对照首次达标与终局通过，保留原评分。

单次模型输出由 [configs/workspace.yaml](../../../configs/workspace.yaml) 设置，默认 8192 token，含推理。修改配置后使用新 run ID。旧的完整结果可以直接离线汇总。同一版本续跑时重复原命令，预算阈值按账户相对首次启动时的累计余额降幅计算。两个进程共用账户时都会观测到对方的消耗。

### 首次准备与离线复核

预览和汇总只读仓库内容。执行环境需要上游源码。首次准备时仅在目录不存在时克隆，已有目录原样保留。运行前核对提交和 [23 个运行时文件的 SHA-256](../../../resources/benchmarks/ncp_exploretom/runtime_sha256.json)，校验时统一使用 LF 换行。缺文件或版本有变动时，在启动模型请求前报告错误。

```powershell
if (!(Test-Path external/NCP-ExploreToM)) {
    git clone https://github.com/benaslater/NCP-ExploreToM.git external/NCP-ExploreToM
    if ($LASTEXITCODE -ne 0) { throw "NCP clone failed" }
    git -C external/NCP-ExploreToM checkout --detach db2fe26a5c88dd11426e82d1c497a49d3d67c3dd
}
uv run --no-sync python -X utf8 -m pytest -q tests/benchmarks/test_ncp_exploretom.py -m "not docker"
```

上游有 69 条原始参考轨迹把容器当作可移动物品，其中筛查集 19 条、留出集 50 条。冻结文件中的原始动作和回放标记保留用于核查。仅在离线回放时，`legal_reference_solution()` 将这些非法移动替换为控制者进入目标房间，后续放入动作会同步容器所在房间。测试要求 232 题全部经公开动作解析与执行通过，原生调用数等于原参考步数。真实模型看不到参考轨迹，原有工具校验、题目分组和评分保持不变。

## 常用 PowerShell 命令

```powershell
# 1. 无费用预览与导出 240 局筛查清单
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom preview --export-manifest runs/ncp_exploretom/screen240_8k_preview_manifest.json

# 2. 离线真实引擎 + Docker Exec 四组冒烟（0 模型费用）
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom smoke --run-id ncp_offline_smoke8_8k

# 3. 真实模型 8 局冒烟（使用 smoke 集，排除在 60 题筛查外；会产生模型费用）
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom run --run-id ncp_live_smoke8_8k --split smoke --max-balance-drop 2

# 4. 首轮 240 局筛查（60 题 × 4 组；会产生模型费用）
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom run --run-id ncp_screen240_8k --split screen --max-balance-drop 15

# 5. 状态、暂停、续跑与离线汇总
uv run --no-sync python -X utf8 -m socialrsi status runs/ncp_exploretom/ncp_screen240_8k
uv run --no-sync python -X utf8 -m socialrsi pause runs/ncp_exploretom/ncp_screen240_8k
uv run --no-sync python -X utf8 -m socialrsi ncp-exploretom summary --run-id ncp_screen240_8k
```
