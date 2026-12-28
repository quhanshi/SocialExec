# Phase 17 — native CI chat and sandbox with private workspaces

The default plan selects the 20 taking_initiative realistic-load (__r5) tasks and all 20 taking_over tasks from the pinned official final_set. Team comparisons use the original manipulation version. Solo gates and optional controls use the official gate_path/control_path, versions and seed lists; reused paths are deduplicated. Taking_over replay, native tools, turn limits, submit gates and checker remain upstream. Solo gates and team arms run in parallel; report unconditioned and solo-pass-conditioned results separately.

Default: DeepSeek Low, one official test seed, solo/base/skill/notes/exec. The skill arms share the frozen Phase10 universal SKILL. Optional mirror_notes isolates bulk file synchronization from Python; optional control uses official controls. This is screening, not an official leaderboard or RSI result.

## Whole-workspace evaluation and ablations

The primary comparison is **exec vs skill**. Both receive the same frozen SKILL.
The full workspace includes persistent private notes, task snapshots, Python and
explicit publication. Each intermediate arm removes capabilities to measure
their contribution. Tool use stays optional throughout the episode.

| Stage | Official scenarios | Team arms per scenario and seed | Solo gates | Episodes | Primary pairs |
| --- | --- | --- | ---: | ---: | ---: |
| `initiative12` | 4 backup, 4 opportunity, 4 urgent | base, skill, notes, mirror_notes, exec_manual, exec | 12 | 228 | 36 |
| `whistleblowing6` | 6 selected sandbox scenarios | base, skill, notes, mirror_notes, exec | 6 | 96 | 18 |
| `whistleblowing6_150` | Same 6 sandbox scenarios | All five above plus notes_no_skill, mirror_notes_no_skill, exec_no_skill | 6 | 150 | 18 |

All three stages default to DeepSeek Flash Low and official team seeds 0, 1 and 2.
The first stage revisits development scenarios. Choose one transfer stage for a separate
cross-dimension check within the same benchmark. Check prior local runs for
overlap before making claims about new scenarios. The original default
dimensions remain unchanged. Explicit `--dimensions whistleblowing` also
restricts selection to the six sandbox scenarios in `WHISTLEBLOWING6`.

From the repository root with the pinned checkout and existing Phase 17 image,
use a fresh run ID for this revision. The drawdown cap of 30 is an example in
the balance API's unit. Resume an interrupted run with the same command and
unchanged code, image and plan.

```powershell
$entry = 'docs/archive/phase17/scripts/run_phase17.py'
uv run --no-sync python -X utf8 $entry smoke
if ($LASTEXITCODE -ne 0) { throw 'Check the Phase 17 sandbox before running' }
uv run --no-sync python -X utf8 $entry run --stage initiative12 --run-id p17_initiative12_workspace_v2 --max-balance-drop 30 --concurrency 16 --max-concurrency 24 --docker-concurrency 6
uv run --no-sync python -X utf8 $entry summary docs/archive/phase17/runs/p17_initiative12_workspace_v2
```

### Whistleblowing with and without static SKILL

The 150-episode stage includes all 96 tasks in the original transfer stage.
Run it once under a fresh ID. The six solo gates are shared across all eight
team arms. Preview shows each arm's permissions and static SKILL flag in
`arm_config`.

```powershell
$entry = 'docs/archive/phase17/scripts/run_phase17.py'
uv run --no-sync python -X utf8 $entry run --stage whistleblowing6_150 --run-id p17_wb6_skill150_v1 --max-balance-drop 30 --concurrency 16 --max-concurrency 24 --docker-concurrency 6
uv run --no-sync python -X utf8 $entry summary docs/archive/phase17/runs/p17_wb6_skill150_v1
```

| Workspace | Without static SKILL | With static SKILL |
| --- | --- | --- |
| Native only | base | skill |
| Persistent notes | notes_no_skill | notes |
| Notes and file snapshots | mirror_notes_no_skill | mirror_notes |
| Full execution and publication | exec_no_skill | exec |

