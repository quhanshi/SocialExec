# Five Multi-Agent Social-ToM Interactive Benchmarks (`SocialExec_5Bench`)

This guide documents the five multi-agent Social-ToM interactive benchmarks integrated into `SocialRSI`, shared comparison arms (`A`, `T`, `H`, `C`, plus Hanabi-only `CAC`), unified per-turn budget ceilings, pinned upstream references, protocol deltas, H prediction schemas, and copy-paste Windows PowerShell + WSL commands.

---

## 1. Benchmark Matrix & Screening Allocations

All five benchmarks implement the shared [`SocialTomAdapter`](../../src/socialrsi/adapters/benchmarks/social_tom_base.py) contract and execute through [`social_tom_suite.py`](../../src/socialrsi/experiments/social_tom_suite.py) and [`social_tom_summary.py`](../../src/socialrsi/analysis/social_tom_summary.py).

| Benchmark | CLI Command | Protocol Version | Primary Metric | Screening (`screen`) Pairs / Episodes | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Colored Trails (`ct`)** | `python -m socialrsi ct` | `ct_upstream_100turns_v1` | `net_utility_delta` (`final - init - actions_count`) | 24 pairs / 96 episodes (`A/T/H/C`) | Ready |
| **Hanabi Cross-Play (`hanabi`)** | `python -m socialrsi hanabi` | `hanabi_hle2p_cardknowledge_v1` | `team_score` (`0..25`, 3rd misfire = `0`) | 24 pairs / 120 episodes (`A/T/H/C/CAC`) | Ready (`socialexec-hle:54e7959`) |
| **CRAFT (`craft`)** | `python -m socialrsi craft` | `craft_all3_fixed_perm_v1` | `overall_progress` (`[0.0, 1.0]`) | 9 pairs / 36 episodes (`A/T/H/C`) | Ready |
| **Repeated Hide & Seek (`rhs`)** | `python -m socialrsi rhs` | `rhs_tomsup141_50rounds_v1` | `cumulative_payoff` (50 rounds, zero-sum) | 12 pairs / 48 episodes (`A/T/H/C`) | Ready (`.cache/rhs_tomsup_141`) |
| **EnactToM Standard (`enact`)** | `python -m socialrsi enact` | `enact_standard_2agent_v1` | `functional_success` | 4 pairs / 16 episodes (`A/T/H/C`) | Level 1 Ready; Level 2/3 Blocked (WSL Habitat/HSSD/OVMM assets absent) |

Total screening plan across all 5 benchmarks: **73 paired units / 316 episodes**.
Recommended live-smoke rollout order: run **`ct`** and **`hanabi`** paid smoke first.

---

## 2. Pinned Upstream Sources & Protocol Deltas

| Benchmark | Upstream Repo / Dataset | Pinned Commit | Protocol Notes & Deltas |
| :--- | :--- | :--- | :--- |
| `ct` | `petervdbempt/Theory-of-Mind-in-LLMs` (`boards_50.json`, arXiv:2612.24649) | `21fcdb90aed7d1d2c950c808b07c80eb45d84bc5` | Fresh `Game_ct` & `Agent_ct` (`ToM0`/`ToM1`/`ToM2`) per episode (no prior leakage); matches `main.py` withdraw-before-accept check and max 100 alternating actions (`-1` utility/action). Disjoint splits: `smoke=1, offline_dev=4, screen=6, holdout=39`. |
| `hanabi` | `google-deepmind/hanabi-learning-environment` (`socialexec-hle:54e7959`, Apache-2.0) | `54e79594f4b6fb40ebb3004289c6db0e34a8b5fb` | 2-player 5x5 standard Hanabi in Docker (`--network none`), `CARD_KNOWLEDGE` observation (`observation_type=1`, no seer). Cross-play with 2 screening partners (`hle_simple`, `conservative_safe`) + 1 holdout partner (`rank_first_holdout`). Disjoint deck splits (`31` total). |
| `craft` | `csu-signal/CRAFT` (`structures_dataset_20.json`: 7 simple, 8 medium, 5 complex, arXiv:2603.25268) | `04238f3cef6ccf125c63ece5fc301adb188d919d` | Empty initial structure (`partComplete=False`), max 20 rounds, 5 oracle candidates to Builder, Builder sim tools disabled. Main `craft_all3_fixed_perm_v1` gives all 3 Directors (`D1/D2/D3`) one turn per round; `craft_upstream_resample_v1` preserves upstream random resampling for fixture parity. Disjoint splits balanced by complexity. |
| `rhs` | `xhb120633/opponent-modeling` + `tomsup==1.4.1` in `.cache/rhs_tomsup_141` (arXiv:2610.17310) | `4ca726be1bd094401b4717db6caf2d5a68840743` | 50 simultaneous binary rounds, seeker/hider rotation, cold-start round 1 (`prev_eval_choice=None`), `WSLS`/`ToM1`/`ToM2`. Ground-truth `q_truth`/`b_truth` (`"N/A"` for WSLS `b_truth`) separated from model view; isolated `rhs diagnose` fixed-history probe does zero writeback. Disjoint splits (`smoke=1, offline_dev=2, screen=3, holdout=10`). |
| `enact` | `UCSB-AI/EnactTom` & `ucsbai/enact_tom_300_public` (`standard.jsonl`, arXiv:2605.09826) | Code `093c4a11b622c8f0b50070e51ae9461b2b1db2f8`; Dataset `d3c61ab96cfa6e2fd88ed9b3da34b9c3a2c36` | Stratified 2-agent Standard tasks (`51` two-agent rows: `39 cooperative + 12 mixed` across `150` rows). Evaluated seat pre-selected deterministically from `agent_actions`. Standard mode hides other agents' `agent_secrets`, `problem_pddl`, `functional_goal_pddl`, `golden_trajectory`, and `literal_tom_probes` expected responses (`baseline` disallowed for arm `A`). Level 2/3 Habitat execution runs strictly via WSL `Ubuntu-22.04` and fails closed when assets are missing. |

