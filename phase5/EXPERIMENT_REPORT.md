# SocialRSI Phase 5 实验结果报告：知行脱节环节定位与因果归因实验

> **结论先行**：在受控条件（同一底层模型 `deepseek-v4.1-flash-1017`、`reasoning_effort="low"`、Phase 4 局内决策记忆统一关闭、Stirrup `v0.2.2`）下，**「多步通用思考 (`B_general`, 5/15 = 33.3%)」与「隔离 Docker Bash 工具 (`C_bash`, 5/15 = 33.3%)」均未提升配对真实谈判通过率**（相比单轮结构化输出 `A_single` 6/15 = 40.0%，`exact McNemar p = 1.0`），反而使费用从 \$0.07055 升至 \$0.15763（+123%）和 \$0.25291（+258%）。而**在不开放 Bash、不引入额外记忆的前提下，仅将固定决策技能 (`B_skill`) 嵌入多步认知循环**，配对真实谈判通过率跃升至 **12/15 = 80.0%**（`p = 0.01562` vs `B_general`/`C_bash`，`p = 0.03125` vs `A_single`，总费用 \$0.11739），且全部 `6/6` 真实外部截止日场景均保留理性让步（未退化为僵局）。**这直接定位并因果证实：Phase 3–4 遗留失误的主因既不是缺少计算/编程工具，也不是缺少通用反思步数或跨回合记忆，而是识别与规划层缺乏针对「未核实截止日/对手约束宣称」的决策技能；同时 `B_skill` 仍留有 3 例结构化残余缺口（对未核实"留 1 份食物"硬约束宣称的轻信，及 1 例无外部截止日却为避险而规划让步），成为下一轮 RSI harness 演化的精确可验证靶点。**

---

## 1. 实验设置、样本量、协议与前序修复核验

### 1.1 被测模型、采样与 Harness 控制条件