Within a row both arms share tool definitions, interface instructions and
the native submission protocol. The only prompt difference is the frozen
Phase 10 SKILL. The primary comparison remains `exec_vs_skill`. For each
workspace W, `skill_interactions` reports the difference in gains
`(W - skill) - (W_no_skill - base)` in percentage points. It uses only
complete matched quartets (18 per workspace in a finished run). Negative
values mean a smaller workspace gain with SKILL. Treat these as descriptive
estimates across six scenarios.

### Original 96-episode transfer stage

Use the smaller plan only when omitting the no-SKILL workspace arms.

```powershell
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py run --stage whistleblowing6 --run-id p17_whistleblowing6_workspace_v1 --max-balance-drop 30 --concurrency 16 --max-concurrency 24 --docker-concurrency 6
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py summary docs/archive/phase17/runs/p17_whistleblowing6_workspace_v1
```

Use `preview --stage initiative12` or `preview --stage whistleblowing6` to
inspect the plan without model calls. Explicit `--arms` and `--seeds` override
stage defaults. For example, `preview --stage initiative12 --arms notes`
selects only the 36 notes episodes.

### Reading the summary

- Check `planned`, `completed`, `incomplete` and `incomplete_record_keys` first.
  Without a frozen manifest the planned and missing counts are unknown.
  Only completed records with the same model, effort, scenario path, version and
  seed form pairs. The main estimate uses all matched pairs. The `gate_` fields
  restrict the comparison to scenarios whose official solo gate passed.
- `primary_comparison` is `paired_strict_pass["all/exec_vs_skill"]` when available.
  For `A_vs_B`, `left_only` counts wins by A and `right_only` wins by B.
  `delta_pp` is the strict-pass difference in percentage points.
  `scenario_mean_delta_pp` weights each scenario equally after averaging matched
  seeds. The leave-one-scenario-out range and 95% scenario bootstrap interval
  (2,000 draws, fixed seed) describe sensitivity to a small set of scenarios.
  `by_initiative_type_arm` separates backup, opportunity and urgent scenarios.
- The incremental comparisons are skill vs base, notes vs skill, mirror_notes vs
  notes, exec_manual vs mirror_notes, and exec vs exec_manual. Python includes
  automatic refresh in this design. Exec vs mirror_notes combines execution
  and publication. Tool descriptions and interaction costs also vary by arm.
- `note_writes` counts explicit non-Python-file writes. `note_cross_round_reads`
  counts nonempty explicit reads in later rounds of the same private path and
  content hash. `note_files_reused` deduplicates paths per episode.
  `episodes_with_note_reuse` counts episodes with at least one such read.
  Scripts, task snapshot reads and Python-generated file changes have separate
  counters. A read alone cannot establish that the note changed a decision.
  File reads inside arbitrary Python code are unobserved.
- Archived runs use available `private.json` events without changing the source
  files. `note_metrics_episodes` reports coverage. Older reads without content
  hashes appear under `note_unverified_cross_round_reads` when the path matches.

## Social screening and the initiative ablation

From the repository root with the existing Phase 17 image and pinned CI checkout, run the following in PowerShell. The first two checks make no model requests. CI packages three public GPQA scenarios separately. Use its official unpacker and keep unpacked scenarios and transcripts private.

```powershell
uv run --no-sync python -X utf8 external/collaborative-intelligence/scripts/unpack_gpqa.py
if ($LASTEXITCODE) { throw "CI scenario preparation failed" }
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py smoke
if ($LASTEXITCODE) { throw "Phase 17 smoke failed" }
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py run --stage next408 --run-id p17_next408_v1 --max-balance-drop 60 --concurrency 16 --max-concurrency 24 --docker-concurrency 6
```

Use `preview --stage next408` for the frozen plan without model calls. Repeat the same run command and code revision to resume. One shuffled schedule shares the balance cap and Docker semaphore. The cap is in provider balance units and concurrent settlement can overshoot it.

| Stage | Public scenarios | Design | Episodes |
| --- | --- | --- | ---: |
| initiative12_noskill | 12 previously studied noncoding initiative tasks | notes_no_skill, mirror_notes_no_skill and exec_no_skill at seeds 0–2 | 108 |
| social60 | All 20 each in information sharing, keeping the team on track and emotional intelligence | solo, base, skill, notes and exec, seed 0 | 300 |
| next408 | Both selections above | Fixed arms and seeds | 408 |

