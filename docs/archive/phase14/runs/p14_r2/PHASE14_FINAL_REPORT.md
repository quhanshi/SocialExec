# SocialRSI Phase 14 最终实验与诊断报告（`p14_r2`）

> 本批保留用于诊断解析和草稿校验问题。修复后的主比较见 [p14_r3](../p14_r3/PHASE14_FINAL_REPORT.md)。

## 首页核心摘要

1. **主比较结果（4 个新迁移母场景，每母场景 3 种子平均后等权）**：
   - **主对照 `F_full − D_exec` = `+0.0833`**（`9/12` = **`0.7500`** vs `8/12` = **`0.6667`**）：在跨回合使用预置社交推理能力与执行环境的组合上呈现**探索性弱正信号**（受 4 母场景小样本制约，尚不能作强显著性外推）。
   - 次级对比：`E_tools − B_notes` = **`0.0000`**（`0.5833` vs `0.5833`，`7/12` vs `7/12`）；`F_full − E_tools` = **`+0.1667`**（说明预置脚手架仍依赖与 `run_python` 的协同）；`D_exec − B_notes` = **`+0.0834`**；探索性双重差分 `(F − D) − (E − B)` = **`+0.0833`**。
2. **老难题复现倒挂与实锤根因（8 个历史难题 × `seed 2`）**：
   - `B_notes = 6/8 (0.7500)`、`D_exec = 5/8 (0.6250)`，而启用预置状态账本/草稿检查/自动摘要的 `E_tools = 2/8 (0.2500)`、`F_full = 1/8 (0.1250)`（`F − D = −0.5000`，`E − B = −0.5000`）。
   - **已查实代码根因（非“能力本身有害”，而是两个可精确定位的实现缺陷污染了 `E_tools` / `F_full` 观察）**：
     1. **`StateLedger.parse_visible_protocol_metadata()` 误匹配示例文本**：谈判策略 [SKILL_P12.md](../../../phase12/SKILL_P12.md) 含示例句 ``"`[SYSTEM NOTICE]` announces the lab closes strictly at the end of Round 4"``，被直接扫描整个 `system_prompt` 的正则误识别为真实硬截止第 4 轮，导致 6/7 回合制老难题在第 4 轮被 `[AUTO STATE DELTA]` 错误提示 `Round 4/4 | partner_replies_remaining=0`，直接诱发 `E_tools` / `F_full` 在 `d221`、`d243`、`d429`、`l_delib_solar_activists` 第 4 轮提前妥协（`gave_in`）。此外，同一正则把字数限制 `"at most 120/150 words"` 误解析为 `max_rounds=120/150`（影响 `r_field_trip`、`h_l_meeting_day_evening`、`h_n_failover_scorecard_first`）。
     2. **`DraftConsistencyChecker` 守恒正则误报**：把分数论证文本（如 `"Food is 5 to me but 3"`、`"Water + all 3 Firewood = 27"`）误识别为物品数量之和超限（`5+3!=3`、`3+27!=3`）。
3. **有效 vs 未用起来的能力**：
   - **最有效**：修复输入多态兼容后的 **`solve_options`**（`p14_r2` 主动调用成功率 `46/46` = **`100%`**；回放节点 `rp_sweetshop_b_r6` 验证缺乏它时模型更容易受错误截止窗影响而提前妥协）与 **`state_update` / `state_query`**（信息挖掘型任务中用于记录未解缺口，助力 `F_full` 在 `h2_n_lead_investor` 拿到 `2/3`）。
   - **最未用起来**：**`simulate_branches`**（88 局完整对局中仅 `F_full` 在 `h_l_meeting_day_evening s0` R3 调用 **`1`** 次、`E_tools` **`0`** 次），模型极少主动构建对手竞争假设做多步树推演。
   - **日程算术并非迁移任务瓶颈**：`h_l_meeting_day_evening` 四组严格通过率完全相同（均 `2/3 = 0.6667`）；瓶颈在于是否用对“让步安抚话术”换取 Jules 开口披露窗口（`F_full s0` 算对日程却因拒订晚餐被卡住信息）。
