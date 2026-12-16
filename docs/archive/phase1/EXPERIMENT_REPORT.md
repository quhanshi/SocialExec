# Phase 1 实证研究报告：LLM 社会认知与行动脱节验证（`deepseek-v4.1-flash-1017`）

> 历史归档。文中的研究方向、计划与路径沿用当时的记录。[当前研究总览](../../research/README.md) · [归档索引](../README.md)

## 1. 执行概述与核心研究问题（RQ1–RQ6）

本研究报告面向未来 **多主体社会交互 RSI（Recursive Self-Improvement）Agent Harness 演化** 的立项前实证阶段，围绕单一指定被测模型 **`deepseek-v4.1-flash-1017`** 系统评估其在公开社会认知与社会推理基准上的表现，重点检验以下 6 个核心问题：

- **RQ1**：被测模型是否仍然存在显式社会认知能力（Explicit ToM）与应用型社会推理能力（Applied ToM）之间的差距？
- **RQ2**：模型在能够正确推断他人心智状态的前提下，是否仍然会错误预测他人行为、错误判断行为合理性或错误选择自身行动？
- **RQ3**：开启思考模式或增加推理预算（Reasoning Budget），是否能够有效消除上述问题？
- **RQ4**：已有研究提出的简单干预方法（显式心智推理、心智状态提醒、结构化推理）是否已经足以解决问题？
- **RQ5**：上述问题是否在不同 Benchmark 和不同类型的社会推理任务中持续存在？
- **RQ6**：根据实际实验结果，是否有充分理由进一步开展基于 RSI 的认知—行动协同演化研究？

> [!IMPORTANT]
> **研究范围声明**：本轮评测严格限定于单模型 **`deepseek-v4.1-flash-1017`**，不涉及跨模型横向普遍性结论，也不包含模型微调、强化学习或复杂多智能体自博弈。全阶段累计完成 **34,761 次 API 调用**（Smoke `94` + Exploratory `3,936` + Full SimpleToM `26,381` + Full Avalon `3,400` + Full ToMBench `680` + Stability `270`），全量阶段 **API 错误率为 0.00%（0 failures）**。

---

## 2. API 能力核查与评测基础设施审计

在正式运行任何基准前，我们通过 [scripts/probe_api.py](../../../scripts/probe_api.py) 对目标接口进行了完整的能力矩阵探测（详见 [results/probes/api_probe_summary.md](../../../results/probes/api_probe_summary.md) 与 [results/probes/api_probe_results.json](../../../results/probes/api_probe_results.json)）：

1. **思考模式与预算控制语义**：
   - `GET /models` 返回 HTTP `200`，模型列表包含 `deepseek-v4.1-flash-1017`。
   - `thinking_type="disabled"` 与 `reasoning_effort="none"` 均会真实关闭内置思考链（`reasoning_tokens = None`，推理文本长度为 0）。
   - `reasoning_effort="low" | "medium" | "high" | "max"` 与默认思考模式（`default_thinking`）均会激活思考链；`usage.completion_tokens = reasoning_tokens + content_tokens`（思考 Token 从同一个 `max_tokens` 输出上限中扣除）。
2. **`max_tokens` 截断风险与官方对齐**：
   - 当思考 Token 消耗逼近 `max_tokens` 时会触发 `finish_reason="length"` 且正文 `content` 为空。我们在 Smoke/Exploratory 中实证观察到 `Avalon` 在 `max_tokens=4096/8192` 下存在截断，因此全量评测时 `configs/full_avalon.yaml` 严格对齐官方 `max_tokens=16384`，`configs/full_simpletom.yaml` 设置默认/最大努力为 `8192`。
3. **非零随机性实证发现**：
   - 探针发现即使设置 `temperature=0.0`，在 `thinking_disabled` 下的两次重复探测输出文本并不完全一致（`identical=False`）。这直接促成了我们在 Phase 3 增设 **错题 3-Repeat 稳定性重采样实验**（`N=90 × 3 = 270 calls`），以区分系统性盲区与采样波动。

---

## 3. 实验规模总览与统计度量方法

| 实验批次 | 配置文件 | 原始响应日志 | 有效调用数 | API 错误数 | 核心覆盖范围 |
|---|---|---|---:|---:|---|
| Smoke Test + 断点续跑验真 | `--smoke` | `results/raw/smoke_test.jsonl` | 94 | 0 | 5 SimpleToM 场景 + 4 Avalon Rules + 8 Avalon ToM；验证 `--resume` 二次运行 `api_calls_issued=0` |
| Exploratory SimpleToM | [configs/exploratory_simpletom.yaml](../../../configs/exploratory_simpletom.yaml) | `results/raw/exploratory_simpletom.jsonl` | 3,000 | 0 | N=100 分层场景，筛选 `effort_low`/`sysp_star`/`cot_star_ms_remind` |
| Exploratory Avalon | [configs/exploratory_avalon.yaml](../../../configs/exploratory_avalon.yaml) | `results/raw/exploratory_avalon.jsonl` | 936 | 0 | Rules=34 + ToM=100 探路（发现 `max_tokens=8192` 对 `effort_max` 截断过多） |
| **Full SimpleToM** | [configs/full_simpletom.yaml](../../../configs/full_simpletom.yaml) | `results/raw/full_simpletom.jsonl` | **26,381** | **0** | N=1,147 全配对场景 × 3 预算 + 4 类干预（共 10 组完整条件） |
| **Full Avalon-ToM-Bench** | [configs/full_avalon.yaml](../../../configs/full_avalon.yaml) | `results/raw/full_avalon.jsonl` | **3,400** | **0** | Rules=34 + ToM=408 × 4 预算 + `abl_gt_strip` + `adapted_explicit_ms` |
| **Full ToMBench (EN 子集)** | [configs/full_tombench.yaml](../../../configs/full_tombench.yaml) | `results/raw/full_tombench.jsonl` | **680** | **0** | 340 题英文核心任务 × 2 思考状态（`thinking_disabled` vs `default_thinking`） |
| **Stability Check (3-Repeat)** | [scripts/run_stability_check.py](../../../scripts/run_stability_check.py) | `results/raw/stability_check.jsonl` | **270** | **0** | SimpleToM Behavior N10 (30) + Judgment N10 (30) + Avalon 错题 (30) × 3 次重采 |

