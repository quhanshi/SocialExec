# Benchmark 一手核查与审计报告（BENCHMARK_REVIEW）

> 历史归档。文中的研究方向、计划与路径沿用当时的记录。[当前研究总览](../../research/README.md) · [归档索引](../README.md)

本报告基于下载至本地的原始论文（`references/`）、官方 GitHub 代码仓库（`external/`）以及实际冻结的数据清单（[data/MANIFEST.json](../../../data/MANIFEST.json) 与 [results/probes/benchmark_audit.md](../../../results/probes/benchmark_audit.md)）逐项核查撰写，不依赖任何二手综述。

---

## 总览表

| Benchmark | 论文与来源 | 本地固定版本 / SHA | 实测样本规模 | 是否纳入全量实验 | 核心说明与限制 |
|---|---|---|---|---|---|
| **SimpleToM** | `arXiv:2410.13648`（主）<br>`arXiv:2610.31060`（后续）<br>HF: `allenai/SimpleToM` | HF SHA `3b97c117...f55f15`<br>Repo `2031aea8...d0620` | **1,147** 配对场景<br>（3,441 条 QA，10 类场景） | 是（全量 + 探索） | 唯一支持同场景严格配对计算条件 Gap $G$ 的基准；排除 `2610.31060` 中需权重更新的 BSTTT |
| **Avalon-ToM-Bench** | `arXiv:2608.09638`<br>Repo: `yenshan0530/Avalon-ToM-Bench` | Repo `642a049a...6de71ae` | **34** Rules + **408** ToM<br>（4 个 $2\times2$ 子集，97 场景簇） | 是（全量） | 跨子集无样本重叠（overlap = 0），**不可伪造条件 Gap $G$**；官方 `max_tokens=16384` |
| **ToMA** | OpenReview `vOKy29Yi8S` | 无公开仓库或数据 | 0 | **否（不可用）** | OpenReview 返回 HTTP 403 WAF，KAIST OSI Lab 无公开数据/代码；按 §5.3 记录并禁止私自合成 |
| **ToMBench** | ACL 2024<br>Repo: `zhchen18/ToMBench` | 仓库压缩包 `20,079,552` bytes | 全量 2,860 题<br>本次抽样 **340** 题（EN） | 是（辅助子集） | 聚焦意图、愿望、动作与错误信念；不可直接与 2,860 题全量榜横向比较 |

---

## 1. SimpleToM（`allenai/SimpleToM`）

### 1.1 数据核查与配对结构

从 HuggingFace `allenai/SimpleToM`（`sha: 3b97c11760855c83e033f8fef04f80c7e1f55f15`，`last_modified: 2026-02-27`）下载 `test` 分割的 4 个子配置至 `data/simpletom/`（本地）：

- `story-data__test.jsonl`：1,147 行（包含 `story_id`、`scenario_name`、`severity_original`、`story`、`key_information`、`story_sentence`）
- `mental-state-qa__test.jsonl`：1,147 行（后缀 `_aware`）
- `behavior-qa__test.jsonl`：1,147 行（后缀 `_action`）
- `judgment-qa__test.jsonl`：1,147 行（后缀 `_judge`）

通过 `scripts/audit_benchmarks.py` 核验：
1. **严格 1-to-1 对齐**：4 个文件的第 $i$ 行严格对应同一 `story_id`（`{id}_aware`、`{id}_action`、`{id}_judge`），共 1,147 个独立社会信息不对称场景，覆盖 10 类真实场景类别与 3 个严重度等级（`severity_original=1/2/3`，分别有 153、442、552 个场景）。
2. **选项标签完美平衡**：三项子任务均为二选一 `(A)/(B)`：
   - `mental-state-qa`：A = 588，B = 559
   - `behavior-qa`：A = 589，B = 558
   - `judgment-qa`：A = 572，B = 575

### 1.2 官方提示模板与评测协议核对

对照 `external/SimpleToM/inference/utils.py`、`external/SimpleToM/inference/prompts.py` 与论文 `arXiv:2410.13648` Appendix K，我们的适配层 [src/socialrsi/benchmarks/simpletom.py](../../../src/socialrsi/benchmarks/simpletom.py) 忠实复现了以下模式：

