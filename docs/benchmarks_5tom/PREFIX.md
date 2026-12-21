# Fixed-prefix diagnostics for CT, Hanabi and RHS

Use [the replay script](../../scripts/replay_social_tom_prefix.py) to compare one fresh decision
per arm on the same public history. These are selected development cases from
[P1](../../reports/SocialExec_Paired_P2/P1.md) and [P2](../../reports/SocialExec_Paired_P2/README.md).
They measure immediate consequences. Repeated samples of a selected failure cannot establish a
change in full-game performance.

## Choose decisions

Use `batch:item:seat:partner:source_arm:global_turn`. Copy the fields from the relevant
`ct_events.csv`, `hanabi_events.csv` or `rhs_events.csv` in the report's `p1` or `p2` directory.
CT and Hanabi use the 1-based global move number, including the partner's moves. Pick a row with
`focal=True`. RHS uses the 1-based simultaneous round. The source arm selects the original history.
The arms supplied to `--arms` each make an independent new decision.

Run from the repository root in PowerShell. This example verifies four decisions, prepares
60 samples and makes zero model or billing requests.

```powershell
$study = @(
  "--case", "p2:ct_b32:P1:ToM0:C1:4",
  "--case", "p2:ct_b45:P1:ToM0:F4:2",
  "--case", "p1:hanabi_d06:P0:hle_simple:C:11",
  "--case", "p2:rhs_s03:seeker:WSLS:C1:40",
  "--arms", "A", "C1", "S0", "S1", "S2",
  "--repeats", "3", "--run-dir", "runs/prefix/diagnostic"
)
.venv\Scripts\python.exe -X utf8 scripts/replay_social_tom_prefix.py @study --dry-run
```

Alternatively use `--cases-file cases.txt` with one selector per line. Blank lines and lines
starting with `#` are ignored. Keep the original `runs/parallel` queue manifests, per-benchmark
run manifests, episode rows and transcripts. Set `--runs-root` if that tree was relocated.
The selected benchmarks require their [pinned environments](README.md) even for offline replay.
Check `workspace_ready` and `preview_manifest.json` before sampling.

## Replay earlier seat views for S3 and S4

By default, `screen_prefix_v1` starts with an empty workspace archive. The target decision
still has its public move history and original decision number. With a registry that includes
S3 and S4, use `--prior-views` to supply their `w.trials` archive. Use a separate run directory.

```powershell
.venv\Scripts\python.exe -X utf8 scripts/replay_social_tom_prefix.py --dry-run --prior-views `
  --case p2:ct_b32:P1:ToM0:C1:4 --case p1:hanabi_d06:P0:hle_simple:C:11 `
  --case p2:rhs_s03:seeker:WSLS:C1:40 --arms A S1 S3 S4 `
  --docker-concurrency 1 --run-dir runs/prefix/trials_diagnostic