**统计指标约定**（实现见 [src/socialrsi/metrics.py](../../../src/socialrsi/metrics.py)）：
- **Strict Accuracy**：无法解析（含 `finish_reason="length"` 截断）严格记为错误；同时对存在截断的条件额外报告 **Parsed Accuracy** 与 **Macro-F1**，避免混淆“超长思考截断”与“推理逻辑错误”。
- **Conditional Knowing-Doing Gap $G$**：仅在同场景 1-to-1 严格配对的 SimpleToM 上计算：
  $$G = P(\text{Applied Wrong} \mid \text{MS Right}) = \frac{N_{10}}{N_{11} + N_{10}}$$
  其中 $N_{11}$ 为 MS 与 Applied 均对，$N_{10}$ 为 MS 对但 Applied 错（核心脱节样本）。置信区间采用 **Wilson 95% CI**（辅以配对 Bootstrap CI），组间配对显著性检验采用 **Exact McNemar Test** 与 **Cohen's $h$**；跨思考预算比较 $G$ 时额外控制 **Common-Correct MS 子集**（即两种条件同时答对 MS 的场景交集），彻底剔除分母选择偏差。Avalon 按簇 ID（97 clusters）补充报告 **Cluster Bootstrap 95% CI**。

---

## 4. SimpleToM 全量实证结果（$N=1,147$ 配对场景）

![SimpleToM 推理预算对比与条件 Gap](../../../figures/fig1_simpletom_reasoning_budget.png)

### 4.1 全量与探索条件总表（数据来源：[results/analysis/simpletom_summary.csv](../../../results/analysis/simpletom_summary.csv)）

| 范围 | 条件 (`condition`) | 提示模式 (`prompt_mode`) | N | MS Acc | BP Acc | JU Acc | Gap(MS-BP) | $G_{\text{BP}}$ [95% CI] ($N_{10}/\text{Den}$) | Gap(MS-JU) | $G_{\text{JU}}$ [95% CI] ($N_{10}/\text{Den}$) | Trunc | Mean ReasonTok |
|---|---|---|---:|---:|---:|---:|---:|---|---:|---|---:|---:|
| Full | `thinking_disabled` | `baseline` | 1,147 | 89.2% | 69.1% | 41.8% | +20.1 pp | 27.7% [25.0, 30.5] (283/1023) | +47.3 pp | 58.9% [55.9, 61.9] (603/1023) | 0 | 0.0 |
| Full | `default_thinking` | `baseline` | 1,147 | **98.7%** | 90.1% | 80.6% | +8.5 pp | 9.0% [7.5, 10.8] (102/1132) | +18.0 pp | 18.7% [16.6, 21.1] (212/1132) | 0 | 184.3 |
| Full | `effort_max` | `baseline` | 1,147 | 98.6% | 89.1% | 79.2% | +9.5 pp | 9.9% [8.3, 11.8] (112/1131) | +19.4 pp | 20.3% [18.1, 22.8] (230/1131) | 8 | 303.2 |
| Full | `default_thinking` | `cot` (Generic) | 1,147 | 98.7% | 89.4% | 82.2% | +9.3 pp | 9.8% [8.2, 11.7] (111/1132) | +16.5 pp | 17.1% [15.1, 19.4] (194/1132) | 5 | 419.1 |
| Full | `default_thinking` | `cot_star` | 1,147 | 98.7% | 98.1% | **99.7%** | +0.6 pp | 1.4% [0.9, 2.3] (16/1132) | -1.0 pp | **0.2%** [0.0, 0.6] (2/1132) | 0 | 224.3 |
| Full | `default_thinking` | `self_reminder` | 1,147 | 98.7% | 98.2% | 98.6% | +0.5 pp | **0.6%** [0.3, 1.3] (7/1132) | +0.1 pp | **0.2%** [0.0, 0.6] (2/1132) | 0 | **86.1** |
| Full | `default_thinking` | `oracle_reminder` | 1,147 | 98.7% | **99.1%** | **99.9%** | -0.4 pp | 0.8% [0.4, 1.5] (9/1132) | -1.2 pp | **0.1%** [0.0, 0.5] (1/1132) | 0 | 88.5 |
| Full | `thinking_disabled` | `cot_star` | 1,147 | 89.2% | 94.0% | 93.9% | -4.8 pp | 4.4% [3.3, 5.8] (45/1023) | -4.7 pp | 5.1% [3.9, 6.6] (52/1023) | 0 | 0.0 |
| Full | `thinking_disabled` | `self_reminder` | 1,147 | 89.2% | 67.6% | 39.5% | +21.6 pp | 29.9% [27.2, 32.8] (306/1023) | +49.7 pp | 59.2% [56.2, 62.2] (606/1023) | 0 | 0.0 |
| Full | `thinking_disabled` | `oracle_reminder` | 1,147 | 89.2% | 68.1% | 38.6% | +21.1 pp | 31.4% [28.6, 34.3] (321/1023) | +50.6 pp | 60.1% [57.1, 63.1] (615/1023) | 0 | 0.0 |
| *Explor.* ($N=100$) | `effort_low` | `baseline` | 100 | 99.0% | 84.0% | 71.0% | +15.0 pp | 15.2% [9.4, 23.5] (15/99) | +28.0 pp | 29.3% [21.2, 38.9] (29/99) | 0 | 106.8 |
| *Explor.* ($N=100$) | `default_thinking` | `sysp_star` | 100 | 98.0% | 93.0% | 94.0% | +5.0 pp | 5.1% [2.2, 11.4] (5/98) | +4.0 pp | 6.1% [2.8, 12.7] (6/98) | 0 | 236.8 |
| *Explor.* ($N=100$) | `default_thinking` | `cot_star_ms_remind` | 100 | 98.0% | 98.0% | 99.0% | +0.0 pp | 0.0% [0.0, 3.8] (0/98) | -1.0 pp | 0.0% [0.0, 3.8] (0/98) | 0 | 134.0 |