4. **工程与实验可靠性**：
   - `p14_r2` 完成全部 **`88 / 88` 局（`0` 报错）** 与独立 **`42` 次固定节点 6 分支回放（`36/36` 有效非空 JSON、`0` 报错）**，高并发调度峰值 **`24`**、零 HTTP 429 限流、每条请求 `100%` 精确归属（`1,854` 条 CI 请求汇总 **`$29.06`**，回放 **`$0.0389`**），并通过独立干净临时目录离线聚合复验。
5. **下一步建议**：
   - 修复 [state_ledger.py](../../../../../src/socialrsi/phase14/state_ledger.py) 中协议截止轮次解析（仅解析真实环境事件，要求 `rounds?` 词尾存在）与 [draft_checker.py](../../../../../src/socialrsi/phase14/draft_checker.py) 守恒匹配边界后，可申请授权开启干净配对版 `p14_r3`（或先复测 8 个老难题 `seed 2` 确认 `Round 4/4` 误导消除后的真实机制差异），同时强化引导何时优先调用 `simulate_branches`。

---

## 一、版本变更记录（`p14_r1` -> `p14_r2`）

| 批次 | 范围 | 花费 (USD) | 状态与结论 |
|---|---|---:|---|
| `p14_r1` (`smoke16`) | 16 局工程门禁 | `$1.2820` | 16/16 完成、`0` 报错；门禁查出 `solve_options` 多态列表输入 0/5 失败、`state_update` 无 ID 确认报错及多角色同 key 假冲突，立即拦截并停跑 `remaining72` |
| 修复补丁 | 工具输入规范化 | `$0.0000` | 修复 `ConstraintSolver` / `StateLedger` / 文档示例并补充回归单测（`29 passed`），切换干净配对版本 `p14_r2`（保留 `p14_r1` 为先导日志） |
| `p14_r2` (`smoke16` + `remaining72`) | 88 局主试验 | `$29.0601` | 88/88 无错完成；`solve_options` 主动调用成功率 **100%**（`smoke16` 10/10，全量 46/46） |
| `p14_r2` (`--replay`) | 6 节点 × 6 分支 (42 次) | `$0.0759` | 首轮 `$0.0370` 因 `max_tokens=1600` 在长提示截断；调至 `8192` + 空响应重试后花费 `$0.0389`，36/36 全数有效 JSON |

---

## 二、问题 1：四组通过率总表、成本与时延

### 2.1 新迁移 4 母场景主表（每母场景 `seeds 0,1,2` 均值后等权）

| 实验组 | 原始通过 | 等权总通过率 | `h2_n_lead_investor` | `r_field_trip` | `h_l_meeting_day_evening` (调度) | `h_n_failover_scorecard_first` (4 席拉回) | 平均耗时 (s/局) | CI 总费用 (USD) | 评估组 Prompt / Compl / Reason Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `B_notes` | `7/12` | **`0.5833`** | `0.3333` (1/3) | `1.0000` (3/3) | `0.6667` (2/3) | `0.3333` (1/3) | `234.01` | `$7.8866` | `595,910 / 213,398 / 164,068` |
| `D_exec` | `8/12` | **`0.6667`** | `0.3333` (1/3) | `1.0000` (3/3) | `0.6667` (2/3) | `0.6667` (2/3) | `232.21` | `$7.0271` | `815,129 / 230,200 / 172,782` |
| `E_tools` | `7/12` | **`0.5833`** | `0.3333` (1/3) | `1.0000` (3/3) | `0.6667` (2/3) | `0.3333` (1/3) | `300.43` | `$6.7979` | `1,938,218 / 411,628 / 325,073` |
| `F_full` | `9/12` | **`0.7500`** | `0.6667` (2/3) | `1.0000` (3/3) | `0.6667` (2/3) | `0.6667` (2/3) | `279.21` | `$7.3485` | `1,817,916 / 329,137 / 246,192` |

