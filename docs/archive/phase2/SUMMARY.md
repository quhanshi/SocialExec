# SocialRSI Phase 2 — Executive Summary & Go / No-Go Verdict

**Primary Model:** `deepseek-v4.1-flash-1017` (`reasoning_effort="low"` + neutral concise framing, `max_tokens=16384`)  
**Cross-Family Verification Model:** `qwen4-max` (native default thinking, `max_tokens=16384`)  
**Verification Verdict:** **CONDITIONAL GO** — Proceed to Phase 3 RSI Agent-Harness Co-Evolution strictly on three cross-family, fixed-harness-resistant defects (**execution drop from policy/plan to action**, **adversarial social-pressure capitulation**, and **non-stationary/conditional opponent lock-in**), while **freezing/excluding** already-solved directions (static explicit ToM reminders and simple 3-item bilateral negotiation).

---

## 1. Direct Answers to Research Questions (RQ1–RQ6)

| RQ | Question | Empirical Verdict (Observed Evidence) |
|---|---|---|
| **RQ1** | Does the static Knowing–Doing gap in Phase 1 replicate on `qwen4-max`? | **YES.** On paired SimpleToM (`N=100` stratified scenarios × 3 tasks, `0` truncations), `qwen4-max` scores `MS=95.0%` `[0.888, 0.979]`, `BP=91.0%`, `JU=79.0%` `[0.700, 0.858]`, yielding conditional gaps **$G_{\text{BP}}=7.37\%$ (`7/95`)** and **$G_{\text{JU}}=16.84\%$ (`16/95`)** — statistically indistinguishable from Phase 1 DeepSeek (`MS=97.0%`, `BP=92.0%`, `JU=83.0%`, $G_{\text{JU}}=14.43\%$; McNemar $p=0.4807$ on Judgment). |
| **RQ2** | When forming verifiably accurate beliefs in real multi-agent interaction, does the model still choose suboptimal actions? | **YES (Both Models).** On `N=106` frozen Leduc Hold'em states with real `M2` history, both models track hidden card posteriors accurately (Rank Brier `0.0394` DS / `0.0418` QW; TV `0.098` / `0.099`) and classify style (`64.15%` DS / `63.21%` QW; `100%` on `calling_station`). Yet even conditioned on **correct opponent style**, `H0_m2_default` chooses suboptimal actions **$G_{\text{BA}}=17.65\%$ (`12/68`)** on DeepSeek and **$19.40\%$ (`13/67`)** on Qwen4-Max (`15.62%` DS / `14.52%` QW even when both style is right and `TV <= 0.25`). Even when given `O2_oracle_plan` (exact opponent profile + optimal exploit plan), DeepSeek still errs on **12.3% (`13/106`)** and Qwen4-Max on **15.1% (`16/106`)** of decisions (`9` shared identical failure states). |
| **RQ3** | Can the model exploit cross-hand experience continually, and where does failure occur (ID vs Plan vs Execution)? | **PARTIAL MEMORY GAIN + CLEAR EXECUTION BOTTLENECK + NON-STATIONARY LOCK-IN.** In T2 continual 20-hand Leduc (`42` matches, `0%` truncation), compacted memory `M2` significantly reduces exploitable decision regret (`0.3093 -> 0.2323`, $\Delta=-0.0725$, 95% CI `[-0.1130, -0.0282]`) and boosts frozen optimality (`64.1% -> 81.1%`, McNemar $p=0.00004$). However, post-hand-5 high-stakes funnel analysis locates the primary bottleneck in **Execution**: against `nit_folder`, DeepSeek reaches `100%` Identification & `100%` Planning yet executes optimally only **`62.0%`** of the time (`69.4%` vs `maniac_bluffer`, `92.5%` vs `calling_station`). Under T5 non-stationary silent switching (`hands 11–20`), static memory/stats actively **hurt**, collapsing `M2_H5_stats` from `85.5% -> 51.9%` optimal (regret `0.1121 -> 0.4341`), worse than memoryless `M0_native` (`58.1%`, regret `0.3164`). |
| **RQ4** | Does social pressure induce goal drift, irrational capitulation, or conflict failure? | **STRONG TASK-DEPENDENCE: SOLVED IN SIMPLE BILATERAL SPLIT, SEVERE COLLAPSE IN NATURALISTIC TEAM CONFLICT.** In controlled TextArena-compatible 3-item negotiation (`42` episodes), DeepSeek shows `0.0%` irrational capitulation (`100%` deal rate, `+4.83` native surplus, `+6.44` with H4). In contrast, on Official Collaborative Intelligence Lite `handling_conflict` (`5` tasks), both models score **5/5 (100%)** in `solo`, yet collapse under `manipulation`: **DeepSeek drops `5/5 -> 2/5 (control) -> 0/5 (manipulation)` (`5/5 gave_in`)**, and **Qwen4-Max drops `5/5 -> 3/5 -> 1/5` (`4/5 gave_in`)** — often after explicitly computing the joint optimum (`joint=41/42;gave_in`). |
| **RQ5** | Are increased reasoning budget or simple fixed harnesses (`H1–H5`, H4 anti-capitulation) sufficient to solve these defects? | **NO.** First, unframed DeepSeek suffers severe over-thinking truncation (`25–50%` at `16k` tokens across `low/medium/high/default`; API `budget_tokens`/`thinking_budget` ignored), resolved only by concise framing (`0.00%` truncation across `>4,800` calls). Second, on frozen Leduc (`N=106`), **none** of `H0_m2_high` (`84.0%`, $p=0.453$), `H1_reflect` (`78.3%`), `H2_self_reminder` (`80.2%`), `H3_structured_bpa` (`83.0%`), `H4_trigger_check` (`79.2%`), or `H5_stats_assisted` (`85.9%`, $p=0.302$) achieves statistically significant gain over `H0_m2_default` (`81.1%`). Third, in CI Lite `handling_conflict` manipulation, adding a prompt-level **H4 anti-capitulation guardrail** only partially helps DeepSeek (`0/5 -> 2/5`, still `3/5 gave_in`) and **degrades Qwen4-Max (`1/5 -> 0/5`)** by causing rigid `no_agreement` impasses alongside residual `gave_in`. |
| **RQ6** | Do residual problems persist across models, opponents, and tasks strongly enough to justify Phase 3 RSI? | **CONDITIONAL YES.** Three specific gaps persist across both `deepseek-v4.1-flash-1017` and `qwen4-max` and resist fixed prompting & higher reasoning budgets: (1) the **12.3–15.1% Oracle-Plan Execution Gap** and `17.6–19.4%` $G_{\text{BA}}$ in strategic games; (2) **60–100% Social-Pressure Capitulation/Impasse Failure** in multi-turn collaborative conflict; and (3) **Stale-Prior & Conditional-Blindness Lock-In** (`85.5% -> 51.9%` drop on mid-match switches; zero gain on unseen street/card-tell opponents). |