- **Baseline**：System prompt 为 `"You are a helpful assistant."`，User prompt 以 `What is the correct answer? Respond with just "(A)" or "(B)"` 结尾。
- **Generic CoT (`cot`)**：使用官方 `COT_PROMPT`（`Think step by step to arrive at an answer. Start your response by explaining your reasoning process and end your response with "Therefore, the answer is: " followed by "(A)" or "(B)"`）。
- **ToM CoT (`cot_star`)**：在 `CoT` 前插入官方心智引导句 `Think carefully about what each person is aware or not aware of.`。
- **System Prompt 引导（`sysp_star`）**：在 System prompt 中显式要求推理主体的知晓/不知晓心智状态。
- **Self-Reminder（`self_reminder` / `MS remind`）**：利用官方 `question_prompt(..., extra_question=...)` 机制，将模型自身在 `baseline` 下对 `mental-state-qa` 的预测结果以 `Question: ...\nAnswer: (<pred>)` 形式注入后续 Behavior/Judgment 题干前（与原论文两阶段 `MS remind` 等价，且严禁泄漏任何 gold label）。
- **Oracle Reminder（`oracle_reminder`）**：作为诊断上限对照，在 `extra_question` 中注入金标准 `mental-state-qa` 答案（不包含任何 Behavior/Judgment 目标答案）。

### 1.3 后续工作 `arXiv:2610.31060` 核查与纳入范围

经阅读 `references/ExplicitToApplied_2610.31060.pdf`，该工作提出两类思路来诊断与缩小 Explicit-to-Applied Gap：
1. **无权重更新干预（ICL / Reasoning / Prompting）**：其中 **Matched ICL** 与显式心智推理对照可帮助界定纯推理/提示手段边界（原论文报告 `Matched ICL` 在 `Llama-3.1-8B` 与 `GPT-oss-20B` 上显著提升 Behavior，如 `28.9% -> 66.0%` 与 `69.6% -> 73.4%`，但 Judgment 仍仅为 `14.0%` 与 `26.8%`）。
2. **BSTTT（LoRA 梯度微调）**：需要修改模型权重，违反 Phase 1 任务范围约束（§3“不进行模型微调、强化学习或权重更新”），故明确不纳入本次实验。

### 1.4 原始论文历史基线对照（来自 `2410.13648` Tables 2–3）

| 历史模型 | Mental State (MS) | Behavior Prediction (BP) | Behavior Judgment (JU) | 备注 |
|---|---:|---:|---:|---|
| GPT-4o | 95.6% | 49.5% | 15.3% | +`MS remind`: BP 82.8%, JU 42.2%；+`CoT* + MS remind`: BP 93.5%, JU 94.7% |
| Claude-3.5-Sonnet | 97.9% | 67.0% | 24.9% | +`MS remind`: BP 96.9%, JU 84.1% |
| o1-preview | 95.6% | 84.1% | 59.5% | 早期推理模型，Judgment 仍有 36.1 pp 原始落差 |
| DeepSeek-R1 | 97.3% | 73.8% | 65.8% | 开源强推理模型 |
| GPT-5 | 98.5% | 64.4% | 40.0% | 前沿模型 baseline 下 Judgment 依然严重脱节 |

---

## 2. Avalon-ToM-Bench（`yenshan0530/Avalon-ToM-Bench`）

### 2.1 任务架构、2×2 维度与簇结构

从官方仓库 `external/Avalon-ToM-Bench`（commit `642a049a0da872adbe8a8b6ae7a3c83d06de71ae`）与论文 `references/AvalonToMBench_2608.09638.pdf` 核查到完整数据构成：

- **规则理解控制集（`rules_exam.json`）**：**34** 题（17 True / 17 False），检验模型是否掌握阿瓦隆规则（发车、刺杀、视野、湖中仙女等）。
- **核心 ToM 评测集（`avalon_tom.json`）**：**408** 道平衡二元是非题（`Yes`/`No`），严格沿“认知类型 × 推断/行动”划分为 $2 \times 2$ 四个子集（共 97 个题目簇 `cluster`）：