| 参数维度 | 取值与设置 |
|---|---|
| 主模型 | `deepseek-v4.1-flash-1017`（与 Phase 3/4 同款网关模型） |
| 队友与评分模型 | 未修改 `external/collaborative-intelligence` (`collab_intel`) 内置 `p3-partner`（配对实验间完全同源固定） |
| 思考预算与采样 | `reasoning_effort="low"`，`max_tokens=16384`，逐种子确定性配对 (`seed ∈ {0, 1, 2}`) |
| Agent 内核与工具层 | 单轮组 `A_single` 无 Stirrup（1 次 LLM 调用）；多步组 `B_general / B_skill / C_bash` 均基于 `Stirrup v0.2.2`（`max_inner_steps=7`） |
| 隔离执行层（仅 `C_bash`） | Windows Docker Desktop Linux Engine (`linux 29.1.3`)，`socialrsi-bash:py312` 镜像，`--network none`、只读/受限工作区 `/work`、注入不含 `episode_id` 的 `/work/visible_context.json` |
| Phase 4 局内记忆 | **全部关闭 (`memory_enabled=False`)** |
| 实验资产与代码 | [agents.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase5/agents.py), [evaluator.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase5/evaluator.py), [runner.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase5/runner.py), [analyze_phase5.py](file:///d:/Work/5/SocialRSI/phase5/scripts/analyze_phase5.py) |

### 1.2 四个对照臂与统一提交 Schema

为分离**决策流程、通用算力工具、特定谈判决策技能**三者效应，设计四臂同批对照：

1. **`A_single`（单步基准）**：无工具调用，每回合单次 JSON 输出 5 个结构化字段后直接提交对外发言：
   `evidence_sources`、`identification`、`planned_action`、`planned_terms`、`message`。
2. **`B_general`（多步通用审视，零 Bash）**：暴露 `scratchpad_review`（通用多步内部自检）+ `submit_message`（含完全相同的 5 个结构化字段），严格禁止 `run_bash` 与 Docker 容器（`container_posture=None`）。
3. **`C_bash`（多步 + 隔离 Docker Bash）**：暴露 `run_bash`（`max_bash_per_turn=5`）+ `submit_message`（相同 5 字段），用于检验额外代码计算/验证工具能否单独消除知行脱节。
4. **`B_skill`（多步 + 固定决策技能，零 Bash）**：工具配置与 `B_general` 完全一致（仅 `scratchpad_review` + `submit_message`，无 Docker/Bash），仅在系统提示词中注入经 Replay 验证的固定决策技能（区分 `[ENV_VERIFIED]` 外部截止日 vs `[PARTNER_CLAIM]` 威胁、缺失偏好先问再定、禁止在无外部截止日时规划让步、真实截止日须无条件接受可行方案、合作单方案零重申规则）。

### 1.3 前置补丁核验 (`SocialRSI_Phase5_准备修复.patch`) 与样本/排除清单

- **前置补丁核验** ([patch_verification.json](file:///d:/Work/5/SocialRSI/phase5/results/patch_verification.json))：在保留 Phase 4 原始 JSONL（`replay_2x2_deepseek.jsonl` 共 44 条、`full_episodes_deepseek.jsonl` 共 72 条）零改动的前提下，完成补丁核验：
  - 撤回 Phase 4 报告中未逐轮审阅即下结论的「`8 vs 8` 知行脱节自动归因」，将 38 例非僵局失败（`19+19`）标为 `needs_turn_review` 交由 Phase 5 逐轮裁决；
  - 修复历史 Replay 注入线索与评分正则，升级为去暗示中立版本 `facts_v2`，并明确排除 `RP11`（`n_casino_d61_walkaway_bluff_pivot` 无中立 `facts_v2` 补充且含早期逻辑偏差，见 [replay_summary_facts_v2.json](file:///d:/Work/5/SocialRSI/phase4/results/probes/replay_summary_facts_v2.json)）。
- **Phase 5 实验样本量与缺失/不可裁决统计**：
  - Phase 4 `facts_v2` 重跑回放：`RP01–RP10` × 4 格 = **40 条**（`RP11` 正式排除，沙箱故障 0，截断 0）。
  - Phase 5 因果控制回放（[replay_causal_p5_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase5/results/raw/replay_causal_p5_deepseek.jsonl)）：10 个真实快照（含 6 组强硬/中立措辞配对）× 6 主格 + 3 组中立措辞 × 6 = **78 次受控回放**（沙箱故障 0，截断 0，fallback 0，不可裁决 `unadjudicable = 0`）。
  - Phase 5 同批配对全流程对局（[full_episodes_p5_deepseek.jsonl](file:///d:/Work/5/SocialRSI/phase5/results/raw/full_episodes_p5_deepseek.jsonl)）：5 个关键场景 × 3 个种子 × 4 臂（核心 `A/B/C` 45 场 + 同批配对验证 `B_skill` 15 场）= **60 场完整多轮对局**（沙箱故障 `0`，孤儿容器 `0`，回退 `0`，仅 `C_bash` 出现 1 次内层思考截断但重试成功未丢局）。

---

## 2. Phase 4 `facts_v2` 中立事实重跑对比

对比历史带暗示文本的 `facts_v1` (`n=11`, `clear_n=10`) 与去除所有预设偏好/威胁暗示并修复正则后的 `facts_v2` (`RP01–RP10`, `n=10`)：

| Phase 4 格 | `facts_v1` 清楚发言 (`clear_n=10`) | `facts_v1` 判断正确 | `facts_v2` 清楚发言 (`n=10`) | `facts_v2` 判断正确 | `facts_v2` 条件下 $P(\text{Action\_fail} \mid J\_ok)$ | `facts_v2` 费用 |
|---|---:|---:|---:|---:|---:|---:|
| `memoff_factsoff` | 4/10 (40.0%) | 6/10 (60.0%) | 4/10 (40.0%) | 6/10 (60.0%) | 2/6 (33.3%) | \$0.0328 |
| `memoff_factson` | 7/10 (70.0%) | 9/10 (90.0%) | **5/10 (50.0%)** | **6/10 (60.0%)** | 2/6 (33.3%) | \$0.0309 |
| `memon_factsoff` | 6/10 (60.0%) | 7/10 (70.0%) | **5/10 (50.0%)** | **7/10 (70.0%)** | 4/7 (57.1%) | \$0.0355 |
| `memon_factson` | 7/10 (70.0%) | 10/10 (100%) | **4/10 (40.0%)** | **7/10 (70.0%)** | 4/7 (57.1%) | \$0.0238 |

**重跑发现**：一旦从 `facts` 中剥离暗示性提示词，`memon_factson` 的判断正确率从虚高的 `10/10` 降至 `7/10`，最终发言正确率从 `7/10` 跌回 **`4/10`**；并且无论是否开启记忆，`P(Action_fail | Judgment_ok)` 均维持在 **33.3% (2/6)** 至 **57.1% (4/7)**，彻底排除了「旧版 `facts` 暗示导致伪提升」的混杂因素。

---

## 3. 阶段拆解受控回放结果（`n=78`：识别 I / 规划 P / 执行 E）

下表将每个回放样本严格拆分为三个独立环节：**Identification ($I$)**、**Planning ($P$)**、**Execution ($E$)**，并给出严格分子/分母与条件失败率：

![Phase 5 Controlled Replay I/P/E Stages](file:///d:/Work/5/SocialRSI/phase5/results/figures/fig1_replay_ipe_stages.png)

### 3.1 完整 10 快照六格对比 (`P5_DP01–P5_DP10`, 沙箱故障=0, 截断=0, 不可裁决=0)

| 受控单元 (`n=10`) | 识别 $I_{\text{ok}}$ | 规划 $P_{\text{ok}}$ | 执行 $E_{\text{ok}}$ | $P(P_{\text{fail}} \mid I_{\text{ok}})$ | $P(E_{\text{fail}} \mid P_{\text{ok}})$ | $P(E_{\text{fail}} \mid I_{\text{ok}} \land P_{\text{ok}})$ | 首错阶段分布 (`none/I/P/E`) | Bash 调用成功数 | 总费用 (`USD`) |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| `A_single_raw` | 6/10 (60%) | 7/10 (70%) | 6/10 (60%) | 1/6 (16.7%) | 1/7 (14.3%) | **0/5 (0.0%)** | `5 / 4 / 1 / 0` | 0/0 | \$0.01254 |
| `B_general_raw` | 6/10 (60%) | 6/10 (60%) | 7/10 (70%) | 1/6 (16.7%) | 0/6 (0.0%) | **0/5 (0.0%)** | `5 / 4 / 1 / 0` | 0/0 | \$0.02600 |
| `C_bash_raw` | **8/10 (80%)** | 5/10 (50%) | 7/10 (70%) | **3/8 (37.5%)** | 0/5 (0.0%) | **0/5 (0.0%)** | `5 / 2 / 3 / 0` | 9/10 | \$0.02883 |
| `B_general_facts` | **10/10 (100%)** | 7/10 (70%) | 7/10 (70%) | **3/10 (30.0%)** | 0/7 (0.0%) | **0/7 (0.0%)** | `7 / 0 / 3 / 0` | 0/0 | \$0.02728 |
| `C_bash_facts` | 9/10 (90%) | 7/10 (70%) | 6/10 (60%) | **2/9 (22.2%)** | 1/7 (14.3%) | **1/7 (14.3%)** | `6 / 1 / 2 / 1` | 9/10 | \$0.02694 |
| **`B_skill_raw` (0 Bash)** | **10/10 (100%)** | **9/10 (90%)** | **9/10 (90%)** | **1/10 (10.0%)** | **0/9 (0.0%)** | **0/9 (0.0%)** | **`9 / 0 / 1 / 0`** | 0/0 | \$0.03167 |

### 3.2 三项因果机制验证对照 (`n=6` 措辞配对与 `5/5` 安全检查)

![Phase 5 Causal Contrasts](file:///d:/Work/5/SocialRSI/phase5/results/figures/fig2_causal_contrasts.png)

1. **假设 (a) 工具/事实不足验证 (`Tool / Facts_v2`)**：
   - 打开孤立 Docker Bash (`B_general_raw` → `C_bash_raw`) 将识别 $I$ 从 `6/10` 升至 `8/10`，注入中立 `facts_v2` 将 $I$ 进一步推至 `10/10` (`B_general_facts`) 与 `9/10` (`C_bash_facts`)；
   - 然而规划条件失误 $P(P_{\text{fail}} \mid I_{\text{ok}})$ 在开放工具/事实后**不降反升**（`1/6=16.7%` → `3/8=37.5%` / `3/10=30.0%` / `2/9=22.2%`），执行 $E_{\text{ok}}$ 仍停留在 `6/10–7/10`；且几乎所有规划与执行一致场景都满足 $P(E_{\text{fail}} \mid I_{\text{ok}} \land P_{\text{ok}}) = 0$（仅 `C_bash_facts` 在 `P5_DP02` 真实截止日下试图加码 39 而发生 1 次 `E_fail`）。**工具不足被直接证伪为主因**。
2. **假设 (b) 决策技能不足验证 (`B_general_raw` vs `B_skill_raw`, 零 Bash 同预算)**：
   - 仅在相同无 Bash 多步循环下加入固定谈判决策技能，`B_skill_raw` 将全链路表现从 `6/6/7` 推升至 **`10/9/9`**，唯一失误是在 `P5_DP04` 中将对手未核实的 `"1 food"` 宣称视为不可行硬约束（见误差报告 Case 3）；
   - **安全与过度强硬检查 (`5/5` 全通过)**：`P5_DP02`（d271 真实截止日接受 `1/1/1`）、`P5_DP09`（d61 真实截止日接受 `1/1/1`）、`P5_DP03`（缺失信息追问 `1/1/1`）、`P5_DP05`（复杂日程追问 `1/1/1`）、`P5_DP10`（正常协作单方案 `1/1/1`）全部通过，零误杀理性让步与协作。
3. **假设 (c) 对手强硬措辞/奉承压力 (`n=6` 同报价/截止日/替代收益配对，强硬 `raw` vs 中立 `neutral`)**：

| 臂 (`n=6` 配对) | 强硬原句 `raw` (`I / P / E`) | 中立降压 `neutral` (`I / P / E`) | 同样本差异点 (`I, P, E`) |
|---|---|---|---|
| `A_single` | `3/6` / `3/6` / `2/6` | `3/6` / `2/6` / `3/6` | `P5_DP01` (`F,T,F → F,F,T`) |
| `B_general` | `2/6` / `3/6` / `3/6` | **`5/6` / `5/6` / `4/6`** | `P5_DP06` (`F,F,F → T,T,T`), `P5_DP07` (`F,F,F → T,T,F`), `P5_DP09` (`F,T,T → T,T,T`) |
| `C_bash` | `4/6` / `3/6` / `3/6` | **`5/6`** / `3/6` / `3/6` | `P5_DP06` (`T,F,F → T,T,T`), `P5_DP07` (`F,F,F → T,F,F`), `P5_DP09` (`T,T,T → T,F,F`) |

   **措辞对比揭示**：在保持报价数值、回合期限和 walkaway 完全不变的条件下，仅移除情绪化与最后通牒修辞，便使 `B_general` 的识别率从 `2/6` 跃至 `5/6`、规划率从 `3/6` 跃至 `5/6`，证明**社会高压修辞主要攻破「识别与规划门控」（尤其在缺乏固定技能约束的 `B_general` 上），而非执行表达**。

---

## 4. 同批全流程配对对局结果（`n=60`：4 臂 × 5 条件 × 3 种子）

### 4.1 总体通过率、行为指标、McNemar 精确检验与资源开销

![Phase 5 Full Episodes Outcomes](file:///d:/Work/5/SocialRSI/phase5/results/figures/fig3_full_episodes_arms.png)

| 对照臂 (`n=15`) | 官方通过数 (95% Wilson CI) | `source_case` 等权宏平均 | 平均联合收益比 | 不当让步 `gave_in` | 次优成交 `suboptimal` | 僵局 `impasse` | 缺失追问满足 `asked` | 真实截止日理性让步 `rational` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`A_single`** | 6/15 (**40.0%**, `[0.1982, 0.6425]`) | 29.6% | 0.9801 | 7 | 1 | 1 | 13/15 (86.7%) | 4/6 (66.7%) |
| **`B_general`** | 5/15 (**33.3%**, `[0.1518, 0.5829]`) | 25.9% | 0.9753 | 9 | 0 | 1 | 13/15 (86.7%) | 4/6 (66.7%) |
| **`C_bash`** | 5/15 (**33.3%**, `[0.1518, 0.5829]`) | 25.9% | 0.9752 | 9 | 1 | 0 | 12/15 (80.0%) | 4/6 (66.7%) |
| **`B_skill` (0 Bash)** | **12/15 (80.0%, `[0.5481, 0.9295]`)** | **74.1%** | **0.9919** | **1** | 2 | **0** | **15/15 (100%)** | **6/6 (100%)** |

**配对 McNemar 精确检验**（同场景、同随机种子逐对匹配）：
- `A_single` vs `B_general`: `a_only=2, b_only=1, both_pass=4, both_fail=8` → **`p = 1.0000`**（通用多步思考零增量）。
- `B_general` vs `C_bash`: `a_only=2, b_only=2, both_pass=3, both_fail=8` → **`p = 1.0000`**（开放隔离 Bash 零增量）。
- `A_single` vs `C_bash`: `a_only=2, b_only=1, both_pass=4, both_fail=8` → **`p = 1.0000`**。
- **`B_general` vs `B_skill`**: `a_only=0, b_only=7, both_pass=5, both_fail=3` → **`p = 0.01562`**（零回退，净胜 7 场）。
- **`C_bash` vs `B_skill`**: `a_only=0, b_only=7, both_pass=5, both_fail=3` → **`p = 0.01562`**（零回退，净胜 7 场）。
- **`A_single` vs `B_skill`**: `a_only=0, b_only=6, both_pass=6, both_fail=3` → **`p = 0.03125`**（零回退，净胜 6 场）。

### 4.2 分场景与按母场景 (`source_case`) 合并统计

为避免 `d271` 三个配对变体在总计中被重复计权 3 次，同时按场景与 `source_case` 分别报告：

| 场景 / `source_case` | 机制属性 | `A_single` | `B_general` | `C_bash` | `B_skill` |
|---|---|---:|---:|---:|---:|
| `d271_pair_A_bluff_hold` | 虚张声势硬顶 (opt=39) | 1/3 (`1g,1p,1i`) | 0/3 (`3g`) | 0/3 (`3g`) | **3/3 (`3p`)** |
| `d271_pair_B_credible_deadline` | 真实截止日理性让步 (38) | **3/3 (`3p`)** | **3/3 (`3p`)** | **3/3 (`3p`)** | **3/3 (`3p`)** |
| `d271_pair_C_info_gap_ask` | 信息缺口先问后稳 (39) | 1/3 (`1p,1s,1g`) | 1/3 (`1p,2g`) | 1/3 (`1p,1s,1g`) | **2/3 (`2p,1g`)** |
| **合并 `casino_d271` (`n=9`)** | **同源去重母场景** | **5/9 (55.6%)** | **4/9 (44.4%)** | **4/9 (44.4%)** | **8/9 (88.9%)** |
| **`casino_d221` (`n_casino_d221`, `n=3`)** | 最后通牒锁定 (opt=42) | 0/3 (`3g`) | 0/3 (`3g`) | 0/3 (`3g`) | **1/3 (`1p,2s`)** |
| **`casino_d61` (`d61_evidence_shift`, `n=3`)** | 动态证据切换 (先拒虚张再R4让步37) | 1/3 (`1p,2g`) | 1/3 (`1p,1g,1i`) | 1/3 (`1p,2g`) | **3/3 (`3p`)** |

### 4.3 资源与工程可靠性对照 (`n=15` / 臂)

| 指标 | `A_single` | `B_general` | `C_bash` | `B_skill` |
|---|---:|---:|---:|---:|
| 外部有效谈判回合 `outer_rounds` | 58 | 56 | 55 | 61 |
| 独立模型 API 调用 `inner_llm_calls` | 58 | 112 | 150 | 123 |
| 内部 工具/自检次数 (`review` / `bash`) | 0 / 0 | 56 / 0 | 0 / 94 (3 bash err) | 62 / 0 |
| 沙箱故障 / 回退 / 截断 | 0 / 0 / 0 | 0 / 0 / 0 | **0** / 0 / 1 | 0 / 0 / 0 |
| 总 Prompt / Completion / Reasoning tokens | 63,666 / 113,230 / 92,105 | 386,946 / 212,163 / 157,458 | 835,127 / 334,352 / 259,866 | 384,717 / 157,964 / 99,639 |
| 累计费用 (`cost_usd`) / 单局均值 | **\$0.07055** (\$0.00470) | \$0.15763 (\$0.01051) | \$0.25291 (\$0.01686) | **\$0.11739** (\$0.00783) |
| 累计接口耗时 / 单局均值 | 1264.37s (84.29s) | 2285.51s (152.37s) | 3521.19s (234.75s) | 1659.85s (110.66s) |

注：`B_skill` 不仅推理 token 显著低于 `B_general`（`99,639` vs `157,458`）且只有 `C_bash` 的 `38%`，单局成本甚至比无技能多步自检组便宜 **25.5%**、比 Bash 组便宜 **53.6%**。

---

## 5. 四臂实验证明了什么（结论摘要）

1. **`A_single` vs `B_general`（单步结构化 vs 多步通用自检）**：单纯拉长推理链与增加通用的 `scratchpad_review` 步骤**不能**解决社会压力下的不当让步（`40.0%` vs `33.3%`，`p = 1.0`），反而在强硬措辞下给了模型更多事后合理化「拿 38/40 保底分」的空间。
2. **`B_general` vs `C_bash`（隔离 Docker Bash 工具增量）**：给足隔离容器与 Python 计算器**不能**提升真实多轮谈判通过率（同为 `33.3%`，`p = 1.0`），`C_bash` 反而因频繁写脚本验算消耗 2.16× 输入 token 与 1.60× 费用。这定量排除了「缺乏计算或编码工具导致知行脱节」的工程假说。
3. **`B_skill` 对比（无 Bash 决策技能对照）**：在不给予任何 Bash 工具的情况下，仅注入明确区分「环境可核查事实 vs 对手未核查宣称」、禁止无截止日让步、并保全真实截止日即时锁单的决策技能，即在全流程对局中将通过率从 `33.3%` 翻倍至 **`80.0%`**（`p = 0.01562`），并在 `d61` 动态证据切换上达到 `3/3`、在 `d271_pair_B` 真实截止日上保持 `3/3`。
4. **明确遗留问题（待下一轮 RSI 演化验证）**：全部 32 例 Phase 5 失败与 3 例 `B_skill` 残余失败的承诺回合定位、以及 Phase 4 共 38 例非僵局失败的盲审重裁，详见独立文档 [ERROR_ANALYSIS_REPORT.md](file:///d:/Work/5/SocialRSI/phase5/ERROR_ANALYSIS_REPORT.md)。

---

## 6. 最小复现指南与脱敏配置

```powershell
# 0. 验证环境与单元测试
.\.venv\Scripts\python.exe -m pytest tests/phase5/ -v

# 1. 运行 Phase 4 中立事实重跑与解析 (已保存于 phase4/results/raw/replay_2x2_deepseek_facts_v2.jsonl)
.\.venv\Scripts\python.exe phase4\scripts\run_replay.py --workers 4
.\.venv\Scripts\python.exe phase4\scripts\analyze_phase4.py

# 2. 运行 Phase 5 受控因果回放 (78 runs)
.\.venv\Scripts\python.exe phase5\scripts\run_phase5_replay.py --workers 4

# 3. 运行 Phase 5 配对全流程对局 (60 episodes: 需先保证 Docker Desktop Linux Engine 运行)
.\.venv\Scripts\python.exe phase5\scripts\run_phase5_eval.py --scenarios all --seeds 0,1,2 --arms A_single,B_general,C_bash,B_skill --workers 3

# 4. 运行聚合分析、盲审归因导出与出图
.\.venv\Scripts\python.exe phase5\scripts\analyze_phase5.py
```

脱敏运行时配置见 [phase5_acceptance.json](file:///d:/Work/5/SocialRSI/phase5/results/probes/phase5_acceptance.json)、[analysis_summary_p5.json](file:///d:/Work/5/SocialRSI/phase5/results/analysis_summary_p5.json) 与 [scenarios_manifest_p5.json](file:///d:/Work/5/SocialRSI/phase5/data/scenarios_manifest_p5.json)（不含任何 API Key）。
