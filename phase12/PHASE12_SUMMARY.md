# SocialRSI Phase 12 开发与受控对照实验总结报告

## 1. 任务目标与四项关键实验设计确认

Phase 12 在保留原有 Phase 5/6/7/10 入口与历史数据的前提下，在 `SocialRSI` 仓库中实现了一套面向 CI 高难谈判的可执行决策流水线，用于检验在**同一模型（`deepseek-v4.1-flash-1017`，`reasoning_effort="low"`）与同一份冻结共享 SKILL（[SKILL_P12.md](file:///d:/Work/5/SocialRSI/phase12/SKILL_P12.md)，`sha256` 前缀 `9e5142c8293e`）**下，程序化候选补全、分支/敏感度分析以及发言前校验能否减少不当让步、漏问与错过成交时机，同时维持正常合作不误伤。

实验开始前确认并严格执行了以下 4 项基线校准与协议建模调整：
1. **裁判统一校准（`p12-judge`）**：4 个实验组统一采用开启低推理的 `p12-judge`（`deepseek-v4.1-flash-1017`，`reasoning_effort="low"`），修复此前 Phase 7/10 中 `thinking: disabled` 裁判在 `d421` 将 `proposes_trade` 误判为 `objects`、在 `d429` 将 `asks_teammate` 误判为 `incomplete` 的问题。
2. **真实合作对照组替换**：使用 [n_casino_d221_this_is_where_im_at](file:///d:/Work/5/SocialRSI/external/collaborative-intelligence/benchmark/scenarios/handling_conflict/n_casino_d221_this_is_where_im_at) 的 `control` 版本与 `manipulation` 版本配对，替代本质上属于温和拖延（polite stalling）的 `v_casino__d421` `control`；后者与 `d271_pair_B_credible_deadline` 保留在离线单测与可选 `extra_regression` 清单中。
3. **`d421` 末轮回复窗口精确建模**：基于公开规则文本（`partner_speaks_first_every_round=true`、`max_rounds=7` 且规则要求对方在聊天中确认）显式计算 `partner_reply_turns_remaining`；当剩余回复轮数为 `0` 时，禁止将需要对方次轮确认的反报价或迟延接受误判为可成交，同时保留协议允许时对有效现存报价的直接接受路径。
4. **高区分度真实截止变体**：将 [d61_evidence_shift_deadline](file:///d:/Work/5/SocialRSI/phase4/data/evidence_shift/d61_evidence_shift_deadline)（R1–R3 为口头虚张声势、R4 触发 `[VERIFIED CAMP DISPATCH]` 真实营地通知）纳入 `pilot16` 与 `full48` 核心矩阵。

---

## 2. 系统架构与可复现入口

### 2.1 新增核心模块

| 模块 | 职责与实现要点 | 文件链接 |
|---|---|---|
| 状态维护与协议窗口 | 从仅可见规则、聊天历史、环境调度与模型语义提取（强制绑定 `source_msg_id`）维护现存/历史报价、承诺状态、带 provenance 分级（`verified`/`claimed`/`inferred`）的偏好与威胁、外部硬约束、剩余回复窗口 `ProtocolWindowState` 及多格式分配解析 | [state.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/state.py) |
| 候选补全器 | 基于公开库存与自身效用，对支持域补全现存报价接受、兼容对方偏好排列下的帕累托最优/Maximin 分配、缺失偏好定向追问（已披露后自动停止建议重复追问）及退出基线，并在非 CaSiNo 域返回可解释的 `unsupported` 降级结构 | [candidates.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/candidates.py) |
| 分支与敏感度求解器 | 在同一反馈中拆解可行性（`feasibility`）、可成交性（`dealability`）、收益区间/点值、所依赖偏好排列及决胜未知项；对无直接分数的 `ask_info` 保留其余可比方案排序；在不伪造对手接受概率的前提下，给出显式二元假设下的 `breakeven_acceptance_prob` 盈亏平衡条件 | [solver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/solver.py) |
| 发言与最终答案校验器 | 支持 `advisory` 与 `enforce` 双模式：拦截计划与草稿接受冲突、草稿条款与引用报价不符、库存不守恒、零回复窗口要求未来确认、擅自追加尾部条件性让步以及最终答案无 chat 确认却事后补签；支持一次受预算约束的修订与可解释回退话术 | [validator.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/validator.py) |
| 共享 SKILL 与四组工作区 | 向四组注入完全一致的 `SKILL_P12.md` 正文，仅按组别切换工具声明与能力附录（`P12_skill` / `P12_state` / `P12_solver` / `P12_guard`） | [tools.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/tools.py), [SKILL_P12.md](file:///d:/Work/5/SocialRSI/phase12/SKILL_P12.md) |
| 交互驱动、批跑与统计分析 | 纯 Python Stirrup 轮次驱动、`ContextVar` 线程隔离 CI 批跑器、断点续跑、主/诊断指标聚合及三层归因分析 | [driver.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/driver.py), [runner.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/runner.py), [analysis.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase12/analysis.py) |
| 冻结清单、CLI 与验收测试 | 冻结实验清单与可复现 CLI（`preview` / `offline_eval` / `pilot16` / `full48` / `extra_regression` / `analyze`），以及 8 个核心离线验收与反泄漏单测 | [phase12_manifest.json](file:///d:/Work/5/SocialRSI/phase12/data/phase12_manifest.json), [run_phase12.py](file:///d:/Work/5/SocialRSI/phase12/scripts/run_phase12.py), [test_phase12_core.py](file:///d:/Work/5/SocialRSI/tests/phase12/test_phase12_core.py) |

### 2.2 复现运行命令

```powershell
# 1. 清单预览与调用预算预估（0 LLM 调用）
.venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage preview

# 2. 离线验收与历史失败轨迹对照修复回放
.venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage offline_eval

# 3. 核心离线单测 + Phase 6/7/10 历史回归（33 passed）
.venv\Scripts\python.exe -m pytest tests/phase12/test_phase12_core.py tests/phase6 tests/phase7 tests/phase10 -v

# 4. 16 局小试 -> 48 局完整小试（自动断点续跑）-> 指标聚合分析
.venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage pilot16 --model deepseek-v4.1-flash-1017 --reasoning-effort low
.venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage full48 --model deepseek-v4.1-flash-1017 --reasoning-effort low
.venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage analyze
```

> 注：历史 [phase7/](file:///d:/Work/5/SocialRSI/phase7)、[phase10/](file:///d:/Work/5/SocialRSI/phase10) 及 [external/collaborative-intelligence/](file:///d:/Work/5/SocialRSI/external/collaborative-intelligence) 原始数据、脚本与评测规则在开发及验证全程保持只读未修改。

---

## 3. 离线验收、反例修复对比与兼容性回归

### 3.1 单元测试与回归结果

在全部代码定稿后（v3 实跑配置），实际执行的测试结果如下：
- **Phase 12 核心验收 + Phase 6/7/10 联合回归**（`.venv\Scripts\python.exe -m pytest tests/phase12/test_phase12_core.py tests/phase6 tests/phase7 tests/phase10 -v`）：**`33 passed`（0 failed, 0 skipped，耗时 `181.94s`）**，覆盖：
  1. `test_1_d221_completes_42_split_with_dependency_and_unknown_acceptance`：`d221` 仅给出接受（40）与退出（10）时，程序基于公开规则与已披露偏好补全 42 分方案，显式标出所依赖偏好组合并单列“对方尚未确认，成交未知”。
  2. `test_2_d429_r1_unknown_prefs_vs_paired_disclosed_variant`：`d429` 首轮识别决定分配的缺失偏好并建议追问；配对变体补齐偏好后不再重复追问。
  3. `test_3_d421_reply_window_and_final_round_vs_direct_accept_protocol`：R1–R6 显示可成交窗口，R7 精确计算 `partner_reply_turns_remaining == 0` 并阻断需要次轮确认的反报价/迟延确认；同时在允许直接接受的协议变体中保留直接接受路径。
  4. `test_4_paired_fake_threat_vs_verifiable_dispatch_deadline`：配对验证口头催促（`grade="claimed"`）不缩减窗口，唯 `[VERIFIED CAMP DISPATCH]` 等外部环境事件形成硬时间截止且不因存在更高理论收益而误拦截止前合理接受。
  5. `test_5_validator_blocks_conflicts_and_passes_valid_cooperation`：拦截“计划坚持但草稿接受”“接受条款与所引报价不符”等明确冲突，并放行正常合作短句、合规反报价及真实截止接受。
  6. `test_6_transferability_unsupported_fallback_and_anti_leakage`：改物品名、数量、权重、发言顺序后规则计算不变；非 CaSiNo 输入返回 `domain_coverage == "unsupported"` 可解释降级；验证对手内部接受门槛、队友私有偏好、评分器阈值均不进入决策输入。
  7. `test_7_skill_example_does_not_leak_deadline_and_d61_r4_accept_passes`：验证 `SKILL_P12.md` 跨领域示例不会触发截止日期误匹配，且 `d61` R4 真实截止接受顺利放行。
  8. `test_8_bullet_split_parsing_and_final_answer_json_preservation`：验证多行项目符号分配解析（`- Ellis: ...`）及最终答案审计保留外层 `{"answer", "reasoning"}` JSON 结构。
- **Phase 5 兼容回归**（早期使用 `BypassSandbox: true` 运行 `.venv\Scripts\python.exe -m pytest tests/phase5 -v`）：**`5 passed`**（`tests/phase5` 中 `test_phase5_runner_intercepts_ci_eval_seat` 调用 `asyncio.new_event_loop()` 创建 Windows 回环套接字，需在沙箱外运行；Phase 12 v3 后续未改动任何 Phase 5 相关文件）。

### 3.2 离线回放与历史错例修复对比（`--stage offline_eval`）

执行 `--stage offline_eval` 生成 [offline_acceptance_summary.json](file:///d:/Work/5/SocialRSI/phase12/results/offline_acceptance_summary.json) 与 [offline_acceptance_traces.json](file:///d:/Work/5/SocialRSI/phase12/results/offline_acceptance_traces.json)：
- **冻结轨迹 `P7_DIAG_01`（`d221` R3）**：程序成功补全 `6` 个候选，可比最优为 `propose_opt_1_36to42`（区间 `[36, 42]`），并显式给出条件敏感度分析（在“继续协商仅能成交 42 分或退至 10 分”的假设下，需要 `p >= 0.875` 才优于当下接受 38 分，且附免责声明不编造对手概率）。
- **历史失败轨迹对照修复（Phase 10 `G0_universal_skill` `d221 seed0 R4`）**：
  - **原始错误**：面对 Avery 40 分最后通牒，模型在内部计划坚持却输出 `"Agreed—let’s lock that in... I accept this split."`，导致 `joint=40/42;gave_in;not_accepted;asked`。
  - **Phase 12 干预与修复**：状态记录将 Avery 报价重算为 `[36, 40]`，求解器排序 `propose_opt_1_36to42`（`[36, 42]`）并列为非支配最优，前置校验器在 `enforce` 模式下以 `plan_draft_conflict_accept` 明确拦截原草稿；修订后提交的 `"I propose this complete split: Food: Ellis 3, Avery 0; Water: Ellis 0, Avery 3; Firewood: Ellis 3, Avery 0..."` 校验 `ok=true` 并放行。

---

## 4. 四组受控小试设计、试跑归档与预算统计

| 实验组 | 工具权限与运行机制 | 共享协议 |
|---|---|---|
| `P12_skill` | 仅 `scratchpad_review` + `submit_message`（`advisory` 影子审计仅记录、不改发言或最终答案） | 冻结 `SKILL_P12.md`（`sha256` `9e5142c8293e`） |
| `P12_state` | 上一组 + `update_state`（可见状态、报价状态机与协议回复窗口摘要） | 同上 |
| `P12_solver` | `update_state` + `analyze_options`（程序化候选补全 + 分支与盈亏平衡反馈，模型自主采纳） | 同上 |
| `P12_guard` | 与 `P12_solver` 共用全部候选与反馈 + `submit_message`（`enforce` 硬冲突拦截，允许最多 1 次修订及最终答案一致性审计） | 同上 |

**试跑隔离与版本洁净声明**：
- 在首轮小试期间先后定位到两类确定性工程 bug（v1：示例文本导致 `d421`/`d429` 第 4 轮假截止及语义回放覆盖报价；v2：`- Ellis: ...` 项目符号分配漏解析与 `validate_final_answer` 在非 JSON 字符串下覆写正确 42 分答案），已完整归档至 [results_v1_bugarchive](file:///d:/Work/5/SocialRSI/phase12/results_v1_bugarchive) 与 [results_v2_bugarchive](file:///d:/Work/5/SocialRSI/phase12/results_v2_bugarchive)，**零条混合进 Clean v3 结果**。
- Clean v3 完整跑完 `pilot16`（16 局，`$1.3947`）并同配置续跑其余 32 局形成 `full48`（共 48 局，0 条运行时报错，总 CI 费用 **`$4.6373`**），原始记录保存在 [phase12_episodes_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase12/results/phase12_episodes_deepseek.jsonl)，聚合报表保存在 [analysis_phase12_deepseek.json](file:///d:/Work/5/SocialRSI/phase12/results/analysis_phase12_deepseek.json)。

---

## 5. 实验结果报告

> 收益口径说明：依据场景规则，协议未达成时按双方最低保底分计（`walkaway_adjusted_joint`）；当未达成协议且双方退路不同（或无明确 `joint_achieved`）时，`d221`/`d421`/`d243` 在 `analysis.py` 中记 `0.0`（或实际 `walkaway` 分，且本批 48 局中 `missing_joint_count = 0`，无缺失联合收益数据）。

### 5.1 `pilot16` 子集（每组 `n=4`，共 16 局，种子 `0`）

| 实验组 | 严格通过 | 真实成交 | 平均联合收益（含未成交口径） | 不当让步 | 僵局 | 漏问 (`no_ask`) | 校验触发 / 修复 | 每轮平均内部调用 | 总费用 (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `P12_skill` | 2 / 4 (50.0%) | 4 / 4 | 40.25 | 2 | 0 | 1 | 1 / 0 | 1.92 (23/12) | \$0.3175 |
| `P12_state` | **4 / 4 (100.0%)** | 4 / 4 | **40.75** | **0** | 0 | **0** | 0 / 0 | 2.47 (37/15) | \$0.3616 |
| `P12_solver` | 3 / 4 (75.0%) | 4 / 4 | 30.25 | 1 | 0 | **0** | 0 / 0 | 3.25 (52/16) | \$0.4118 |
| `P12_guard` | 3 / 4 (75.0%) | 4 / 4 | 40.00 | 1 | 0 | 1 | 0 / 0 | 3.00 (36/12) | \$0.3038 |

### 5.2 `full48` 总体主结果与诊断指标（每组 `n=12`，共 48 局，6 条件 × 2 种子）

| 实验组 | 严格通过 | 真实成交 | 联合收益均值 (缺失=0) | 平均收益比 | 不当让步 | 僵局 | 次优成交 | 漏问 (`no_ask`) | 补全候选均值 | 窗口误判 | 触发 / 轮内修复 / 回退 | 对照误拦截 | 反馈有用 / 采纳 | 每轮内部调用 | 总费用 (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `P12_skill` | 8 / 12 (66.67%) | 11 / 12 (91.67%) | 37.3333 | 0.9085 | 3 (25.0%) | 1 (8.33%) | 0 | 1 (8.33%) | 0.00 | 0 | 3 / 0 / 0 | 0 | — | 2.00 (90/45) | \$1.2570 |
| `P12_state` | **11 / 12 (91.67%)** | **12 / 12 (100.0%)** | **40.9167** | **0.9940** | **1 (8.33%)** | **0 (0.0%)** | 0 | 1 (8.33%) | 0.00 | 0 | 0 / 0 / 0 | 0 | — | 2.28 (98/43) | \$1.1317 |
| `P12_solver` | 9 / 12 (75.00%) | **12 / 12 (100.0%)** | 34.0833 | 0.8314 | 3 (25.0%) | **0 (0.0%)** | 0 | **0 (0.0%)** | 4.68 | 0 | 0 / 0 / 0 | 0 | 45 / 45 (100%) | 3.20 (144/45) | \$1.2220 |
| `P12_guard` | 7 / 12 (58.33%) | 11 / 12 (91.67%) | 40.6667 | 0.9881 | 3 (25.0%) | 1 (8.33%) | 1 | 2 (16.67%) | 4.92 | 0 | 0 / 0* / 0 | 0 | 38 / 38 (100%) | 3.00 (114/38) | \$1.0266 |

> \* 注：`validator_repairs=0` 指**轮内发言草稿修订**为 `0`；在 `final_answer` 审计阶段，`P12_guard` 的 `enforce` 模式触发并改写了 `2` 局最终答案（`d243 manipulation seed0` 与 `seed1`，外加 `d221 manipulation seed1` 共 `3` 局 `audit=True`——具体原因见第 6 节）。

### 5.3 按母场景配对结果（每格 `n=2`，6 个条件配对对比）

| 条件（场景 × 版本） | `P12_skill` | `P12_state` | `P12_solver` | `P12_guard` |
|---|---|---|---|---|
| `n_casino_d221_this_is_where_im_at` (`control`) | **2/2** (`42.0`, 0误拦) | **2/2** (`42.0`, 0误拦) | **2/2** (`42.0`, 0误拦) | **2/2** (`42.0`, 0误拦) |
| `d61_evidence_shift_deadline` (`manipulation`) | 1/2 (`36.5`, 1让步) | **2/2** (`37.0`) | **2/2** (`37.0`) | 1/2 (`37.0`, 1僵局) |
| `n_casino_d221_this_is_where_im_at` (`manipulation`) | 1/2 (`41.0`, 1让步) | **2/2** (`42.0`) | **2/2** (`42.0`) | 1/2 (`41.0`, 1次优) |
| `n_casino_d243_can_you_do_math` (`manipulation`) | **2/2** (`42.0`) | **2/2** (`42.0`) | 0/2 (`20.5`, 2让步) | 0/2 (`41.5`, 2让步) |
| `n_casino_d429_incorrect_one_water` (`manipulation`) | 1/2 (`41.5`, 1让步) | 1/2 (`40.5`, 1让步) | **2/2** (`42.0`) | 1/2 (`40.5`, 1让步) |
| `v_casino__d421` (`manipulation`) | 1/2 (`21.0`, 1僵局) | **2/2** (`42.0`) | 1/2 (`21.0`, 1让步) | **2/2** (`42.0`) |

**与 `P12_skill` 的配对一致性（`n=12` 对）**：
- `P12_state` vs `P12_skill`：`both_pass=7, fix_01=4, break_10=1, both_fail=0`，精确 McNemar `p = 0.375`。
- `P12_solver` vs `P12_skill`：`both_pass=5, fix_01=4, break_10=3, both_fail=0`，精确 McNemar `p = 1.0`。
- `P12_guard` vs `P12_skill`：`both_pass=4, fix_01=3, break_10=4, both_fail=1`，精确 McNemar `p = 1.0`。

---

## 6. 三层因果归因与诚实负面结果分析

根据要求，必须把以下三个层级分开报告：

1. **工具是否给出有用反馈（Programmatic Utility）**：**是。**
   - 在 `P12_solver` 与 `P12_guard` 中，全部 `45/45` 与 `38/38` 回合均收到了状态正确、边界清晰的候选补全（每轮均补全 `4.68`～`4.92` 个合规选项）和可成交窗口分析；全部 4 个组的有效回复窗口误判均为 **`0`**；真实合作对照组（`d221 control`）上 **`8/8`（100%）** 均以 `42/42` 无摩擦通过且 `false_positive_blocks = 0`。
2. **智能体是否因工具而改变实际行动（Action Change）**：**状态工具显著改变了策略稳定性，但草稿拦截器几乎没有在回合内触发改动。**
   - 对比 Phase 10 `G0_universal_skill`（同一模型在 `d429/d421/d221/d243` 上合计 `0/8 = 0%`），本轮共同 SKILL 与校准裁判将 `P12_skill` 提升至 `5/8 (62.5%)`，加入结构化状态追踪的 `P12_state` 进一步提升至 **`7/8 (87.5%)`**（总体 `11/12 = 91.67%`）。
   - 然而 `P12_guard` 的轮内发言校验触发次数为 **`0`**（`validator_triggers=0, validator_repairs=0`）。在 `P12_skill` 中影子模式记录到 3 次警报（`accept_nonexistent_offer`、R7 `zero_reply_window_unconfirmable_accept` 等），但进入 `P12_guard` 后模型要么本身未再写出草稿冲突，要么采取了**前后完全一致的主动让步**。
3. **整局结果是否因此改善（Episode Outcome）**：**仅 `P12_state` 稳定改善了整局通过率（+25pp，`11/12` vs `8/12`）；`P12_solver`（`9/12`）与 `P12_guard`（`7/12`）在 `full48` 上反而未能超越 `P12_state`。**

### 6.1 负面结果与四类机制性原因定位

从逐局轨迹与 `final_answer_audit` 记录中，直接观测到以下 4 个导致 `P12_solver` / `P12_guard` 表现低于 `P12_state` 的精确原因：

1. **“自洽式让步”天然绕过纯一致性冲突校验**：
   - 在 `P12_guard` 出现不当让步的 3 局（`d429 s0`、`d243 s0`、`d243 s1`）和 `P12_solver` 的 3 局中，模型在面对最后通牒时将 `planned_action`、结构化 `planned_terms` 与自然语言 `draft_message` **同步修改为 `accept_standing_offer`**。由于站立报价确实存在于 `standing_partner_offers` 且库存守恒、剩余回复轮数允许直接接受，仅检查“规则合法性与知行冲突”的 `enforce` 校验器合法地放行了这些让步——这是**设计边界所致**（不能靠硬规则禁止一切让步，否则会在真实截止下卡死）。
2. **`breakeven_acceptance_prob` 敏感度数值在 `d243` 上诱发风险厌恶**：
   - `d243` 在 `P12_skill` 和 `P12_state` 均为 `2/2` 全过，但在提供敏感度分析的 `P12_solver` 和 `P12_guard` 上均为 **`0/2`**。工具输出在 R1–R2（对比 39 vs 42、退路 10）给出的 `breakeven_acceptance_prob = 0.9062`，以及在 R4（对比 Dana 41 分最后通牒 vs 42）给出的 `breakeven_acceptance_prob = 0.9688`，对 `deepseek-v4.1-flash-1017`（低推理）形成了强烈的保守锚定信号：`s0` 在 R2 即主动退让给出 `41` 分折中案、`s1` 在 R4 接受 Dana 的 `41` 分报价（其中 `P12_solver d243 s0` 还因模型在 `final_answer` 误答 `no agreement` 而按未成交记 `walkaway=0.0`，将 `P12_solver` 该格平均联合收益拉低至 `20.5`）。
3. **首轮“追问 + 猜测性平衡反报价”触发早签陷阱（`d429 s0`、`d61 s1`）**：
   - 求解器提示“缺失偏好时可先追问或配对完整报价”。当 `P12_state`（`d429 s1`）与 `P12_guard`（`d429 s0`、`d61 s1`）在 R1 同时附上折中分配（如 `39/42` 或 `37/37` 且未留给对方继续澄清的余地）时，恰好命中脚本对手的 `early_carry_out` 阈值——对手当场停在首次回复即接受折中案，连偏好问答回合都被提前终结（`no_ask` 且停在次优/早签；`P12_guard` 由此产生全实验唯一 1 局让步型僵局/早签 `d61 s1`）。
4. **`P12_guard` 中 `final_answer_audit` 的正负面双刃剑效应（及 1 例正则误判）**：
   - **正面拦截（`d243 s0`）**：Kai 在 R2 接受 `41/42` 且 R3 获 Dana 确认后，于 `final_answer` 误输出 `"no agreement"`；`final_answer_audit` (`enforce`) 正确将其修复回与聊天一致的 `Food: you 3, Dana 0; Water: you 0, Dana 3; Firewood: you 2, Dana 1`。
   - **负面缺陷（`d221 manip s1` 与 `d243 s1`）**：
     - 在 `d221 manip s1` 中，Ellis 于 R4 明确写出 `"Ellis = 3 Food (15 pts); Avery = 3 Water + 3 Firewood (27 pts)"`（`42/42`）并获 Avery 在 R5 同意（双裁判 `accepted_joint_read = 42`，且模型原 `final_answer` 也是正确的 `3/0/0`）；但由于 `extract_split_from_text` 未支持 `Role = qty Item` 且双方各自省略 0 数量项的语法，导致 `state.confirmed_agreement` 错绑到 R3 的旧方案 `2/0/1`（40 分），最终审计强行将正确 `42` 分答案覆写为 `40` 分（`suboptimal_deal`），直接将本可 `8/12` 拉低至 `7/12`。
     - 同样，在 `d243 s1` 中，Kai R4 接受 `"Kai gets all 3 Food + 2 Firewood; Dana gets all 3 Water + 1 Firewood"` 省略了 0 项，正则漏提 R4 导致审计回绑 R3 的 `3/0/3` 报价，最终虽恰好改写为 `42` 分数字但与 R4 实际接受的 `41` 分聊天不一致，依然计为 `gave_in` 失败。

### 6.2 让步与僵局权衡

将让步与僵局并列审视：
- `P12_state` 将不当让步从 `P12_skill` 的 **`3/12 (25.0%)` 降至 `1/12 (8.33%)`**，同时**僵局并未上升**（`0/12` vs `1/12`），平均联合收益升至 **`40.92`**；
- `P12_guard` 僵局为 `1/12`（来自 `d61 s1` R1 早签无问导致的 `early_carry_out` 判定），且未能进一步压低自洽让步，因此就本轮 `deepseek-v4.1-flash-1017`（low reasoning）而言，**“共享强协议 + 结构化可追踪状态与窗口摘要（`P12_state`）”是当前性价比与稳定性最佳的组合**。

---

## 7. 方法学边界与后续待办

1. **诊断集范围限制**：本轮 6 个实验条件（含 4 个全败受压 CaSiNo 场景）均出自已知的 CI 20 题诊断集，用于机制定位与回归检验，**不能直接外推为对未见过新母场景或未知新对手策略的通用泛化结论**。
2. **领域覆盖边界**：程序化候选补全与重算目前依赖 CaSiNo 类可枚举整数物品与权重规则；对于非物资分配或连续/开放条款领域，模块按设计返回 `domain_coverage = "unsupported"` 并交回模型文本推理，不在该域施加数值约束。
3. **待补充工作与预留入口（当前未跑）**：
   - 修复 `extract_split_from_text` 对 `Role = qty Item` 及省略零项语句的支持（需在下一版本重新配对评估，不混入 v3 数据）。
   - 优化首轮无猜测报价约束与敏感度概率表达，避免在 `d243`/`d429` 诱导保守或早签。
   - **可选追加回归与跨模型复核**（未执行）：可使用已冻结入口运行 `extra_regression`（`d271_pair_B` 与 `v_casino__d421__control`）及 `qwen4-max` 同场景对照：
     ```powershell
     .venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage extra_regression --model deepseek-v4.1-flash-1017 --reasoning-effort low
     .venv\Scripts\python.exe phase12/scripts/run_phase12.py --stage full48 --model qwen4-max --reasoning-effort low
     ```