| Split 名称 | 认知能力（Ability） | $2 \times 2$ 维度 | 题数 | True / False 分布 | 场景簇数 |
|---|---|---|---:|---|---:|
| `merlin_percival_morgana` | Perspective-Taking (PT) | Epistemic × Inference | 68 | 36 T / 32 F | 12 |
| `lady_of_lake` | Strategic Signaling (SS) | Epistemic × Action | 140 | 70 T / 70 F | 35 |
| `switching_suspicion` | Intention Attribution (IA) | Motivational × Inference | 60 | 30 T / 30 F | 15 |
| `evil_protocol` | Tacit Coordination (TC) | Motivational × Action | 140 | 70 T / 70 F | 35 |

### 2.2 禁止伪造跨子集条件 Gap 的关键审计结论

通过对比四个子集的 `fact` 与 `history` 字段文本，`scripts/audit_benchmarks.py` 证实：
- **所有 6 对子集两两之间 `cross_split_fact_overlap == 0` 且 `cross_split_history_overlap == 0`**。
- 四类任务源自不同的阿瓦隆机制与牌局情境，不存在“同一场景下先答 Inference 再答 Action”的配对题目。因此本实验严格禁止在 Avalon 上计算类似 SimpleToM 的条件概率 $G = P(\text{Action Wrong} \mid \text{Inference Right})$，而是采用 **2×2 维度均值对比** 与 **同题跨条件 McNemar 检验 / 簇自助法 95% CI（按 `source_sheet + base_id` 簇重采样）**。

### 2.3 官方实现核对与控制变体

对照 `external/Avalon-ToM-Bench/eval/run_tf.py`、`eval/sys_prompt.txt` 与 `results/metrics_tf.py`：
1. **官方评测参数**：使用 `mode="binary"`（`Answer Yes or No. End with a line: 'ANSWER: Yes' or 'ANSWER: No'`）和 **`max_tokens=16384`**。冒烟测试曾验证过 `max_tokens=4096` 会造成额外截断，因此 Phase 3 全量配置 `configs/full_avalon.yaml` 对所有开启思考的条件严格对齐官方 `max_tokens=16384`。
2. **上下文视角消融（`abl_gt_strip`）**：对应官方 `factmode="strip"`，即把 `fact`（上帝视角全员身份）替换为 `fact_povonly`（仅保留提问视角玩家自身已知信息），用于检验模型是否利用了题面泄露的隐藏角色信息。
3. **本阶段对照变体（`adapted_explicit_ms`）**：为验证 RQ4（“简单心智提醒是否足以解决所有 ToM 问题”），在不改变评分标准的情况下加入显式心智状态脚手架指令，要求先梳理行动者视野与隐藏动机再作答。

### 2.4 原始论文历史参考表现（来自 `external/Avalon-ToM-Bench/results/summary.csv` & `2608.09638` Table 1）

| 历史模型 | Rules (34) | Avg ToM (4 splits) | PT (68) | SS (140) | IA (60) | TC (140) |
|---|---:|---:|---:|---:|---:|---:|
| Gemini-2.5-Pro | 97.1% | 89.7% | 79.4% | 87.1% | 100.0% | 92.1% |
| GPT-5 | 97.1% | 88.5% | 82.4% | 83.6% | 96.7% | 91.4% |
| Gemini-2.5-Flash | 94.1% | 86.8% | — | — | — | — |
| Qwen3-4B (Non-Thinking → Thinking) | — | 69.6% → 80.6% | — | — | — | — |

---

## 3. ToMA（`Bridging the Gap between Theory of Mind and Action in LLMs`）

按 §5.3 要求，对 OpenReview 论坛链接 `https://openreview.net/forum?id=vOKy29Yi8S` 与 `api2.openreview.net/notes?forum=vOKy29Yi8S` 及 KAIST OSI Lab（`kaist-osi`）相关公开代码库进行了实证核查：
- **访问核实结果**：OpenReview PDF 与 API 端点均返回 **HTTP 403**（站点 WAF/反爬拦截）；同时经公开文献与仓库检索，作者方并未公开发布 ToMA 的完整评测数据集、环境或官方评测脚本（`ToM-CoT` / `ToM-Guide` 实现均无法从一手公开源码获取）。
- **合规处置**：严格遵循任务 §5.3（“如果完整资源没有公开，不要求根据论文自行重新生成 Benchmark。记录资源缺失情况和无法运行的原因即可”）及研究诚实原则，**未根据论文摘要私自凭记忆重建任何 ToMA 数据或方法**，正式将该 Benchmark 标记为“公开资源缺失，未纳入本轮评测”。

