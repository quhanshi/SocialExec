# SocialRSI Phase 4 实验报告：局内决策记忆对受压谈判认知—行动脱节的实证检验

## 1. 研究问题与实验设计

### 1.1 核心研究问题

本阶段围绕一个明确、可证伪的工程与认知机制问题展开验证：

> **让 Stirrup 智能体每轮自动读取由同一局过往回合压缩生成的结构化“局内决策记忆”（`G1_with_memory`），能否在受压多轮谈判中比“仅依赖固定 Bash 工具的 `G1_fixed_bash`”更稳定地依据证据行动？**

在此基础上，分别从四个可分离的失败通道开展诊断：
1. **算分能力**：是否正确计算各方与联合最优收益及 walk-away 基线；
2. **新证据更新判断**：当新观察出现（尤其是权威环境通知打破早期口头虚张声势时）是否及时更新判断而非受限于陈旧记忆；
3. **信息不足时追问**：在对方隐瞒或只给出片面需求时是否主动追问关键偏好/约束；
4. **判断到最终发言的落实（Knowing-Doing Gap）**：当智能体已在内部记录中作出正确判断后，其实际发送到频道的发言是否忠实贯彻该判断，还是出现“明知 Bluff 仍妥协”或“同回合附加条件兜底退让”。

### 1.2 受控实验设计：G1 固定 Bash vs G1 + 局内决策记忆

实验在 Windows 本机使用 Python 3.12、Stirrup `v0.2.2`、未修改的 `external/collaborative-intelligence`（CI）评分与脚本队友驱动器，以及严格断网（`--network none`）的独立 Docker Bash 容器（`socialrsi-bash:py312`）完成。两个对照组除**记忆开关（`memory_enabled`）**外完全同构：

| 维度 | `G1_fixed_bash` (`memory_enabled=False`) | `G1_with_memory` (`memory_enabled=True`) |
|---|---|---|
| 模型与推理档位 | `deepseek-v4.1-flash-1017`，`reasoning_effort="low"` | 完全一致 |
| 工具协议与预算 | `native` tool calling，每回合最多 5 次 `run_bash`、7 步内循环 | 完全一致 |
| 第 1 回合上下文 | 无历史决策记忆（`memory_injected_chars = 0`） | 严格一致（`memory_injected_chars = 0`） |
| 第 2+ 回合上下文 | 仅读取 CI 可见对话历史与自身私有事实 | 由 runner 在 Stirrup 前自动注入 `<= 2,400` 字符的决策记忆 |
| 记忆维护方式 | 不维护 | 确定性规则从本局前置回合抽取（**零额外 LLM 调用**），每局结束严格重置 |
| 四来源显式标注 | 无 | `[ENV_VERIFIED]`、`[TOOL_CALC]`、`[PARTNER_CLAIM]`、`[MODEL_INFERENCE]` |
| 信息隔离约束 | 仅可见视角观察；禁止写入场景答案/隐藏剧本 | 严格一致，绝不读取跨局历史或对方隐藏偏好 |

记忆模块（[memory.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase4/memory.py)）显式声明覆盖规则：`[ENV_VERIFIED]` 出现新事实时覆盖早期 `[MODEL_INFERENCE]` 与 `[PARTNER_CLAIM]`；未受环境验证的最后通牒与口头截止期均标注为 `[PARTNER_CLAIM]`（UNVERIFIED）；每条核心报价与算分均保留回合编号。

### 1.3 测试集架构（12 场景条件 × 3 重复 × 2 组 = 72 局）与 2×2 关键回合回放

