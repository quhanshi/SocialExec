# External Baselines & Unified 8-Arm Comparison (`baselines/external_methods`)

Implements the Chapter 5 external comparison methods from `docs/reports/socialexec-report-1.md` on top of the scenario-agnostic `ScenarioTurnAdapter` + `TurnMethod` protocol, alongside internal reference arms (`base`, `skill`, `notes`, `exec`) under **one unified strict budget protocol** (`strict_tool_v2`) and optional **frozen Base opening replay** (`--fixed-openings`).

## Arm Matrix

| Arm | Category | Universal SKILL | Cross-Turn Workspace | Python Sandbox | Turn Loop & Budget |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `base` | Reference | No | None | None | Native CI under unified `strict_tool_v2` |
| `skill` | Reference | Yes | None | None | Native CI under unified `strict_tool_v2` |
| `notes` | Reference | Yes | `private_list/read/write` | None | `DualWorkspace` under unified `strict_tool_v2` |
| `exec` | Reference | Yes | `private_list/read/write` (+ sync/publish in sandbox) | `private_run_python` | `DualWorkspace` under unified `strict_tool_v2` |
| `self_refine` | External | Off by default (`--use-skill` opt-in) | None | None | `SelfRefineMethod` (`Generate -> Feedback -> Refine`, `self_refine_v2`) |
| `codeact` | External | Off by default (`--use-skill` opt-in) | None (turn-local REPL only) | Per-turn `DockerCodeActSession` | `CodeActMethod` (`codeact_v2`, Route A) |
| `voi_text` | External | Off by default (`--use-skill` opt-in) | None | None | `VoIMethod(backend="text")` (`voi_v2`) |
| `voi_exec` | External | Off by default (`--use-skill` opt-in) | None | Ephemeral `execute_oneshot` Bayes solver | `VoIMethod(backend="exec")` (`voi_v2`) |

### Unified Strict Budget Ceilings

- **CI Chat (`DEFAULT_CHAT_POLICY`, `strict_tool_v2`)**: `max_private_steps_per_turn=6`, `max_model_calls_per_turn=6`, `max_tool_calls_per_turn=12`, `max_subcalls_per_turn=2`, `max_tokens_per_call=4096`, `max_total_tokens_per_turn=65536`, `reserve_public_closing=True`.
- **CI Sandbox (`DEFAULT_SANDBOX_POLICY`, `strict_tool_v2`)**: `max_private_steps_per_turn=12`, `max_model_calls_per_turn=14`, `max_tool_calls_per_turn=24`, `max_subcalls_per_turn=4`, `max_tokens_per_call=4096`, `max_total_tokens_per_turn=131072`, `reserve_public_closing=True`.

## Commands

### 1. Zero-Cost Verification (`smoke`, `preview`, `check-openings`)

```powershell
uv run --no-sync python -X utf8 -m socialrsi baselines smoke
uv run --no-sync python -X utf8 -m socialrsi baselines preview --stage social60 --environment chat --fixed-openings --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings --stage social60 --environment chat --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0
```

### 2. Small Pilot Run (Chat, 3 scenarios x 1 seed)

```powershell
uv run --no-sync python -X utf8 -m socialrsi baselines run --stage all --environment chat --fixed-openings --arms base notes self_refine codeact voi_text voi_exec --limit-per-dimension 1 --seeds 0 --run-id pilot_ext_v1 --max-balance-drop 2
```

### 3. Formal Full Runs (`social60` Chat w/ Fixed Openings + `social60` Sandbox)

```powershell
# Pure Chat (57 scenarios x 3 seeds x 8 arms = 1,368 episodes, unified frozen Base openings)
uv run --no-sync python -X utf8 -m socialrsi baselines preview --stage social60 --environment chat --fixed-openings --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings --stage social60 --environment chat --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2
uv run --no-sync python -X utf8 -m socialrsi baselines run --stage social60 --environment chat --fixed-openings --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2 --run-id formal_chat_8arms_v1 --max-balance-drop 25

# Native Sandbox (3 scenarios x 3 seeds x 8 arms = 72 episodes, live environment)
uv run --no-sync python -X utf8 -m socialrsi baselines preview --stage social60 --environment sandbox --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2
uv run --no-sync python -X utf8 -m socialrsi baselines run --stage social60 --environment sandbox --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2 --run-id formal_sandbox_8arms_v1 --max-balance-drop 10

# Offline Summary (reports vs_base, vs_skill, vs_notes, vs_exec)
uv run --no-sync python -X utf8 -m socialrsi baselines summary --run-id formal_chat_8arms_v1
```
