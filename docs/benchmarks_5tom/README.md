# Five Multi-Agent Social-ToM Interactive Benchmarks (`SocialExec_5Bench`)

[CT、RHS、Hanabi 可选基线与冻结程序](BASELINES.md) · [自主编程小样本对照](../../reports/SocialExec_20261220/p64/README.md)

This guide documents the five multi-agent Social-ToM interactive benchmarks integrated into `SocialRSI`, shared comparison arms (`A`, `T`, `H`, `C`, plus Hanabi-only `CAC`), unified per-turn budget ceilings, pinned upstream references, protocol deltas, H prediction schemas, and copy-paste Windows PowerShell + WSL commands.

---

## 1. Benchmark Matrix & Screening Allocations

All five benchmarks implement the shared [`SocialTomAdapter`](../../src/socialrsi/adapters/benchmarks/social_tom_base.py) contract and execute through [`social_tom_suite.py`](../../src/socialrsi/experiments/social_tom_suite.py) and [`social_tom_summary.py`](../../src/socialrsi/analysis/social_tom_summary.py).

| Benchmark | CLI Command | Protocol Version | Primary Metric | Screening (`screen`) Pairs / Episodes | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Colored Trails (`ct`)** | `python -m socialrsi ct` | `ct_upstream_100turns_v2` | `net_utility_delta` (`final - init - actions_count`) | 24 pairs / 96 episodes (`A/T/H/C`) | Ready |
| **Hanabi Cross-Play (`hanabi`)** | `python -m socialrsi hanabi` | `hanabi_hle2p_cardknowledge_v2` | `team_score` (`0..25`, 3rd misfire = `0`) | 48 pairs / 240 episodes (`A/T/H/C/CAC`) | Ready (`socialexec-hle:54e7959`) |
| **CRAFT (`craft`)** | `python -m socialrsi craft` | `craft_all3_fixed_perm_v3` | `overall_progress` (`[0.0, 1.0]`) | 9 pairs / 36 episodes (`A/T/H/C`) | Diagnostic only (candidate and feasibility checks below) |
| **Repeated Hide & Seek (`rhs`)** | `python -m socialrsi rhs` | `rhs_tomsup141_50rounds_v1` | `cumulative_payoff` (50 rounds, zero-sum) | 12 pairs / 48 episodes (`A/T/H/C`) | Ready (`.cache/rhs_tomsup_141`) |
| **EnactToM Standard (`enact`)** | `python -m socialrsi enact` | `enact_standard_2agent_v1` | `functional_success` | 4 pairs / 16 episodes (`A/T/H/C`) | Level 1 Ready; Level 2/3 Blocked (WSL Habitat/HSSD/OVMM assets absent) |

The full screening plan across all 5 benchmarks covers **97 paired units / 436 episodes**.
Recommended live-smoke rollout order: run **`ct`** and **`hanabi`** paid smoke first.

---

## 2. Pinned Upstream Sources & Protocol Deltas