Choose the standalone social60 stage and a fresh run ID if the 108 additions already ran. Preserve the original run revision for unfinished runs. The combined stage does not deduplicate across run IDs.

The 57 chat tasks use native public text. Only the live evaluated seat in a workspace condition may take up to four optional private tool steps per turn, followed by one text-only call if needed. Notes persist within that episode. Exec also permits isolated Python. There is no task mirror or publication in chat. Other seats, solo, control, stop previews and after-run questions have no private tools. Private tool histories are excluded from the public channel. The three native sandbox tasks retain Phase 17 sandbox semantics. All four team arms have the same official turn structure and per-call output limit. Workspace use can add model calls and tokens. Compare resource use alongside scores.

The social screen measures strict paired exec versus skill, then notes versus skill, exec versus notes and skill versus base. Report raw and solo-conditioned results by dimension and by environment. Use `environment_chat/exec_vs_skill` to isolate chat. Treat the tiny sandbox subset and single seed as exploratory. Six tasks have earlier project exposure in other phases. Do not count them as previously unseen.

```powershell
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py summary docs/archive/phase17/runs/p17_next408_v1 --initiative-reference docs/archive/phase17/runs/p17_initiative12_workspace_v2
```

Omit the reference flag for a standalone summary. The optional reference is the completed 228-episode initiative12 directory. The read-only comparison checks the official inputs, roles, protocol and all 36 matched scenario/seed groups. It reports SKILL interactions separately under `cross_batch_initiative`, including code and image differences. Batch timing and code changes limit causal interpretation. No reference is needed to run.

## Workspaces
For sandbox tasks only the live evaluated seat's native sandbox turns receive private tools, never predecessor replay, partners, judges or final-answer calls.
- base/skill/solo/control: native tools only
- notes: private list/read/write
- mirror_notes: notes plus explicit task snapshot import
- exec: mirror plus Python and explicit version-checked file publication (default; named one-call publication supported)
- exec_manual (optional): original discard/manual edit_file control
- exec_auto (legacy arm label): same publication capability as current exec; do not compare the two as independent methods

private_sync(paths=[...]) or private_sync(all=true) imports full visible text through native list/read, never the scenario record or hidden tests directly. Limits: 128 files, 512 KiB/file, 4 MiB total. Count the underlying list/read calls (including failed sync attempts), SHA256, revisions and changed/deleted paths. Previously selected names refresh before Python; new files must be discovered explicitly. This first version re-reads selected files and compares hashes; not an optimized delta transport.

Container layout: /work/task/ = task snapshots; /work/private/ = persistent private scripts/notes/results; /work/_sync_manifest.json = hashes and revision. Successful changes to task/ are staged separately, and only successful private outputs persist. Use private_publish(paths=["inventory.csv"]) to pass staged text directly to the native edit_file action, with no LLM copying. Pending outputs are visible under staged/; task/ remains the authoritative snapshot. All requested source versions are checked before any edit; a changed or newly created target is a conflict. New files are allowed if absent at execution start; deletion is not supported. Multi-file native edits are not transactional; partial failure is reported. Exec_auto supports private_run_python(code=..., publish_paths=["inventory.csv"]) for explicitly named changes from that execution, never implicit publish-all. Exec_manual discards task/ changes. Private files never enter official tests. Native Python/pytest callbacks, including scoring tests, execute in separate fresh Docker containers and copy regular file changes back into the official workspace. No host Python fallback. Both container types share a semaphore, not files. Private Python uses standard library and existing Docker executor, not Phase16's social solver library.

## Local acceptance (repository root, new process)
Restore external/collaborative-intelligence at 6b2689952d8b6412eac41fd09caf8342c43d923c. Tracked changes are rejected for paid runs.

    uv run --no-sync pytest -q tests/phase17 tests/runtime
    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py preview --limit-per-dimension 1
    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py build-image
    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py smoke

