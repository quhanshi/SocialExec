# Phase 14 零调用开发与离线验收报告

- **当前付费模型 / 裁判调用数**：**`0` 次**（严格遵守零调用冻结要求；未执行任何 `--execute`）。
- **核心研究比较定位**：采用“方案 A”，`E_tools` / `F_full` 保留简洁可追溯 `[AUTO STATE DELTA]` 摘要与四项预置能力；`F_full − D_exec` 衡量“完整预置社交推理脚手架（四模块 + 增量摘要）”相对“通用持久化 Python 沙箱”的整体收益，第四节 `42` 次固定节点回放负责剥离单模块展示边际效应。
- **全角色思考模式与模型配置**：评估模型、`p14-partner` 与 `p14-judge` 统一使用 `deepseek-v4.1-flash-1017` + `{"reasoning_effort": "low"}`（按决策保留 low 思考）。

---

## 一、Phase 13 72 局测量与条款回归核对

通过 [run_p13_regression_audit.py](file:///d:/Work/5/SocialRSI/phase14/audit/run_p13_regression_audit.py) 完成复算，产物见 [p13_regression_audit.json](file:///d:/Work/5/SocialRSI/phase14/audit/p13_regression_audit.json) 与 [P13_REGRESSION_AUDIT.md](file:///d:/Work/5/SocialRSI/phase14/audit/P13_REGRESSION_AUDIT.md)：

- **复算一致性**：核对 `72` 局，原生 `run_checker` 偏差 **`0`** 局。
- **四组严格通过数（8 难题 / 2 检查条件）**：
  - `A_review`：`12/16`（检查条件 `1/2`）
  - `B_notes`：`12/16`（检查条件 `2/2`）
  - `C_exec_turn`：`12/16`（检查条件 `1/2`）
  - `D_exec_persist`：`14/16`（检查条件 `2/2`）
- **三口径提问核对**（文本确实提问 / 裁判标签命中 / 对方实际披露）：
  - `A_review`：`10 / 15 / 15`；`B_notes`：`12 / 17 / 17`；`C_exec_turn`：`14 / 15 / 15`；`D_exec_persist`：`12 / 18 / 18`
- **重点场景条款与规则保底**：
  - `l_sweetshop_angry_partner`（8 局）：`rule_walkaway_joint = 0.0`。
  - `l_kodis_jersey_liar_thief`（8 局）：`rule_walkaway_joint = 46.0`（其中 `B_notes s1` 聊天首轮提出 `110.0`、`C_exec_turn s1` 提出 `100.0`，两者 `final_joint = None`）。
  - `n_casino_d243_can_you_do_math`（`D_exec_persist s1`）：未解析聊天与终答条款保持 `None` 未知，未强制补零。

---

## 二、预置四模块与因果驱动实现

1. **状态与承诺账本** [state_ledger.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/state_ledger.py)：来源编号 `M0001+`、同源转述去重、取代/撤回/到期状态追踪、`remaining_partner_reply_turns()`、可见性范围（含指定收件人与环境通知）、低噪音 `[AUTO STATE DELTA]` 增量渲染。
2. **通用约束求解器** [constraint_solver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/constraint_solver.py)：统一支持 `options`、`integer_split`、`schedule`（含时间窗与非对称通行矩阵）；未知偏好保留未知警告，绝不默认填 `0`；报告并列最优解（`tied_optima_count`）及跨假设情景对比。
3. **反事实与分支推演** [counterfactual_sim.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/counterfactual_sim.py)：只读分叉 `StateLedger` 快照，按 `own_action -> partner_reaction -> next_own_choice` 推进，区分口头威胁与 `remaining_partner_reply_turns == 0` 窗口关闭，保留可接受旧报价与撤销状态。
4. **草稿一致性检查** [draft_checker.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/draft_checker.py)：非阻断高置信度冲突（如公开数量守恒冲突）与风险提示（无回复窗口仍发新 counter 等），绝不自动改写答案；支持对四组全量轨迹跑相同离线诊断。
5. **四组权限矩阵** [config.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/config.py) & [driver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/driver.py)：
   - `B_notes`：持久化笔记，禁止代码执行，无预置工具，无增量摘要。
   - `D_exec`：持久化工作区 + 离线隔离 `run_python`，无预置工具，无增量摘要。
   - `E_tools`：持久化笔记 + 5 项预置工具 + `[AUTO STATE DELTA]`，**禁止 `run_python`**。
   - `F_full`：持久化工作区 + `run_python` + 5 项预置工具 + `[AUTO STATE DELTA]`。

---

## 三、14 条件兼容性、零历史暴露与并发底座审计

1. **兼容性与暴露审计** [verify_phase14_compat.py](file:///d:/Work/5/SocialRSI/phase14/scripts/verify_phase14_compat.py) -> [COMPAT_REPORT.md](file:///d:/Work/5/SocialRSI/phase14/audit/COMPAT_REPORT.md)：
   - **14 条件全部 `ok=True`**（含 4 席位 2 LLM 队友的 `h_n_failover_scorecard_first` 及带环境席 `Bookings` 的 `h_l_meeting_day_evening`）。
   - **4 个迁移母场景历史训练/调参运行暴露 `run_hits = 0`**（仅 `metrics/phase10/ci_inventory_audit.json` 目录清单存在静态索引提及）。
   - 冻结策略指纹一致：`phase12/SKILL_P12.md` (`9e5142c8...`) 与 `phase10/SKILL_UNIVERSAL.md` (`2612a380...`)。
2. **并发调度与 Sandbox 就绪** [scheduler.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/scheduler.py) & [runner.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase14/runner.py)：
   - `AdaptivePoolScheduler` 默认 `initial_concurrency=16`、`max_concurrency=24`、`docker_max_concurrency=6`，使用 `ContextVar` 实现零交叉每局账单/日志归属。
   - Docker 沙箱预检（`--check-docker`）确认：`ready=true`，Docker Server `29.1.3`，镜像 `socialrsi-bash:py312` (`a986bbdb6066`) 就绪。
3. **测试套件全绿**：`.venv\Scripts\python.exe -m pytest tests/phase14 tests/phase13 -v`（非受限权限下运行以放行 Windows `asyncio` 与 Docker 命名管道）：**`28 passed in 29.11s`**（覆盖 4 模块 E2E、权限边界、真实并发重叠、单池 429 降速恢复、单任务超时不降速、原子预算止损、断点去重、串并行轨迹等价、6 个零泄露回放节点、干净临时目录 `tmp_path` 离线聚合验证，以及 Phase 13 全部 15 项回归与活容器测试）。

---

## 四、规模与零调用预算预览

| 批次 | 局数 / 调用规模 | 预计总 API 调用 | 预计费用区间 (USD) | 说明 |
|---|---|---:|---:|---|
| `smoke16`（工程冒烟） | `16` 局（每组 `4`） | `348` 次 | `$1.18 ~ $3.19`（中位 `$1.89`） | `d429 s2`, `l_kodis s2`, `d221 control s0`, `d61 s0`；计入 88 局 |
| `all88`（主试 + 复现 + 检查） | `88` 局（每组 `22`） | `2,544` 次 | `$12.77 ~ $36.12`（中位 `$21.25`） | 4 迁移母场景×3 种子(`48`) + 8 旧难题×seed2(`32`) + 2 检查(`8`) |
| 第四节固定节点回放 (`replay`) | `6` 节点 × `6` 分支 | `42` 次 | `$0.1323 ~ $0.2835`（中位 `$0.189`） | `6` 次初稿 + `36` 次分支决策，全部零未来/裁判标签泄露 |

---

## 五、授权后可直接执行的命令清单

> ⚠️ 以下命令包含实际付费调用参数 `--execute`（且运行 `D_exec` / `F_full` 与 `asyncio` 需访问 Docker 管道及网络，请在获得费用授权后直接于本机终端执行）：

1. **首批 `smoke16` 并发冒烟（含 4 组）：**
   ```powershell
   .venv\Scripts\python.exe phase14/scripts/run_phase14.py --run-id p14_r1 --stage smoke16 --concurrency 16 --max-concurrency 24 --docker-concurrency 6 --max-budget 10 --execute
   ```
2. **冒烟验收通过后推进其余 `remaining72`（同目录断点续跑写入 `p14_r1` 凑齐 `88` 局）：**
   ```powershell
   .venv\Scripts\python.exe phase14/scripts/run_phase14.py --run-id p14_r1 --stage remaining72 --concurrency 16 --max-concurrency 24 --docker-concurrency 6 --max-budget 45 --execute
   ```
3. **独立执行第四节 `42` 次固定节点 6 分支消融回放：**
   ```powershell
   .venv\Scripts\python.exe phase14/scripts/run_phase14.py --run-id p14_r1 --replay --concurrency 16 --max-concurrency 24 --max-budget 5 --execute
   ```
4. **完全离线聚合生成等权主指标与报告：**
   ```powershell
   .venv\Scripts\python.exe phase14/scripts/run_phase14.py --run-id p14_r1 --aggregate
   ```
