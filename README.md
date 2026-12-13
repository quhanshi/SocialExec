# SocialExec

研究智能体如何在多轮社交任务中获取信息、更新判断并落实行动。广义私有工作区包括跨轮笔记、可执行计算和显式发布。当前研究能力与机制，暂缓 RSI。保留 `socialrsi` 导入名和旧阶段兼容入口。

- **按功能索引与实验入口**：[experiments/README.md](experiments/README.md) · [研究总览](docs/research/README.md) · [工作区证据与配对数据](docs/research/workspace.md) · [重构设计基线](docs/research/refactor.md) · [待验证实验](docs/research/plan.md)
- **核心架构模块（`src/socialrsi/`）**：
  - `core/`：最小场景、席位可见观测、动作、事件、预算与协议（零外部/基准/阶段依赖）
  - `workspace/`：局内私有文件存储、路径与归档校验、隔离 Docker Bash/Python 沙箱（不可用时失败关闭）
  - `runtime/`：共享传输、自适应调度、控制器、断点恢复、账本与余额预算（无 `phaseN` 反向依赖）
  - `adapters/models/` & `adapters/benchmarks/`：模型角色与响应清洗（DSML）、静态基准及 CI（chat/sandbox/镜像/发布桥）适配器
  - `capabilities/`：可复用的来源账本、约束求解器、草稿一致性检查与反事实推演（供原生工具与 CodeAct 共享）
  - `agents/` & `analysis/`：静态提示装配、私有工具发言循环、纯离线只读结果读取（含冲突检测）与行为归因
  - `experiments/` 与统一 CLI（`python -m socialrsi`）：覆盖 `list`、`info`、`preview`、`run`、`summary`、`smoke`、`status`、`usage`、`pause`、`balance`、`task`、`reprice`
- [研究边界](docs/research_focus.md) · [共享运行时](docs/runtime.md) · [当前 CI 运行说明](phase17/README.md)

```powershell
# 查看按功能组织的实验目录与历史阶段映射
python -m socialrsi list
python -m socialrsi info workspace/social_interaction

# 零费用预览计划与离线只读汇总（无需 API Key 或 Docker）
python -m socialrsi preview --stage social60 --arms base skill notes exec --seeds 1 2
python -m socialrsi summary --social60 p17_next408_v1 p17_social60_s12_v1
```

> 历史阶段目录（`phase2/`–`phase17/`）与本机未入库运行记录保持原位，旧入口通过单向兼容层继续工作。下文保留早期 Phase 1 复现说明，研究优先级以总览与 [experiments/README.md](experiments/README.md) 为准。

---

## 历史复现说明 · Phase 1

本项目为面向多主体社会交互的 RSI（Recursive Self-Improvement）研究立项前 **Phase 1 实证验证工程**。所有实验统一评测用户指定模型 **`deepseek-v4.1-flash-1017`**（通过兼容 OpenAI Chat Completions 接口的 API 服务 `https://api.galaxywaveai.com/v1` 调用），旨在不修改权重、不构建复杂演化框架的前提下，通过严格复现公开 Benchmark 回答 **RQ1–RQ6**，判断后续是否具备基于 Agent Harness 演化缓解社会认知—行动脱节的立项依据。

## 核心结论速览

- **主要报告与结论文档**：
  - 执行摘要：[SUMMARY.md](SUMMARY.md)
  - 完整实证实验报告（含 6 张高清图表与统计/案例剖析）：[EXPERIMENT_REPORT.md](EXPERIMENT_REPORT.md)
  - Benchmark 一手核查报告：[BENCHMARK_REVIEW.md](BENCHMARK_REVIEW.md)
  - 全量统计摘要表：[results/analysis/FULL_ANALYSIS_DIGEST.md](results/analysis/FULL_ANALYSIS_DIGEST.md)
  - 探针与审计记录：[results/probes/benchmark_audit.md](results/probes/benchmark_audit.md)、[results/probes/api_probe_summary.md](results/probes/api_probe_summary.md)、[results/probes/exploratory_summary.md](results/probes/exploratory_summary.md)