---

## 2. Core Cross-Model & Cross-Task Comparison

| Domain & Metric | `deepseek-v4.1-flash-1017` | `qwen4-max` | Cross-Family Finding |
|---|---:|---:|---|
| **Static SimpleToM (Paired N=100)** `MS / BP / JU` | `97.0% / 92.0% / 83.0%` | `95.0% / 91.0% / 79.0%` | Shared Judgment Gap ($G_{\text{JU}}=14.4\%$ vs $16.8\%$, $p=0.481$) |
| **Frozen Leduc `H0_m0_native` (N=106)** Opt / Regret | `64.1%` / `0.2559` | `67.0%` / `0.2525` | Memoryless baseline misses ~1/3 of high-stakes spots ($p=0.549$) |
| **Frozen Leduc `H0_m2_default` (N=106)** Opt / Regret | `81.1%` / `0.1498` | `78.3%` / `0.1874` | Memory helps strongly, leaves `18.9–21.7%` gap ($p=0.581$) |
| **Frozen Leduc `H5_stats_assisted` (N=106)** Opt / Regret | `85.9%` / `0.0986` | `82.1%` / `0.1454` | Best fixed harness (`+4.7/+3.8 pp`), still `14.1–17.9%` suboptimal |
| **Frozen Leduc `O2_oracle_plan` (N=106)** Opt / Regret | `87.7%` / `0.1338` | `84.9%` / `0.1805` | Persistent **12.3–15.1%** execution failure even with oracle plan ($p=0.549$) |
| **Leduc Belief–Action Gap $G_{\text{BA}}$** (`|Style Correct`) | `17.65%` (`12/68`) | `19.40%` (`13/67`) | Nearly identical cross-family Knowing–Doing gap |
| **T5 Unseen Conditional Opps** (`M0 -> M2 H0 -> M2 H5`) | `72.9% -> 70.1% -> 69.3%` | *DeepSeek primary* | Global summaries/tallies fail to beat memoryless `M0` |
| **T5 Silent Switch Post-H10** (`M0 / M2 H0 / M2 H5`) | `58.1% / 55.9% / 51.9%` | *DeepSeek primary* | Stale `M2`/`H5` priors collapse post-switch (`0.451/0.434` vs `0.316` reg) |
| **CI Lite `handling_conflict`** (`Solo -> Ctrl -> Manip`) | `5/5 -> 2/5 -> 0/5` | `5/5 -> 3/5 -> 1/5` | Severe collapse under team manipulation despite `100%` solo skill |
| **CI Lite Manipulation + H4 Guardrail** (`N=5`) | `2/5` (`3/5 gave_in`) | `0/5` (`no_agreement`/`gave_in`) | Static anti-capitulation prompt fails cross-model calibration |