```

The `screen_prefix_prior_views_v1` protocol reconstructs the selected prefix during preflight.
Immediately before each **earlier decision by this seat**, it copies the native shell projection
and public moves visible at that time. Each trial workspace receives these projections in order
through its normal turn initializer. There are no earlier model calls, tool executions, files,
saved policies or private messages. Methods without the trials interface keep their normal
fresh inputs. All arms still make only one new decision.

In `from w.trials import c, moves, trials`, `c` is the target context. Each `(before, replies)`
contains the earlier context and the public moves from that decision up to the next decision by
the same seat, including its own move. A partner opening before this seat's first action appears
in `moves` only. The example yields 1, 5 and 39 trials respectively. In RHS, each completed
simultaneous round is one public row. The target round's opponent draw stays outside the archive.

The manifest records `prior_view_count` and `prior_views_sha256` in the case and each task.
The hash covers the ordered earlier seat projections including their public move prefixes.
The current view retains its own `visible_sha256`. The offline summary checks counts and matching
digests, reports the protocol, and lists both hashes in `reference.csv`. Duplicate observations
in this protocol must match both hashes. To resume, keep the same switch, code and options.
This diagnostic tests access to earlier visible evidence. It cannot measure the value of a
policy actually installed on an earlier turn.

## Run or resume metered sampling

The following command **uses the gateway**. The example uses an account drawdown limit of
one billing unit. The controller stops admitting new work based on observed spending. Concurrent
account activity, in-flight calls and delayed settlement affect the final amount.

```powershell
.venv\Scripts\python.exe -X utf8 scripts/replay_social_tom_prefix.py @study --live --max-balance-drop 1 --concurrency 4 --max-concurrency 8 --docker-concurrency 2
```

Use `--stop-at` with an ISO 8601 timestamp including the timezone to pause scheduling and drain
active samples. `--max-tokens` limits aggregate recorded usage. The first source supplies the
default model and effort. The current suite supplies the common per-decision budget. Rerunning
the live command in the same directory skips completed keys. The controller rejects changes to
the frozen manifest. Use a new directory for changed conditions or code.

## Interpret the records

Preflight replays the original focal moves through the native engine and independently regenerates
each partner move. It checks the recorded events, the saved partial observation summary and
the result of the original move through the immediate response. The agent receives a fresh
copy of the current seat view and full public history. Source scripts, private files, target
actions, future moves, partner identifiers, seeds and hidden scoring data stay outside that view.
The original turn number is preserved. A method that saves code can use it within this decision.
There is no earlier policy file or subsequent decision on which to assess reuse.

* `frozen_manifest.json` stores `extra.cases[case].original`, the local reference outcome, and
  `visible_sha256` to help identify duplicate visible histories across cases.
* `episodes.jsonl` stores one completed decision per `record_key`. Group by `pair_key` for a
  case and repeat across arms. Filter unresolved transport errors separately. Count
  `parse_failed` explicitly. Those completed attempts have a null `outcome`.
* CT `outcome.focal_gain` and `other_gain` are offline chip utility changes for the selected
  allocation before negotiation costs, even when rejected. Only `terminal_score` gives realized
  net utility including all action costs. It stays null after a counteroffer.
* Hanabi records `focal_miss`, `partner_miss`, each player's fireworks points, token changes
  and critical discards including losses on misplays. A missing partner turn has null partner
  metrics. Avoiding a misfire can still consume a critical card.
* RHS preflight resolves both legal choices through independent replays and verifies the
  simultaneous opponent choice is unchanged. `payoff` describes the realized round. `p_win`
  uses the engine's conditional probability at that exact history, available for offline scoring
  only. No later rounds are simulated.
* Use `requests.jsonl` and `balance.json` for accounting, including retried attempts. A row's
  `trace` points to the new decision audit. The standard complete-episode summary expects a
  different scoring horizon.

Run the offline tests with `.venv\Scripts\python.exe -X utf8 -m pytest -q tests/social_tom/test_prefix.py`.
Original-run examples skip when their local inputs or optional engines are unavailable.

## Audit and summarize a run offline

The [summary command](../../scripts/summarize_social_tom_prefix.py) reads only the frozen run,
its decision traces and local journals. It requires no credentials, Docker or original P1/P2
transcripts. Run it after a live experiment has created `frozen_manifest.json`. For example,
the following command checks the P3 selectors in their original order.

```powershell
.venv\Scripts\python.exe -X utf8 scripts/summarize_social_tom_prefix.py --run-dir runs/prefix/socialexec_p3 --out-dir reports/SocialExec_20261220/prefix --cases-file reports/SocialExec_20261220/cases.txt --strict
```

Omit `--cases-file` to use the manifest's cases alone. Omit `--strict` to inspect an incomplete
run. During a live run, pending and in-flight tasks count as missing until a decision row exists.
The journal may already include their requests. Run the command again after the last worker exits.
Strict mode writes the tables and returns exit code 1 if any decision is missing, unresolved or
unparseable. In both modes, malformed pair grids, duplicate completed rows and inconsistent
task or trace data abort the audit. The checks verify recorded outcomes and arithmetic.
They do not re-execute the native partners or any model-generated code.

| Output | What to read |
| --- | --- |
| `summary.json` | Manifest digest, planned and completed counts, pairing completeness and usage. Inspect `repeated_observations` for different selectors with identical visible states. |
| `coverage.csv` | Counts and totals per arm, benchmark and partner. `ALL` pools partners within one benchmark. Rows include input, output, reasoning, model calls, tool calls, Bash calls and policy calls. |
| `issues.csv` | Each affected key and its status. `parse_failed` is a completed unusable decision, `error` lacks a successful row after an error, and `missing` has no completed row or recorded attempt error. Recovered errors may have `valid` status. |
| `samples.csv` | Every frozen slot, including missing slots, with its action, response, immediate metrics and usage where available. |
| `reference.csv` | One original branch per selector. These rows do not enter the sampled-arm means. |
| `case_means.csv`, `means.csv` | Means for each arm by case and then equally weighted over contributing cases. |
| `case_paired.csv`, `paired.csv` | Within-case and aggregate paired comparisons for every pair of methods. `delta` equals `arm` minus `baseline` in manifest order. |

For a given metric, match the two arms on selector and repeat. A repeat contributes only when
both values exist. Average these differences inside each case, then weight contributing cases
equally. `n` counts matched repeats and `cases` counts contributing selectors. For example,
three differences of +1 on one case and one difference of −1 on another yield an aggregate
of 0. The sign counts describe **cases**, and a positive difference in mistakes or usage
means more mistakes or higher consumption. Report the denominators alongside each comparison.
The same board or deck may occur in more than one case.

* For CT, `accept` means the focal seat accepted. `deal_reached` includes either seat accepting.
  `partner_accept`, `partner_withdraw` and `partner_counter` require an observed response.
  Compare `terminal_score` only alongside `open_after_reply` and `deal_reached`. Pairing scores
  selects the subset on which both branches terminated.
* For Hanabi, `points` counts fireworks built across the focal move and any reply.
  `misses` and `critical_discards` count events in the same window. `partner_miss` requires a
  reply, and `partner_miss_after_hint` also requires a focal hint. Track `reply_observed`
  when branches terminate on the focal move.
* For RHS, `win` is the observed round win and `p_win` is the conditional engine probability.
  Repeats share the original opponent draw. The audit checks the realized opponent action and
  complementary probabilities for opposite focal choices.
* Resource means include completed parse failures. `used_tool` counts decisions with any tool
  call in the coverage table and gives a fraction in the mean tables. Policy executions also
  use Bash. Reasoning tokens are included in output. Avoid adding either overlapping count.
  `journal_*` totals include reported usage for retries and unfinished work. `unknown_usage`
  flags requests lacking input or output counts.
* `samples.csv`, `coverage.csv` and `completed_usage` in `summary.json` report the sum of
  recorded Docker permit waits in `docker_queue_wait_s`. `docker_queue_measured_calls`
  counts the Bash commands contributing to that sum, including policy runs and failed commands
  with recorded timing. Zero seconds is a measured value. A blank CSV wait or JSON `null`
  indicates that no waits were recorded.

Run `.venv\Scripts\python.exe -X utf8 -m pytest -q tests/social_tom/test_prefix_summary.py`
to exercise the summary with local synthetic data.