- **核心判断**：**有条件立项（Conditional Go — Scoped & Redirected）**。一阶静态场景（`SimpleToM`）经由“思考开启 + 一行结构化提醒（`self_reminder` / `cot_star`）”即可收敛至 `98.2%–99.9%`（几乎消除脱节且推理 Token 降低 `53%`）；真正值得投入 Phase 2 RSI Harness 演化的是 **高阶递归博弈（`Avalon-ToM-Bench` 中静态 `adapted_explicit_ms` 反致降分）、愿望/说服推理（`ToMBench` 中 `Discrepant Desires` `45.0%`、`Persuasion Story Task` `62.0%`）、自适应推理预算控制（`effort_max` 截断率达 `11.8%`），以及 `-10.8 pp` 保守否定偏差与 `40%–43%` 决策边界不稳定性**。

---

## 工作区目录结构

```text
SocialRSI/
├── README.md                         # 本工程说明与全流程复现指南
├── BENCHMARK_REVIEW.md               # Benchmark 原始论文/仓库/数据核查报告
├── EXPERIMENT_REPORT.md              # Phase 1 完整实证研究报告
├── SUMMARY.md                        # 管理层/立项评审执行摘要
├── pyproject.toml                    # Python 3.12 + uv 依赖清单
├── uv.lock                           # 锁定的可复现依赖树
├── .gitignore                        # 忽略 llm.toml、.venv/、.cache/ 等敏感或大体积目录
├── configs/                          # YAML 实验配置文件
│   ├── exploratory_simpletom.yaml    # SimpleToM N=100 探索批（含 effort_low/sysp_star 等）
│   ├── exploratory_avalon.yaml       # Avalon Rules=34 + ToM=100 探索批
│   ├── full_simpletom.yaml           # SimpleToM 全量 N=1,147 实验（26,381 calls）
│   ├── full_avalon.yaml              # Avalon 全量 Rules=34 + ToM=408 实验（3,400 calls）
│   └── full_tombench.yaml            # ToMBench 英文核心子集 N=340 实验（680 calls）
├── src/socialrsi/                    # 核心评测 Harness 源码
│   ├── env.py                        # 工作区缓存隔离环境变量 & llm.toml 凭据读取
│   ├── config.py                     # YAML 实验配置模型（Condition / BenchmarkSpec）
│   ├── llm_client.py                 # 异步 OpenAI 客户端（限流/重试/思考参数/Token 解析）
│   ├── storage.py                    # 线程安全只追加 JSONL 存储 & 幂等断点续跑键
│   ├── runner.py                     # 并发实验调度器、自提醒依赖注入与干跑预算估算
│   ├── metrics.py                    # 严格准确率、Wilson CI、簇自助法 CI、条件 Gap G、McNemar
│   └── benchmarks/
│       ├── base.py                   # Benchmark 统一抽象与二选一/布尔/四选一解析器
│       ├── simpletom.py              # SimpleToM 适配器（baseline/cot/cot_star/sysp_star/self&oracle）
│       ├── avalon.py                 # Avalon-ToM-Bench 适配器（main/abl_gt_strip/adapted_explicit_ms）
│       └── tombench.py               # ToMBench 适配器（唯一 row ID 修复 & 显式 parse_fail）
├── scripts/                          # 数据获取、探针、评测、分析与绘图脚本
│   ├── download_data.py              # 从 HuggingFace 下载 allenai/SimpleToM 并生成 MANIFEST
│   ├── download_tombench.py          # 下载并解压 zhchen18/ToMBench 仓库
│   ├── download_papers.py            # 下载原始研究论文 PDF 至 references/
│   ├── audit_benchmarks.py           # 核查数据对齐、类别平衡、交叉重叠并生成审计报告
│   ├── probe_api.py                  # 接口能力探测（thinking/reasoning_effort/temp/json/并发）
│   ├── run_experiment.py             # 统一实验运行入口（支持 --smoke / --config / --dry-run / --resume）
│   ├── run_stability_check.py        # 针对 baseline 错题的 3-repeat 稳定性重采样测试（270 calls）
│   ├── summarize_exploratory.py      # 冒烟与探索批汇总脚本
│   ├── analyze_full_results.py       # 全量离线统计检验、CSV/JSON 导出与失败案例档案提取
│   └── generate_figures.py           # 生成 6 张 300 DPI 发表级图表（PNG）
├── tests/                            # 自动化单元测试（14/14 passed）
│   ├── test_loaders.py               # 数据配对对齐、Oracle 零泄漏、Avalon/ToMBench 加载测试
│   ├── test_parsers.py               # 响应解析边界测试
│   ├── test_metrics.py               # Wilson CI、条件 Gap G、common-MS 子集、McNemar 测试
│   └── test_storage_runner.py        # JSONL 断点续跑、重试与 self_reminder 依赖测试
├── data/                             # 已冻结的原始评测数据（SimpleToM + MANIFEST.json）
├── external/                         # 官方 Benchmark 源码仓库（SimpleToM / Avalon-ToM-Bench / ToMBench）
├── references/                       # 一手论文 PDF（2410.13648 / 2610.31060 / 2608.09638 / ToMBench）
├── results/
│   ├── probes/                       # 基准审计与 API 能力探测输出
│   ├── raw/                          # 全量可追溯 JSONL 原始请求与模型响应
│   └── analysis/                     # 离线统计 JSON/CSV、失败案例档案与 FULL_ANALYSIS_DIGEST.md
├── figures/                          # 6 张 300 DPI 可视化图表
│   ├── fig1_simpletom_reasoning_budget.png
│   ├── fig2_simpletom_interventions.png
│   ├── fig3_simpletom_scenarios_and_contingency.png
│   ├── fig4_avalon_2x2_and_budget.png
│   ├── fig5_cost_vs_performance.png
│   └── fig6_cross_benchmark_and_stability.png
├── .venv/                            # 工作区隔离 Python 3.12 虚拟环境（gitignored）
└── .cache/                           # 工作区隔离 uv / HuggingFace / temp 缓存（gitignored）
```