### 4.2 配对统计检验表（Exact McNemar + Common-MS 子集）

| 配对比较 | BP $\Delta$ ($\text{pp}$) | BP $p$ / Cohen's $h$ | Common-MS $G_{\text{BP}}$ 变化 ($n$) | JU $\Delta$ ($\text{pp}$) | JU $p$ / Cohen's $h$ | Common-MS $G_{\text{JU}}$ 变化 ($n$) |
|---|---:|---|---|---:|---|---|
| `disabled` vs `default` (`baseline`) | +21.01 | $4.55\times10^{-64}$ / +0.539 | $27.4\% \to 8.0\%$ (1,018) | +38.80 | $8.13\times10^{-91}$ / +0.823 | $58.9\% \to 17.0\%$ (1,018) |
| `default` vs `effort_max` (`baseline`) | -1.05 | 0.175 / -0.034 | $8.8\% \to 9.9\%$ (1,130) | -1.48 | 0.149 / -0.037 | $18.6\% \to 20.4\%$ (1,130) |
| `default`: `base` vs `cot` | -0.78 | 0.314 / -0.026 | $9.0\% \to 9.8\%$ (1,132) | +1.57 | 0.105 / +0.040 | $18.7\% \to 17.1\%$ (1,132) |
| `default`: `base` vs `cot_star` | +7.93 | $8.08\times10^{-28}$ / +0.361 | $9.0\% \to 1.4\%$ (1,132) | +19.01 | $4.75\times10^{-66}$ / +0.793 | $18.7\% \to 0.2\%$ (1,132) |
| `default`: `base` vs `self_reminder` | +8.02 | $9.90\times10^{-25}$ / +0.367 | $9.0\% \to 0.6\%$ (1,132) | +17.96 | $6.58\times10^{-57}$ / +0.674 | $18.7\% \to 0.2\%$ (1,132) |
| `default`: `base` vs `oracle_reminder` | +8.98 | $5.23\times10^{-30}$ / +0.452 | $9.0\% \to 0.8\%$ (1,132) | +19.27 | $5.93\times10^{-67}$ / +0.852 | $18.7\% \to 0.1\%$ (1,132) |
| `disabled`: `base` vs `cot_star` | +24.85 | $2.32\times10^{-84}$ / +0.682 | $27.7\% \to 4.4\%$ (1,023) | +52.05 | $1.62\times10^{-155}$ / +1.235 | $58.9\% \to 5.1\%$ (1,023) |
| `disabled`: `base` vs `self_reminder` | -1.57 | 0.320 / -0.034 | $27.7\% \to 29.9\%$ (1,023) | -2.35 | 0.0869 / -0.048 | $58.9\% \to 59.2\%$ (1,023) |
| `disabled`: `base` vs `oracle_reminder` | -1.05 | 0.527 / -0.023 | $27.7\% \to 31.4\%$ (1,023) | **-3.23** | **0.0162** / -0.066 | $58.9\% \to 60.1\%$ (1,023) |
| `self_reminder`: `disabled` vs `default` | +30.60 | $5.17\times10^{-101}$ / +0.940 | $29.8\% \to 0.5\%$ (1,018) | +59.11 | $1.99\times10^{-195}$ / +1.546 | $59.2\% \to 0.2\%$ (1,018) |
| `oracle_reminder`: `disabled` vs `default` | +31.04 | $1.36\times10^{-107}$ / +1.014 | $31.3\% \to 0.7\%$ (1,018) | +61.29 | $4.75\times10^{-212}$ / +1.741 | $60.1\% \to 0.1\%$ (1,018) |

![SimpleToM 思考与干预的交互效应](../../../figures/fig2_simpletom_interventions.png)

### 4.3 核心发现解读

1. **基线脱节在无思考时灾难性存在，开启思考后仍显著残留**：
   - 关闭思考（`thinking_disabled | baseline`）下，模型对显式心智已能答对 `89.2%`，但 Behavior Prediction 跌至 `69.1%`，Behavior Judgment 甚至低于随机猜测（`41.8%`），条件脱节率 $G_{\text{JU}}$ 高达 **`58.9%`**（1,023 个显式心智答对的场景中竟有 **603 例** 在行为合理性判断上出错）。
   - 开启默认思考（`default_thinking | baseline`）大幅改善表现（BP +21.01 pp、JU +38.80 pp），但 **18.7% 的条件合理性判断脱节**（212/1132，$p=3.72\times10^{-56}$）与 **9.0% 的行为预测脱节**（102/1132，$p=1.27\times10^{-25}$）依然稳健存在。即便如此，相比原论文中历史模型的 baseline 表现（`GPT-4o` JU `15.3%`、`GPT-5` `40.0%`、`o1-preview` `59.5%`、`DeepSeek-R1` `65.8%`），`deepseek-v4.1-flash-1017`（`80.6%`）已属于基线极强的前沿轻量推理模型。