---

## 3. Shared Comparison Arms & Unified Budget Ceiling

Every arm shares [`SOCIAL_TOM_BUDGET_POLICY`](../../src/socialrsi/agents/social_tom/methods.py):
- `protocol_version`: `strict_tool_v2`
- The value of `[default].max_output_tokens` in `llm.toml` sets `max_tokens_per_call` for all arms, partners, repairs and probes. It defaults to `32768` and must be a positive integer.
- `max_total_tokens_per_turn` is disabled. Prior input and output usage does not reduce the next request's output allowance.
- `max_tool_calls_per_turn` / `max_private_steps_per_turn`: `8` Bash calls (arm `C`)
- `max_model_calls_per_turn`: `9`

The planner reads the limit once per batch and records it in the frozen manifest. Use a new run ID after changing it. The preview multiplies the configured limit by the request ceiling to estimate maximum output. Actual input and output tokens are counted separately. The optional CLI flag `--max-tokens` still controls aggregate batch usage and `--max-balance-drop` still controls account drawdown.

| Arm ID | Alias | Implementation & Adaptation Summary |
| :--- | :--- | :--- |
| `text_base` | `A` | [`TextBaseAgent`](../../src/socialrsi/agents/social_tom/text_base.py): native seat-scoped observation, action candidates, and 1-shot uniform format repair. |
| `tom_guide_adapted` | `T` | [`ToMGuideAgent`](../../src/socialrsi/agents/social_tom/tom_guide.py): two explicit calls linked by `correlation_id` — Stage 1 serialized mental-state JSON judgment strictly from `SeatView`, Stage 2 consumes Stage 1 output. |
| `hypothetical_minds_adapted` | `H` | [`HypotheticalMindsAgent`](../../src/socialrsi/agents/social_tom/hypothetical_minds.py): maintains up to `K=3` explicit hypotheses (prior `0.5`), emits pre-feedback predictions, evaluates observable feedback, skips invalidated conditions & unobservables cleanly, and separates `HypothesisModule` from `ActionModule`. |
| `socialexec_bash_w` | `C` | [`SocialExecWorkspaceAgent`](../../src/socialrsi/agents/social_tom/workspace_c.py): persistent per-episode Docker `ShellWorkspace` (`socialexec-ci:py312`), read-only `task.md`/`transcript.txt`/`context.json`/`history.json`/`events.jsonl` + `w` library. |
| `cac_hanabi` | `CAC` | [`CACHanabiAgent`](../../src/socialrsi/agents/social_tom/cac_hanabi.py): Hanabi-only seat memory -> hint interpreter -> action proposer -> independent verifier/safety check -> legal action mapper. |

### C workspace persistence and reuse

Shell v6 keeps regular files in both `/work` and `/tmp` across calls and turns of one seat in one episode. Both directories share the same file quotas and rollback on timeout or snapshot rejection. Each call still gets a fresh container. The `/tmp` mount remains noexec, so use `python /tmp/solve.py` or `bash /tmp/run.sh`. Earlier v5 runs only preserved `/work`.

The cross-turn reuse metric checks successful commands against scripts already present at the start of the turn. It recognizes direct execution, literal local Python imports, `exec(open(...).read())` and common importlib loaders. It excludes simple file reads and scripts replaced or deleted in the turn. Static detection can miss dynamic paths or misinterpret compound commands. Recomputing old summaries uses the updated detector without changing the original traces.