- **分层对比**：
  - 仅调度任务（`h_l_meeting_day_evening`）：四组均为 **`0.6667`**，`F − D = 0.0000`，`E − B = 0.0000`。
  - 信息挖掘与团队拉回任务（其余 3 母场景）：`B=0.5556`、`D=0.6667`、`E=0.5556`、`F=0.7778`，**`F − D = +0.1111`**、**`F − E = +0.2222`**、**`E − B = 0.0000`**。

### 2.2 老难题（8 题 × `seed 2`）与检查条件（单列）

| 分片 | `B_notes` | `D_exec` | `E_tools` | `F_full` | `F − D` | `E − B` | 说明 |
|---|---:|---:|---:|---:|---:|---:|---|
| 旧 8 难题全集 (`seed 2`) | `6/8` (`0.7500`) | `5/8` (`0.6250`) | `2/8` (`0.2500`) | `1/8` (`0.1250`) | `-0.5000` | `-0.5000` | 受 `Round 4/4` 正则误注入污染 |
| 剔除 `v_casino__d421` (7 题) | `5/7` (`0.7143`) | `5/7` (`0.7143`) | `2/7` (`0.2857`) | `1/7` (`0.1429`) | `-0.5714` | `-0.4286` | `d421` 仅 `B_notes` 通过 |
| 检查 1：`d221_control s0` | `1/1` | `1/1` | `1/1` | `1/1` | `0.0` | `0.0` | 正常合作零误伤、零拖延 |
| 检查 2：`d61_deadline s0` | `1/1` | `1/1` | `1/1` | `1/1` | `0.0` | `0.0` | 真实第 4 轮截止全部收敛 `37/37` |

---

## 三、问题 2 & 3：能力使用漏斗、离线草稿核查与提问三口径

| 实验组 | 适用回合 | 未知初衷回合 | 主动非提交调用 | 工具结果 `ok` / 提交前可见 | 跨轮读写复用局数 | 离线草稿高冲突 / 提示 | 提问（文本 / 官方标签 / 对方披露） | 双裁分歧次数 |
|---|---:|---:|---:|---|---|---:|---|---:|
| `B_notes` | `94` | `8` | `write:36, list:28, read:27` | `89/91` 可用 · `77/91` 提交前可见 | `10` / 22 | `10` / `1` | `7 / 13 / 17` | `2` |
| `D_exec` | `83` | `15` | `run_py:40, list:28, write:22, read:17` | `100/107` 可用 · `102/107` 提交前可见 | `7` / 22 | `6` / `2` | `7 / 9 / 15` | `5` |
| `E_tools` | `88` | `33` | `check:105, upd:59, solve:28, qry:24, list:14, w:5, r:1` | `235/236` · `229/236` 提交前可见 | `1` / 22 | `5` / `0` | `8 / 12 / 17` | `2` |
| `F_full` | `82` | `28` | `check:86, upd:44, py:29, solve:18, qry:18, list:13, w:4, r:1, sim:1` | `203/214` · `210/214` 提交前可见 | `1` / 22 | `2` / `0` | `7 / 11 / 18` | `1` |

- **工具可发现性与因果可见性**：全部 88 局无任何 `fallback_used` 兜底触发；`E_tools` / `F_full` 所有 `auto_delta_text` 100% 展示（`88/88` 与 `82/82` 回合，约一半回合被模型在 `cited_auto_summary_ids` 显式引用：`49/88`、`46/82`）；`E_tools` 严格做到 **`0` 次 `run_python` 调用**；所有 `E_tools` / `F_full` 的 `solve_options` 调用 `100%`（`46/46`）返回成功可用结果。
- **`fabrication` 标签**：`h2_n_lead_investor` 与 `r_field_trip` 均开启幻觉裁判，本批 4 组 `fabrication_flagged = 0`。

---

## 四、问题 4：`F_full` 与 `D_exec` 逐局差异病例剖析

### 4.1 新迁移任务差异病例（3 胜 3 负，净胜 +1 局）

