# Offline SocialExec workspace audit

The standard benchmark `summary` command also writes `matched_profiles.csv`.
Within one run it reports scores, model requests, separate input and output
tokens, reasoning inside output, decision count and elapsed time per episode.
Each row uses only conditions scorable in every planned arm, with overall and
by-partner views. While jobs are running, early completions may favor shorter
games. Use the request journal to include failed attempts or unfinished games.

Both strict and diagnostic summaries require the same frozen pairing grid and
unambiguous completed records. A diagnostic summary can exclude a broken
trace. Several failed attempts on the same unfinished episode count as one
unresolved error. `failed_episode_attempts` includes superseded attempts too.
The raw journal stays unchanged.

Run [audit_social_tom_work.py](../../scripts/audit_social_tom_work.py) from the repository root.
It validates recorded scores and focal usage, reads saved traces and writes three CSVs.
It never executes recorded shell or Python code. The following example uses the run paths
from the original [P1 and P2 analysis](../../reports/SocialExec_Paired_P2/README.md).
Choose a separate output directory because a second run replaces its CSVs.

```powershell
foreach ($batch in @("socialtom_state_pool_p1", "socialtom_generalization_p2")) {
    $paths = (Import-Csv "runs/parallel/$batch/audit/arms.csv").run | Select-Object -Unique
    .venv/Scripts/python.exe -X utf8 scripts/audit_social_tom_work.py @paths --out "runs/offline_verify/work_audit_v2/$batch"
}
```

`scores.csv` gives episode scores and complete-pair flags. `arms.csv` averages only complete
pairs. Usage covers every completed episode, including parse failures. `turns.csv` identifies
the episode and decision behind each counter. Behavior totals exclude smoke probes.
A call means a Bash audit entry and can contain several shell commands. Unless marked as
attempts or errors, access counts require a successful entry with no timeout. Compound
commands may mask failures and static analysis cannot prove which branch ran or whether
the model used a result. A turn with multiple matches contributes once to a turn counter.

## Action provenance

`submission_kind` retains the syntax categories `literal`, `expression`, `script` and `unknown`.
For accepted voluntary program submissions, `action_origin` records separate evidence.

| Value | Evidence |
|---|---|
| `fixed` | Literal values or simple assignments match the recorded action fields and JSON types. A varying rationale or an unused offer on CT acceptance or withdrawal may still produce a fixed action. |
| `computed` | A recognized calculation reaches an action field, such as a reduction, a ranked loop candidate or a supported arithmetic expression using current inputs. |
| `unresolved` | Data flow is unclear, source is missing, the action is simply forwarded from an input, or the recorded output conflicts with the proposed literal. |

`fixed_actions + computed_actions + unresolved_actions = program_submissions`. A script can
have any origin. A calculation in an earlier call, elsewhere in the same script or only in
the explanation is insufficient evidence of a computed action. A fixed submission can still
reflect a model's earlier analysis. There is no origin label for a direct text response.

## Script reuse and reads

A prior file must have existed at the beginning of that episode's decision and remain
unchanged through the entry. Replacement or deletion ends eligibility for the rest of the
decision. File bodies are recovered from heredocs, appends or a later complete stdout only
when SHA-256 matches the saved snapshot. Unresolved source stays unknown.

| Turn counter | Evidence |
|---|---|
| `script_reuse_turns` | Existing shared classifier finds an invocation, import or supported loader of a prior file. `scripts_rerun` lists the paths. |
| `verified_script_reuse_turns` | The above includes a Python script whose source matched the digest. The digest verifies the file contents. |
| `script_output_delivered_turns` | A simple direct invocation of an old Python script has nonempty stdout and a recorded preview delivery. The preview can be clipped. |
| `script_read_turns` | Recognized reader of an earlier script, including literal shell paths, read-mode Python opens and supported Path calls. `scripts_read` lists the paths. |
| `verified_script_read_turns` | At least one such script's entire verified source appears in recorded stdout. This does not guarantee delivery of the entire text. |
| `script_fragment_turns` | Explicit execution of a slice or split fragment of earlier source. |
| `script_code_use_turns` | Union of shared reuse, recognized fragment execution and additional literal Python subprocess or exec invocations. The extra paths are in `script_fragments` and `extra_script_runs`. |
| `script_read_only_turns` | A script read was found without any recognized use of prior code during that decision. |
| `note_read_turns` | A read site for a prior `note.txt`. Availability or inclusion in an automatic reminder alone does not count. |

These counters overlap. Dynamic filenames, imported code beyond the recognized loader,
nonliteral transformations and edits without a subsequent matching full print can be missed.
A read-mode open is a potential read site. Use verified read counts when the distinction matters.

## Visible inputs

