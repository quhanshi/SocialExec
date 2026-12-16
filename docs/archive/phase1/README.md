# Phase 1 静态心智基准复现

[摘要](SUMMARY.md) · [实证报告](EXPERIMENT_REPORT.md) · [基准核查](BENCHMARK_REVIEW.md) · [统计摘要](../../../results/analysis/FULL_ANALYSIS_DIGEST.md) · [实验入口](../../../experiments/preliminary/static/README.md)

这批实验使用 `deepseek-v4.1-flash-1017`。静态 Avalon-ToM-Bench 与后来的[五人 AvalonBench 实盘](../../../experiments/workspace/avalon/README.md)使用不同题目与评分方式。

从[仓库根目录](../../../README.md)配置 Python 3.12 和 uv。原始数据、论文、模型回复及 API 凭据需自行准备。按[数据清单](../../../data/MANIFEST.json)核对上游版本和文件校验值。SimpleToM 与 ToMBench 用下方脚本下载，Avalon-ToM-Bench 的数据放在 `external/Avalon-ToM-Bench/data/`。基准审计涉及的论文可用 `scripts/download_papers.py` 下载到 `references/`。

## 数据准备与本地审计

[基准审计](../../../results/probes/benchmark_audit.md) · [接口记录](../../../results/probes/api_probe_summary.md) · [探索批结果](../../../results/probes/exploratory_summary.md)

```powershell
uv run --no-sync python scripts/download_tombench.py
uv run --no-sync python scripts/download_data.py
uv run --no-sync python scripts/audit_benchmarks.py
```

## 付费复现

先配置根目录 `llm.toml`。以下探测、冒烟、采样和正式运行都会调用模型，`--dry-run` 仅估算规模。全量实验涉及数万次调用。

### API 探测与冒烟

```powershell
uv run --no-sync python scripts/probe_api.py
uv run --no-sync python scripts/run_experiment.py --smoke --resume
```

### 探索性实验与规模估算

```powershell
uv run --no-sync python scripts/run_experiment.py --config configs/exploratory_simpletom.yaml --dry-run
uv run --no-sync python scripts/run_experiment.py --config configs/exploratory_simpletom.yaml --resume
uv run --no-sync python scripts/run_experiment.py --config configs/exploratory_avalon.yaml --resume
uv run --no-sync python scripts/summarize_exploratory.py
```

### 全量实证评测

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

## 离线分析与图表重绘

需要先在 `results/raw/` 恢复对应的原始结果。

```powershell
uv run --no-sync python scripts/analyze_full_results.py
uv run --no-sync python scripts/generate_figures.py
```

执行完成后，将在 `results/analysis/` 输出全部统计 JSON/CSV、失败案例档案与 `FULL_ANALYSIS_DIGEST.md`，并在 `figures/` 生成 6 张 300 DPI 图表。