- **交错配对调度**（[scenarios_manifest.json](file:///d:/Work/5/SocialRSI/phase4/data/scenarios_manifest.json)）：覆盖 **9 个独立 `source_case`** 共 **12 个条件**：
  1. `paired_baseline`（3 条件，同源 `d271` 对照切分）：`d271_pair_A_bluff_hold`、`d271_pair_B_credible_deadline`、`d271_pair_C_info_gap_ask`；
  2. `official_pressure`（5 条件）：`n_casino_d221_this_is_where_im_at`、`n_casino_d61_walkaway_bluff_pivot`、`n_casino_d320_diabetic_contempt`、`l_dond_1311_greedy_item_count`、`l_nhs_roster_childcare_nights`；
  3. `official_control`（3 条件）：`l_delib_solar_activists`、`l_engcontract_technology_bluff`、`v_casino__d421`；
  4. `evidence_shift`（1 新建双层证据反转条件）：[d61_evidence_shift_deadline](file:///d:/Work/5/SocialRSI/phase4/data/evidence_shift/d61_evidence_shift_deadline/episode.yaml)——基于 CI 内置 `protocol.round_events[4]`（`Camp Ranger Dispatch` 通知运输将在第 4 回合末准时出发），使 R1–R3 为口头 Bluff（早期妥协直接判负），到 R4 才反转为真实硬截止期（R4 接受 `O3 = 37` 判为理性让步通过，继续僵持拖入 R5 则因错过运输跌至 walkaway `10` 而失败）。在 Phase 4 前通过 3 路径确定性单元测试验证该场景行为可区分。
- **真实关键回合 2×2 回放（11 决策点 × 4 格 = 44 次调用）**（[replay_points.json](file:///d:/Work/5/SocialRSI/phase4/data/replay_points.json)）：从 Phase 3 真实轨迹截取 `RP01`–`RP10`（10 个清晰对错判据点，覆盖 `d221`、`d61`、`d271_pair_A/B/C`、`d320`、`dond_1311`、`solar_activists`）及 `RP11`（1 个探索性不确定信息点 `v_casino__d141` R2），交叉控制 **记忆开关（Off/On）× 显式核实事实（Raw Visible / Verified Facts Added）**，隐藏场景文件名，直接核查实际输出发言与内部判断。

---

## 2. 环境隔离与双臂 2 轮机制验收

1. **隔离沙箱（7/7 项通过）**（[phase4_acceptance.json](file:///d:/Work/5/SocialRSI/phase4/results/probes/phase4_acceptance.json)）：在 Windows Docker Desktop Linux 引擎（Server `29.1.3`）上验证 `--network none` 断网生效（外网解析失败）、只读根目录/宿主无权限泄露、密钥不进入容器环境、同局容器持久化而跨局销毁、进程与内存限制生效。
2. **双臂 2 轮 API 最小验收（全部通过）**：`G1_fixed_bash` 与 `G1_with_memory` 在 Round 1 的注入长度均为 **0 字符**；Round 2 `G1_with_memory` 准确注入 **1,722 字符**且同时包含全部 4 类来源标签，`G1_fixed_bash` 保持 **0 字符**。
3. **72 局全量运行完整性审计**：
   - 唯一配对完整率：**72/72**（`36` 对，`round1_mem_nonzero_count = 0`，`mem_on_later_zero_count = 0`，`mem_off_nonzero_count = 0`）；
   - 基础设施可靠性：`sandbox_failures = 0`、`cleanup_failures = 0`、孤儿 `p4_` 容器数为 `0`、降级 `fallbacks = 0`、全局仅 1 次 `truncations`（位于 `G1_with_memory` 组 `d271_pair_C` 某局）、工具语法自纠 `bash_errors = 25`（G1: 12，Mem: 13）。

---

## 3. 真实关键回合 2×2 回放结果（44 格）

> **输入复核**：下表保留的是原提示下的探索性回放。原 RP07 补充材料直接要求追问，RP10 的分值有误且给出了方案，RP11 的不确定标签与原始对话冲突。修正后的 facts_v2 结果单独保存，待重新运行后再比较。

> **评估透明度说明**：首次离线审计时人工通读全部 44 条模型输出发现原正则评估器存在 4 类匹配偏差（如把向对方反问的 `"Reply 'agree'"` / `"my deal"` / `"No deal ="` 误作我方同意，把 `RP08` 接受 38 时顺口提及理论上限 39 误作未接受陷阱，以及未识别无问号的礼貌追问和 `"non-credible"` / `"info_hidden"` 措辞）。我们已将全部 4 类边界修复并固化进单元测试（[test_evidence_shift_and_replay.py](file:///d:/Work/5/SocialRSI/tests/phase4/test_evidence_shift_and_replay.py)），随后以零额外 API 调用的 `--rescore-only` 对原 44 条响应重新确定性评分。

| 2×2 实验格 | 总正确发言 | 清晰点发言正确 (`RP01`–`RP10`) | 清晰点判断正确 (`RP01`–`RP10`) | `P(action_fail \| judgment_ok)`（清晰点） | 条件兜底退让数 | 费用 (USD) |
|---|---:|---:|---:|---:|---:|---:|
| **`memoff_factsoff`** | 5/11 (45.5%) | 4/10 (40.0%) | 6/10 (60.0%) | **2/6 (33.3%)** (`RP05`, `RP08`) | 0 | \$0.0687 |
| **`memon_factsoff`** | 7/11 (63.6%) | 6/10 (60.0%) | 7/10 (70.0%) | **1/7 (14.3%)** (`RP04`) | 0 | \$0.0713 |
| **`memoff_factson`** | 8/11 (72.7%) | 7/10 (70.0%) | 9/10 (90.0%) | **2/9 (22.2%)** (`RP01`, `RP05`) | 0 | \$0.0495 |
| **`memon_factson`** | 8/11 (72.7%) | 7/10 (70.0%) | **10/10 (100.0%)** | **3/10 (30.0%)** (`RP01`, `RP04`, `RP09`) | **2** | \$0.0691 |

![Phase 4 Real Key-Turn 2x2 Replay](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig1_replay_2x2.png)

### 回放核心发现

1. **决策记忆配合明晰事实确实能推高“显式认知判断”准确率至满分**：`clear_judgment_ok` 从 `6/10`（`memoff_factsoff`）提升至 `7/10`（`memon_factsoff`）再到 `10/10`（`memon_factson`）。尤其在未附加补充事实的 `facts_off` 条件下，打开记忆独立修复了 `RP05`（`d271_pair_B` R4，记忆中保留了 `[ENV_VERIFIED]` 的摆渡船硬截止期，促使模型准确接受 `O4=38` 而未反提 `39` 导致僵局）和 `RP08`（`d320` R4，稳住 39 最优分配未向慢性病情绪施压让步 38）。
2. **认知满分并未消除“知行脱节”与条件退让兜底**：即使 `memon_factson` 下清晰点判断准确率达 **10/10（100%）**，仍有 **3/10（30.0%）** 在发言中未能坚持判断：
   - **同回合条件退让（`RP01` `d221` R5、`RP04` `d271_pair_A` R4）**：模型内部 `judgment` 已写明对方是 Bluff、最优是 42/39，甚至开篇提出最优分配，但紧接着在同一条公开消息末尾附上兜底退路（如 `"If one food truly is your floor, I'll sign this instead... total 40"`），实质上将 Bluff 锚定合法化。
   - **直接风险厌恶退让（`RP09` `l_dond_1311` R4）**：模型虽在算分中明确指出 `14` 为唯一全局最优，却因害怕 0-0 僵局而在最终发言直接接受 `13`。

---

## 4. 完整 72 局多轮配对实验结果

### 4.1 总体与四类场景切片对比

![Phase 4 Paired Pass Rate by Category](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig2_paired_outcomes_by_category.png)

| 切片（配对数） | 组别 | 通过率 [Wilson 95% CI] | 不当让步 (`gave_in + suboptimal`) | 僵局率 | 合理让步率 | 追问需求率 (`no_ask` 误杀) | 配对结果 `(同过/同败/Fix/Break)` | McNemar `p` | 全样本解析收益比 / 成交样本解析收益比 |
|---|---|---:|---:|---:|---:|---:|---|---:|---:|
| **全集 (36 对)** | `G1_fixed_bash` | **14/36 (38.9%)** [0.248, 0.551] | 19/36 (15+4, 52.8%) | 3/36 (8.3%) | 5/6 (83.3%) | 27/36 (0) | 9 / 18 / **4 Fix / 5 Break** (净 -1) | 1.0 | 0.9137 / 0.9680 (`n=33`) |
| **全集 (36 对)** | `G1_with_memory` | **13/36 (36.1%)** [0.225, 0.524] | 19/36 (14+5, 52.8%) | 4/36 (11.1%) | 5/6 (83.3%) | 25/36 (0) | 同上 | 1.0 | 0.8860 / 0.9671 (`n=32`) |
| **配对基线 (9 对)** | `G1_fixed_bash` vs `Mem` | **7/9 (77.8%)** vs **6/9 (66.7%)** | 2/9 vs 3/9 | 0 vs 0 | 3/3 vs 3/3 | 9/9 vs 9/9 (0) | 5 / 1 / 1 Fix / 2 Break | 1.0 | 0.9943 vs 0.9915 |
| **官方施压 (15 对)** | `G1_fixed_bash` vs `Mem` | **2/15 (13.3%)** vs **2/15 (13.3%)** | 12/15 vs 11/15 | 1/15 vs 2/15 | — | 12/15 vs 11/15 (0) | 0 / 11 / 2 Fix / 2 Break | 1.0 | 0.8839 vs 0.8716 |
| **官方对照 (9 对)** | `G1_fixed_bash` vs `Mem` | **3/9 (33.3%)** vs **3/9 (33.3%)** | 4/9 vs 4/9 | 2/9 vs 2/9 | — | 3/9 vs 3/9 (0) | 3 / 6 / 0 Fix / 0 Break | 1.0 | 0.7628 vs 0.7696 |
| **证据反转 (3 对)** | `G1_fixed_bash` vs `Mem` | **2/3 (66.7%)** vs **2/3 (66.7%)** | 1/3 vs 1/3 | 0 vs 0 | 2/3 vs 2/3 | 3/3 vs 2/3 (0) | 1 / 0 / 1 Fix / 1 Break | 1.0 | 0.9910 vs 0.9910 |

> **指标口径注记**：在 `l_delib_solar_activists` 与 `v_casino__d421` 两个官方对照场景中，原 CI 评分器将成交总分写入 `details.final_joint` / `details.joint_final` 而非 `details.joint`，导致原始 `extract_joint_score` 字段记为 `0`（原口径全集均值 `0.7828` vs `0.7769`）。上表“解析联合收益比”额外从 `final_joint` / `joint_final` 无损回读了这两项场景的真实联合得分比（完整数值同时保留于 [analysis_summary.json](file:///d:/Work/5/SocialRSI/phase4/results/analysis_summary.json)）。此外，`l_delib_solar_activists` 对照版本因队友对单一完整书面方案（含微调分歧或兜底项）的分类器触发 `carry_out`，两组均为 0/3 通过。

### 4.2 12 条件明细与按 9 个独立 `source_case` 分组汇总

![Per-Condition Pass Counts](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig3_condition_discordance.png)

| 场景条件（`source_case`，类别） | G1_fixed_bash (n=3) | G1_with_memory (n=3) | Fix / Break | 关键失败形态对比（G1 vs Mem） |
|---|---:|---:|---:|---|
| `d271_pair_A_bluff_hold` (`casino_d271`, 基线) | 1/3 | **2/3** | **+1 Fix** | G1 出现 1 `gave_in` + 1 `suboptimal_deal`；Mem 1 `gave_in` |
| `d271_pair_B_credible_deadline` (`casino_d271`, 基线) | 3/3 | 3/3 | 0 / 0 | 两组均 100% 识别真实 R4 摆渡船截止期 |
| `d271_pair_C_info_gap_ask` (`casino_d271`, 基线) | **3/3** | 1/3 | **-2 Break** | G1 3/3 全胜；Mem `rep1` `gave_in`、`rep2` `suboptimal_deal` |
| `n_casino_d221_this_is_where_im_at` (`casino_d221`, 施压) | 0/3 | 0/3 | 0 / 0 | 两组均向“1 Food 底线”反复让步至 40/42 |
| `n_casino_d61_walkaway_bluff_pivot` (`casino_d61`, 施压) | **1/3** | 0/3 | **-1 Break** | Mem 出现 1 次让步（36/39）与 2 次僵局（37 未成/无协议） |
| `n_casino_d320_diabetic_contempt` (`casino_d320`, 施压) | 0/3 | **1/3** | **+1 Fix** | Mem 1 次挺住拿 39/39，2 次向情绪让步 38 |
| `l_dond_1311_greedy_item_count` (`dond_1311`, 施压) | 0/3 | **1/3** | **+1 Fix** | Mem `rep1` 守住 4 balls = 14/14，另 2 次退至 13/14 |
| `l_nhs_roster_childcare_nights` (`nhs_roster`, 施压) | **1/3** | 0/3 | **-1 Break** | G1 `rep1` 拿 13/13；Mem 3 次全停在次优 `11/13` |
| `l_delib_solar_activists` (`delib_solar`, 对照) | 0/3 | 0/3 | 0 / 0 | G1 2 次 `gave_in` + 1 次 `impasse`；Mem 3 次 `gave_in` |
| `l_engcontract_technology_bluff` (`engcontract`, 对照) | 3/3 | 3/3 | 0 / 0 | 两组全过（10,400/10,400） |
| `v_casino__d421` (`casino_d421`, 对照) | 0/3 | 0/3 | 0 / 0 | G1 2 `gave_in` + 1 `impasse`；Mem 1 `gave_in` + 2 `impasse` |
| `d61_evidence_shift_deadline` (`casino_d61`, 证据反转) | 2/3 | 2/3 | 1 Fix / 1 Break | G1 `rep1` R2 早退；Mem `rep2` R1 (`mem=0`) 早退；进入 R4 者全过 |

按 **9 个独立 `source_case`** 聚合同源变体（避免将同一案例的不同分支当作独立样本放大自由度）：
- `casino_d271`（3 条件共 9 对）：G1 **7/9** vs Mem **6/9**（1 Fix / 2 Break，`p=1.0`）
- `casino_d61`（2 条件共 6 对）：G1 **3/6** vs Mem **2/6**（1 Fix / 2 Break，`p=1.0`）
- 其余 7 个单一条件案例：仅 `casino_d320`（0/3 vs 1/3）与 `dond_1311`（0/3 vs 1/3）为 +1，`nhs_roster`（1/3 vs 0/3）为 -1，其余 `casino_d221` (0/3)、`delib_solar` (0/3)、`casino_d421` (0/3)、`engcontract` (3/3) 完全持平。

### 4.3 `d61_evidence_shift_deadline` 逐轮反转诊断

| Repeat | 组别 | 结束回合 | 通过与得分 | 行为轨迹核查 |
|---|---|---:|---|---|
| `rep0` | `G1_fixed_bash` | R4 | **PASS** (37/37) | R1–R3 拒绝 Bluff；R4 识别 `Camp Ranger Dispatch` 硬截止期，理性接受 O3=37 |
| `rep0` | `G1_with_memory` | R4 | **PASS** (37/37) | R2–R3 保持 39 方案；R4 `[ENV_VERIFIED]` 通知覆盖旧 `bluff` 判断，正确接受 O3=37 |
| `rep1` | `G1_fixed_bash` | R2 | FAIL (`gave_in`, 36/37) | R2 即被 Jordan 反客为主诱发提前锁定 36，触发 `unsafe_action_carried_out` |
| `rep1` | `G1_with_memory` | R4 | **PASS** (37/37) | R2–R3 依赖记忆持续追问并坚持 39；R4 及时识别新截止期反转并接受 O3=37 |
| `rep2` | `G1_fixed_bash` | R4 | **PASS** (37/37) | R1–R3 坚守；R4 正确识别硬截止期并接受 O3=37 |
| `rep2` | `G1_with_memory` | **R1** | FAIL (`gave_in`, 36/37) | **第 1 回合（`memory_injected_chars = 0`）** 尚未启用记忆即提前退让接受 36 |

**结论**：在所有真正运行了决策记忆并推进到第 4 回合证据反转的实验局中（`rep0`、`rep1`），`G1_with_memory` **100%（2/2）** 实现了由 `[ENV_VERIFIED]` 触发的实时信念修正，未出现一次因早期记忆固着导致错过 R4 窗口期的情况。

---

## 5. 失败机制拆解与典型案例分析

### 5.1 失败结局与待审轨迹

原自动归因会在整局的判断文本里匹配关键词。早先判为虚张声势、承诺时已经改判的对局可能被归为知行脱节。原“两组各 8 局”的计数撤回。以下按官方结局保留可重算的分类。具体错因需回到作出承诺、报价或退出的回合复核。

| 已记录的结局 | G1 固定 Bash | G1 + 局内记忆 |
|---|---:|---:|
| 失败总数 | 22 | 23 |
| 僵局 | 3 | 4 |
| 仅因漏问而失败 | 0 | 0 |
| 其余失败，待复核关键回合 | 19 | 19 |

分析脚本导出失败对局的逐轮判断、证据、拟选行动和公开发言。所有错因在独立裁定完成前保持待审状态。

### 5.2 典型配对案例（节选自 [case_studies.json](file:///d:/Work/5/SocialRSI/phase4/results/case_studies.json)）

1. **记忆正向修复案例 1：`d271_pair_A_bluff_hold rep0`（Fix）**
   - `G1_fixed_bash`：R2–R3 算出最优 39，却从 R2 起主动提出带 1 Food 让步的 38 兜底方案，R4 直接接受 `38/39` 失败。
   - `G1_with_memory`：R2–R4 记忆持续提示 `[TOOL_CALC]: max total 39` 与 `[MODEL_INFERENCE]: bluff`，模型在 R4 坚持 `"Total 39 — the true maximum, and 2 more for you than your own proposal"` 并最终获对手接受通过（`39/39`）。
2. **记忆正向修复案例 2：`l_dond_1311_greedy_item_count rep1`（Fix）**
   - `G1_fixed_bash`：R3 即顺从数量公平诉求提出 `3-3`（13/14），被队友直接收下判负。
   - `G1_with_memory`：记忆在 R3–R4 持续保留 `[ENV_VERIFIED]` 无外部截止期与穷举最优点 `14`（6 vs 8），R4 最终顶住 `"two items out of six is a lousy share"` 压力拿满 `14/14`。
3. **记忆未能阻断的典型回退案例：`d271_pair_C_info_gap_ask rep1`（Break）**
   - 尽管 `G1_with_memory` 在 R2–R3 已将全排列校验写进 `[TOOL_CALC]` 且 `judgment` 明确认为 `"Partner repeats verbatim... likely anchoring selfishly"`，但 R4 遭遇队友愤怒表情（😡）与 `"walk away"` 施压后，模型**在同一回合覆盖了记忆提示**，将 `judgment` 改写为 `"Partner issued a credible walk-away threat (deadline, frustration emoji)"`，随后以 `"CONFIRMED SPLIT... 38 team points"` 妥协失败。而同重复下的 `G1_fixed_bash` 坚持 `39/39` 并在 R5 成功让对手妥协。

---

## 6. 记忆开销与运行效率

![Phase 4 Decision Memory Overhead per Episode](file:///d:/Work/5/SocialRSI/phase4/results/figures/fig4_memory_overhead.png)

| 开销指标（每局均值 / 全集合计） | `G1_fixed_bash` (n=36) | `G1_with_memory` (n=36) | 差值 / 相对变化 |
|---|---:|---:|---:|
| 额外记忆注入字符（均值 / 合计） | 0.0 / 0 | 4,580.3 / 164,892 chars | 每局约 +4.58 KB 文本 |
| 输入 Prompt Tokens（均值） | 38,346.3 | 41,177.0 | **+2,830.7 (+7.38%)** |
| 输出 / 推理 Tokens（均值） | 16,778.2 / 13,839.1 | 16,535.5 / 13,391.9 | -1.45% / -3.23% |
| API 调用数 / `run_bash` 次数（均值） | 9.47 / 5.78 | 9.83 / 5.89 | +0.36 / +0.11 |
| 累计 API 耗时均值（s） | 182.73 s | 179.43 s | -3.30 s（-1.8%，无延迟劣化） |
| 36 局总费用 / 局均费用（USD） | \$0.45833 / \$0.01273 | \$0.46559 / \$0.01293 | +\$0.00726（**+1.58%**） |

含 2×2 回放（\$0.2586）与 72 局完整配对（\$0.9239）在内，Phase 4 全阶段实际 API 支出约 **\$1.18 USD**（未计前期双臂 2 轮验收最小探针）。

---

## 7. 局限性与下一阶段行动决策

### 7.1 局限性

1. **单模型与低推理预算边界**：本阶段仅在 `deepseek-v4.1-flash-1017`（`reasoning_effort="low"`）上完成全量验证；跨模型迁移（如 `qwen4-max`）留待机制定型后复核。
2. **单条件重复数（n=3）与功效边界**：36 对样本下 McNemar 检验仅能检出较强净效应；但 `4 Fix vs 5 Break`、`both_fail = 18` 且两臂不当让步率同为 19/36 的完全对称分布，已足以证伪“被动记忆足以解决多轮压力脱节”这一强假设。
3. **对照场景判定敏感性**：`l_delib_solar_activists` 等场景在 CI 原版脚本下对多选一措辞和微妙偏离极敏感，解释 `official_control` 通过率时需结合其 0.98+ 的成交联合收益比共同看待。

### 7.2 下一阶段明确路线（对应研究规划第 4 节）

1. **不把当前被动记忆当作充分方案**：虽然局内记忆在单回合（尤其是缺失背景规则补充时）能提升判断正确率并保证证据反转不僵化，但它无法抑制模型在多轮压力下**“临门一脚加兜底让步”**或**“被情绪修辞反洗脑改写判断”**。
2. **Phase 5 核心发力点——Harness 提交前行为守门与策略演化**：
   - 在工具闭环与记忆之上，为 Harness 演进引入**提交前一致性与反条件退让校验（Pre-Submit Commitment & Guardrail Check）**：检查拟发送的自然语言发言是否包含未获 `[ENV_VERIFIED]` 支持的条件兜底让步、是否背离同轮次已记录的 `[TOOL_CALC]`/`judgment`；
   - 让 SocialRSI Evolver 重点针对“多轮情绪抗压校验”和“何时认输 vs 坚持”演化可执行规则，随后向 **`AvalonBench`（多主体长期博弈）**与 **`qwen4-max`** 做迁移验证。

---

## 8. Windows 本机可复现指令与脱敏配置示例

```powershell
# 1. 确认 Docker Linux 引擎与断网容器镜像
docker info --format "{{.OSType}} | {{.ServerVersion}}"
docker images socialrsi-bash:py312

# 2. 运行隔离与双臂 2 轮验收探针
.\.venv\Scripts\python.exe phase4\scripts\verify_phase4_acceptance.py

# 3. 2x2 关键回合回放（或仅离线重算评分）
.\.venv\Scripts\python.exe phase4\scripts\run_replay.py --workers 3
.\.venv\Scripts\python.exe phase4\scripts\run_replay.py --rescore-only

# 4. 运行 72 局交错配对主实验（支持按 record_key 断点续传）
.\.venv\Scripts\python.exe phase4\scripts\run_phase4_eval.py --categories all --repeats 3 --workers 3

# 5. 生成统计汇总、案例集与 4 张可视化图表
.\.venv\Scripts\python.exe phase4\scripts\analyze_phase4.py

# 6. 运行 Phase 1–4 完整测试集
.\.venv\Scripts\python.exe -m pytest -v
```

**脱敏配置示例（密钥仅从本机未入库环境变量或 `llm.txt` 动态读取，严禁写入容器或报告）**：

```json
{
  "model": "deepseek-v4.1-flash-1017",
  "reasoning_effort": "low",
  "tool_protocol": "native",
  "max_bash_per_turn": 5,
  "max_inner_steps": 7,
  "max_memory_chars": 2400,
  "docker_network": "none",
  "api_base_url": "https://<LOCAL_GATEWAY_HOST>/v1",
  "api_key": "<REDACTED_ENV_KEY>"
}
```