---

## 环境配置与工作区隔离

### 1. Python 3.12 + `uv` 隔离配置

在 Windows PowerShell 环境中运行前，建议显式将所有缓存固定到当前工作区内的 `.cache/`，避免写入用户全局目录：

```powershell
$env:UV_CACHE_DIR = "d:\Work\5\SocialRSI\.cache\uv"
$env:HF_HOME = "d:\Work\5\SocialRSI\.cache\huggingface"
$env:HF_DATASETS_CACHE = "d:\Work\5\SocialRSI\.cache\huggingface\datasets"
$env:XDG_CACHE_HOME = "d:\Work\5\SocialRSI\.cache\xdg"
$env:TMP = "d:\Work\5\SocialRSI\.cache\tmp"
$env:TEMP = "d:\Work\5\SocialRSI\.cache\tmp"
```

同步依赖（锁文件见 `uv.lock`）：

```powershell
uv sync --python 3.12
```

> 说明：`src/socialrsi/env.py` 中的 `configure_workspace_env()` 在运行时亦会自动设置上述本地缓存目录及 `MPLCONFIGDIR`、`TORCH_HOME`（均指向 `.cache/`）。

### 2. API 凭据管理

在仓库根目录创建本地 `llm.toml`（已被 Git 忽略）。不要提交真实凭据，也不要将其写入日志和报告。

```toml
[default]
base_url = "https://your-gateway.example/v1"
api_key = "YOUR_API_KEY"
model = "deepseek-v4.1-flash-1017"

[profiles.qwen]
model = "qwen4-max"
# base_url = "https://other-gateway.example/v1"
# api_key = "YOUR_QWEN_API_KEY"
```

环境变量 `SOCIALRSI_BASE_URL`、`SOCIALRSI_API_KEY`、`SOCIALRSI_MODEL` 可分别覆盖默认值。Phase 16 按被测模型的 ID 匹配 profile；profile 可覆盖地址和 Key，未填写时继承默认值。搭档和裁判继续使用默认网关。

---

## 本地论文与实验数据

论文 PDF、上游原始数据、完整模型响应、运行日志和 ZIP 交付包保存在本地。仓库保留实验报告引用的图表、汇总指标和数据清单。