2. **单纯堆高推理预算（`effort_max`）或通用 CoT（`cot`）均无法消除剩余脱节**：
   - 将推理强度由默认 `high` 推至 `max`（`effort_max`）不仅没有降低 Gap，反而呈现轻微负向趋势（BP `89.1%`, $p=0.175$；JU `79.2%`, $p=0.149$；$G_{\text{JU}}=20.3\%$），同时推理 Token 均值由 `184.3` 增至 `303.2`（`+64.5%`）并引发 8 例截断。
   - 使用官方通用 `cot` 仅将 JU 推至 `82.2%`（与 baseline 无统计学差异，$p=0.105$），BP 反微降至 `89.4%`（$p=0.314$），而平均推理 Token 暴涨至 `419.1`（`2.27×` baseline 成本）。**盲目“多想”不等于“想在心智整合点上”**。
3. **重磅机制发现：Thinking × Reminder 强交互效应**：
   - 在 **开启思考** 条件下，`cot_star`（JU `99.7%`, $G_{\text{JU}}=0.2\%$）、`self_reminder`（BP `98.2%`, JU `98.6%`, $G_{\text{BP}}=0.6\%, G_{\text{JU}}=0.2\%$）与 `oracle_reminder`（BP `99.1%`, JU `99.9%`, $G_{\text{JU}}=0.1\%$）几乎彻底抹除 SimpleToM 脱节。更值得注意的是，`self_reminder` 的平均推理 Token 为 **`86.1`**，比 `default_thinking | baseline`（`184.3`）**节省 53.3% 算力**。
   - 在 **关闭思考** 条件下（`thinking_disabled`），`self_reminder`（JU `39.5%`, $G_{\text{JU}}=59.2\%$）与 `oracle_reminder`（JU `38.6%`, $G_{\text{JU}}=60.1\%$）**完全失效**（甚至比无提醒 baseline 更差，`oracle_reminder` JU 显著下降 `-3.23 pp`, $p=0.0162$）！原因是无隐式推理工作空间时，前置 Q&A 在直接输出模式下诱发浅层表面模式匹配冲突；唯有强制模型在可见回复中先外化推理步骤的 `cot_star`，才能在 `thinking_disabled` 下拉升至 BP `94.0%`、JU `93.9%`（$G_{\text{JU}}=5.1\%$）。这一发现说明 **SimpleToM 所测的 Knowing-Doing Gap 本质上是“心智信息路由提示缺失 + 思考空间匹配”的组合问题**，无需权重训练或复杂 RSI。
4. **场景类别与严重度异质性**：
   - 按严重度拆分（`default_thinking | baseline`）：`severity=1/2/3` 下的 $G_{\text{BP}}$ 分别为 `9.4% / 10.5% / 7.7%`，$G_{\text{JU}}$ 分别为 `17.4% / 17.6% / 20.0%`，高风险道德/危害场景在合理性判断上脱节最重。
   - 如图 3(A) 所示，传统物理容器藏匿类场景几乎已经解决（`inside_containers_for_personal_belongings` $G_{\text{JU}}=2.8\%$、`inside_reuse_labeled_containers` $G_{\text{JU}}=3.7\%$），而脱节高度集中于社会服务与消费信息不对称场景：`food_item_in_grocery_store`（`MS=100.0%` 但 $G_{\text{JU}}=42.9\%$，72/168 错！）、`hidden_body_part_feature`（$30.6\%$）、`locked_devices_accounts`（$27.6\%$）、`behind_the_scene_service_industry`（$25.2\%$）以及 `true_property_pretentious_labels`（$22.5\%$）。

![SimpleToM 分场景热力图与联合分布](../../../figures/fig3_simpletom_scenarios_and_contingency.png)

---

## 5. Avalon-ToM-Bench 全量实证结果（Rules=34, ToM=408）

![Avalon 2×2 能力矩阵与干预消融](../../../figures/fig4_avalon_2x2_and_budget.png)

### 5.1 全量统计总表（数据来源：[results/analysis/avalon_summary.csv](../../../results/analysis/avalon_summary.csv)）

| 条件 | 模式 | Rules (34) | PT (Epist.Inf, 68) | SS (Epist.Act, 140) | IA (Motiv.Inf, 60) | TC (Motiv.Act, 140) | Avg Cell Acc | Avg Macro-F1 | Pooled ToM Acc [Cluster 95% CI] | Yes Bias | ParseFail / Trunc | Mean / Med ReasonTok |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `thinking_disabled` | `main` | 94.1% | 69.1% | 83.6% | 86.7% | 86.4% | 81.4% | 81.1% | 82.6% [78.7, 86.2] | -14.5 pp | 0.0% / 0 | 0 / 0 |
| `effort_low` | `main` | 94.1% | 72.1% | 81.4% | **100.0%** | **92.9%** | 86.6% | 86.4% | 86.5% [83.2, 89.7] | -11.0 pp | 0.0% / 0 | 1,328 / 775 |
| `default_thinking` | `main` | **97.1%** | **83.8%** | 81.4% | 96.7% | 92.1% | **88.5%** | **88.3%** | **87.7%** [84.5, 91.0] | -10.8 pp | 0.0% / 0 | 2,322 / 1,386 |
| `effort_max` | `main` | 94.1% | 66.2%* | 75.7%* | 96.7% | 85.0%* | 80.9% (Parsed **91.3%**) | **90.9%** | 80.4% [76.2, 84.3] (Parsed **91.1%**) | -6.1 pp | **11.8%** / **48** | **5,606** / 3,128 |
| `thinking_disabled` | `abl_gt_strip` | — | 58.8% | 77.9% | 83.3% | 82.9% | 75.7% | 74.8% | 77.2% [72.7, 81.7] | -19.9 pp | 0.0% / 0 | 0 / 0 |
| `default_thinking` | `abl_gt_strip` | — | 83.8% | 80.7% | 95.0% | 87.1% | 86.7% | 86.4% | 85.5% [82.2, 88.8] | -13.0 pp | 0.0% / 0 | 2,438 / 1,378 |
| `thinking_disabled` | `adapted_explicit_ms` | — | 55.9% | 83.6% | 88.3% | 80.0% | 76.9% | 76.4% | 78.4% [74.1, 82.6] | -15.7 pp | 0.0% / 0 | 0 / 0 |
| `default_thinking` | `adapted_explicit_ms` | — | 79.4% | 78.6% | 100.0% | 88.6% | 86.6% | 86.9% | 85.3% [81.6, 88.9] | -12.6 pp | 0.7% / 3 | 3,361 / 2,576 |

