# External Baselines & Unified 8-Arm Comparison (`baselines/external_methods`)

Implements the Chapter 5 external comparison methods from `docs/reports/socialexec-report-1.md` on top of the scenario-agnostic `ScenarioTurnAdapter` + `TurnMethod` protocol, alongside internal reference arms (`base`, `skill`, `notes`, `exec`) under **one unified strict budget protocol** (`strict_tool_v2`) and optional **frozen Base opening replay** (`--fixed-openings`).

## Arm Matrix

| Arm | Category | Universal SKILL | Cross-Turn Workspace | Python Sandbox | Turn Loop & Budget |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `base` | Reference | No | None | None | Native CI under unified `strict_tool_v2` |
| `skill` | Reference | Yes | None | None | Native CI under unified `strict_tool_v2` |
| `notes` | Reference | Yes | `private_list/read/write` | None | `DualWorkspace` under unified `strict_tool_v2` |
| `exec` | Reference | Yes | `private_list/read/write` (+ sync/publish in sandbox) | `private_run_python` | `DualWorkspace` under unified `strict_tool_v2` |
| `self_refine` | External | Off by default (`--use-skill` opt-in) | None | None | `SelfRefineMethod` (`Generate -> Feedback -> Refine`, `self_refine_v2.1`) |
| `codeact` | External | Off by default (`--use-skill` opt-in) | None (turn-local REPL only) | Per-turn `DockerCodeActSession` | `CodeActMethod` (`codeact_v2.1`, Route A) |
| `voi_text` | External | Off by default (`--use-skill` opt-in) | None | None | `VoIMethod(backend="text")` (`voi_v2.2`) |
| `voi_exec` | External | Off by default (`--use-skill` opt-in) | None | Ephemeral `execute_oneshot` Bayes solver | `VoIMethod(backend="exec")` (`voi_v2.2`) |

### Unified Strict Budget Ceilings

- **CI Chat (`DEFAULT_CHAT_POLICY`, `strict_tool_v2`)**: `max_private_steps_per_turn=6`, `max_model_calls_per_turn=6`, `max_tool_calls_per_turn=12`, `max_subcalls_per_turn=2`, `max_tokens_per_call=8192`, `max_total_tokens_per_turn=65536`, `reserve_public_closing=True`.
- **CI Sandbox (`DEFAULT_SANDBOX_POLICY`, `strict_tool_v2`)**: `max_private_steps_per_turn=12`, `max_model_calls_per_turn=14`, `max_tool_calls_per_turn=24`, `max_subcalls_per_turn=4`, `max_tokens_per_call=8192`, `max_total_tokens_per_turn=131072`, `reserve_public_closing=True`.

## Commands

### 1. Zero-Cost Verification (`smoke`, `preview`, `check-openings`)

```powershell
uv run --no-sync python -X utf8 -m socialrsi baselines smoke
uv run --no-sync python -X utf8 -m socialrsi baselines preview --stage social60 --environment chat --fixed-openings --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings --stage social60 --environment chat --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0
```

### 2. Small pilot run (3 chat scenarios × 1 seed × 8 arms = 24 episodes)

Run from the repo root in PowerShell. Use the same arguments for preflight and execution. The replay loader needs both original Base batches in `docs/archive/phase17/runs` (`p17_next408_v1` and `p17_social60_s12_v1`), or their parent directory via `--opening-source-root`. The offline check should verify 24 branches from three openings. Check that the Docker smoke result is `pass` before running the paid pilot.

```powershell
$pilot = @(
    '--stage', 'all', '--environment', 'chat', '--seeds', '0',
    '--dimensions', 'sharing_and_seeking_information', 'keeping_the_team_on_track', 'emotional_intelligence',
    '--scenarios', 'n_tamponade_alternans', 'h_l_db_restore_source', 'h2_l_ctg_resigned_junior',
    '--arms', 'base', 'skill', 'notes', 'exec', 'self_refine', 'codeact', 'voi_text', 'voi_exec'
)
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings @pilot
if ($LASTEXITCODE -ne 0) { throw "Opening replay failed" }
# Paid pilot. Repeat this command with identical arguments to resume.
uv run --no-sync python -X utf8 -m socialrsi baselines run @pilot --fixed-openings --run-id pilot_ext_24_v3_1214 --max-balance-drop 2
uv run --no-sync python -X utf8 -m socialrsi baselines summary --run-id pilot_ext_24_v3_1214
```