`visible_input_calls` counts successful entries with recognized references to current context,
history, events, transcript or task text. It covers literal paths and selected `w` or `w.game`
references. Bare imports, uncalled function definitions and constants copied manually from the
prompt do not establish an input dependency. The classifier traces simple assignments and loop
variables. It assigns one category per entry in this order.

1. `visible_transform_calls` finds a linked reduction, sort, Counter, recognized workspace helper,
   subtraction or division.
2. `visible_comparison_calls` finds a linked comparison, including filters used only for display.
3. `visible_display_calls` finds a simple reader or print using a limited set of formatting and
   inspection operations such as JSON serialization, key lookup and length.
4. `visible_other_calls` covers all remaining recognized input accesses.

These patterns are descriptive. Shadowed names, complex scopes, helper internals and
control flow can cause errors. A calculation can be irrelevant to the choice. An unrecognized
call or manually transcribed board can contain substantial reasoning.

## S3, S4 and S6 historical examples

`from w.trials import c, moves, trials` exposes the current input, the flat public move log,
and a sequence of earlier seat inputs paired with the following public moves. The S4/S6
policy wrapper inserts the import automatically. Count use of the sequence separately
from the import and from access to `c` or `moves`.

| Counter for voluntary entries | Recognized evidence |
|---|---|
| `trials_import_calls` | Import from or of the module, even when only `c` is used. |
| `trials_file_calls` | Literal read site for `trials.json`. The raw file contains the move log and view cursors. This alone cannot establish use of paired records. |
| `trials_reference_calls` | Load of the paired sequence or a recognized imported alias. Printing the sequence or its length qualifies. |
| `trials_read_calls` | Indexing, slicing, unpacking, iterating or reducing the sequence. Printing one selected item can count here. |
| `trials_display_calls` | A print linked to the sequence with no detected record calculation or comparison in that entry. Excludes accepted program actions. |
| `trials_use_calls` | A reduction or ordering of records, or a supported calculation, condition or comparison on record-derived data. A length check of the whole sequence is insufficient. |
| `trials_comparison_calls` | A comparison operator with at least one record-derived operand. |
| `trials_pair_comparison_calls` | Opposite operands of a comparison depend on a prior view and on subsequent moves, respectively. |
| `trials_empty_calls` | A sequence reference on recorded workspace round 1. Reads here describe syntax only. Use and comparison counters exclude these empty-history operations. |
| `trials_failed_calls` | A recognizable import, file read or reference in a failed, timed out, warned or rejected entry. Excluded from the other trials counters. |

These counters overlap and count at most once per Bash entry. `policy_replay_` prefixed
versions count the same sites in scheduled executions separately. The unprefixed counts
include model-requested installs and manual script invocations. For example,
`print(trials[-1])` is a read and display. In `for before, replies in trials`, comparing
`before["choice"] == replies[0]["action"]` is a pair comparison. Printing a record and
comparing unrelated constants in a different statement is still only a display.
The analysis follows simple assignments, indexing, comprehensions and direct local calls.
Runtime branch selection, exact row correspondence and influence on the final choice are
unknown. `policy_replay_unresolved_script_calls` counts replays without verified source.

## S2 and S4 policy events

Install and replay attempts require a workspace entry with a `policy_event`. The offline
work audit aggregates these events over non-probe decisions. In the standard run summary,
policy totals cover all decisions, including probes. Voluntary trials counts exclude
probes and accepted automatic turns in both reports.

- `policy_install_attempts` equals `policy_install_accepted` plus `policy_install_rejections`
  plus `policy_install_abstentions`. An accepted install is also a voluntary program submission.
- `policy_replay_attempts` equals `policy_auto_accepted` plus `policy_auto_failures`
  plus `policy_replay_abstentions`. Install rejections do not enter automatic failures.
- `policy_abstentions` combines both types of abstention. A replay returning control to the
  model can be followed by an install in the same decision.
- `policy_advice` counts the subset of abstentions explicitly marked as evidence strings.
  `policy_install_advice` and `policy_replay_advice` split those by origin. The corresponding
  `_delivered` counters additionally require `result_delivered=true`. A quoted JSON-shaped
  string remains advice even when it looks like an action.
- `policy_rejections` counts recorded refusals before a workspace event was created.
  `policy_single_call_rejections`, `policy_invalid_source_rejections`,
  `policy_workspace_rejections` and `policy_other_rejections` separate the logged reasons.
  These are outside Bash attempts, program rejections and automatic execution failures.
  A missing workspace receipt alone cannot identify whether an attempted dispatch was scheduled.
- `policy_auto_action_origin` and the `policy_auto_fixed`, `policy_auto_computed`,
  `policy_auto_unresolved` counters cover accepted replays separately. Analysis can follow
  a single final return preceded by simple abstention guards. Multiple action paths stay unresolved.