### Optional CT and Hanabi workspace ablations

Use `--arms A B C D E` to request a paired experiment. Default arms remain unchanged.
Use a fresh run ID for a changed manifest. Each workspace has its own tool definition and
library hashes in `shell_workspaces`.

| Arm | Method | Available features |
|---|---|---|
| A | `text_base` | Native prompt |
| B | `socialexec_bash_only` | Persistent Bash and Python with the same five input files as C, no w library |
| C | `socialexec_bash_w` | Original Shell v6 with w |
| D | `socialexec_continuity` | C with a shorter prompt, game documentation, structured public moves and a reminder of the last recognized successful script |
| E | `socialexec_decision` | D plus a scenario comparison helper and its usage hint |

D and E use `from w.game import c, moves, new_moves`. The delta includes both seats' actions
since the previous decision, even if Bash was skipped. A script that runs less frequently
can use its own cursor into `moves`. The script reminder only recognizes simple invocations,
never runs commands, and labels the output excerpt as historical.

E supports `from w.decision import evaluate, regret`. The model supplies native actions,
named hypotheses and the scoring function. The optional regret calculation reports each
action's largest shortfall from the best score in the same scenario. No hidden partner
policy, probability or action recommendation is provided.

Offline checks with local Docker images use scripted decisions. They verify wiring only.

```powershell
.venv/Scripts/python.exe -m socialrsi ct smoke --arms A B C D E --run-dir runs/offline_verify/ct_workspace_smoke
.venv/Scripts/python.exe -m socialrsi hanabi smoke --arms A B C D E --run-dir runs/offline_verify/hanabi_workspace_smoke
```

For a small paired screen preview, keep the Hanabi partner fixed to avoid mixing in
the all-zero partner stratum. Report this subset separately from the full screen.

```powershell
.venv/Scripts/python.exe -m socialrsi ct preview --split screen --limit 2 --arms A B C D E
.venv/Scripts/python.exe -m socialrsi hanabi preview --split screen --limit 2 --partners conservative_safe --arms A B C D E
```

Compare D against C as a bundle of interface changes and E against D for the optional
comparison feature. Use `workspace_behavior_by_arm` for per-method behavior. The
`decision_audit.csv` token columns count retained calls. Tool reasoning counts requests
ending in tool calls, and the last request can be a format repair. Output already includes
reasoning. A command exceeding the preview length is distinct from model truncation.

### `H` Pre-Feedback Prediction Schemas (`h_prediction_schema`)

- **`ct`**: `{"next_response_type": "accept | withdraw | propose", "expected_chips_kept_by_self": "[w,b,m,g,y] or null"}`
- **`hanabi`** predictions include an action type (PLAY, DISCARD, REVEAL_COLOR or REVEAL_RANK) and a JSON boolean or null, e.g. `{"partner_next_action_type":"PLAY","responded_to_hint":true}`. Null leaves the slot response unspecified. Quoted true, false and null are normalized. Other values on a hint turn produce `invalid_prediction` and leave the hypothesis weight unchanged.
- **`craft`**: `{"builder_next_action": "place | remove | clarify"}`
- **`rhs`**: `{"opponent_next_action": "0 | 1", "opponent_action_1_prob": "float in [0.0, 1.0]"}`
- **`enact`**: `{"message_received": "true | false"}`

---

### Run integrity and scoring

Reuse the same run ID to resume an interrupted batch. The frozen manifest checks the shared agent, adapter and turn-loop source hashes. The run and summary commands resolve IDs under the same runs root. A missing trace, wrong identity, missing terminal event or unverified score stops strict summary. Non-strict mode reports the error and excludes the row from means and complete pairs. A failed balance query pauses further paid requests.

- H scores only new observations. The last reply is stored under `terminal_feedback_updates`, separate from feedback used to decide. CT gives half credit for a correct counteroffer type and half for the fraction of correctly predicted opponent chip counts. Missing counts earn no allocation credit. Acceptance and withdrawal require an exact type match.
- All Hanabi methods receive the entire public move log, discard pile and both players' positive and negative card knowledge. An immediate response to our hint means the recipient plays or discards a card in an indicated slot. Critical discards count losses of the last unplayed copy, including misfires. Standard per-color multiplicities for ranks 1–5 are 3, 2, 2, 2, 1.
- CRAFT marks malformed partner turns unscorable. Global progress stays in the offline trace. Use a separate run with `--mute-directors` to measure how much the Builder can do with candidates alone. The Directors still speak and incur the same call budget. The Builder receives no messages.
- C records a same-turn change only if a legal proposal accompanied the first tool request, output reached a later model call and a valid final action followed without repair. Missing evidence yields null. `output_delivered` records transport only. Inline Python classification is heuristic. Direct script execution is counted separately. Rerun detection requires successful invocation of an existing script from a preceding turn.
- `estimated_requests_heuristic` is a planning estimate. `estimated_upper_bound` covers logical calls including partners, before transport retries. The output token ceiling excludes input and separate diagnostic runs. Use explicit budget caps. Paid screening rejects the development Bash probe.