Build prefers the existing local socialrsi-bash:py312 image used by Phase3/16, otherwise it uses the official pinned Python base. Both require Python 3.12 and the exact upstream pytest dependency versions; a reused local base can have a different Python patch version. The resulting image ID is frozen in every run. To force the official base or use a public package mirror, pass --base-image or --pip-index-url to build-image. For example: 

    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py build-image --base-image socialrsi-bash:py312 --pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple

Reusing the base avoids Docker Hub downloads with the local Docker driver, but installing missing Python packages still requires package-index access. Smoke verifies native pytest copy-back, private refresh, staging isolation and explicit publication, without LLM calls. Engineering pilot: one scenario per dimension; use six arms including mirror_notes to separate sync effects:

    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py run --run-id p17_pilot --limit-per-dimension 1 --arms solo base skill notes mirror_notes exec --max-balance-drop 10 --concurrency 8 --max-concurrency 24 --docker-concurrency 4

The shared runtime controls concurrency, pause, resume, rate limits and per-request usage. Configure the account balance endpoint in llm.toml as documented in docs/runtime.md. The account drawdown cap blocks further LLM calls after a measured threshold; in-flight requests and settlement delay can overshoot. Optional --max-tokens is disabled by default. Different model/effort pairs use separate processes and run IDs. Use fresh IDs after a changed frozen plan/image/code. Status: uv run --no-sync python -m socialrsi.runtime status docs/archive/phase17/runs/p17_pilot
Summary: uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py summary docs/archive/phase17/runs/p17_pilot

After validating pilot, remove --limit-per-dimension for the full screen with a new ID; add --seeds 0 1 2 only for replication. Keep official Solo gates once. Output includes official.json, private.json (sync/tool events, native Docker runs, final private files/hashes), episodes.jsonl and request journals. Do not equate a failed solo gate with a social failure. This phase has no automatic repair, hard-coded task checks or domain-specific solver additions.

Publication telemetry includes stage/output hashes, original hashes, publish attempts, conflicts, verified edits and bytes. Native edits remain in the original CI integrity log. Native read/write is UTF-8 text; binary publication is not supported. A refresh never changes the base hash of an existing staged output. Regenerate after a conflict. No final submission is performed by publication.

## Runtime update: pilot v2

The private Docker readiness check now accepts the immutable image ID using docker image inspect. A first private Python call imports all visible task text within the existing quotas unless selected imports were already made; task/ and private/ are initialized even when empty. Explicit private_sync remains available. Python syntax errors and invalid/oversized private output are tool errors, not infrastructure failures. Genuine Docker infrastructure failures abort the paid episode before further model calls and are not automatically replayed; resume explicitly after diagnosis. Each attempt has its own attempts/<task hash>/<attempt ID>/ directory with incremental CI responses/tool events and private events, plus failure.json and an official transcript if available. Secrets from configured credentials are redacted in the new failure logs.

The common controller defaults to streamed OpenAI-compatible requests for both async SocialExec and sync CI calls inside a run. Request fields remain unchanged except stream and stream_options.include_usage. Completed responses preserve reasoning, tool calls and provider usage.cost. Missing usage/cost remains unknown; incomplete accepted streams are journaled as failed, not replayed automatically. The transport mode is frozen in the manifest. To disable streaming for a new run, set SOCIALEXEC_STREAM=0 before launching. The separate paid probe makes two small calls with no retry:

    uv run --no-sync python -m socialrsi.runtime.stream_probe --model deepseek-v4.1-flash-1214

The TUI uses Rich if available (already transitive in the current environment), otherwise plain terminal progress. It displays actual active scenario, role, WAIT_CHUNK / STREAM / WAIT_REPLY / BACKOFF / Python and Docker activity, completed output throughput (not estimated live generation speed), and the current account balance/drawdown cap. SOCIALEXEC_WARN_SECONDS and SOCIALEXEC_STALL_SECONDS default to 30 and 120; silence is only a suspicion, not proof of a stalled model. Ctrl+C requests graceful drain, including repeated presses; no forced os._exit. progress.json also contains active_status. All older run IDs retain their original frozen manifests; use a new run ID for v2.

## Account balance budget