VoI recommendation rates use valid decisions. Fallback rates use all turns. Means use the reported counts of valid decisions with a numeric value for the respective field. A missing mean or recommendation rate indicates no eligible observations. Inspection adoption requires a successful call with the recommended name and arguments. Free-form recommendations require offline review. Python counts track dispatched execution attempts, including failed attempts.

#### Targeted VoI retest after the v2.2 update

Use a fresh run ID to keep v2.1 traces separate. The following paid retest uses the same three chat scenarios and seed as the eight-arm pilot. It verifies six branches before dispatch.

```powershell
$voi = @(
    '--stage', 'all', '--environment', 'chat', '--seeds', '0',
    '--dimensions', 'sharing_and_seeking_information', 'keeping_the_team_on_track', 'emotional_intelligence',
    '--scenarios', 'n_tamponade_alternans', 'h_l_db_restore_source', 'h2_l_ctg_resigned_junior',
    '--arms', 'voi_text', 'voi_exec'
)
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings @voi
if ($LASTEXITCODE -ne 0) { throw "Opening replay failed" }
uv run --no-sync python -X utf8 -m socialrsi baselines run @voi --fixed-openings --run-id pilot_voi_6_v22_1214 --max-balance-drop 1
uv run --no-sync python -X utf8 -m socialrsi baselines summary --run-id pilot_voi_6_v22_1214
```

VoI v2.2 quotes the scenario as data during private modeling. Each backend may rebuild an invalid or truncated model once from the original observations within the same turn budget. Every request counts toward the method totals. Review these fields under `process_metrics[arm]`.

- `voi.first_failure_reasons` separates non-JSON replies, malformed JSON, truncation and schema errors before retry. `retry_turns` counts dispatched retries and `retry_recovered_turns` counts those that produced a validated model. A later evaluation can still fail. `fallback_reasons` counts the final failure once per turn.
- `truncated_calls` includes all recorded method calls that stopped at the output limit, including retries. The per-call ceiling comes from [configs/workspace.yaml](../../../configs/workspace.yaml).
- `codeact.step_kinds` separates direct environment calls (`action_only`), successful steps containing arithmetic, comparisons, comprehensions or common aggregation calls (`computation`), `other` and `failed`. This static estimate cannot prove that a computed value affected the public action. Older episode summaries lack these classifications.

### 3. Formal Full Runs (`social60` Chat w/ Fixed Openings + `social60` Sandbox)

```powershell
# Pure Chat (57 scenarios x 3 seeds x 8 arms = 1,368 episodes, unified frozen Base openings)
uv run --no-sync python -X utf8 -m socialrsi baselines preview --stage social60 --environment chat --fixed-openings --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2
uv run --no-sync python -X utf8 -m socialrsi baselines check-openings --stage social60 --environment chat --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2
uv run --no-sync python -X utf8 -m socialrsi baselines run --stage social60 --environment chat --fixed-openings --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2 --run-id formal_chat_8arms_v1_1214 --max-balance-drop 25

# Native Sandbox (3 scenarios x 3 seeds x 8 arms = 72 episodes, live environment)
uv run --no-sync python -X utf8 -m socialrsi baselines preview --stage social60 --environment sandbox --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2
uv run --no-sync python -X utf8 -m socialrsi baselines run --stage social60 --environment sandbox --arms base skill notes exec self_refine codeact voi_text voi_exec --seeds 0 1 2 --run-id formal_sandbox_8arms_v1_1214 --max-balance-drop 10

# Offline Summary (reports vs_base, vs_skill, vs_notes, vs_exec)
uv run --no-sync python -X utf8 -m socialrsi baselines summary --run-id formal_chat_8arms_v1_1214
```
