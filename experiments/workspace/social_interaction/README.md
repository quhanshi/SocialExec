# CI Chat & Sandbox Private Workspace, Mirror/Publish & SKILL Ablations

- **Experiment ID**: `workspace/social_interaction`
- **Legacy Phase**: Phase 17
- **Protocol Version**: `ci_dual_workspace_v17`
- **Status**: `runnable`
- **Entrypoint**: `python -m socialrsi preview --stage social60 --arms base skill notes exec --seeds 1 2`
- **Legacy Entrypoint**: `python phase17/scripts/run_phase17.py preview --stage social60 --arms base skill notes exec --seeds 1 2`

## Summary

Active flagship experiment comparing Base, Skill, Notes, Mirror, and Exec (with no-SKILL ablations) across CI chat and sandbox dimensions.

## Outputs

Frozen 1,266 valid episode records across 4 batches (228 initiative, 150 whistleblowing, 408 next408, 480 social60 s12), transcripts, and private traces.

## Legacy Paths

- `phase17/`
- `src/socialrsi/phase17/`
- `phase17/scripts/run_phase17.py`

## Run IDs / Data Locations

- `p17_initiative12_workspace_v2`
- `p17_wb6_skill150_v1`
- `p17_next408_v1`
- `p17_social60_s12_v1`

## Historical Reports

- `docs/research/README.md`
- `docs/research/workspace.md`
- `docs/research/behavior.md`
- `docs/research/social60.csv`
- `docs/research/ablations.csv`
- `phase17/README.md`