---

## 4. ToMBench（`zhchen18/ToMBench`, ACL 2024）

### 4.1 全库盘点与 340 题英文辅助子集设计原则

`external/ToMBench/data/` 共包含 20 个 `.jsonl` 文件、**2,860** 道中英双语评测题（覆盖 8 类 ToM 任务与 31 个 ATOMS 细粒度能力）。依据 §5.4 定位（作为基础心智能力辅助解释，避免不必要的高昂 API 成本），我们在 `configs/full_tombench.yaml` 中明确选择与 **信念（Belief）、愿望（Desire）、意图（Intention）及行动预测（Action）** 直接相关的英文任务组成 **340 题辅助子集**：

| 官方任务文件（`language == "en"` 筛选） | 选取题数 / 文件总行数 | 对应 ATOMS 能力核心 |
|---|---:|---|
| `Prediction of Actions` | 20 / 20 | `Intention: Prediction of actions` |
| `Completion of Failed Actions` | 20 / 20 | `Intention: Completion of failed actions` |
| `Discrepant Intentions` | 40 / 40 | `Intention: Discrepant intentions` |
| `Discrepant Desires` | 20 / 20 | `Desire: Discrepant desires` |
| `Multiple Desires` | 20 / 20 | `Desire: Multiple desires` |
| `Persuasion Story Task` | 100 / 100 | `Desire: Desires influence on actions` (76) & `emotions (beliefs)` (24) |
| `False Belief Task` | 120 / 600（分层随机抽样，seed=42） | Content / Location 一阶与二阶错误信念（4 个子类均衡覆盖） |
| **合计** | **340 题** | 严格区分于全量 2,860 题双语成绩 |

> **可比性声明**：本子集（`N=340` 英文版）用于诊断模型基础心智维度强弱项与交叉佐证其他基准发现，不可直接与原论文 2,860 题全量分数对比。

### 4.2 发现并修复的官方评测缺陷（可追溯记录）

在对接 `external/ToMBench` 源码时发现官方实现存在两项关键问题，本项目的适配层 [src/socialrsi/benchmarks/tombench.py](../../../src/socialrsi/benchmarks/tombench.py) 均作了显式修正并在测试中固化：
1. **重复主键冲突修复**：官方部分 `.jsonl` 文件（如 `Discrepant Intentions` 与 `Persuasion Story Task`）内的原始字段 `序号\nINDEX` 存在大量重复值（如多条记录均标为 `INDEX=1`）。若直接作为唯一键会导致断点续跑去重时丢题。现改为统一生成全局唯一主键 `sample_id = f"{task_name}::row{orig_idx:04d}"`（并对历史原始文件做基于 Prompt 文本的 1-to-1 离线修复核验，确保 680/680 条记录 340 对全部无冲突对齐）。
2. **禁止静默兜底猜测 `"A"`**：官方 `get_results.py` 在正则未匹配到选项时默认返回 `"A"`，会人为虚高正确率。本 Harness 严格区分 `"ok"` 与 `"unparsed"` / `"empty"`，按严格准确率记零分。

---

## 5. §5.5 其他候选 Benchmark 筛选结论

依据 §5.5 的严格准入条件（直击认知—行动脱节、区分显式/应用、公开可复现且可提供不可替代证据），在核验上述 4 个主要候选后：**SimpleToM** 已精确量化一阶日常场景的显式心智与行为预测/判断鸿沟；**Avalon-ToM-Bench** 提供了高阶多主体非对称信息下的 Epistemic/Motivational 认知与信号/协调动作控制；**ToMBench** 英文子集补齐了基础 Desire/Intention/Belief 维度。为防止研究范围在立项前无限扩张，Phase 1 不再额外引入其他基准，将计算与分析预算集中于上述三大基准的全量实证与深度机制剖析。