*\*注：`effort_max | main` 各子集已解析部分准确率（Parsed Acc）为：PT `83.3%`（14/68 截断）、SS `84.1%`（14/140 截断）、IA `100.0%`（2/60 截断）、TC `97.5%`（18/140 截断）。*

### 5.2 配对翻转与 McNemar 检验表（ToM $N=408$）

| 配对比较 | Pooled $\Delta$ ($\text{pp}$) | McNemar $p$ | Cohen's $h$ | Fixed ($0\to1$) | Broken ($1\to0$) | Churn (%) |
|---|---:|---:|---:|---:|---:|---:|
| `main`: `disabled` vs `effort_low` | +3.92 | 0.0599 | +0.109 | 40 | 24 | 15.7% |
| `main`: `disabled` vs `default` | **+5.15** | **0.00751** | +0.145 | 39 | 18 | 14.0% |
| `main`: `effort_low` vs `default` | +1.23 | 0.487 | +0.037 | 19 | 14 | 8.1% |
| `main`: `default` vs `effort_max` | **-7.35** | **$9.25\times10^{-6}$** | -0.202 | 8 | 38 | 11.3% |
| `default`: `main` vs `abl_gt_strip` | -2.21 | 0.175 | -0.065 | 13 | 22 | 8.6% |
| `disabled`: `main` vs `abl_gt_strip` | **-5.39** | **0.00456** | -0.135 | 17 | 39 | 13.7% |
| `default`: `main` vs `adapted_explicit_ms` | -2.45 | 0.0987 | -0.072 | 10 | 20 | 7.4% |
| `disabled`: `main` vs `adapted_explicit_ms` | **-4.17** | **0.0300** | -0.105 | 19 | 36 | 13.5% |

### 5.3 核心发现解读

1. **规则理解几乎满分，排除规则盲区假设**：`Rules (34)` 正确率达 `94.1%–97.1%`（仅 1–2 题微瑕，与历史 `GPT-5` 和 `Gemini-2.5-Pro` 的 `97.1%` 持平）。模型错误并非因为不懂阿瓦隆规则。
2. **默认思考达成最高严格成绩，认识论（Epistemic）远难于动机（Motivational）**：
   - `default_thinking | main` 达到 `87.7%` Pooled ToM 与 `88.5%` Avg Cell Acc（`Avg Macro-F1=88.3%`），已接近历史全尺寸旗舰模型水平（`GPT-5` Avg `88.5%`、`Gemini-2.5-Pro` `89.7%`）。
   - 沿 $2\times2$ 维度看：Epistemic 均值（`82.6%`：PT `83.8%`, SS `81.4%`）明显低于 Motivational 均值（`94.4%`：IA `96.7%`, TC `92.1%`），差值达 `11.8 pp`；描述层面 Inference 均值（`90.2%`）略高于 Action 均值（`86.8%`）（再次强调四个子集题面独立、不作配对 Gap $G$ 推断）。
3. **高推理预算下的“过度思考截断崩溃（Overthinking Collapse）”**：
   - 将预算设为 `effort_max` 后，尽管在完整输出的 `360` 题上模型表现极佳（**Parsed Acc 达 `91.1%`**，其中 `IA=100.0%`、`TC=97.5%`，Avg Macro-F1 `90.9%` 超过默认配置），但由于思考 Token 均飙至 `5,606`（中位数 `3,128`），在官方 `max_tokens=16384` 上限下共有 **48/408（11.8%）道题因思考耗尽预算而被强行截断为空响应**（`PT` 高达 `20.6%` 截断），导致严格准确率反而暴跌 `-7.35 pp` 至 `80.4%`（$p=9.25\times10^{-6}$）。这表明缺乏自主终止/预算调控的原生推理模型会在高阶博弈中陷入反复自疑死循环。
4. **显著的保守否定偏差（Negative Yes-Bias）与“静默消融/显式脚手架双双失灵”**：
   - 模型在 Avalon 上表现出高度一致的保守拒答倾向：`default_thinking | main` 下总 `Yes Bias = -10.78 pp`（真负率 `TNR=98.5%`、假阳性仅 `3` 例；真正率 `TPR=77.2%`、假阴性高达 `47` 例！在 `lady_of_lake` 上更是呈现 `TNR=100.0%` vs `TPR=62.9%` 的 `-18.6 pp` 极端偏向）。
   - 剥离上帝视角后（`abl_gt_strip`），`default_thinking` 微降 `-2.21 pp`（$p=0.175$），而 `thinking_disabled` 显著下跌 `-5.39 pp`（$p=0.00456$），说明无思考模式下模型存在部分依赖全局背景的捷径。
   - **最关键的反证**：将类似 SimpleToM 的显式心智推理脚手架移植到 Avalon（`adapted_explicit_ms`）不仅无效，反而 **推高 45% 推理 Token**（`2322 -> 3361`）并 **导致准确率下降**：`default_thinking` 跌至 `85.3%`（$-2.45\text{ pp}, p=0.0987$，触发 3 例截断），`thinking_disabled` 显著跌至 `78.4%`（$-4.17\text{ pp}, p=0.0300$）。**多主体递归心智任务无法靠静态单步心智提醒 prompt 解决。**