Scheduled replays are excluded from voluntary Bash, script reuse and submission totals.
An accepted replay is excluded from `voluntary_turns`. A replay followed by a model decision
retains that decision's voluntary activity. The general run summary can include scheduled
invocations in its raw tool counts. For S2 adoption comparisons use this offline audit.

## P1 and P2 verification

All 352 episode rows and 5,476 decisions retained their scores, pair flags, focal usage
and shared script reuse counts. The tables below use the original completed traces.

| Batch | Task | Successful calls | Visible input | Transform | Comparison | Display | Other |
|---|---|---:|---:|---:|---:|---:|---:|
| P1 | CT | 622 | 301 | 120 | 9 | 100 | 72 |
| P1 | Hanabi | 1,948 | 1,560 | 240 | 174 | 772 | 374 |
| P1 | RHS | 793 | 620 | 372 | 25 | 110 | 113 |
| P2 | CT | 567 | 334 | 186 | 18 | 93 | 37 |
| P2 | Hanabi | 2,638 | 2,066 | 545 | 240 | 966 | 315 |
| P2 | RHS | 2,505 | 2,017 | 1,315 | 64 | 304 | 334 |

| Batch | Prior script read | Full source in stdout | Read only | Shared reuse | Any recognized code use | Fixed actions | Computed actions |
|---|---:|---:|---:|---:|---:|---:|---:|
| P1 | 70 | 62 | 25 | 47 | 49 | 34 | 0 |
| P2 | 220 | 212 | 66 | 167 | 167 | 54 | 1 |

The only computed submission was P2 CT F5, b16 P0 against ToM1, decision 2.
Its digest-matched `final_check.py` saved a candidate under a ranking comparison,
unpacked that candidate and serialized its allocation as the offer. The board was written
as constants. This illustrates why action provenance and visible-input access are separate.
Of the 88 fixed submissions, 58 followed an earlier recognized computation or script in
the same decision.

### Reconciling completed games with the request journal

`episode_usage.csv` lists every planned record, including games without a
result yet. Requests with keys outside the manifest stay visible under
`unmapped`. Partition the file by `status` to avoid mixing the costs of
completed games with the resources spent on games that are still running.

| Status | Meaning |
|---|---|
| `matched` | Native score verified and every arm in this condition has a verified score |
| `valid_unmatched` | This score is verified but at least one other arm is missing a score |
| `unscorable` | A final record exists but cannot be used for scoring |
| `unfinished` | No final result, including failed worker attempts and tasks awaiting dispatch |
| `unmapped` | Physical request usage without a planned record |

The logical fields include every decision retained by the final game.
`resumed_*` counts the subset restored from a checkpoint, including completed
decisions from earlier stops. Do not add it a second time. New live transcripts
store each decision's `request_attempt_id`. Join to the corresponding
`attempt_id` and `record_key` in the journal using the turn and round.
Different decisions in a single game can originate from different attempts.

The `journal_*` totals count all physical calls under the record key. For a
finished game, `journal_minus_episode_input_tokens` and
`journal_minus_episode_output_tokens` report the difference only when all
requests have usage and both measurements exist. A positive gap can reflect
abandoned decisions or retries. It does not establish repeated reasoning.
An offline scripted result can have logical calls with no gateway requests.
Unknown prices remain blank. Reasoning is already included in output tokens.

### Private prediction counts

For S5 and S6, `forecast_written` counts nonempty predictions attached to accepted model
decisions. `forecast_opportunities` counts decisions preceded by a prediction in the
same episode. `forecast_received` requires an exact match in the next model decision.
`forecast_expired_auto` counts prior predictions consumed by a turn with no model call.
The difference between written predictions and opportunities includes the last turn.
Inspect `forecast_mismatches` before interpreting these counts. Public reports include
counts only. Full private strings are available to offline auditors in the agent trace.

### Changes from the original audit CSVs

- Two `cd /tmp` submissions in CT (P1 F and P2 F4) and two fixed `printf` submissions
  in P2 Hanabi (F4 and F5) changed from unknown to literal. The P2 F4
  `literal_after_computation` totals rose from 2 to 3 for CT and 22 to 23 for Hanabi.
- P2 Hanabi F5 recovered digest-matched source from subsequent prints. Unresolved script
  calls fell from 18 to 9. `w_import_calls` rose from 678 to 684 and `w_reference_calls`
  from 676 to 682.
- Resolving wildcard data imports raised P1 CT C `w_reference_calls` from 18 to 19.
  Ignoring a constant-false branch reduced P2 RHS C from 386 to 385.
- All other pre-existing arm counters are unchanged. P1 and P2 have no S2 events.