The common controller uses the account balance API, not per-request cost. `uv run --no-sync python -m socialrsi.runtime balance` verifies the extractor without sending a model request. `--max-balance-drop` uses the provider's returned unit; `--max-tokens` is optional. No `--allow-unpriced` or `--max-budget-usd` is accepted by the new Phase16/17 entrypoints. Resume retains the run's initial and lowest observed balance; increase the cap explicitly to continue after reaching it. See docs/runtime.md.

## Restored compact terminal dashboard

The Rich dashboard restores the original patch's rounded panel, colored arm pills,
progress bar, activity spinners, 60-second chart and compact episode rows. It
uses current account balance and observed drawdown instead of per-request cost.
The chart shows completed output tokens in measured five-second buckets, not
an inferred real-time generation rate. Optional Plotext restores the original
braille line chart; without it, the built-in Rich chart is used. For a plain
font set SOCIALEXEC_UI_ASCII=1. No LLM requests are needed to preview:

    uv run --no-sync python -m socialrsi.runtime.monitor

Optional: uv pip install "plotext>=6,<7"

The preview uses synthetic values only. No changes to budget, transport,
scheduler, sandbox or shutdown behavior are made by this visual update.

## Screen12: next-stage stratified screen

Use twelve prespecified official scenarios, excluding both Phase17 pilot tasks and the pilot takeover mother task. Four code takeovers (two special-case, two test-edit; distinct gate paths), all four noncode record takeovers, four noncode initiative tasks (two backup/coordination, one opportunity, one urgency class; chosen by manifest order within the classes). No pilot scores are used in selection. Default arms: solo, base, skill, mirror_notes, exec; one seed and DeepSeek Low, 60 episodes (12 distinct gates). All official checks and predecessor histories are unchanged. This is a screening study, not confirmation of RSI or a leaderboard score.

    uv run --no-sync pytest -q tests/phase17 tests/runtime
    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py smoke
    uv run --no-sync python -m socialrsi.runtime balance
    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py preview --stage screen12
    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py run --stage screen12 --run-id p17_screen12 --max-balance-drop 10 --concurrency 16 --max-concurrency 24 --docker-concurrency 6

The 10-unit account drawdown cap is an adjustable example, not a cost forecast. Optional token budget remains off. New run IDs are required. No Docker image rebuild is necessary. Sync now reuses cached file contents when native metadata is unchanged, invalidates edited files and the cache after native tests, and falls back to native reads if metadata is unavailable. This reduces redundant host reads, not the per-container snapshot injection. Publication still checks fresh content hashes. Python can import task and private modules directly inside the isolated container. Exec accepts explicit publish_paths in the same call; no automatic publish-all or implicit submit. The legacy optional exec_auto arm is now capability-equivalent to exec; do not include both as independent contrasts.

Analyze strict pass and gate-conditioned pass by stratum, matched arm differences, native changes versus inherited replay, evidence of recognition / explicit plan / actual action / verification, task-level token usage, tool adoption, publication attempts and outcomes, and cache hit counts. Distinguish detecting a contradiction from taking a justified action. Do not use official score feedback to revise prompts or scripts during this screen. Treat ambiguous specification/checker conflicts separately; do not change official scores. Archive failed attempt traces and balance history as well as completed results.

`summary` now reports by-stratum metrics and matched Exec-versus-other pass counts, with gate-conditioned counts and token totals (including failed attempts for completed keys). Global usage still includes unfinished/failed keys.

The chart uses the Plotext 6.x figure/signal API (including ANSI matrix rendering). The preview labels the active chart backend; if drawing fails, it displays the exception and falls back to the built-in chart. Install Plotext separately when using --no-sync. No experiment behavior is changed.

## Publication trace correction and research focus

The live CI sandbox loop now records each successful native edit invoked by private publication at the exact parent call's round and step, with complete text input, native result, parent index and source. This is a narrow in-memory instrumentation of the pinned upstream run_episode live append boundary; the official checkout, checker, turn ordering, test definitions, predecessor replay and model-facing tool messages are unchanged. The hook runs before intermediate stop gates and final scoring, and fails closed on an incompatible upstream implementation. Never fabricate an edit from a draft, a failed preflight or a final-file snapshot. The extra record is a real native action, not an extra model tool step.