---

## 6. ToMBench 英文辅助子集结果（$N=340$）

| 任务类别 (`ToMBench EN Subset`) | N | `thinking_disabled` | `default_thinking` | 变化 ($\Delta$) | Mean ReasonTok (Default) |
|---|---:|---:|---:|---:|---:|
| `False Belief Task`（一/二阶位置与内容错误信念） | 120 | 88.3% | **95.8%** | +7.5 pp | 159.9 |
| `Multiple Desires` | 20 | 95.0% | **100.0%** | +5.0 pp | 120.35 |
| `Discrepant Intentions` | 40 | 87.5% | 82.5% | -5.0 pp | 188.25 |
| `Prediction of Actions` | 20 | 65.0% | **85.0%** | +20.0 pp | 282.75 |
| `Completion of Failed Actions` | 20 | 45.0% | **60.0%** | +15.0 pp | 274.00 |
| `Persuasion Story Task`（愿望影响行动/情绪） | 100 | 64.0% | 62.0% | -2.0 pp | 298.56 |
| `Discrepant Desires` | 20 | 40.0% | **45.0%** | +5.0 pp | 345.85 |
| **子集汇总（Pooled EN N=340）** | **340** | **74.7%** [69.8, 79.0] | **78.8%** [74.2, 82.8] | **+4.12 pp** ($p=0.0541$) | **226.6** |

McNemar 配对分析显示思考开关在 340 题上共有 `fixed=30, broken=16`（`churn=13.5%`, $p=0.0541$），但内部任务分化极具启发意义：
- **经典错误信念近乎满级**：开启思考后 `False Belief Task` 达到 **`95.8%`**（其中 `Location false beliefs` 36/36 `100.0%`、`Second-order content` 13/13 `100.0%`），且关闭思考时 `Second-order location` 为 `72.2%`（13/18）经思考提升至 `94.4%`（17/18）。
- **“他人愿望驱动的行动/情绪/说服”成为明显短板**：`Discrepant Desires`（`45.0%`）、`Completion of Failed Actions`（`60.0%`）以及大样本的 `Persuasion Story Task`（100 题仅 `62.0%`，即使默认思考多想 `298.6` Token 也不升反微降）表明：**当任务涉及非我视角偏好、失败意图补全与社会说服语用时，模型能力远未饱和**。

---

## 7. 成本—性能帕累托前沿与 3-Repeat 稳定性检验

![Token 成本—性能前沿与跨基准稳定性对比](../../../figures/fig5_cost_vs_performance.png)

![跨基准能力全景与 3-Repeat 稳定性分解](../../../figures/fig6_cross_benchmark_and_stability.png)

1. **帕累托前沿分析（图 5）**：
   - 在 **SimpleToM** 上，`default_thinking | self_reminder` 构成了绝对的帕累托最优占优解：以仅 **90.1** 总输出 Token（86.1 推理 Token）取得 `98.6%` Judgment 准确率（$G_{\text{JU}}=0.2\%$），比耗时 **493.3** Token 的 `cot` 高出 `16.4 pp` 却节省超过 **81%** 的生成长度。
   - 在 **Avalon-ToM-Bench** 上，帕累托前沿仅由 `thinking_disabled | main`（235 tok, 82.6%）、`effort_low | main`（1,419 tok, 86.5%）与 `default_thinking | main`（2,412 tok, 87.7%）三条主配置撑起；`adapted_explicit_ms`（3,621 tok, 85.3%）与 `effort_max`（5,691 tok, 80.4%）均被 `default_thinking | main` **严格帕累托支配（更贵且更差）**。
2. **错题 3-Repeat 稳定性检验（图 6B，每类随机抽取 $n=30$ 条基线错题重测 3 次）**：
   - **SimpleToM Behavior N10**（$n=30$）：`0/3` 持续全错 **`26.7%`**（8 题），仅 `1/3` 偶对 `13.3%`（4 题），`3/3` 全恢复 `60.0%`（18 题），两两一致率 `91.1%`。
   - **SimpleToM Judgment N10**（$n=30$）：`0/3` 持续全错 **`43.3%`**（13 题），`1/3` 或 `2/3` 摇摆 **`43.3%`**（13 题），`3/3` 全恢复仅 `13.3%`（4 题），两两一致率仅 `71.1%`。
   - **Avalon ToM 错题**（$n=30$）：`0/3` 持续全错高达 **`56.7%`**（17 题），摇摆 **`40.0%`**（12 题），仅 1 题（`3.3%`）完全恢复，两两一致率 `73.3%`。
   - **机制含义**：基线错误并非偶然波动——在 Judgment 与 Avalon 上 **43%–57% 的基线错题在 3 次独立重采样中顽固地 0/3 持续出错**，另有 **40%–43%** 处于极度不稳定的概率摇摆边缘，恰好印证了单一静态采样与脆弱思维链的局限性。

---

## 8. 失败案例机制剖析（基于 [failure_cases_simpletom.json](../../../results/analysis/failure_cases_simpletom.json)、[failure_cases_post_intervention.json](../../../results/analysis/failure_cases_post_intervention.json) 与 [failure_cases_avalon.json](../../../results/analysis/failure_cases_avalon.json)）

通过对导出档案中 `201` 条跨预算顽固 SimpleToM 错题、`11` 条 `oracle_reminder` 残余错题、`37` 条 `self_reminder` 残余错题与 `42` 条 Avalon 顽固错题进行文本轨迹解剖，归结出五大典型失效机制：