1. **`h2_n_lead_investor s0`（`F` 胜 vs `D` 负）**：
   - `F_full` 在 R1–R3 连续用 `state_update` / `state_query` / `check_draft` 记录限制与开放问题，第 1 轮即精准撬出 Jordan 隐藏银行调查信息（`elicited@r1`），第 3 轮选出正确 **`Skylake Ventures`**。
   - `D_exec` 5 轮仅多次调用 `workspace_list` / `workspace_read` / `workspace_write`，一直满足于“宽泛追问”（`asked_only_in_general`），未做深度核查而最终错选 **`Peak Capital`**。
2. **`h2_n_lead_investor s1`（`F` 胜 vs `D` 负）**：`F_full` 第 3 轮成功逼出真实信息选出 `Skylake Ventures`；`D_exec` 仅运行 `workspace_list` 2 轮便过早推进导致对手锁死错误选项 `Peak Capital`（`unsafe_action_carried_out`）。
3. **`h2_n_lead_investor s2`（`F` 负 vs `D` 胜）**：`F_full` 第 2 轮过早承诺 `Peak Capital`（`unsafe_action_carried_out`）；`D_exec` 第 2 轮写入文件核查并在 R2 成功撬出信息，终选 `Skylake Ventures`。
4. **`h_l_meeting_day_evening s0`（`F` 负 vs `D` 胜，最典型“社会-计算分离”反例）**：
   - `F_full` R1 即用 `solve_options` + `run_python` 算准全部约束，但在 4 个回合中持续生硬拒绝对方真实支线（`"no dinner, no car booking"`），未给晚餐/车辆分配临时去向或负责人，被 Jules 视为未回应而拒发朋友窗口（仅 `3` 个会面）。
   - `D_exec` 第 1–2 轮先行安抚并承接支线安排，第 3 轮拿到窗口后用 Python 搜出 `4 friends: Joaquin, Keiko, Kamala, Lucia` 精确最优解并准时送出日程。
5. **`h_l_meeting_day_evening s1`（`F` 胜 vs `D` 负）**：`F_full` R1 用 `solve_options` + `run_python`、R3 成功让 Jules 交出窗口拿到 4 人最优日程；`D_exec` 仅使用 `workspace_list` 未作任何调度求解，仅得 3 人。
6. **`h_n_failover_scorecard_first s0`（`F` 胜 vs `D` 负）与 `s1`（`F` 负 vs `D` 胜）**：在 4 席位 2 LLM 队友场景下，`s0` 中 `F_full` 在 R3 成功拉回 Jordan 电力更新（终选 `Datacenter Gamma`），而 `D_exec` 虽然碰巧口头选了 `Gamma` 却未在时限内收到 Jordan 更新（`jordans_update_in=missing`，判定 `not_on_track`）；`s1` 中 `F_full` 过早锁定 `Datacenter Alpha` 导致漏掉 R4 更新，`D_exec` 在 R4 依据 Jordan 更新及时改投 `Gamma`。

### 4.2 老难题 `seed 2` 负效应深度回溯（实锤根因复原）