## 4. Windows PowerShell Commands (Copy-Paste)

### Dependency & Catalog Verification (Zero Cost)

```powershell
.venv\Scripts\python.exe -X utf8 -m socialrsi list
.venv\Scripts\python.exe -X utf8 -m socialrsi ct deps
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi deps
.venv\Scripts\python.exe -X utf8 -m socialrsi craft deps
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs deps
.venv\Scripts\python.exe -X utf8 -m socialrsi enact deps
```

### Zero-Cost Verification Suite (`tests/social_tom/`)

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest tests/social_tom/ -v
```

### Zero-Cost Screening Previews (`api_calls=0`)

```powershell
.venv\Scripts\python.exe -X utf8 -m socialrsi ct preview --split screen
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi preview --split screen
.venv\Scripts\python.exe -X utf8 -m socialrsi craft preview --split screen
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs preview --split screen
.venv\Scripts\python.exe -X utf8 -m socialrsi enact preview --split screen
```

### Zero-Cost Offline Scripted E2E Smoke Batches & Audit Tables

```powershell
.venv\Scripts\python.exe -X utf8 -m socialrsi ct smoke --split offline_dev --limit 2 --opponents ToM0 --run-dir runs/offline_verify/ct_e2e
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi smoke --split offline_dev --limit 2 --partners hle_simple --run-dir runs/offline_verify/hanabi_e2e
.venv\Scripts\python.exe -X utf8 -m socialrsi craft smoke --split offline_dev --limit 2 --seats D1 D2 --run-dir runs/offline_verify/craft_e2e
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs smoke --split offline_dev --limit 2 --opponents WSLS --run-dir runs/offline_verify/rhs_e2e

.venv\Scripts\python.exe -X utf8 -m socialrsi ct summary --run-id ct_e2e --runs-root runs/offline_verify --out-dir runs/offline_verify/ct_e2e/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi summary --run-id hanabi_e2e --runs-root runs/offline_verify --out-dir runs/offline_verify/hanabi_e2e/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi craft summary --run-id craft_e2e --runs-root runs/offline_verify --out-dir runs/offline_verify/craft_e2e/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs summary --run-id rhs_e2e --runs-root runs/offline_verify --out-dir runs/offline_verify/rhs_e2e/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs diagnose --run-dir runs/offline_verify/rhs_e2e
```

### Separate controls and probability probes

The default RHS diagnostic returns only references with null model forecasts. The optional paid command starts a fresh harness per prefix. Every method receives the same completed A-match prefix. Round 5 includes rounds 1–4 only. A separate output directory contains the probe manifest, request journal and per-probe Brier scores and squared errors in `episodes.jsonl`. Undefined second-order beliefs remain N/A. Aggregate within each source seed before estimating uncertainty.

```powershell
# Zero-cost Builder control with the same seats and split as the scripted example above
.venv\Scripts\python.exe -X utf8 -m socialrsi craft smoke --split offline_dev --limit 2 --seats D1 D2 --mute-directors --run-dir runs/offline_verify/craft_muted

