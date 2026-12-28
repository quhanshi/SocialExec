# Shared runtime foundation

## Layer boundary

- `socialrsi.runtime.transport`: shared async chat transport, retries, status
  classification, Retry-After and proxy normalization.
- `runtime.client`, `runtime.stirrup`, `runtime.legacy_http`,
  `runtime.request_runner`: reusable client/adaptor implementations. Legacy
  imports continue to work; older synchronous and request replay protocols
  remain distinct adapters, rather than forcing a scientific-protocol change.
- `adapters.benchmarks.ci.gateway` handles CI role routing and response-level metering. `runtime.ci_gateway` remains a compatibility import.
- `runtime.accounting`: per-request journal and pricing.
- `runtime.scheduler`, `runtime.controller`, `runtime.storage`: adaptive
  episode concurrency, persistent results, progress, drain/pause and resume.
- Phase16 owns its plan, environment, scoring and worker only. Historical
  phase-specific batch entrypoints are not all migrated to the new controller.

## Request-level usage (not the budget authority)

The actual gateway bill is authoritative. A numeric provider-reported
`usage.cost` (including zero) is used as reported USD. Otherwise only an
explicit price configured for the **actual model ID**, not the CI role alias,
is used. No $5/$25 fallback. For example, append tables to llm.toml:

    # [pricing."deepseek-v4.1-flash-1017"]
    # input_usd_per_million = YOUR_INPUT_RATE
    # output_usd_per_million = YOUR_OUTPUT_RATE

Replace both placeholders with actual numeric rates and uncomment the table.
Omit pricing tables until you know the rates. Optional
Qwen table follows the same format. Estimates are input/output-only; cache,
discounts, minimum charges and gateway credits may differ from invoice.

New runs record requests.jsonl, including attempts in failed episodes, and
origin (provider_reported / configured_estimate / unknown /
rejected_no_reported_charge). A compatibility cost field in the old CI output
is not the billing authority. Legacy runs without a request journal are
reported as legacy_unverified; their existing results are never rewritten.

## Account balance and token budgets

For Phase16/17, account balance is the monetary budget authority. The request
journal's cost fields are optional diagnostics, never a monetary stop condition.
Missing usage.cost does not stop a run. Configure a read-only JSON extractor:

```toml
[billing]
timeout_seconds = 10
poll_seconds = 5
# unit_fallback = "USD"  # only if the service omits unit and the unit is known
# api_key = "..."        # optional separate billing credential, otherwise default
# account_covers_profiles = true # assert ONLY if distinct model credentials share this account

[billing.request]
url = "{{baseUrl}}/v1/usage"
method = "GET"

[billing.request.headers]
Authorization = "Bearer {{apiKey}}"
Accept = "application/json"
User-Agent = "socialexec/1.0"

[billing.extractor]
remaining = "remaining"
unit = "unit"
quota = "quota"
mode = "mode"
error = "error"
```

The defaults match this template, so the billing section is optional for that
endpoint. {{baseUrl}} removes a trailing /v1 from the normalized LLM URL;
{{apiBaseUrl}} retains it. Extractor values are dotted JSON paths, e.g.
data.remaining. No JavaScript execution, no redirects, no keys in logs.
Test with:

    uv run --no-sync python -m socialrsi.runtime balance

Use --max-balance-drop in the endpoint's returned unit (not automatically USD).
The run's initial and lowest observed balances are durable in balance.json,
and all successful readings in balance_history.jsonl. Restarting the same run
does not reset its baseline; explicitly increase the cap to continue after
reaching it. Do not change accounts mid-run. Account activity by other clients
counts toward the observed drawdown; top-ups may mask later spending. Do not
treat the drawdown as exact experiment attribution.

The controller polls independently, requires a valid initial balance, and
blocks further LLM requests (including active episodes' next calls and CI
HTTP retries) once a limit is observed or the balance query fails/stales.
Already dispatched requests can settle later; polling and settlement delay
can cause overshoot. A provider-side quota remains necessary for an exact
monetary limit. Incomplete episodes are deferred for explicit resume.
Optional --max-tokens counts reported input+output tokens across all roles
and attempts, excluding double counting reasoning tokens; omit to disable.
Ctrl+C and operator pause still drain active episodes normally.

The old --max-budget-usd and --allow-unpriced flags are removed for Phase16/17.

## Operations from the repository root

    uv run --no-sync python -m socialrsi.runtime status docs/archive/phase16/runs/MY_RUN
    uv run --no-sync python -m socialrsi.runtime status docs/archive/phase16/runs/MY_RUN --watch 2
    uv run --no-sync python -m socialrsi.runtime usage docs/archive/phase16/runs/MY_RUN
    uv run --no-sync python -m socialrsi.runtime pause docs/archive/phase16/runs/MY_RUN

Python API: query_progress(Path(...)), request_pause(Path(...)) in
runtime.controller; usage_report(Path(...)) in runtime.accounting.
Pause drains running episodes, stops new dispatch, then releases the OS lock.
Resume with the original run command and identical scientific settings.
A new key for the same account or a higher balance-drawdown cap can be supplied on restart. Requests and
completed episodes are durable; a partially executed episode is not resumed
from its last turn. Status of legacy runs is read-only, and their live
concurrency is not available. The .runtime.lock file is not a stale directory
lock: the OS releases its held lock automatically.

## Integrating another experiment

Call execute_batch(tasks=..., run_dir=..., frozen=..., prepare=..., worker=...,
prices=..., billing_provider=..., max_balance_drop=..., max_tokens=None). Each task exposes record_key and model.
prepare(run_dir) initializes provider/benchmark adapters. worker(task,
scheduler) performs the scientific episode and returns its completed result
with record_key and error=None. Use the shared LLM adapter and the current
request scope, never duplicate budget/progress/result-save loops. The CI
adapter is specialized to the pinned collaborative-intelligence harness.

This refactor changes implementation fingerprints: **do not use a new
checkout to resume an old Phase16 run**. Keep the original branch for ongoing
experiments; use new run IDs on the runtime branch. Historical runners retain
their old protocols for reproducibility. Run offline tests and the CI/Docker
smoke before a paid run.


## Inspect tasks and reprice historical runs

    uv run --no-sync python -m socialrsi.runtime task docs/archive/phase16/runs/MY_RUN "RECORD_KEY"
    uv run --no-sync python -m socialrsi.runtime reprice docs/archive/phase16/runs/OLD_RUN --alias p14-judge=deepseek-v4.1-flash-1017 --alias p14-partner=deepseek-v4.1-flash-1017

The repricer ignores old cost_usd and uses the configured token prices and
explicit alias mapping. Missing usage/rates remain unknown. This is a fresh
estimate, not an invoice, and does not rewrite any historical file. The CLI
returns JSON, and the Python APIs are query_task and reprice_legacy.
Progress includes active keys and completed counts by model/effort/arm.
