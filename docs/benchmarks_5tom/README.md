# Five Multi-Agent Social-ToM Interactive Benchmarks (`SocialExec_5Bench`)

This guide documents the five multi-agent Social-ToM interactive benchmarks integrated into `SocialRSI`, shared comparison arms (`A`, `T`, `H`, `C`, plus Hanabi-only `CAC`), unified per-turn budget ceilings, pinned upstream references, protocol deltas, H prediction schemas, and copy-paste Windows PowerShell + WSL commands.

---

## 1. Benchmark Matrix & Screening Allocations

All five benchmarks implement the shared [`SocialTomAdapter`](file:///d:/Work/5/SocialRSI/src/socialrsi/adapters/benchmarks/social_tom_base.py) contract and execute through [`social_tom_suite.py`](file:///d:/Work/5/SocialRSI/src/socialrsi/experiments/social_tom_suite.py) and [`social_tom_summary.py`](file:///d:/Work/5/SocialRSI/src/socialrsi/analysis/social_tom_summary.py).

| Benchmark | CLI Command | Protocol Version | Primary Metric | Screening (`screen`) Pairs / Episodes | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Colored Trails (`ct`)** | `python -m socialrsi ct` | `ct_upstream_100turns_v1` | `net_utility_delta` (`final - init - actions_count`) | 24 pairs / 96 episodes (`A/T/H/C`) | Ready |
| **Hanabi Cross-Play (`hanabi`)** | `python -m socialrsi hanabi` | `hanabi_hle2p_cardknowledge_v1` | `team_score` (`0..25`, 3rd misfire = `0`) | 24 pairs / 120 episodes (`A/T/H/C/CAC`) | Ready (`socialexec-hle:54e7959`) |
| **CRAFT (`craft`)** | `python -m socialrsi craft` | `craft_all3_fixed_perm_v1` | `overall_progress` (`[0.0, 1.0]`) | 9 pairs / 36 episodes (`A/T/H/C`) | Ready |
| **Repeated Hide & Seek (`rhs`)** | `python -m socialrsi rhs` | `rhs_tomsup141_50rounds_v1` | `cumulative_payoff` (50 rounds, zero-sum) | 12 pairs / 48 episodes (`A/T/H/C`) | Ready (`.cache/rhs_tomsup_141`) |
| **EnactToM Standard (`enact`)** | `python -m socialrsi enact` | `enact_standard_2agent_v1` | `functional_goal_rate` | 4 pairs / 16 episodes (`A/T/H/C`) | Level 1 Ready; Level 2/3 Blocked (WSL Habitat/HSSD/OVMM assets absent) |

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

Every arm shares [`SOCIAL_TOM_BUDGET_POLICY`](file:///d:/Work/5/SocialRSI/src/socialrsi/agents/social_tom/methods.py):
- `protocol_version`: `strict_tool_v2`
- `max_tokens_per_call`: `8192`
- `max_total_tokens_per_turn`: `60000`
- `max_tool_calls_per_turn` / `max_private_steps_per_turn`: `8` Bash calls (arm `C`)
- `max_model_calls_per_turn`: `9`

| Arm ID | Alias | Implementation & Adaptation Summary |
| :--- | :--- | :--- |
| `text_base` | `A` | [`TextBaseAgent`](file:///d:/Work/5/SocialRSI/src/socialrsi/agents/social_tom/text_base.py): native seat-scoped observation, action candidates, and 1-shot uniform format repair. |
| `tom_guide_adapted` | `T` | [`ToMGuideAgent`](file:///d:/Work/5/SocialRSI/src/socialrsi/agents/social_tom/tom_guide.py): two explicit calls linked by `correlation_id` — Stage 1 serialized mental-state JSON judgment strictly from `SeatView`, Stage 2 consumes Stage 1 output. |
| `hypothetical_minds_adapted` | `H` | [`HypotheticalMindsAgent`](file:///d:/Work/5/SocialRSI/src/socialrsi/agents/social_tom/hypothetical_minds.py): maintains up to `K=3` explicit hypotheses (prior `0.5`), emits pre-feedback predictions, evaluates observable feedback, skips invalidated conditions & unobservables cleanly, and separates `HypothesisModule` from `ActionModule`. |
| `socialexec_bash_w` | `C` | [`SocialExecWorkspaceAgent`](file:///d:/Work/5/SocialRSI/src/socialrsi/agents/social_tom/workspace_c.py): persistent per-episode Docker `ShellWorkspace` (`socialexec-ci:py312`), read-only `task.md`/`transcript.txt`/`context.json`/`history.json`/`events.jsonl` + `w` library. |
| `cac_hanabi` | `CAC` | [`CACHanabiAgent`](file:///d:/Work/5/SocialRSI/src/socialrsi/agents/social_tom/cac_hanabi.py): Hanabi-only seat memory -> hint interpreter -> action proposer -> independent verifier/safety check -> legal action mapper. |

### `H` Pre-Feedback Prediction Schemas (`h_prediction_schema`)

- **`ct`**: `{"next_response_type": "accept | withdraw | propose", "expected_chips_kept_by_self": "[w,b,m,g,y] or null"}`
- **`hanabi`**: `{"partner_next_action_type": "PLAY | DISCARD | REVEAL_COLOR | REVEAL_RANK", "responded_to_hint": "true | false | null"}`
- **`craft`**: `{"builder_next_action": "place | remove | clarify"}`
- **`rhs`**: `{"opponent_next_action": "0 | 1", "opponent_action_1_prob": "float in [0.0, 1.0]"}`
- **`enact`**: `{"partner_next_action": "<Primitive>[<arg>] | Wait[] | Communicate[...]", "partner_location_belief": "string"}`

---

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
.venv\Scripts\python.exe -X utf8 -m socialrsi ct smoke --split offline_dev --limit 2 --opponents ToM0 --run-dir runs/offline_verify/ct_e2e_v1
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi smoke --split offline_dev --limit 2 --partners hle_simple --run-dir runs/offline_verify/hanabi_e2e_v1
.venv\Scripts\python.exe -X utf8 -m socialrsi craft smoke --split offline_dev --limit 2 --seats D1 D2 --run-dir runs/offline_verify/craft_e2e_v1
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs smoke --split offline_dev --limit 2 --opponents WSLS --run-dir runs/offline_verify/rhs_e2e_v1

.venv\Scripts\python.exe -X utf8 -m socialrsi ct summary --run-id ct_e2e_v1 --runs-root runs/offline_verify --out-dir runs/offline_verify/ct_e2e_v1/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi summary --run-id hanabi_e2e_v1 --runs-root runs/offline_verify --out-dir runs/offline_verify/hanabi_e2e_v1/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi craft summary --run-id craft_e2e_v1 --runs-root runs/offline_verify --out-dir runs/offline_verify/craft_e2e_v1/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs summary --run-id rhs_e2e_v1 --runs-root runs/offline_verify --out-dir runs/offline_verify/rhs_e2e_v1/audit_tables
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs diagnose --run-dir runs/offline_verify/rhs_e2e_v1
```

### Live Paid Smoke & Screening Runs (Explicit Budget Cap Required)

Start with **`ct`** and **`hanabi`** paid smoke first:

```powershell
# Paid smoke (tiny cap)
.venv\Scripts\python.exe -X utf8 -m socialrsi ct run --run-id ct_paid_smoke_v1 --split smoke --limit 1 --opponents ToM0 --max-balance-drop 1.00 --smoke-probe-bash
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi run --run-id hanabi_paid_smoke_v1 --split smoke --limit 1 --partners hle_simple --max-balance-drop 2.00 --smoke-probe-bash

# Staged live screening
.venv\Scripts\python.exe -X utf8 -m socialrsi ct run --run-id ct_screen_v1 --split screen --max-balance-drop 10.00
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi run --run-id hanabi_screen_v1 --split screen --max-balance-drop 25.00
.venv\Scripts\python.exe -X utf8 -m socialrsi craft run --run-id craft_screen_v1 --split screen --max-balance-drop 15.00
.venv\Scripts\python.exe -X utf8 -m socialrsi rhs run --run-id rhs_screen_v1 --split screen --max-balance-drop 10.00
```

### Status, Pause, Resume, Usage & Summary

```powershell
.venv\Scripts\python.exe -X utf8 -m socialrsi status --run-dir runs/ct/ct_screen_v1
.venv\Scripts\python.exe -X utf8 -m socialrsi pause --run-dir runs/ct/ct_screen_v1
.venv\Scripts\python.exe -X utf8 -m socialrsi ct run --run-id ct_screen_v1 --split screen --max-balance-drop 10.00
.venv\Scripts\python.exe -X utf8 -m socialrsi usage --run-dir runs/ct/ct_screen_v1
.venv\Scripts\python.exe -X utf8 -m socialrsi ct summary --run-id ct_screen_v1 --out-dir runs/ct/ct_screen_v1/audit_tables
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