| Benchmark | Upstream Repo / Dataset | Pinned Commit | Protocol Notes & Deltas |
| :--- | :--- | :--- | :--- |
| `ct` | `petervdbempt/Theory-of-Mind-in-LLMs` (`boards_50.json`, arXiv:2612.24649) | `21fcdb90aed7d1d2c950c808b07c80eb45d84bc5` | Fresh `Game_ct` & `Agent_ct` (`ToM0`/`ToM1`/`ToM2`) per episode (no prior leakage); matches `main.py` withdraw-before-accept check and max 100 alternating actions (`-1` utility/action). Disjoint splits: `smoke=1, offline_dev=4, screen=6, holdout=39`. |
| `hanabi` | `google-deepmind/hanabi-learning-environment` (`socialexec-hle:54e7959`, Apache-2.0) | `54e79594f4b6fb40ebb3004289c6db0e34a8b5fb` | 2-player 5x5 standard Hanabi in Docker (`--network none`), `CARD_KNOWLEDGE` observation (`observation_type=1`, no seer). Four screening partners and two holdout partners. See [Hanabi partner pools](#hanabi-partner-pools). Disjoint deck splits (`31` total). |
| `craft` | `csu-signal/CRAFT` (`structures_dataset_20.json`: 7 simple, 8 medium, 5 complex, arXiv:2603.25268) | `04238f3cef6ccf125c63ece5fc301adb188d919d` | Empty initial structure (`partComplete=False`), max 20 rounds, 5 oracle candidates to Builder, Builder sim tools disabled. Main `craft_all3_fixed_perm_v3` gives all 3 Directors (`D1/D2/D3`) one turn per round; `craft_upstream_resample_v3` preserves upstream random resampling for fixture parity. Disjoint splits balanced by complexity. |
| `rhs` | `xhb120633/opponent-modeling` + `tomsup==1.4.1` in `.cache/rhs_tomsup_141` (arXiv:2610.17310) | `4ca726be1bd094401b4717db6caf2d5a68840743` | 50 simultaneous binary rounds, seeker/hider rotation, cold-start round 1 (`prev_eval_choice=None`), `WSLS`/`ToM1`/`ToM2`. Ground-truth `q_truth`/`b_truth` (`"N/A"` for WSLS `b_truth`) separated from model view; isolated `rhs diagnose` fixed-history probe does zero writeback. Disjoint splits (`smoke=1, offline_dev=2, screen=3, holdout=10`). |
| `enact` | `UCSB-AI/EnactTom` & `ucsbai/enact_tom_300_public` (`standard.jsonl`, arXiv:2605.09826) | Code `093c4a11b622c8f0b50070e51ae9461b2b1db2f8`; Dataset `d3c61ab96cfa6e2fd88ed9b3da34b9c3a2c36` | Stratified 2-agent Standard tasks (`51` two-agent rows: `39 cooperative + 12 mixed` across `150` rows). Evaluated seat pre-selected deterministically from `agent_actions`. Standard mode hides other agents' `agent_secrets`, `problem_pddl`, `functional_goal_pddl`, `golden_trajectory`, and `literal_tom_probes` expected responses (`baseline` disallowed for arm `A`). Level 2/3 Habitat execution runs strictly via WSL `Ubuntu-22.04` and fails closed when assets are missing. |

---

### Hanabi partner pools

The deck split and partner pool are separate choices. By default, `--split` selects
the matching pool. Use either `--partner-pool` or an explicit `--partners` list to
override it. The model sees public moves and seat observations. Partner identity
is recorded for analysis only.

| Pool | Partners | Use |
|---|---|---|
| `smoke` | `hle_simple`, `legal_random` | Verify environment and action handling |
| `offline_dev` | `conservative_safe`, `iggi` | Develop against fixed reference partners |
| `screen` | `iggi`, `internal`, `outer`, `piers` | Compare methods on six decks in both seats |
| `holdout` | `van_den_bergh`, `rank_first_holdout` | Evaluate reserved partners |
| `stress` | `flawed`, `hle_simple` | Opt-in robustness check, reported separately |

The [Python rules](../../src/socialrsi/adapters/benchmarks/hanabi/rule_partners.py)
adapt [Canaan et al.](https://arxiv.org/abs/2004.13291) from their
[pinned implementation](https://github.com/rocanaan/hanabi-ad-hoc-learning/tree/dde3edbf7c59d5f1edb0aae13660c06774413169/Experiments/Rulebased).
Each partner uses a private random stream seeded with the episode's `env_seed`,
shared across paired arms by value. A fresh stream starts on replay. The port uses
the seat's plausible colors and ranks. It preserves the Python rule order, including
Piers' strict `info < 3` check and Van den Bergh's ineffective `tell_most_information`.
The [reference test](../../tests/social_tom/test_hanabi.py) checks complete action
sequences on the smoke deck against four original rule pairings. The
[source manifest](../../resources/benchmarks/hanabi/UPSTREAM.json) records the pin and license.

Use a new run ID for the `hanabi_rules_v1` pool. The game and scoring protocol
stay at v2. Old two-partner averages and new four-partner averages cover
different populations. Report `summary/matched_profiles.csv` by partner and overall.
For deck-only generalization use `--split holdout --partner-pool screen`.
For partner-only generalization use `--split screen --partner-pool holdout`.
Reserve these evaluations until development is complete.

The default five-arm screen covers 240 episodes. These examples only preview a
two-episode comparison and run a four-game scripted check on the smoke deck.
Neither uses a model API.

```powershell
.venv/Scripts/python.exe -m socialrsi hanabi preview --split screen --limit 1 --seats P0 --partners iggi --arms A C
.venv/Scripts/python.exe -m socialrsi hanabi smoke --split smoke --partner-pool screen --seats P0 --arms A --run-dir runs/offline_verify/hanabi_rules_check
```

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

### Unified SocialExec workspace

Use [SocialExec](SOCIALEXEC.md) with `--arms SocialExec` on CT, Hanabi or RHS.
One Bash tool exposes the current seat view, reply windows, private notes and
optional pre-turn checks. The model always chooses the action. Existing
defaults and the historical method IDs below keep their original behavior.
See the [offline checks](../../reports/SocialExec_20261220/workspace_v1/README.md).

### Optional C1 and C2 workspace variants

CT, Hanabi and RHS support `--arms A C C1 C2`. The default screen stays unchanged.
Both new arms keep C's files, library, Bash schema, call limits and seat isolation.
Both expose the same current observation as C. In RHS, use
`from w import context as c` and `c["round_history"]` for the visible round records.

* **C1** (`socialexec_compact`) replaces the directory tour and README suggestion
  with a short description of the current input keys and optional Bash.
* **C2** (`socialexec_work_state`) adds guidance on saving checks and a private
  reminder based on earlier Bash activity. It includes the most recent exit
  status, up to three filenames, a recognized successful script command and
  up to 160 characters from an optional `/work/note.txt`. The JSON is bounded
  to 640 characters. The agent decides whether to rerun a script. The harness
  neither executes it automatically nor inserts old stdout or prior reasoning.

Compare C1 with C to measure the effect of the shorter instructions. C2 versus
C1 measures the **combined** effect of the reuse guidance, optional notes and
reminder. A file can change between decisions even if its path stays the same.

### Response comparison and optional policies

CT, Hanabi and RHS support `--arms A S0 S1 S2 S3 S4 S5 S6 S8`. These optional S methods share
one short instruction to check a possible partner rule against the observed
timing and counterexamples, compare outcomes and reconsider after new evidence.
No partner identifier, true hidden state, solving function or task-specific
decision rule is added.

| Comparison | Difference |
| :--- | :--- |
| S0 (`response_text`) vs A | The response instruction alone |
| S1 (`socialexec_response`) vs S0 | C1's compact private workspace, tool schema and usage guidance |
| S1 vs C1 | The same response instruction with workspace access held constant |
| S2 (`socialexec_policy`) vs S1 | Voluntary policy tool and its usage guidance |
| S3 (`socialexec_trials`) vs S1 | Structured prior seat observations and public moves, with corresponding usage guidance |
| S4 (`socialexec_trial_policy`) vs S3 | Voluntary Python policy with optional evidence for the model |
| S5 (`forecast_text`) vs S0 | A private one-turn prediction in the text-only condition |
| S6 (`socialexec_forecast_policy`) vs S4 | The same private prediction in the workspace condition |
| S6 vs S5 | Offer the S4 workspace while holding the prediction instruction constant |
| S8 (`socialexec_review_policy`) vs S4 | Ask the model to review its own rule after eight consecutive automatic plays |

In S2 a single `policy(python)` call supplies `def choose(c): ...` or its function body.
The guest saves it as `policy.py` and runs it immediately with the current
seat's context. A legal action dictionary is submitted directly. Returning
`None` leaves the decision to the model. The same file runs with fresh input
before later decisions for that seat in that game. An error, invalid action
or change to the file pauses replay. Each invocation counts against the
private step and tool budgets, including automatic invocations. A legal
replay can finish a turn with zero model calls. A valid but poor rule can
repeat mistakes, so inspect the rule and the resulting actions. Returning
`None` defers this decision only. At a manual decision, `rm policy.py` in
Bash stops later replays. Call `policy` to install a new rule.

S8 uses S4's prompt and tools. After eight consecutive automatic actions, the next
valid proposal goes to the model privately, alongside a preview of its saved code.
The model acts this turn. It can replace or remove the rule, otherwise it resumes
on the next decision. An install, abstention, error or review resets the count.
Reviews use the usual turn budget, including one tool step for the scheduled
run. The trigger uses only this agent's automatic action count. Compare
`--arms S4 S8` within one run and retain all pairs, even when no rule is installed.
Use `policy_reviews` and `policy_reviews_delivered` to audit handoffs separately
from automatic submissions and failures. This arm is opt-in. S7 was an isolated
wording experiment and has no alias in the shared runner.

S3, S4, S6 and S8 support `from w.trials import c, moves, trials`. The read-only
archive pairs each earlier `c` with the public moves up to the next decision
of that seat. CT and Hanabi start the interval with the focal action. RHS
records both simultaneous choices in one row. No earlier views are available
at the seat's first decision. S4, S6 and S8 preload these names in the policy.
In those variants a returned string supplies up to 640 characters of private
evidence for the current decision. A string containing JSON is still evidence.
Automatic runs consume a tool step even if they return a string or `None`.

S5 and S6 ask for a short prediction in a top-level `_next` string in the
final model response. The agent strips it before native action parsing. A
successful response can leave at most 240 characters for the next decision
of this seat in the same game. An absent prediction never triggers a repair.
An intervening automatic move expires the prediction. Scripts receive only
the usual seat-projected files. The model may disregard a prediction.
This comparison changes the request to predict and the availability of
private memory together. The summary's `forecast_contrast` uses only units
scored in all four conditions (S0, S4, S5, S6).

Use the [workspace audit](AUDIT.md) to separate volunteered calls from
automatic replay and measure token usage. [Fixed-prefix diagnostics](PREFIX.md)
compare one decision on identical visible histories. `--prior-views` can
rebuild the earlier seat projections. Neither protocol restores private
scripts, forecasts or previously installed policies. Evaluate their reuse
in complete episodes.

For development results, see the [experiment report](../../reports/SocialExec_20261220/README.md).

### Optional CT and Hanabi workspace ablations

Version 2 clarifies public rules in the common prompt for every arm. CT now states
movement, net payoff and the precedence of withdrawal over acceptance. The workspace
exposes `rules` and `max_actions`. Hanabi states deck composition, play and clue
semantics, final turns and team scoring. Its `rank_copies` array is indexed by
zero-based rank within each color. Scoring and hidden information are unchanged.
Start a new run ID. Analyze v1 and v2 separately, even on identical seeds.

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
| F | `socialexec_execute` | E's library, a shorter prompt, script command reminder without prior stdout and optional direct action submission |
| F1 | `socialexec_batch` | F plus an instruction to combine related checks in a single Python program |
| F2 | `socialexec_batch_8k` | F1 plus a soft target of 8,000 generated tokens per decision |
| F3 | `socialexec_batch_16k` | F1 plus a soft target of 16,000 generated tokens per decision |
| F4 | `socialexec_pool` | F plus `w.pool` and a short usage hint, with no soft target |
| F5 | `socialexec_computed` | F with guidance to submit the result of a calculation in the same program and reply directly for a fixed choice |
| G | `socialexec_think_once` | F with DeepSeek thinking disabled on follow-up calls after a tool request |
| P | `socialexec_prepare` | One optional Bash batch with thinking disabled, then a tool-free decision with the configured effort |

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

For a small paired screen preview, keep the Hanabi partner fixed to limit cost.
Report this subset separately from the full screen.

```powershell
.venv/Scripts/python.exe -m socialrsi ct preview --split screen --limit 2 --arms A B C D E
.venv/Scripts/python.exe -m socialrsi hanabi preview --split screen --limit 2 --partners iggi --arms A B C D E
```

Compare D against C as a bundle of interface changes and E against D for the optional
comparison feature. Use `workspace_behavior_by_arm` for per-method behavior. The
`decision_audit.csv` token columns count retained calls. Tool reasoning counts requests
ending in tool calls, and the last request can be a format repair. Output already includes
reasoning. A command exceeding the preview length is distinct from model truncation.

#### Finite pools and submission evidence

Use `--arms A C F F4` for a paired v2 run. Compare F4 to F within this run.
The [pool helper](../../src/socialrsi/workspace/shell_lib/w/pool.py) enumerates
bounded allocations and returns exact per-slot probabilities given caller-supplied
counts and constraints under uniform sampling without replacement. It has no
access to the simulator. It does not infer partner intent or choose an action.
See the [guest examples](../../src/socialrsi/workspace/shell_lib/pool.md).

The decision audit recomputes command categories and cross-turn reuse from saved
traces. `read_only_calls`, `computation_calls` and `script_calls` are syntax-based
counts. `prior_script_available` records whether a Python or shell file existed at
turn start. `script_reused` requires a recognized invocation of an unchanged file.
`submission_kind` classifies only the final accepted command. A `literal` matches
observed JSON printed as constants or direct assignments. `expression` and
`script` indicate syntax only. Unrecognized submissions are `unknown`.
`prior_computation` records earlier computation or script execution in that decision.
These measures cannot establish whether the computation changed the decision.

#### Measuring repeated reasoning

Use a fresh run directory. Workspace model requests now pass the configured reasoning
effort explicitly, including the final tool-free call. Older traces with unknown effort
should be reported separately. G and P require DeepSeek for live evaluation.

In F, F1–F3 and G, the model can set `submit=true` on a single Bash call. If the command succeeds
and its complete stdout is one native action object accepted by the game parser, that
action ends the decision immediately. A rejected submission returns feedback within the
remaining tool budget. The model can still return an action directly. P always runs a
separate decision call, even when the preparation step returns `SKIP`.

Compare F1 to F for the batching instruction and F2/F3 to F1 for budget reminders.
The reminder subtracts cumulative model output (including reasoning and tool arguments)
from the target after each model request. All tool receipts in one batch show the same
remaining amount. Input and Bash stdout are tracked separately. Reaching zero leaves
the model free to continue. The configured per-call output limit, effort, allowed
actions and maximum number of tool calls remain unchanged. The target resets at each
decision. The manifest records the setting in `soft_output_targets`. The summary counts
`decisions_over_soft_target` using total generated tokens including any format repair.

Use `--items` to select IDs within the specified split. It is mutually exclusive with
`--limit`. These commands preview full episodes for selected items.

```powershell
.venv/Scripts/python.exe -m socialrsi ct preview --split screen --items ct_b28 ct_b32 --arms A C E F G P
.venv/Scripts/python.exe -m socialrsi hanabi preview --split screen --items hanabi_d05 hanabi_d07 --partners conservative_safe --arms A C E F G P
.venv/Scripts/python.exe -m socialrsi ct preview --split screen --items ct_b16 ct_b28 ct_b30 ct_b32 --arms C F F1 F2 F3
.venv/Scripts/python.exe -m socialrsi hanabi preview --split screen --items hanabi_d05 hanabi_d06 hanabi_d07 hanabi_d08 --partners conservative_safe --arms C F F1 F2 F3
```

In the per-arm summary and `decision_audit.csv`, `docker_queue_wait_s` sums the
measured time spent waiting for a Docker permit, including automatic policy
replays. Compare `docker_queue_measured_calls` with `total_bash_calls` for
coverage. The wait is blank when no measurement exists. It is already included
in decision time. Command execution time still excludes the permit wait.

In `decision_audit.csv`, `requested_efforts` lists the requested settings in call order.
`post_tool_*` counts all calls after the first tool request, including format repair.
These counts include any useful analysis of new evidence. Compare them with
`decision_elapsed_s`, `program_submitted`, `program_rejections` and game outcomes.
Compare F with G to study follow-up reasoning. Comparing E with F also changes the prompt.

### `H` Pre-Feedback Prediction Schemas (`h_prediction_schema`)

- **`ct`**: `{"next_response_type": "accept | withdraw | propose", "expected_chips_kept_by_self": "[w,b,m,g,y] or null"}`
- **`hanabi`** predictions include an action type (PLAY, DISCARD, REVEAL_COLOR or REVEAL_RANK) and a JSON boolean or null, e.g. `{"partner_next_action_type":"PLAY","responded_to_hint":true}`. Null leaves the slot response unspecified. Quoted true, false and null are normalized. Other values on a hint turn produce `invalid_prediction` and leave the hypothesis weight unchanged.
- **`craft`**: `{"builder_next_action": "place | remove | clarify"}`
- **`rhs`**: `{"opponent_next_action": "0 | 1", "opponent_action_1_prob": "float in [0.0, 1.0]"}`
- **`enact`**: `{"message_received": "true | false"}`

---

### Run integrity and scoring

Reuse the same run ID and the original source revision to resume an interrupted batch.
The frozen manifest checks the shared agent, adapter and turn-loop source hashes.
The run and summary commands resolve IDs under the same runs root. A missing
trace, mismatched trace identity, missing terminal event or unverified score
stops strict summary. Non-strict mode reports these trace errors and excludes
the affected rows from scores. Both modes reject conflicting frozen pair
conditions or duplicate completed records. See [matched profiles](AUDIT.md)
for per-opponent scores and costs on the same set of completed games.

The balance check holds new requests while retrying a transient read failure
(at most twice, after 1 and 3 seconds). An unresolved failure pauses admission.
This retry applies only to reading the balance. It never resubmits a completion.
Keep the original billing account and endpoint. New balance ledgers also bind
the credential fingerprint. The worker uses the model profile checked at startup.

#### Resuming long games

Use the original run command, directory, frozen sources and request journal.
An ordinary pause drains games already in progress. A hard budget stop can
interrupt a decision. In new live CT, Hanabi and RHS runs with a native partner,
text and SocialExec agents save the last **completed** decision under
`checkpoints/`. The engine replays saved actions, validates the seat views,
events and matching requests, then restores the seat's workspace and counters.
Replay makes no model or shell calls. If verification fails, inspect the original
run rather than copying checkpoints into a new directory.

- A partial decision starts over. A stop before the first completed decision,
  a killed worker or a run predating this feature can still repeat paid work.
  Check for `CheckpointWriteError` in `attempt_errors.jsonl` before restarting
  after a storage failure. Retain the full run directory as private data.
- A resumed result reports `resumed_decisions`, `resumed_model_calls` and
  `checkpoint_attempt_id`. The final trace counts each logical decision once.
  The resumed episode's `cost_usd` is null. Use `usage` and `requests.jsonl`
  for all physical attempts including incomplete ones. A provider can omit
  token counts on a failed stream. Completed episodes always take precedence.
- A request journal, transcript or episode write failure halts dispatch.
  A failed sync can leave a full line on disk. Check the affected files
  before resuming. Do not delete progress to clear an error. In particular,
  `request_journal_write_failed` can mean that an already paid call is
  missing from the journal. If durable progress is ahead, restore the
  original receipts before resuming.

Each RHS episode uses its own TomSup process. New runs limit OpenBLAS, MKL
and OpenMP to one thread each inside the worker and dependency check.
Parallelism comes from running multiple games. The caller's settings are
unchanged. See [worker memory and native replay](../../reports/SocialExec_20261220/rhs_diagnostic/THREADS.md).

- H scores only new observations. The last reply is stored under `terminal_feedback_updates`, separate from feedback used to decide. CT gives half credit for a correct counteroffer type and half for the fraction of correctly predicted opponent chip counts. Missing counts earn no allocation credit. Acceptance and withdrawal require an exact type match.
- All Hanabi methods receive the entire public move log, discard pile and both players' positive and negative card knowledge. An immediate response to our hint means the recipient plays or discards a card in an indicated slot. Critical discards count losses of the last unplayed copy, including misfires. Standard per-color multiplicities for ranks 1–5 are 3, 2, 2, 2, 1.
- CRAFT marks malformed partner turns unscorable. Global progress stays in the offline trace. Use a separate run with `--mute-directors` to measure how much the Builder can do with candidates alone. The Directors still speak and incur the same call budget. The Builder receives no messages.
- C records a same-turn change only if a legal proposal accompanied the first tool request, output reached a later model call and a valid final action followed without repair. Missing evidence yields null. `output_delivered` records transport only. Inline Python classification is heuristic. Direct script execution is counted separately. Rerun detection requires successful invocation of an existing script from a preceding turn.
- `estimated_requests_heuristic` is a planning estimate. `estimated_upper_bound` covers logical calls including partners, before transport retries. The output token ceiling excludes input and separate diagnostic runs. Use explicit budget caps. Paid screening rejects the development Bash probe.

### CRAFT candidate control

See [CRAFT](CRAFT.md) for the v3 identity normalization, replay checks and
limitations of the candidate list as a test of communication.

Use a new run ID for v3. Builder instructions specify how to copy the
second coordinate. Both the bare endpoint and an explicit `span_to:` label
are accepted. Unknown block codes still go through the simulator unchanged.
The CRAFT loader redirects simulator debug output to logging so the host
console encoding cannot reject a placement when printing the span arrow.
Discard v1 comparisons affected by GBK output errors or partner parse failures.

Run the offline control before interpreting Director scores. It withholds all
Director messages and selects the first, last or a uniformly sampled visible
candidate (ten seeds for the random policy). An empty list triggers a clarification.
It uses no model calls. The target is inspected only for evaluation.

```powershell
.venv\Scripts\python.exe scripts/audit_craft_candidates.py --split screen --out runs/offline_verify/craft_candidates.csv
```

With the pinned CRAFT revision, the first candidate alone scores 0.9848 on
`structure_008`. On `structure_013` and `structure_020`, four and two target spans
respectively include cells where the upstream simulator forbids large blocks.
The first-candidate control runs out of moves for the last 12 and 3 rounds,
respectively. Candidate selection alone can produce high scores or stall.
Keep these diagnostics separate from evidence for a Director intervention.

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

### Parallel queue for CT, Hanabi and RHS

The following preview checks the three manifests and dependencies locally.
It makes no model calls. Remove `--dry-run` to start a **paid** batch. These
example IDs refer to new runs. Reuse the original command and queue directory
for an interrupted batch. A changed plan or changed frozen code needs new IDs.

```powershell
.venv\Scripts\python.exe -X utf8 scripts/run_social_tom_parallel.py --dry-run `
  --queue-dir runs/parallel/socialtom_state_pool_p1 --max-balance-drop 15 `
  --concurrency 24 --max-concurrency 24 --docker-concurrency 6 `
  --job "ct --run-id ct_acff4_screen_rules2_p1 --split screen --arms A C F F4" `
  --job "hanabi --run-id hanabi_acff4_d05d06_iggi --split screen --items hanabi_d05 hanabi_d06 --partners iggi --arms A C F F4" `
  --job "rhs --run-id rhs_acc1c2_s03_p1 --split screen --limit 1 --arms A C C1 C2"
```

Each job starts with eight episode slots in this example. As jobs run out of
work, their unused initial shares become available to jobs with pending episodes,
subject to job caps and rate-limit recovery. The shared ceiling
limits concurrent episodes across the jobs. Active requests can be lower while
episodes run tools or wait for the simulator. The Docker limit covers workspace
commands. Hanabi uses a separate HLE simulator per active game.

Inspect local progress and the shared balance delta without making a request.
Each job reports active phases, the longest active episode, idle time,
request failures, input and output token totals. Long streamed answers can
remain active while the time since the latest chunk stays low.

```powershell
.venv\Scripts\python.exe scripts/run_social_tom_parallel.py --queue-dir runs/parallel/socialtom_state_pool_p1 --status
```

The shared `balance.json` tracks the account's maximum observed drawdown in USD.
Each run links to the same ledger through `shared_balance.json`. Count the
drawdown once. Other spend on the same account can contribute to it. Polling,
delayed settlement and in-flight requests can cause overshoot. Reaching the
threshold stops new requests. Completed episodes and all issued requests remain
in their individual run directories. Resume skips complete episodes. An
interrupted episode can incur new charges when restarted.

An optional `$env:SOCIALEXEC_RETRY_STREAM_DISCONNECT='1'` permits one retry of
an interrupted network stream without a reported usage record. A server can
accept and charge for a request before it disconnects. Keep the same setting
on resume. New manifests freeze this choice, the streaming mode and runtime
hashes. The workspace uses its frozen local Docker image ID throughout the
batch. Every command still gets its own isolated container.

Use `usage_summary.csv` and `journal_*` columns to count physical requests.
`accepted_failed_unknown_usage` flags accepted attempts ending without
reported usage. Keep their costs unknown. Reasoning is part of output.
Cached tokens are part of input. For a cache rate use `cached_input_tokens`
over `cache_reported_input_tokens`. The coverage count is
`cache_reported_requests`. A blank cache total means there was no cache
report. For batches sharing an account over overlapping times, use one
balance interval across the queues. Adding the drawdowns double counts spend.

For new runs, a live episode's `cost_usd` covers its final worker attempt,
including transport retries. An unavailable price leaves the field null.
Some older transcripts wrote a zero when no price was available. Include
earlier worker attempts and unfinished games using the physical request log.
The summary separates errors that reached `episodes.jsonl` from entries
in `attempt_errors.jsonl`, which also contains retries before success.
Resume from the original directory with the manifest, usage journal and
balance ledger intact. A completed status requires the planned records.

In new CT, Hanabi and RHS runs, a request made during a focal decision
carries `turn_idx` (the seat's decision number) and `round_no` (the
environment's turn). HTTP retries and format repairs share the decision
number. The live status adds a `decision` object while that seat is acting,
with separate input and output counts for completed request attempts.
An automatic play may have zero requests. The active task also exposes
episode-level input, output and reasoning tokens. The legacy `tokens`
field is an alias for output only. No prompt or hidden game state is copied
to this progress object.

Use `matched_profiles.csv` for comparisons on the intersection of **all**
scored arms, overall and by partner. `paired_comparisons.csv` uses each
two-arm intersection. It reports the planned count, the count scored only
on each side, the count scored on neither side, and input and output totals
for the paired sample. The two weighted ratios divide the left total by the
right total after valuing output at 4 or 5 times the uncached input price.
They are sensitivity estimates. `scoring_exclusions.csv` identifies pending
records, unresolved errors, parsing failures and unverified scores. A
Hanabi team losing its last life earns zero. An illegal action with no
successful repair has no native score and is excluded from paired means.

The [December 20 development report](../../reports/SocialExec_20261220/README.md)
separates the paired screen, fixed-history probes and continuation tests.
In particular, prior observations can expose information that is no longer
recoverable from the current view and public moves. The Hanabi memory
comparison shows both text and execution arms the same older observations.

Run this offline audit against the recorded runs. It writes tables to a separate
directory and never runs commands recovered from model transcripts.

```powershell
.venv\Scripts\python.exe scripts/audit_social_tom_work.py `
  runs/ct/ct_acff4_screen_rules2_p1 runs/hanabi/hanabi_acff4_d05d06_rules2_p1 `
  runs/rhs/rhs_acc1c2_s03_p1 --out runs/parallel/socialtom_state_pool_p1/audit
```

`scores.csv` marks units with a score for every planned arm. `arms.csv`
uses these units for mean scores and all completed decisions for focal token
usage, including failed games. `turns.csv` reports individual decisions.
Repeat document access means the same recognized path was accessed on an
earlier turn of the same episode. `repeat_library_doc_turns` tracks static
README, guide, game and pool markdown files under `lib/`. For `task.md`,
`same_task_doc_turns`, `changed_task_doc_turns` and `unknown_task_doc_turns`
compare the current input digest with the previous read. A turn can include
both a library reread and a changed task. Commands that also perform other work
are reported separately. Static analysis can miss dynamic paths or infer a
call inside an untaken branch. `after_first_*` includes format repairs.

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
.venv\Scripts\python.exe -X utf8 -m socialrsi hanabi run --run-id hanabi_iggi_pilot --split screen --limit 1 --partners iggi --seats P0 --arms A C --max-balance-drop 2.00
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
