# Experiments Catalog (By Research Function)

Functional index of all SocialExec experiments. Shared implementations live under `src/socialrsi/` and versioned assets under `resources/`; historical phase numbers are preserved only for traceability, migration mapping, and read-only historical run resolution. Existing local run directories remain in place.

## CLI Usage

```powershell
python -m socialrsi list
python -m socialrsi info workspace/social_interaction
python -m socialrsi info workspace/active_workspace
python -m socialrsi active-workspace preview
python -m socialrsi active-workspace check
python -m socialrsi active-workspace smoke
python -m socialrsi preview --experiment preliminary/static
python -m socialrsi preview --experiment preliminary/interactive
python -m socialrsi preview --experiment preliminary/tool_access
python -m socialrsi preview --experiment preliminary/memory
python -m socialrsi preview --stage social60 --arms base skill notes exec --seeds 1 2
python -m socialrsi summary --social60 p17_next408_v1 p17_social60_s12_v1
```

## Mapping From Legacy Phases

| Legacy Phase | Experiment Path | Status | Classification | Scope |
|---|---|---|---|---|
| 1 | [preliminary/static](preliminary/static/README.md) | `runnable` | `active_implementation` | Static Social Cognition vs. Behavior (SimpleToM, ToMBench, Avalon) |
| 2 | [preliminary/interactive](preliminary/interactive/README.md) | `runnable` | `active_implementation` | Interactive Multi-Turn Games & Negotiation Plan-Action Gap |
| 3 | [preliminary/tool_access](preliminary/tool_access/README.md) | `runnable` | `active_implementation` | Isolated Docker Bash & Tool Availability Baseline |
| 4 | [preliminary/memory](preliminary/memory/README.md) | `runnable` | `active_implementation` | Fixed Tool & Automatic Memory Injection Baseline |
| 5 | [diagnostics/failure_modes](diagnostics/failure_modes/README.md) | `archived_readable` | `archived_readonly` | Failure Taxonomy, Decision-Point Replay & Static Controls |
| 6, 7 | [grounding/evidence_solver](grounding/evidence_solver/README.md) | `archived_readable` | `shared_capability` | Source Binding, Candidate Extraction, Formalization & Rule Solver |
| 8 | [screening/agentworld](screening/agentworld/README.md) | `archived_readable` | `archived_readonly` | AgentWorld Calibration & Early-Stop Screening |
| 9 | [screening/sotopia_tom](screening/sotopia_tom/README.md) | `archived_readable` | `archived_readonly` | Sotopia-ToM Signal Audit & Early-Stop Screening |
| 10 | [transfer/conflict](transfer/conflict/README.md) | `archived_readable` | `compat_entrypoint` | Universal SKILL Backtest on CI Conflict Negotiation |
| 11 | [transfer/takeover](transfer/takeover/README.md) | `archived_readable` | `archived_readonly` | CI Takeover Opportunity, Signoff & Repair Calibration |
| 12 | [decision/state_solver_guard](decision/state_solver_guard/README.md) | `archived_readable` | `archived_readonly` | State Ledger, Solver & Guard Stepwise Ablations |
| 13 | [workspace/persistence](workspace/persistence/README.md) | `archived_readable` | `compat_entrypoint` | Executable Workspace & Cross-Round Persistence (2x2) |
| 14 | [workspace/structured_tools](workspace/structured_tools/README.md) | `archived_readable` | `shared_capability` | Prebuilt Structured Capabilities (Ledger, Solver, Draft Checker, Simulator) |
| 15 | [diagnostics/feedback_replay](diagnostics/feedback_replay/README.md) | `archived_readable` | `archived_readonly` | Consequence Feedback, Blind Rescore & Action-Change Audit (Dev Set) |
| 16 | [workspace/tool_interfaces](workspace/tool_interfaces/README.md) | `archived_readable` | `compat_entrypoint` | Native Tools vs. CodeAct Library & Thinking Budget Controls |
| 17 | [workspace/social_interaction](workspace/social_interaction/README.md) | `runnable` | `active_implementation` | CI Chat & Sandbox Private Workspace, Mirror/Publish & SKILL Ablations |
| — | [workspace/fixed_opening_v1](workspace/fixed_opening_v1/README.md) | `runnable` | `active_implementation` | Study A: 33 Fixed Base Openings × 4 Controls (Skill, Reflection, Scratch, Notes) |
| — | [workspace/perspective_simulation_v1](workspace/perspective_simulation_v1/README.md) | `runnable` | `active_implementation` | Study B: 2×2 Same-Model Perspective Simulation vs Self-Review across Tool Call & Isolated Python (240 Episodes) |
| — | [workspace/hiddenbench](workspace/hiddenbench/README.md) | `runnable` | `active_implementation` | HiddenBench group voting with a single treated seat and matched openings |
| — | [workspace/ncp_exploretom](workspace/ncp_exploretom/README.md) | `runnable` | `active_implementation` | NCP-ExploreToM non-conversational planning Theory of Mind (action track, 60 screen tasks × 4 arms) |
| — | [workspace/avalon](workspace/avalon/README.md) | `runnable` | `active_implementation` | AvalonBench 5-player no-discussion single Servant live play (60 screen openings × 4 arms) |
