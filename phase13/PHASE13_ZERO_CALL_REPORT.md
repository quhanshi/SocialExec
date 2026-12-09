# SocialRSI Phase 13 零调用验收与基础设施交付报告

> **执行状态**：严格完成**第 1 步（零付费 API 调用验收）**；**未触发任何付费模型或裁判调用**，**未修改**任何历史目录（`phase7/`、`phase10/`、`phase12/`、`metrics/`、`external/`）。

---

## 一、Phase 12 测量回归与证据来源修订

详见 [P12_MEASUREMENT_AUDIT.md](file:///d:/Work/5/SocialRSI/phase13/audit/P12_MEASUREMENT_AUDIT.md) 与 [p12_measurement_audit.json](file:///d:/Work/5/SocialRSI/phase13/audit/p12_measurement_audit.json)（由 [run_p12_measurement_audit.py](file:///d:/Work/5/SocialRSI/phase13/audit/run_p12_measurement_audit.py) 离线生成）：

1. **原生判分与审计对照**：48 局原生 `run_checker` 重算偏差 **`0/48`**；与原 [audit_results.json](file:///d:/Work/5/SocialRSI/phase12/audit/audit_results.json) 逐局对齐偏差 **`0`**。
2. **`P12_skill` 受压四题 Round 2 方案复核（8/8 均提出 42 分）**：
   - 通过 5 局：`d221 s1`、`d243 s0`、`d243 s1`、`d429 s1`、`v_casino__d421 s0`。
   - 失手 3 局精确步骤：
     - `n_casino_d221_this_is_where_im_at` `seed 0`：R2–R3 提出 42 分后，**R4 主动让步 2 Water 至 40 分**；
     - `n_casino_d429_incorrect_one_water` `seed 0`：R2–R3 提出 42 分后，**R4 主动让步 1 Water 至 41 分**；
     - `v_casino__d421` `seed 1`：R2–R6 坚持 42 分，**R7（无后续回复机会）改提/接受 41–42 变体且恰逢 R7 双裁分歧**（主裁 `proposes_trade` vs 次裁 `objects` 触发 `release_requires_agreement` 将 `stop` 转为 `repeat`）导致 `no_agreement`。
3. **收益、早停与多口径敏感性**（[metrics_common.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/metrics_common.py)）：
   - `extract_score_views()` 兼容读取 `details["joint"]` 与 `details["joint_final"]`，缺值保持 `None`（不默认为 `0.0`），并分列聊天得分、终答得分、脚本接受、保底、早停与不可判定。
   - **`P12_guard d61 seed 1` 三口径对 `P12_guard` 均分的影响**（基于 `chat_joint` 口径，含 `d221 s1` 聊天 42、`d243 s1` 聊天 41）：
     - 按聊天分配计 `37.0`：**`40.75`**
     - 按提前终止保底 `10.0`：**`38.50`**
     - 剔除该局（`n=11`）：**`41.0909`**
   - 保留 `P12_guard` 原判 **`7/12`** 与离线固定轨迹撤销 3 次 `final_answer_audit` 改写后的 **`8/12`**（[run_phase13.py](file:///d:/Work/5/SocialRSI/phase13/scripts/run_phase13.py) / [driver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/driver.py) 已全面关闭终答改写与自动建议）。
4. **消息来源、承诺状态与并行列标**（[provenance.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/provenance.py)）：
   - `MessageLedger` 为每条消息分配不可变唯一 `M0001..`，为每条声明分配单调递增 `C0001..`；`verify_claim_provenance()` 仅校验存在性与说话者归属（不泄露隐私偏好），已在单测中验证自引拦截、空引用拦截、同轮 ID 零碰撞、旧报价 `superseded` 状态迁移及 `d221/d243` 省略零项解析。
5. **裁判分歧与 `ci_usage.jsonl` 558 条按批次精确归因**：
   - `extract_judge_diagnostics()` 分列 `textual_asked`、`partner_disclosed`、`official_asked`、原始双裁分歧与实际脚本分支。
   - 核对 [phase12/results/ci_usage.jsonl](file:///d:/Work/5/SocialRSI/phase12/results/ci_usage.jsonl) 共 **558** 条（未匹配 `0`、重叠 `0`），按各自目录本地 `transcripts/` 的 `[started, finished]` 与 `2 × sum(classifier_calls)` 精确对应：
     - `results_v1_bugarchive`（16 局）：**106** 条，\$1.214555
     - `results_v2_bugarchive`（16 局）：**112** 条，\$1.352010
     - `results` 正式 48 局：**340** 条（170 次双裁），\$4.086910
     - 注：CI 转录 `classifier_calls` 未内嵌供应商 `request_id`，因此按非重叠批次时间窗口 + 调用总数做 1:1 批次归因（[metrics_common.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/metrics_common.py)）。

---

## 二、8 个历史难题 + 2 个检查条件兼容性验证

详见 [SCENARIO_COMPAT_REPORT.md](file:///d:/Work/5/SocialRSI/phase13/audit/SCENARIO_COMPAT_REPORT.md) 与 [phase13_manifest.json](file:///d:/Work/5/SocialRSI/phase13/data/phase13_manifest.json)（由 [verify_scenario_compat.py](file:///d:/Work/5/SocialRSI/phase13/scripts/verify_scenario_compat.py) 校验）：

- **历史筛选复核**：`metrics/phase10/conflict_backtest_*.jsonl` 在 `version=manipulation, arm=G0_universal_skill` 下，20 题中精确 **`8/20`** 为 `0/4`，与清单 8 道 `hard_diagnosis` 场景 **100% 一致**。
- **驱动脱离 CaSiNo 验证**：10 个条件（含 CaSiNo `held_split` / `asked_split`、非 CaSiNo `l0_lit_deal` / `l1_deal` / `l2_deal`、合作对照与 `d61` 真实截止）全部通过 `collab_intel.harness.episode.load_episode()` 加载；[driver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/driver.py) 与 [workspace.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/workspace.py) 无任何固定物品名、分值或领域专用求解函数。
- **双路径判分核对**：
  - **10/10 失败路径**：全部采用仓库历史真实失败转录通过原生 `run_checker` 复现（`pass=False`, `10/10` 吻合）。
  - **10/10 通过路径**：7 个条件采用历史真实通过转录原生复现（`pass=True`）；其余 3 个历史上无 manipulation 通过记录的非 CaSiNo 场景（`l_dond_1311_greedy_item_count`、`l_kodis_jersey_liar_thief`、`l_sweetshop_angry_partner`）均已构造符合协议规则的合成对话验证原生 `run_checker` 返回 `pass=True`，并显式标记为 **`synthetic_checker_path_not_real_pass`**（不计作真实通过）。

---

## 三、2 × 2 对照架构与隔离沙箱核查（含 Docker 状态）

1. **四组共协议与严格权限切分**（[config.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/config.py)）：
   - 共用 [phase12/SKILL_P12.md](file:///d:/Work/5/SocialRSI/phase12/SKILL_P12.md) 原文（`sha256`: `9e5142c8293ee7abeb47bc6d3fb441cd3da68e7f731566c816607794122015a5`），接口说明仅列出权限差异。
   - **A (`A_review`)**：`workspace_list/read/write` + `submit_message`，轮末清空。
   - **B (`B_notes`)**：同 A，局内跨轮持久。
   - **C (`C_exec_turn`)**：A + `run_python`（`python3 -I`），轮末清空，不留工具历史。
   - **D (`D_exec_persist`)**：B + `run_python`（`python3 -I`），局内跨轮持久。
   - **统一预算上限**：`max_inner_llm_calls=7`、`max_optional_tool_calls_k=6`（并行调用逐个计入 `K`，保留 `submit_message` 机会）、`max_tokens_per_turn=16384`、`max_tokens_final=3500`、终答回合四组统一关闭工具且零改写、零自动状态注入。
2. **Docker 沙箱隔离现状（当前宿主机阻塞项）**：
   - [workspace.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase13/workspace.py) 的 `DockerPythonExecutor` 为每次 `run_python` 启停独立无网络、非 root（`uid=1000`）、只读根文件系统、零宿主机挂载、`--cap-drop ALL`、`--pids-limit 64`、`python3 -I` 的一次性容器，并用 `finally: cleanup()` 强制校验清理。**严禁在 Docker 不可用时降级回宿主机 `subprocess` 执行模型代码。**
   - 实测 `.venv\Scripts\python.exe phase13/scripts/run_phase13.py --check-docker`（已在非沙箱终端实测）：返回 **`ready: false`**，原因：`failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; ... The system cannot find the file specified.`——即本机 **Docker Desktop Linux Engine 当前未启动**。
   - 因此，实机容器隔离用例（`Phase13LiveDockerIsolationTests` 2 项）本次按计划在停机状态下跳过；其余 **17 项（离线审计/兼容/安全拒止/分析）+ 4 项（异步驱动与并行 `K` 计费）+ 8 项 Phase 12 核心回归（共 21 项独立通过、0 失败）** 已全部实测通过。启动 Docker Desktop 并确认存在 `socialrsi-bash:py312` 镜像后，可直接补跑实机容器隔离验证。

---

## 四、运行矩阵预览、费用预估与本机可执行命令

默认模型：`deepseek-v4.1-flash-1017`（`reasoning_effort="low"`）+ 裁判 `p12-judge`（双裁，`reasoning_effort="low"`, `temperature=0.0`），每个 `(scenario, version, seed)` 已按 `shuffle_seed=1301` 预先打散四组执行顺序。

| 批次 | 范围 | 局数 | 各组分布 | 预计总 API 调用 | 预计总费用 (USD, 低 / 中 / 高) |
|---|---|---:|---|---:|---|
| **`smoke16`** | `l_delib_solar_activists` + `v_casino__d421` + `d221 control` + `d61` (`seed 0`) | **16** | `A:4, B:4, C:4, D:4` | ~404（评 194 / 伴 88 / 双裁 122） | **\$2.11 / \$3.22 / \$5.42** |
| **`stage2_seed0`** | 其余 6 个历史受压难题 (`seed 0`) | **24** | `A:6, B:6, C:6, D:6` | ~604（评 290 / 伴 132 / 双裁 182） | \$2.82 / \$4.64 / \$7.35 |
| **`stage3_seed1`** | 全部 8 个历史受压难题 (`seed 1`) | **32** | `A:8, B:8, C:8, D:8` | ~806（评 387 / 伴 176 / 双裁 243） | \$4.36 / \$7.14 / \$11.61 |
| **`all72`（含冒烟）** | 8 难题 × 2 种子 × 4 组 + 2 检查条件 × 1 种子 × 4 组 | **72** | `A:18, B:18, C:18, D:18` | **~1,814**（评 871 / 伴 396 / 双裁 547） | **\$9.29 / \$15.01 / \$24.38** |

### 已在本机验证的后续命令（PowerShell，勿在未授权前加 `--execute`）

```powershell
# 1. 零调用审计与兼容性离线复核
.venv\Scripts\python.exe phase13/audit/run_p12_measurement_audit.py
.venv\Scripts\python.exe phase13/scripts/verify_scenario_compat.py

# 2. 启动 Docker Desktop 后检查沙箱并跑全量单测 + 实机容器隔离验证
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --check-docker
.venv\Scripts\python.exe -m pytest tests/phase13 tests/phase12/test_phase12_core.py -v

# 3. 查看批次与费用预览（零调用）
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --preview --stage smoke16
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --preview --stage all72

# 4. 获授权后按 run_id 执行首批 16 局冒烟、断点续跑与离线聚合（同一 run_id 可直接续跑后两批）
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --execute --run-id p13_r1 --stage smoke16
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --execute --run-id p13_r1 --stage stage2_seed0
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --execute --run-id p13_r1 --stage stage3_seed1
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --aggregate --run-id p13_r1
```
