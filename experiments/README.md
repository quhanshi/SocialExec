# Experiments Catalog (By Research Function)

Functional index of all SocialExec experiments per [docs/research/refactor.md](../docs/research/refactor.md). Shared implementations live under `src/socialrsi/`; historical phase numbers are preserved only for traceability, migration mapping, and read-only historical run resolution. Existing local run directories remain in place.

## CLI Usage

```powershell
python -m socialrsi list
python -m socialrsi info workspace/social_interaction
python -m socialrsi preview --stage social60 --arms base skill notes exec --seeds 1 2
python -m socialrsi summary phase17/runs/p17_social60_s12_v1
```

## Mapping From Legacy Phases

| Legacy Phase | Experiment Path | Status | Scope |
|---|---|---|---|
| 1 | [preliminary/static](preliminary/static/README.md) | `runnable` | Static Social Cognition vs. Behavior (SimpleToM, ToMBench, Avalon) |
| 2 | [preliminary/interactive](preliminary/interactive/README.md) | `runnable` | Interactive Multi-Turn Games & Negotiation Plan-Action Gap |
| 3 | [preliminary/tool_access](preliminary/tool_access/README.md) | `archived_readable` | Isolated Docker Bash & Tool Availability Baseline |
| 4 | [preliminary/memory](preliminary/memory/README.md) | `archived_readable` | Fixed Tool & Automatic Memory Injection Baseline |
| 5 | [diagnostics/failure_modes](diagnostics/failure_modes/README.md) | `archived_readable` | Failure Taxonomy, Decision-Point Replay & Static Controls |
| 6, 7 | [grounding/evidence_solver](grounding/evidence_solver/README.md) | `archived_readable` | Source Binding, Candidate Extraction, Formalization & Rule Solver |
| 8 | [screening/agentworld](screening/agentworld/README.md) | `archived_readable` | AgentWorld Calibration & Early-Stop Screening |
| 9 | [screening/sotopia_tom](screening/sotopia_tom/README.md) | `archived_readable` | Sotopia-ToM Signal Audit & Early-Stop Screening |
| 10 | [transfer/conflict](transfer/conflict/README.md) | `archived_readable` | Universal SKILL Backtest on CI Conflict Negotiation |
| 11 | [transfer/takeover](transfer/takeover/README.md) | `archived_readable` | CI Takeover Opportunity, Signoff & Repair Calibration |
| 12 | [decision/state_solver_guard](decision/state_solver_guard/README.md) | `archived_readable` | State Ledger, Solver & Guard Stepwise Ablations |
| 13 | [workspace/persistence](workspace/persistence/README.md) | `archived_readable` | Executable Workspace & Cross-Round Persistence (2x2) |
| 14 | [workspace/structured_tools](workspace/structured_tools/README.md) | `archived_readable` | Prebuilt Structured Capabilities (Ledger, Solver, Draft Checker, Simulator) |
| 15 | [diagnostics/feedback_replay](diagnostics/feedback_replay/README.md) | `archived_readable` | Consequence Feedback, Blind Rescore & Action-Change Audit (Dev Set) |
| 16 | [workspace/tool_interfaces](workspace/tool_interfaces/README.md) | `archived_readable` | Native Tools vs. CodeAct Library & Thinking Budget Controls |
| 17 | [workspace/social_interaction](workspace/social_interaction/README.md) | `runnable` | CI Chat & Sandbox Private Workspace, Mirror/Publish & SKILL Ablations |