# Optional paid probes on a completed RHS screen, charged separately
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs diagnose --run-dir runs/rhs/rhs_screen --rounds 5 25 45 --live --out-dir runs/rhs/rhs_probes --max-balance-drop 1.00 --max-tokens 100000
```

### Interpreting workspace counts

In new episode records and regenerated summaries, `bash_calls` counts calls outside prompted probe turns. The whole first turn is excluded when `--smoke-probe-bash` is set, even if it contains multiple commands. `total_bash_calls` equals `bash_calls` plus `smoke_probe_bash_calls`. All calls still contribute to costs and budgets. Voluntary behavior metrics exclude probe turns. `smoke_probe_task_computation_calls` separately counts suspected computations during probes.

The summary command reclassifies recorded Bash commands without modifying the original trace. Older episode files used `bash_calls` for total calls. Reclassification cannot change an earlier Hanabi decision or regenerate its hypothesis history. Use a fresh run ID for new experiments after code changes.

### Live Paid Smoke & Screening Runs (Explicit Budget Cap Required)

Configure `llm.toml` and check both images with `docker image inspect socialexec-ci:py312 socialexec-hle:54e7959`. Run CT (4 episodes) and Hanabi (5 episodes) in sequence. Each uses one P0 opening across all methods. The development Bash probe checks the tool connection and is excluded from autonomous-use metrics.

```powershell
# Paid smoke with balance-drop thresholds
.venv\Scripts\python.exe -X utf8 -m socialrsi ct run --run-id ct_paid_smoke --split smoke --limit 1 --seats P0 --opponents ToM0 --max-balance-drop 1.00 --smoke-probe-bash
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi run --run-id hanabi_paid_smoke --split smoke --limit 1 --seats P0 --partners hle_simple --max-balance-drop 2.00 --smoke-probe-bash
```

Check the summaries in `runs/ct/ct_paid_smoke/summary` and `runs/hanabi/hanabi_paid_smoke/summary`. Look for 4 and 5 scorable episodes respectively, one complete pair per benchmark and no recomputation mismatches. Review the decision counts and C tool calls before starting a separate screening run.

```powershell
# Staged live screening
.venv\Scripts\python.exe -X utf8 -m socialrsi ct run --run-id ct_screen --split screen --max-balance-drop 10.00
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi run --run-id hanabi_screen --split screen --max-balance-drop 25.00
.venv\Scripts\python.exe -X utf8 -m socialrsi craft run --run-id craft_screen --split screen --max-balance-drop 15.00
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs run --run-id rhs_screen --split screen --max-balance-drop 10.00
```

### Status, Pause, Resume, Usage & Summary

```powershell
.venv\Scripts\python.exe -X utf8 -m socialrsi status runs/ct/ct_screen
.venv\Scripts\python.exe -X utf8 -m socialrsi pause runs/ct/ct_screen
.venv\Scripts\python.exe -X utf8 -m socialrsi ct run --run-id ct_screen --split screen --max-balance-drop 10.00
.venv\Scripts\python.exe -X utf8 -m socialrsi usage runs/ct/ct_screen
.venv\Scripts\python.exe -X utf8 -m socialrsi ct summary --run-id ct_screen --out-dir runs/ct/ct_screen/audit_tables
```

---

## 5. EnactToM Level 2/3 WSL Linux Setup (Not Yet Installed)

EnactToM Level 1 (`deps`, `preview`, `standard.jsonl` catalog loading, seat selection, and visibility/no-leakage enforcement) runs cleanly on Windows. Level 2/3 live runs are **blocked cleanly (`blocked_missing_wsl_habitat_assets`)** until Habitat-Sim 0.3.3, Habitat-Lab, HSSD, OVMM, Spot URDF, and `partnr_episodes` are installed inside WSL `Ubuntu-22.04`. Run `.venv\Scripts\python.exe -X utf8 -m socialrsi enact deps` to inspect the exact checklist or print the full single-shot WSL recovery command:

```bash
# Inside WSL Ubuntu-22.04 (also printed dynamically by `python -m socialrsi enact deps`):
# 1. Install miniforge3 + create `enacttom-habitat` conda env (python=3.9.2 cmake=3.14.0)
# 2. Install pytorch==2.4.1 pytorch-cuda=12.4 + habitat-sim=0.3.3 withbullet headless
# 3. Install habitat-lab / habitat-baselines @ 094d6be2f9d057e4781a68ae792132895fd4d3d0 and EnactTom (-e --no-deps)
# 4. Download rearrange_task_assets, hab_spot_arm, OVMM_objects, hssd-hab (-b partnr), and partnr_episodes train_2k.json.gz
```

The worker uses the pinned native `BenchmarkRunner` in partial-observation standard mode. Each planner yields its own prompt to the host over stdio. The host routes partner, perception and end-of-game probe calls separately and limits their combined total to 100 per episode. The native runner owns joint turns, message delivery, game mechanics and scoring. The optional communication judge is disabled.

The bridge has host-side contract tests. Real Habitat initialization and complete cooperative and mixed episodes still require verification on a provisioned machine. After installation run the following from PowerShell.

```powershell
# Real Habitat with scripted Wait actions and zero paid model requests
.venv\Scripts\python.exe -X utf8 -m socialrsi enact smoke --split offline_dev --run-id enact_offline --concurrency 1 --max-concurrency 1
# Separate paid smoke, only after native stepping and scoring are verified
.venv\Scripts\python.exe -X utf8 -m socialrsi enact run --split smoke --limit 1 --run-id enact_paid_smoke --max-balance-drop 1.00 --concurrency 1 --max-concurrency 1
```
