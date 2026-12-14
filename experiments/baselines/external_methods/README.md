# External Baselines (`baselines/external_methods`)

Implements the Chapter 5 external comparison methods from `docs/reports/socialexec-report-1.md` on top of the scenario-agnostic `ScenarioTurnAdapter` + `TurnMethod` protocol:

- `self_refine`: NeurIPS 2023 `Generate -> Feedback -> Refine` within each turn (no Python, no cross-turn memory).
- `codeact`: ICML 2024 CodeAct (Route A) using an ephemeral per-turn isolated Docker Python REPL (`DockerCodeActSession`) bridged to `ScenarioTurnAdapter` actions.
- `voi_text`: ACL 2026 Value of Information with LLM-estimated information value.
- `voi_exec`: ACL 2026 Value of Information with LLM elicitation + deterministic Bayesian VoI computation in isolated Docker Python.

Universal `SKILL_UNIVERSAL.md` is **disabled by default** (`--use-skill` enables it for ablation runs). Both CI Chat and CI Sandbox scenarios execute through the shared multithreaded `runtime.controller.execute_batch` and `RuntimeMonitor`.

## Commands

```powershell
.venv\Scripts\python.exe -m socialrsi baselines preview --stage social60 --seeds 0
.venv\Scripts\python.exe -m socialrsi baselines smoke
.venv\Scripts\python.exe -m socialrsi baselines run --stage social60 --seeds 0 1 2 --run-id ext_social60_v1 --max-balance-drop 10
.venv\Scripts\python.exe -m socialrsi baselines summary --run-id ext_social60_v1
```