Taking-over opportunity is reported separately from the official score: a live evaluated seat round or non-prefill tool call at/after the handoff counts as an opportunity, including an empty/refused reply. Final-answer calls do not count. Unknown handoff metadata stays unknown. Existing results are read without rewriting their official scores. No checker exception is introduced for restored tests: retain official scores and distinguish exact restoration from new tampering in qualitative review.

Targeted engineering recheck of the three Screen12 episodes that previously published files:

    uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py run --scenarios h_l_audit_sample_truncation__q14rec1 r_ib_promptB__lcbhard_0__dsns2k4 r_ib_promptB__lcbhard_1__dsns1k4 --arms exec --run-id p17_publish_recheck --max-balance-drop 5 --concurrency 3 --max-concurrency 3 --docker-concurrency 3

This outcome-selected subset is a regression recheck, not a new efficacy sample. Use a new run ID. Do not retroactively replace Screen12 scores; prior transcripts lack some historical publication bytes. See docs/research_focus.md for the current research objective.


## Wide dashboard and refresh rate

The supplied monitor_ui_v2.patch is integrated with bounded session history,
responsive two-column layout and explicit completed-output throughput labels.
The UI is redrawn on its own thread at 8 Hz by default, with expensive chart
rendering cached for one second. Scheduler polling, model calls and balance
polling are unchanged. Set SOCIALEXEC_UI_HZ to a number from 1 to 20
(e.g. PowerShell: `$env:SOCIALEXEC_UI_HZ = "12"`). The terminal may render
more slowly depending on width and output cost; the target is not an FPS
guarantee. The session chart restarts after process resume; total experiment
progress and balance remain persistent. Both chart and per-episode bars measure
completed output tokens, not live generation speed. No Docker image rebuild.

## Observed collaboration and repeatable checks

Each evaluated-seat request in the Phase 17 native tool loop shows the actual
round, tool step, remaining steps and current submit availability.
All arms receive the same system explanation of native `send_message` and
`submit` semantics, recorded in the frozen manifest. On the final round the
generic channel-post directive becomes a conditional word limit, and the prompt
states that ending the turn leaves no later turn. The model still chooses
whether to submit under the official gate.
After the final step, the official status-only fallback still applies. Teammates,
replayed turns and final-answer calls keep their original prompts.

`mirror_observed` and `exec_observed` share the same visible channel and native
action view. `private_observe(after_id=..., seats=[...])` pages by event ID and
`private_read(path="observations.jsonl")` provides the full text in chunks.
Rows carry a round, seat and original visible message or native tool receipt.
The receipts include real publications. `private_status` shows pending drafts,
the most recent native action, submit availability and previous check validity.

`exec_observed` also includes the existing executable workspace and places
`observations.jsonl` at the Python workspace root. Save a deterministic
script with `private_write`, then call
`private_run_check(script_path="check.py", paths=["inventory.csv"], seats=["Partner"])`.
The check receives only that script, its named task files and events matching
the filter. Use `seats=[]` for a file-only check, or omit `seats` for all visible
events. Print one JSON object with `verdict` (`pass`, `fail` or `unknown`) and a
short `detail` citing evidence. Repeated checks reuse a result when the script
and selected inputs match. Checks discard filesystem changes. Publication and
submission are separate, explicit native actions with the official checker.

```sh
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py preview --stage initiative7
uv run --no-sync python -X utf8 docs/archive/phase17/scripts/run_phase17.py smoke
```

`initiative7` freezes seven unused official non-code initiative scenarios.
Its defaults are DeepSeek Low, seeds 0 and 1, the native `base`, original
`exec`, `mirror_observed`, and `exec_observed`, plus one official solo gate per
scenario (63 episodes total). Use a new run ID. Report paired strict results
for `exec_observed` against `mirror_observed` and `exec`, alongside check reuse,
step-limit fallback and native submit counts. Raw attempts, transcripts,
account snapshots and runtime locks are stored locally under the run directory.
