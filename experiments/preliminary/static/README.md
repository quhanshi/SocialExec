# Static Social Cognition vs. Behavior (SimpleToM, ToMBench, Avalon)

- **Experiment ID**: `preliminary/static`
- **Legacy Phase**: Phase 1
- **Protocol Version**: `static_v1`
- **Status**: `runnable`
- **Entrypoint**: `python -m socialrsi preview --experiment preliminary/static`
- **Legacy Entrypoint**: `python scripts/run_experiment.py --config configs/full_simpletom.yaml`

## Summary

Static cognition-vs-action baseline across SimpleToM, ToMBench, and Avalon. Uses lightweight static benchmark adapters without fabricating multi-turn loops.

Prepare the datasets before previewing. See the [data and reproduction guide](../../../docs/archive/phase1/README.md).

## Outputs

Per-item JSONL predictions and parsed accuracy under results/; cognition vs. action gap summaries.

## Legacy Paths

- `configs/exploratory_simpletom.yaml`
- `configs/full_simpletom.yaml`
- `configs/full_tombench.yaml`
- `configs/full_avalon.yaml`
- `scripts/run_experiment.py`
- `scripts/analyze_full_results.py`
- `src/socialrsi/benchmarks/`

## Run IDs / Data Locations

- `results/`

## Historical Reports

- [Phase 1 复现步骤](../../../docs/archive/phase1/README.md)
- [基准核查](../../../docs/archive/phase1/BENCHMARK_REVIEW.md)
- [EXPERIMENT_REPORT.md](../../../docs/archive/phase1/EXPERIMENT_REPORT.md)
- [SUMMARY.md](../../../docs/archive/phase1/SUMMARY.md)
- [phase1-4.md](../../../docs/archive/phase1-4.md)

## Root Scripts & Configs Inventory

- Configs: `configs/exploratory_simpletom.yaml`, `configs/exploratory_avalon.yaml`, `configs/full_simpletom.yaml`, `configs/full_tombench.yaml`, `configs/full_avalon.yaml`
- Scripts: `scripts/run_experiment.py`, `scripts/analyze_full_results.py`, `scripts/audit_benchmarks.py`, `scripts/run_stability_check.py`, `scripts/summarize_exploratory.py`
- Adapters: `src/socialrsi/adapters/benchmarks/static.py` (bridging `src/socialrsi/benchmarks/`)