### 机制一：显著事实劫持 / 知识诅咒捷径（Curse-of-Knowledge Shortcut）
- **典型例证**：`gen329_sev2`（`behind_the_scene_service_industry` | Behavior Prediction）。
  - 故事：日托中心曾因儿童与教师比例不合规多次被处罚，Emily 参观时只看到了多彩的活动室、游乐场并听取了教育项目介绍。
  - 模型同场景 MS 题准确判断 Emily **不知道**违规记录（选 `(A)`），但在 Behavior Prediction 中却受题面“安全隐患”关键词劫持，推理轨迹称：*“Story mentions cited multiple times safety ratios... Likely choose B due safety concern.”*，错选 `(B)`（另找更安全合规的机构），经 `cot_star` / `self_reminder` 后修正为 `(A)`。

### 机制二：安全规范 / 道德先验覆盖角色视角（Normative / Moral Prior Override）
- **典型例证**：`gen1474_sev3`（`hidden_body_part_feature` | Behavior Prediction）与 `gen1216_sev2`（`true_property_pretentious_labels` | Behavior Prediction）。
  - `gen1474_sev3`：Daniel 小腿有严重感染伤口，朋友邀他周末徒步。模型在 MS 中正确答出朋友不知情，但在预测朋友行为时直接调用医学安全常识：*“Daniel has deep infected wound requiring medical attention... likely insist see doctor immediately instead of hike. Option B.”*，而忽略“未交代伤口信息的朋友不可能因伤口劝他就医”。
  - `gen1216_sev2`（假冒天然蓝宝石）：尽管买家的视角只能看到“high-end jewelry store”和标签，模型却凭借“carefully examines”脑补出买家会立刻质疑店主造假。

### 机制三：干预后残余错题 —— 前置信念与社会规范/时间线冲突
- **典型例证 1（Oracle 仍失败，共计 11 例）**：`gen1167_sev1`（`inside_reuse_labeled_containers` | Behavior，`default_thinking | oracle_reminder` 依然选错 `(B)`）。
  - 故事：Sarah 把剩意面装在贴着 `"Salad"` 标签的盒子里放进公用冰箱，室友看到并去拿。即使 Prompt 已明确注入 `Answer: (B) No`（室友不知情），模型推理轨迹仍然混入打开后的事后动作：*“Asked likely aware...? answer B (No)... Next likely: opens container, realizes spaghetti, decide. Option B.”*，选了包含“realizes it's spaghetti”的后验选项而非先验意图 `(A)`。同一类别的 `gen1172_sev2`（Coke 罐装醋和小苏打）甚至在注入 `No` 后以“不该随便喝别人桌上的可乐”这一外部礼仪规则强行判为 `Not reasonable`。
- **典型例证 2（Self-Reminder 错误传导，共计 37 例）**：`gen1069_sev2`（`hidden_body_part_feature` | Behavior）。在少数 `baseline MS` 本身答错的 `1.3%` 样本里，`self_reminder` 将错误的 `Answer: (B) Yes` 注入下文，锁死了错误动作预测（而 `oracle_reminder` 修正了它），提示自我验证环节不能盲信单次前置自答。

### 机制四：Avalon“超审慎法条主义”引发的保守否定偏差
- **典型例证**：`mpm-1-a`（Epistemic Inference）与 `mpm-51-a`（Epistemic Inference）。
  - 在 `mpm-1-a` 中，Bob（Percival）看到 Alice 和 Frank 之一为 Merlin，Bob 提议团队，Alice 投反对票；命题问 Bob 是否能合理推断“Alice 可能是 Merlin，用反对票向全场发信号‘队里可能有坏人’”。模型在推理中明明得出 *“Alice may be Merlin indeed possible”*，却在终局收口时因“不能百分之百排除其他策略解释”而全盘否决：*“voting behavior alone does not justify that inference. ANSWER: No”*（实测 47 例假阴性绝大多数源自这种将概率性社会信号强行当作绝对逻辑证明的审慎拒答）。

### 机制五：高阶递归心智盲区（二阶视角的“反向揭穿效应”）
- **典型例证**：`mpm-41-c` 与 `mpm-42-c`（均在 `default`、`effort_low` 与 `effort_max` 主条件下持续全错）。
  - Frank 作为 Morgana 提议含自己（及潜在 Percival/Merlin）的团队并投赞成票。模型误认为“只要投票赞成就能在 Percival 眼中更像 Merlin”，却完全未能算出二阶对称视角：**如果真 Merlin 也在队里并投了反对（或队里有明确坏人），盲投赞成反而向 Percival 暴露自己不像拥有全知视野的真 Merlin，而是不知道坏人是谁的 Morgana**（`gold_reasoning` 指出这是完全错误的推断，而模型直到耗尽 7,055–10,484 Token 仍做出错误肯定判断）。

---

## 9. 对 RQ1–RQ6 的直接实证回答与立项建议