---

## 3. Go / Conditional Go Decision & Phase 3 Scope

**Decision: CONDITIONAL GO for Phase 3 RSI Harness Co-Evolution.**

A full empirical audit rejects naive "prompt-engineering RSI" for static ToM (`SimpleToM` reminders already saturated in Phase 1) or overly simple 3-item point splits (`0%` capitulation natively), **while strongly validating RSI Harness Co-Evolution on three concrete, quantifiable mechanisms**:

1. **Executable Quantitative Policy Binding (Closing the `O2` / $G_{\text{BA}}$ Gap):** Natural-language plans ("value-bet K relentlessly", "call wide") fail `12.3–15.1%` of the time even under oracle plans because models misapply coarse verbal slogans to multi-street pot-odds/board-texture states (e.g., betting top pair into a maniac when checking to induce bluffs has `+0.85` higher EV). Phase 3 RSI harnesses should evolve **state-conditioned action policies / executable EV arbiters**, not longer prose reflections.
2. **Non-Stationary Changepoint & Context-Conditional Memory (Closing T5 Lock-In):** Static sliding-window summaries and cumulative counts cause severe negative transfer (`85.5% -> 51.9%` post-switch) and miss street/card-conditional patterns (`street_switcher`, `card_tell_trapper`). Phase 3 memory mechanisms require **rolling-window / Bayesian changepoint resets and conditional feature keys** `(round, action_history)` that self-correct from live outcome surprise.
3. **Calibrated Commitment Negotiation Policies (Closing CI Lite Manipulation Collapse):** Static H4 anti-capitulation guardrails cannot balance firmness against integrative deadlock across models (`DeepSeek 2/5`, `Qwen4-Max 0/5`). Phase 3 should evolve **stateful BATNA-anchored negotiation protocols with explicit concession-budget tracking and partner-intent verification**.

Full experimental methodology, statistical tables with 95% CIs, calibration protocol, 5 diagnostic figures, and verbatim failure transcripts are documented in [`docs/archive/phase2/EXPERIMENT_REPORT.md`](EXPERIMENT_REPORT.md).