- SimpleToM 和 ToMBench 数据分别通过下方的 `download_data.py` 和 `download_tombench.py` 获取。Avalon 数据从 `data/MANIFEST.json` 记录的官方仓库与版本取得，并放在 `external/Avalon-ToM-Bench/data/`。
- Phase 9 复现需要将 `yashwanthys/sotopia-tom` 的 `gold` 数据导出至 `phase9/data/sotopia_tom_raw/gold.jsonl`。论文可按需使用 `scripts/download_papers.py` 下载到 `references/`。
- 历史结果重算和审计需要将存档的原始记录放回对应目录，例如 `results/raw/`、`metrics/phase*/` 或 `phase*/runs/`。依赖历史存档的专项测试会在缺少存档时跳过。

## 完整实验复现命令

以下命令均在项目根目录 `d:\Work\5\SocialRSI` 下通过 `uv run --no-sync` 执行。

### 第一步：获取数据、运行测试和基准审计

```powershell
uv run --no-sync python scripts/download_tombench.py
uv run --no-sync python scripts/download_data.py
uv run --no-sync pytest -v
uv run --no-sync python scripts/audit_benchmarks.py
```

### 第二步：API 能力探测与端到端冒烟测试

```powershell
uv run --no-sync python scripts/probe_api.py
uv run --no-sync python scripts/run_experiment.py --smoke --resume
```

### 第三步：探索性实验与规模估算（Dry-Run + Run）

```powershell
uv run --no-sync python scripts/run_experiment.py --config configs/exploratory_simpletom.yaml --dry-run
uv run --no-sync python scripts/run_experiment.py --config configs/exploratory_simpletom.yaml --resume
uv run --no-sync python scripts/run_experiment.py --config configs/exploratory_avalon.yaml --resume
uv run --no-sync python scripts/summarize_exploratory.py
```

### 第四步：全量实证评测（均支持幂等断点续跑 `--resume`）

```powershell
# 1. Avalon-ToM-Bench 全量（Rules=34 + ToM=408，共 3,400 calls）
uv run --no-sync python scripts/run_experiment.py --config configs/full_avalon.yaml --resume

# 2. ToMBench 英文核心子集（N=340，2 种思考开关，共 680 calls）
uv run --no-sync python scripts/run_experiment.py --config configs/full_tombench.yaml --resume

# 3. SimpleToM 全量（N=1,147 配对场景，共 26,381 calls）
uv run --no-sync python scripts/run_experiment.py --config configs/full_simpletom.yaml --resume

# 4. 错题 3-Repeat 稳定性重采样检验（90 题 × 3 = 270 calls）
uv run --no-sync python scripts/run_stability_check.py
```

### 第五步：全量离线统计分析与图表重绘（零 API 成本）

```powershell
uv run --no-sync python scripts/analyze_full_results.py
uv run --no-sync python scripts/generate_figures.py
```

执行完成后，将在 `results/analysis/` 输出全部统计 JSON/CSV、失败案例档案与 `FULL_ANALYSIS_DIGEST.md`，并在 `figures/` 生成 6 张 300 DPI 图表。

---

## 工作区外部依赖与环境例外说明

按 Phase 1 工作区隔离要求，除本仓库内 `.venv/` 与 `.cache/` 外，以下外部环境与系统条件特此披露：
1. **基础 Python 3.12 解释器**：`.venv` 复用了宿主系统预先安装的 Python 3.12.13 解释器（符合任务“如果系统已经存在可用的 Python 3.12，可以直接复用”的规定），所有实验第三方包均严格安装于工作区 `.venv` 内，未修改系统 Python 包列表或用户全局环境变量。
2. **宿主代理配置**：实验期间宿主存在 SOCKS 代理环境变量，项目已显式引入 `httpx[socks]` 与 `socksio` 以保证 API 请求稳定可达。
3. **PowerShell 5.1 语法差异**：在 Windows PowerShell 5.1 中不支持 `&&` 链接符，建议分别运行上述命令或使用 `; if ($LASTEXITCODE -eq 0) { ... }`。