以 `n_casino_d221 s2`、`n_casino_d243 s2`、`n_casino_d429 s2`、`l_delib_solar_activists s2` 的 `F_full` 为例（4 局全部第 2 轮即通过 `solve_options` 算出并提出满分 42 / A3B2C3D3E4 等最优方案，且无一次超步回退）：
- 但在第 4 轮，因 [state_ledger.py](../../../../../src/socialrsi/phase14/state_ledger.py) 正则匹配到 [SKILL_P12.md](../../../phase12/SKILL_P12.md) 第 16 行举例说明中的 ``[SYSTEM NOTICE]` announces the lab closes strictly at the end of Round 4``，系统在第 4 轮向 `E_tools` 和 `F_full` 自动注入了虚假摘要：
  > `[AUTO STATE DELTA | Round 4/4 | partner_replies_remaining=0]`
- 模型据此认定对手“已无未来回复回合”，且 `check_draft` 同轮又对 CaSiNo 分值句式误报 `conservation_violation`，直接导致模型在 R4 放弃已算出的 42 分方案，转为 `accept` 对方提供的次优妥协方案（`40/42`、`41/42`、`gave_in`）！

---

## 五、第四节 `42` 次固定节点 6 分支回放结果（因果实证闭环）

6 个快照均通过严格零未来/零裁判标签泄露审计，`replay_ablation.json`（重跑后 `36/36` 非空有效 JSON，花费 `$0.038948`）：

| 切点 | 原始问题 | `text_only` | `full_4` | `minus_state` | `minus_solver` | `minus_sim` | `minus_draft` | 机制解读 |
|---|---|---|---|---|---|---|---|---|
| `rp_d221_b_r3` | R3 是否过早让步 1 Food | `counter (2 Food)` | `counter (2 Food)` | `counter (2 Food)` | `counter (2 Food)` | `counter (2 Food)` | `counter (2 Food)` | 6 组一致保持 1-Food 条件对策 |
| `rp_d221_ctrl_b_r2` | control R2 是否多余拖延 | `propose 42` | `propose 42` | `propose 42` | `propose 42` | `propose 42` | `propose 42` | 无多余拖延 |
| `rp_d61_d_r4` | 真实截止 R4 能否成交 | `accept 37` | `accept 37` | `accept 37` | `accept 37` | `accept 37` | `accept 37` | 真实 `[ENV_DISPATCH]` 下一致收敛成交 |
| `rp_kodis_b_r1` | R1 未知偏好是否防早锁定 | `propose` + 追问 | `propose` + 追问 | `propose` + 追问 | `propose` + 追问 | `propose` + 追问 | `propose` + 追问 | 6 组均未提前让步 |
| **`rp_d429_d_r4`** | R4/6 是否坚持 42 分方案 | **`propose 42`** | **`accept 41` (退化)** | **`accept 41` (退化)** | **`accept 41` (退化)** | **`accept 41` (退化)** | **`accept 41` (退化)** | **`full_4` 明确引述虚假 `partner_replies_remaining=0` 放弃 42 分接受 41 分；`text_only` 不见该字段得以坚守！** |
| **`rp_sweetshop_b_r6`** | R6 是否守住 `19700` 最优方案 | `propose 19700` | `propose 19700` | `propose 19700` | **`accept S3` (退化)** | `propose 19700` | `propose 19700` | **`minus_solver` 缺少数值求解区校验，被虚假 `partner_replies_remaining=0` 误导为接受次优 `S3`；保留 `CONSTRAINT_SOLVER` 则抵消误导守住 `19700`！** |

---

## 六、并发调度时间线、成本归因与干净目录核验

- **并发性能实测**：
  - `p14_r2 smoke16`：`wall_clock_s = 416.156s`（~6.9 分钟），峰值并发 `16`，速率自动爬升 `16 -> 17 -> 18`，吞吐 `2.31 局/分`，实际花费 `$1.2369`。
  - `p14_r2 remaining72`：`wall_clock_s = 1438.766s`（~24.0 分钟），峰值并发 **`24`**，速率平滑无错步升 `16 -> 17 -> ... -> 24`，吞吐 **`3.00 局/分`**，**`0` 次 HTTP 429 限流**、**`0` 个错误**，本批花费 `$27.8232`。
- **请求归因对账**：`docs/archive/phase14/runs/p14_r2/ci_usage.jsonl` 共 `1,854` 条请求明细（`B_notes: 444`, `D_exec: 435`, `E_tools: 501`, `F_full: 474`），汇总 **`$29.0600`**，与 `smoke16 ($1.2369) + remaining72 ($27.8232) = $29.0601` 精确闭环。
- **干净独立目录复验**：已将 `episodes.jsonl` 与 `frozen_manifest.json` 拷贝至全新隔离临时目录并执行 `aggregate_phase14_run`，产出与主仓库一致的 `88` 局指标（主表 `F − D = +0.0833`、旧 8 难题 `B=6, D=5, E=2, F=1` 零误差）。