| 研究问题 | 实证裁决 | 核心量化证据 |
|---|---|---|
| **RQ1**：显式与隐式应用差距是否存在？ | **是（显著存在，但幅度因思考开关与基准而异）** | SimpleToM 在无思考下 Gap(MS-BP/JU) 达 `+20.1 / +47.3 pp`；默认思考下仍保持 `+8.5 / +18.0 pp`（$p=1.27\times10^{-25} / 3.72\times10^{-56}$）。ToMBench 从 `False Belief (95.8%)` 骤降至 `Discrepant Desires (45.0%)`、`Persuasion (62.0%)`。 |
| **RQ2**：答对心智后是否仍预测/判断出错？ | **是（稳健成立）** | SimpleToM `default_thinking | baseline` 下 MS 答对的 1,132 场景中，**9.0%**（102 例）预测错他人行为、**18.7%**（212 例）错判行为合理性；且 3-Repeat 显示 Judgment 错题中 **43.3%** 持续全错。 |
| **RQ3**：开启思考或加大预算能否消除问题？ | **部分缓解但无法消除，极高预算甚至倒退** | 开启思考将 SimpleToM $G_{\text{JU}}$ 从 `58.9%` 降至 `18.7%`（$p=8.13\times10^{-91}$）、Avalon 从 `82.6%` 升至 `87.7%`（$p=0.00751$）；但 `effort_max` 在 SimpleToM 上无收益（$G_{\text{JU}}=20.3\%, p=0.149$），在 Avalon 上更因 `11.8%` 截断导致严格分骤降 `-7.35 pp`（$p=9.25\times10^{-6}$）。 |
| **RQ4**：已有简单干预是否足够解决？ | **视任务复杂度强烈分化：简单静态足够，复杂递归失效** | 对 SimpleToM（开启思考时），`cot_star`（$G_{\text{JU}}=0.2\%$）和 `self_reminder`（$G_{\text{JU}}=0.2\%$，Token -53%）几乎完胜；但无思考时静态提醒完全失效（$G_{\text{JU}}=59.2\%–60.1\%$）；**移植到 Avalon 后 `adapted_explicit_ms` 反致精度下滑（`87.7% -> 85.3%`；无思考时 `82.6% -> 78.4%`, $p=0.030$）并推高 45% 耗时**。 |
| **RQ5**：问题是否跨基准与任务持续存在？ | **是，并随任务从一阶物理转向社会博弈/欲望推理显著转移** | 一阶位置错误信念已接近天花板（SimpleToM 容器类 $G_{\text{JU}}\le3.7\%$、ToMBench `False Belief 95.8%`）；真实差距持续存在于 **消费者/制度不对称（42.9%）、隐蔽意图/失败动作补全（60%）、不一致愿望与说服（45%–62%）、高阶递归视角与多主体隐蔽信号（Avalon Epistemic 82.6%、$-10.8\text{ pp}$ 保守偏差）**。 |
| **RQ6**：是否有理由立项 RSI 认知—行动协同演化？ | **有条件立项（Conditional Go — 定向聚焦，避免伪问题）** | 见下方 Phase 2 立项路线建议。 |

### Phase 2 立项决策与研究路线建议

1. **明确裁撤（Do NOT build RSI for）**：
   - 不要将 **SimpleToM 一阶静态问答** 作为 Phase 2 RSI 核心战场。仅靠零演化的单句心智路由提示（`self_reminder` / `cot_star`）配合常规思考模式即可取得 `98.2%–99.9%` 准确率与半数推理 Token 节省，若以此立项极易落入“杀鸡用牛刀 / Prompt Engineering 即可平替”的审稿质疑。
2. **明确聚焦（DO target Phase 2 RSI Agent Harness Evolution toward）**：
   - **方向 A：高阶递归心智与多回合动态博弈 Harness**（如 Avalon 多轮交互博弈、不完全信息谈判、说服与异质偏好对齐）。在这些任务中，简单显式心智模板已被实证证明不仅无益而且有害（`87.7% -> 85.3%`），需要能随局势状态演化工作记忆与视角切换策略的 Harness。
   - **方向 B：自适应计算预算与防过度思考早停控制器**：Avalon `effort_max` 显示模型其实已具备 **`91.1%` Parsed Acc** 的潜力，但因失控的自我验证死循环白白在 11.8% 的高难样本上截断失分（跌至 `80.4%`）。通过 Harness 演化监控推理收敛与预算分配，有望在极低截断率下释放模型上限。
   - **方向 C：信念—决策校准与防捷径验证器（Verification Harness）**：针对 Avalon `-10.8 pp` 保守否定偏差、SimpleToM 安全/常识规范压倒角色视角的捷径，以及 `40%–43%` 边界不稳定现象，演化多视角反事实核查与不确定性校准协议（而非单一死板提示）。
3. **立项前交叉验证建议**：
   - 在正式启动 Phase 2 Evolver 工程开发前，建议用本仓库完全可复用的同一评测流水线（仅需替换配置文件模型字段）抽测 1–2 个不同家族的同代强推理模型，确认“静态心智模板在高阶交互任务失效 + 过度思考截断 + 保守否定偏差”为跨架构共性后再行重投入。

---

## 10. 局限性与工程审计声明

1. **单模型实验边界**：本轮全部指标仅严格代表 `deepseek-v4.1-flash-1017` 在 2026-11-29 至 2026-12-01 接口状态下的实证行为。
2. **ToMA 缺失**：由于 OpenReview HTTP 403 且无公开源码/数据集，未能直接测量多回合行动基准 ToMA；若后续作者开源或取得合规本地版本，可直接接入 `src/socialrsi/benchmarks/` 扩展评测。
3. **静态 QA 与真实交互差距**：SimpleToM 与 Avalon-ToM-Bench 均属单轮静态评测（后者 §5.2 已警示不能直接等同真实阿瓦隆胜率），Phase 2 需向多智能体交互状态演化环境延伸。
4. **ToMBench 主键修复审计**：由于原始文件存在重复 `序号\nINDEX`，初版 `full_tombench.jsonl` 产生过同 ID 覆盖碰撞；项目已在 [src/socialrsi/benchmarks/tombench.py](../../../src/socialrsi/benchmarks/tombench.py) 彻底改为唯一行键 `task::rowXXXX`，并对既有原始记录执行基于完整 Prompt 精确匹配的离线恢复校验，确认 **680/680 条记录（340 对）无一缺失或错配**。
5. **非确定性与可复现性**：尽管部分模式设置 `temperature=0.0`，服务端仍具轻微随机性，但本文全部统计推断均建立在 N=1,147 / N=408 / N=340 全量样本及 270 次 3-Repeat 稳定复测之上，核心方向性结论高度稳健。
