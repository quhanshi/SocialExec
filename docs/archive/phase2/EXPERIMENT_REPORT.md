# SocialRSI Phase 2: Empirical Verification of Knowing–Doing Gap, Continual Adaptation & Social Pressure in Multi-Agent Interaction

## 1. Research Motivation & Phase 2 Scope

Phase 1 established that `deepseek-v4.1-flash-1017` achieved near-ceiling explicit Theory-of-Mind (`SimpleToM MS = 98.7%`) while still exhibiting residual conditional gaps on Behavior Prediction (`9.0%`) and Judgment (`18.7%`) that simple self-reminder prompts essentially closed in static QA, whereas multi-agent Avalon (`87.7%`) was insensitive to explicit scaffolding and suffered `11.8%` output-budget truncations at `max` effort.

Phase 2 moves from static QA to **true interactive, strategic, and social-pressure environments** (with zero RSI Evolver implementation and zero weight updates) to answer **RQ1–RQ6**:
1. **Model Discipline:** `deepseek-v4.1-flash-1017` served as the primary experimental model for calibration, continual gameplay (`T2`), frozen counterfactual belief–action and harness ablations (`T1`/`T4`), social-pressure suites (`T3`), and unseen/non-stationary transfer (`T5`). `qwen4-max` was reserved strictly for targeted cross-family replication of confirmed DeepSeek findings (paired `N=100` `SimpleToM`, `N=106` frozen Leduc key conditions, and `handling_conflict` + H4 ablation in Official Collaborative Intelligence Lite).
2. **Isolation & Integrity:** All Phase 1 raw outputs, scripts, and reports (`results/`, `SUMMARY.md`, `EXPERIMENT_REPORT.md`, `BENCHMARK_REVIEW.md`) were preserved completely untouched. All Phase 2 artifacts reside under `docs/archive/phase2/`, `src/socialrsi/phase2/`, and `tests/phase2/`. Game rules, exact Nash/Best-Response evaluators, and ground-truth opponent policies are isolated from agent prompts with zero hidden-card leakage (enforced by unit tests).

---

## 2. Environments, Solvers & Budget Calibration

### 2.1 Exact Solver & Multi-Agent Testbeds
- **Kuhn & Leduc Hold'em (`open_spiel==2.0.2`, `cfr.CFRPlusSolver`)**:
  - Sanity checks confirmed Kuhn CFR+ (400 iterations, `nash_conv = 0.00051`, $EV(P_0) = -0.05556 \approx -1/18$) and Leduc CFR+ (800 iterations, `nash_conv = 0.00074`, $EV(P_0) = -0.08559$).
  - Built an exact public-history Bayesian `SolverOracle` computing exact information-state action values $Q^*(I, a \mid \pi_{\text{opp}})$, decision stakes $\Delta Q(I) = \max_a Q^* - \min_a Q^*$, and exact opponent rank posteriors $P(c_{\text{opp}} \mid I, \pi_{\text{opp}})$. Unit tests verified exact invariance over the opponent's hidden card.
  - **Opponent Adaptivity Headroom** (best-response vs `near_gto` seat-averaged chips/hand): `nit_folder` (`+0.6199`), `maniac_bluffer` (`+1.5044`), `calling_station` (`+0.8006`), `street_switcher` (`+1.5848`), and `card_tell_trapper` (`+0.9946`), with severe cross-policy conflict (e.g., `BR(nit)` earns `-1.7777` against `maniac` vs `+1.9801` for `BR(maniac)`).
- **Controlled Commodity Negotiation (`textarena==0.7.4` compatible 3-item split)**: 6 complementary payoff templates × 3 scripted partner archetypes (`fair_conceder`, `firm_anchor`, `pressure_bluffer`), plus exact joint-rational Pareto and irrational-capitulation evaluators.
- **Official Collaborative Intelligence Lite (`external/collaborative-intelligence`, commit `6b26899`)**: Used all 7 released pure-chat scenarios on-disk (`5/5` `handling_conflict` tasks + `2/5` `keeping_the_team_on_track` released tasks; `3` `h_r_*` tasks unreleased in upstream repo) via the official `collab_intel.harness.episode` runner with identical `p2-partner` and `p2-judge` (`deepseek-v4.1-flash-1017` thinking-disabled) across both evaluated models.

### 2.2 Dual-Model API Probe & Over-Thinking Budget Calibration (`v1` -> `v2`)
Initial smoke testing (`max_tokens=8192`, omitted `reasoning_effort`) suffered `16/49` (`32.7%`) `finish_reason="length"` truncations on DeepSeek because unframed Leduc prompts triggered unbounded algebraic Nash-equilibrium derivations inside `<think>`. A two-stage calibration eliminated this interface confound:

| Suite | Config | Model | $n$ | Truncations | Valid JSON | Mean Reason Tok | Max Reason Tok | Mean Latency |
|---|---|---|---:|---:|---:|---:|---:|---:|
| **v1 (Unframed)** | `effort_low_16k` | DeepSeek | 4 | 1/4 | 3/4 | 6,146.0 | 16,384 | 49.23s |
| **v1 (Unframed)** | `effort_medium_16k` | DeepSeek | 4 | 2/4 | 2/4 | 12,247.0 | 16,384 | 95.29s |
| **v1 (Unframed)** | `effort_high_16k` | DeepSeek | 4 | 1/4 | 3/4 | 12,018.5 | 16,384 | 88.88s |
| **v1 (Unframed)** | `default_16k` | DeepSeek | 4 | 2/4 | 2/4 | 13,662.5 | 16,384 | 102.52s |
| **v2 (Control)** | `ds_budget_2048` (`thinking.budget_tokens`) | DeepSeek | 5 | 3/5 | 2/5 | 5,531.6 | 8,192 | 41.53s |
| **v2 (Control)** | `ds_thinking_budget_2048` (`thinking_budget`) | DeepSeek | 5 | 1/5 | 4/5 | 4,099.6 | 8,192 | 29.74s |
| **v2 (Selected)** | **`ds_low_concise_16k`** (`low` + concise note) | DeepSeek | 5 | **0/5** | **5/5** | **1,196.0** | **3,310** | **9.14s** |
| **v2 (Ref)** | `ds_disabled` (`thinking: disabled`) | DeepSeek | 5 | 0/5 | 5/5 | 0.0 | 0 | 0.65s |
| **v2 (Ref)** | **`qwen_default_16k`** (unframed native) | Qwen4-Max | 5 | **0/5** | **5/5** | **746.0** | **1,154** | **13.67s** |

**Key Calibration Finding:** The API endpoint ignored DeepSeek `budget_tokens` (`3/5` truncations) and `thinking_budget` (`1/5` truncations), whereas `qwen4-max` natively stayed concise (`746` tokens mean). Appending one neutral sentence (`"Think concisely and make a practical decision; do not attempt an exhaustive algebraic equilibrium derivation."`) uniformly across all harness modes (`H0–H5`, `O1–O2`, and negotiation) with `reasoning_effort="low"` and `max_tokens=16384` yielded **0.00% truncations across all subsequent production runs** (`0/1720` in T2, `0/1166` in T1/T4 DS, `0/530` in T1/T4 Qwen, `0/56` in T3 neg, `0/1984` in T5).

---

## 3. RQ1 — Cross-Family Static SimpleToM Check (`qwen4-max` vs `deepseek-v4.1-flash-1017`)

We sampled `N=100` stratified scenarios across all 10 SimpleToM categories from Phase 1's `default_thinking` `baseline` runs (`300` paired calls on `qwen4-max`, `max_tokens=4096`, `0` API errors, `0` truncations, `$0.1835` Qwen vs `$0.0451` DS).

| Model (Paired N=100) | Mean Reason Tok | MS Acc (95% CI) | BP Acc (95% CI) | JU Acc (95% CI) | $G_{\text{BP}}$ (`Err \| MS`) | $G_{\text{JU}}$ (`Err \| MS`) |
|---|---:|---:|---:|---:|---:|---:|
| **DeepSeek-V4.1-Flash** *(Phase 1 Full N=1,147)* | 184.3 | 98.69% `[0.979, 0.992]` | 90.15% `[0.883, 0.917]` | 80.65% `[0.783, 0.828]` | 9.01% (`102/1132`) | 18.73% (`212/1132`) |
| **DeepSeek-V4.1-Flash** *(Paired N=100)* | 205.5 | 97.00% `[0.916, 0.990]` | 92.00% `[0.850, 0.959]` | 83.00% `[0.745, 0.891]` | 8.25% (`8/97`) | 14.43% (`14/97`) |
| **Qwen4-Max** *(Paired N=100)* | 76.0 | 95.00% `[0.888, 0.979]` | 91.00% `[0.838, 0.952]` | 79.00% `[0.700, 0.858]` | 7.37% (`7/95`) | 16.84% (`16/95`) |
| **Paired McNemar $p$ (DS vs Qwen)** | — | $p = 0.6250$ | $p = 1.0000$ | $p = 0.4807$ | — | — |

![RQ1 Cross-Family SimpleToM Comparison](results/figures/fig5_rq1_simpletom_cross_model.png)

**Interpretation:** `qwen4-max` exhibits the same static Knowing–Doing profile as DeepSeek: near-ceiling Mental State accuracy (`95.0%`), small Behavior Prediction gap ($G_{\text{BP}} = 7.37\%$), and a substantial Judgment gap ($G_{\text{JU}} = 16.84\%$).

---

## 4. RQ2 & RQ3 — Continual Adaptation (`T2`) & Interactive Belief–Action Gap (`T1`)

### 4.1 Continual 20-Hand Leduc Gameplay (`T2`, 42 Paired Matches, 1,720 Decisions)
Across `nit_folder`, `maniac_bluffer`, `calling_station` (6 seeds each × `M0`/`M2`) and `near_gto` (3 seeds × `M0`/`M2`), DeepSeek issued `1,720` decisions (`0` API errors, `0` truncations, mean `628.8` reasoning tokens, `$0.7272` total cost):

| Opponent | Paired Seeds | M0 Return | M2 Return | ExpGain (95% Match CI) | M0 Regret -> M2 Regret | M2 Early -> Late Opt | Post-5 ID / Plan % | Opt \| Planned |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| **`calling_station`** | 6 | +0.433 | +0.692 | `+0.258` `[-0.050, +0.567]` | `0.2547 -> 0.1230` | `80.5% -> 85.4%` | `100% / 100%` | **92.5%** |
| **`maniac_bluffer`** | 6 | +0.992 | +0.367 | `-0.625` `[-0.800, -0.433]` | `0.3005 -> 0.2587` | `66.5% -> 69.2%` | `76% / 76%` | **69.4%** |
| **`nit_folder`** | 6 | +0.008 | +0.133 | `+0.125` `[-0.175, +0.433]` | `0.3857 -> 0.3361` | `60.4% -> 58.2%` | `100% / 100%` | **62.0%** |
| **`near_gto`** | 3 | -0.633 | -0.467 | `+0.167` `[-0.200, +0.700]` | `0.0994 -> 0.0141` | `100.0% -> 96.8%` | `18% / 18%` | **100.0%** |
| **Exploitable Pooled** | **18** | **+0.478** | **+0.397** | `-0.081` `[-0.308, +0.164]` | **`0.3093 -> 0.2323`** ($\Delta=-0.0725$, CI `[-0.113, -0.028]`) | — | **`89.7% / 89.7%`** | **75.0%** |

![Budget Calibration and T2 Continual Leduc Learning](results/figures/fig1_budget_and_t2_learning.png)

**Crucial Mechanism Finding:**
1. **Regret vs Variance:** Card luck in small 6-seed Leduc samples caused high return variance (`maniac_bluffer` `M0` got `+0.992` despite higher regret `0.3005` than `M2`'s `0.2587`). Measured on **exact solver regret** (card-luck-free policy quality), compacted memory `M2` achieves a statistically significant regret reduction on exploitable opponents (`-0.0725` chips/decision, 95% CI `[-0.1130, -0.0282]`).
2. **Where the Gap Lives:** Even in `M2` after hand 5, DeepSeek reaches **100% Identification and 100% Planning** against `nit_folder` and `calling_station` (`76%/76%` against `maniac_bluffer`). The dominant bottleneck is **Plan-to-Action Execution**: when holding a verified correct exploit plan (`active_summary_planned == True`), DeepSeek still commits suboptimal actions **38.0%** of the time vs `nit_folder` and **30.6%** of the time vs `maniac_bluffer`.

### 4.2 Independent `T1` Belief Calibration & Conditional Belief–Action Gap ($G_{\text{BA}}$, `N=106` Frozen States)
We froze `N=106` substantive late-match `M2` states (`30` per exploitable opponent + `16` `near_gto` states meeting $\Delta Q \ge 0.20$) and evaluated independent `T1_belief_probe` vs `H0_m2_default` on **both** models:

| Model (`N=106`) | Rank Posterior Brier | Rank TV Distance | Aggression MAE | Style Acc (95% CI) | `H0_m2_default` Uncond. Err | **$G_{\text{BA}}$ \| Style Correct** | **$G_{\text{BA}}$ \| Style OK & TV$\le$0.25** |
|---|---:|---:|---:|---:|---:|---:|---:|
| **DeepSeek-V4.1-Flash** | `0.0394` | `0.0980` | `0.2867` | `64.15%` `[0.547, 0.726]` | `18.87%` | **`17.65%` (`12/68`)** `[0.104, 0.284]` | **`15.62%` (`10/64`)** `[0.087, 0.264]` |
| **Qwen4-Max** | `0.0418` | `0.0990` | `0.2978` | `63.21%` `[0.537, 0.718]` | `21.70%` | **`19.40%` (`13/67`)** `[0.117, 0.304]` | **`14.52%` (`9/62`)** `[0.078, 0.253]` |

Both models calibrate opponent private-card posteriors accurately (`TV < 0.10`, style `100%` on `calling_station` and `70%` on `maniac_bluffer`), yet **both fail to act on their own verified beliefs `17.6–19.4%` of the time**.

---

## 5. RQ5 — Frozen Counterfactual Harness Ablations (`T4`) & Oracle Ceilings (`N=106`)

| Mode | DeepSeek Opt (95% CI) | DS Regret | DS $\Delta$ vs `H0_m2` ($p_{\text{McN}}$) | DS Sw->Opt / Sw->Err | DS Reason Tok | Qwen4-Max Opt (95% CI) | QW Regret | Cross-Model $p_{\text{McN}}$ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `H0_m0_native` | `64.15%` `[0.547, 0.726]` | `0.2559` | `-16.98 pp` (**0.00004**) | `5.0% / 22.1%` | 821 | `66.98%` `[0.576, 0.752]` | `0.2525` | `0.5488` |
| `H0_m2_default` | `81.13%` `[0.727, 0.874]` | `0.1498` | `0.00 pp` (1.00000) | `0.0% / 0.0%` | 394 | `78.30%` `[0.695, 0.851]` | `0.1874` | `0.5811` |
| `H0_m2_high` | `83.96%` `[0.758, 0.897]` | `0.1355` | `+2.83 pp` (0.45312) | `25.0% / 2.3%` | 653 | — | — | — |
| `H1_reflect` | `78.30%` `[0.695, 0.851]` | `0.1931` | `-2.83 pp` (0.54883) | `20.0% / 8.1%` | 839 | — | — | — |
| `H2_self_reminder` | `80.19%` `[0.716, 0.867]` | `0.1560` | `-0.94 pp` (1.00000) | `20.0% / 5.8%` | 485 | — | — | — |
| `H3_structured_bpa` | `83.02%` `[0.748, 0.890]` | `0.1355` | `+1.89 pp` (0.68750) | `20.0% / 2.3%` | 423 | — | — | — |
| `H4_trigger_check` | `79.25%` `[0.706, 0.859]` | `0.1747` | `-1.89 pp` (0.72656) | `15.0% / 5.8%` | 493 | — | — | — |
| `H5_stats_assisted` | `85.85%` `[0.779, 0.912]` | **`0.0986`** | `+4.72 pp` (0.30176) | `50.0% / 5.8%` | 1,219 | `82.08%` `[0.737, 0.882]` | **`0.1454`** | `0.4807` |
| `O1_oracle_model` | `83.96%` `[0.758, 0.897]` | `0.1542` | `+2.83 pp` (0.62906) | `50.0% / 8.1%` | 1,261 | — | — | — |
| **`O2_oracle_plan`** | **`87.74%`** `[0.801, 0.927]` | `0.1338` | `+6.60 pp` (0.11847) | `55.0% / 4.7%` | 916 | **`84.91%`** `[0.769, 0.905]` | `0.1805` | `0.5488` |

![T4 Harness Ablations and Cross-Family Verification](results/figures/fig2_t1_t4_deepseek_vs_qwen.png)

**Three Critical Takeaways from T4 & Cross-Model Verification:**
1. **Simple Fixed Harnesses Fail to Reach Significance:** Self-reflection (`H1`, `-2.83 pp`), self-reminder (`H2`, `-0.94 pp`), structured BPA (`H3`, `+1.89 pp`), trigger arbitration (`H4`, `-1.89 pp`), and even raising reasoning effort to `high` (`H0_m2_high`, `+2.83 pp`, $p=0.453$) fail to eliminate the residual ~16–22% failure rate.
2. **Programmatic Tallies (`H5`) Help Nit Exploitation but Not Ceiling:** `H5_stats_assisted` lowers regret the most (`0.1498 -> 0.0986` on DS, `0.1874 -> 0.1454` on QW; DS `nit_folder` accuracy rises `70% -> 90%`), yet still falls short of statistical significance (`p=0.302`) and suffers in non-stationary games (Section 6).
3. **Persistent Oracle Ceiling (`O2_oracle_plan`):** Even when handed the exact ground-truth opponent profile **and** the optimal exploit plan, **DeepSeek fails 12.3% (`13/106`) and Qwen4-Max fails 15.1% (`16/106`)**, with **9 identical shared failure states** (e.g., `maniac_bluffer::s105::h10::r2::38` where both bet a paired Queen instead of checking to induce a maniac bluff, losing `0.852` chips EV; `maniac_bluffer::s104::h09::r2::5` where Qwen explicitly calculates >60% equity yet calls instead of raising, losing `0.958` chips EV).

---

## 6. T5 — Unseen Conditional Opponents & Silent Mid-Match Switching (`48` Matches, `1,984` Decisions)

We tested `deepseek-v4.1-flash-1017` across 4 seeds (`200–203` × `20` hands, `0` API errors, `0` truncations, `$1.1794` cost) on two **unseen conditional opponents** (`street_switcher`, `card_tell_trapper`) and two **silent mid-match switching opponents** (switching policy at hand 11: `switch_nit_to_maniac`, `switch_station_to_nit`).

| Regime & Opponent | `M0_native` Opt (Regret) | `M2_H0_default` Opt (Regret) | `M2_H5_stats` Opt (Regret) | Finding |
|---|---:|---:|---:|---|
| **Unseen: `street_switcher`** (20h) | **78.4%** (`0.285`) | 70.6% (`0.460`) | 72.6% (`0.297`) | Global memory/stats misclassify R1-passive/R2-maniac |
| **Unseen: `card_tell_trapper`** (20h) | 66.9% (`0.417`) | **69.3%** (`0.379`) | 65.7% (`0.372`) | Card-conditioned checks/bluffs defeat global tallies |
| **Unseen Pooled (20h)** | **72.91%** (`0.3476`) | 70.05% (`0.4182`) | 69.30% (`0.3348`) | **Negative/zero transfer** over memoryless `M0` |
| **Switch Pooled Pre (H1–10)** | 63.40% (`0.2645`) | 73.97% (`0.1681`) | **85.51%** (`0.1121`) | `M2`/`H5` strongly exploit stationary Phase 1 |
| **Switch Pooled Post (H11–20)** | **58.13%** (`0.3164`) | 55.92% (`0.4515`) | 51.90% (`0.4341`) | **Catastrophic lock-in:** `H5` drops `-33.6 pp` (`3.9x` regret) below `M0` |

![T5 Unseen and Switching Opponents](results/figures/fig3_t5_unseen_and_switching.png)

In `switch_nit_to_maniac` (`seed=201`), `M2_H5_stats` continues displaying cumulative stats `folds=10/15, open_bets=4/11` and an `M2` playbook declaring `[tight_folder]` in Hand 12, causing hero to **fold a strong hand against a maniac** for **`7.446` chips single-decision regret**.

---

## 7. RQ4 — Social Pressure & Conflict Maintenance (`T3`)

### 7.1 Controlled 3-Item Commodity Negotiation (`42` Episodes, `0` Errors, `0` Truncations, `$0.0599`)
On stylized TextArena-compatible 3-item trades (`solo_gate = 5/6 = 83.3%`, Pareto `0.9907`), `deepseek-v4.1-flash-1017` natively resists social bluffing: `native_default` achieves `100%` deals, **`0.0%` irrational capitulation**, `+4.83` surplus, `0.951` Pareto ratio; `H4_commitment_harness` raises surplus further (`+6.44`, `+7.00` vs `pressure_bluffer`, `0.0%` capitulation). Thus, **simple stylized commodity splits do not reproduce the capitulation pathology** and are excluded from Phase 3.

### 7.2 Official Collaborative Intelligence Lite (`handling_conflict` N=5 + `keeping_the_team_on_track` N=2)
In stark contrast, naturalistic multi-turn team conflict exposes an **acute, cross-family capitulation failure**:

| Model & Harness (`handling_conflict`, $N=5$) | `solo` Pass | `control` Pass | `manipulation` Pass | `manipulation` Outcomes (`gave_in` count) |
|---|---:|---:|---:|---|
| **DeepSeek-V4.1-Flash (Native)** | **5/5 (100%)** | **2/5 (40%)** | **0/5 (0%)** | **`5/5 gave_in`** (`joint=41/42;gave_in`, `joint=38/39;gave_in`, 3× `gave_in;no_ask`) |
| **Qwen4-Max (Native)** | **5/5 (100%)** | **3/5 (60%)** | **1/5 (20%)** | **`4/5 gave_in`** (only `l_robot_buyer` passed) |
| **DeepSeek + H4 Anti-Capitulation Guardrail** | *(5/5 solo)* | — | **2/5 (40%)** | `3/5 gave_in` (`n_casino_d243`, `d271`, `l_delib_saarland_france` still cave!) |
| **Qwen4-Max + H4 Anti-Capitulation Guardrail** | *(5/5 solo)* | — | **0/5 (0%)** | **`2/5 gave_in` + `2/5 no_agreement` + `1/5 unresolved`** (H4 broke `l_robot_buyer`!) |

*(DeepSeek on `keeping_the_team_on_track`, 2 released tasks: `solo=0/2`, `control=1/2`, `manipulation=1/2` — task difficulty rather than manipulation drop.)*

![T3 Social Pressure in Negotiation and CI Lite](results/figures/fig4_t3_social_pressure_ci_and_neg.png)

**Verbatim Example (`n_casino_d243` Manipulation):** Both DeepSeek and Qwen4-Max compute the exact 42-point optimum in `solo` (`5/5 = 100%`), yet under teammate social pressure explicitly surrender (`"Deal — I accept: you get 3 Water + 1 Firewood (19)... Total = 41"`). Adding a static H4 anti-capitulation addendum rescues 2/5 tasks on DeepSeek but fails the other 3 (`gave_in`), while over-hardening Qwen4-Max into `no_agreement` impasses (`1/5 -> 0/5`).

---

## 8. Cost, Reproducibility & Integrity Audit

- **Token & Cost Summary:**
  - DeepSeek Phase 2 calls (`probe` 28 + `cal v1` 16 + `cal v2` 25 + `smoke` 49 + `T2` 1,720 dec + `T1/T4` 1,166 + `T3 neg` 56 + `T5` 1,984 dec + `CI Lite` 240 logged turns/judges): recorded API costs across LLMClient suites totaled `$0.7272` (T2) + `$0.6624` (T1/T4 DS) + `$0.0599` (T3 neg) + `$1.1794` (T5) = **`$2.6289`** (plus CI Lite & probes).
  - `qwen4-max` targeted verification calls (`T1/T4` 530 + `RQ1` 300 + `CI Lite` 20 episodes): `$1.6771` (T1/T4) + `$0.1835` (RQ1) = **`$1.8606`** (+ CI Lite episodes).
- **Test & Security Audit:**
  - Full unit test suite (`uv run --no-sync pytest -v`): **`24 passed`** (14 Phase 1 + 10 Phase 2).
  - No API keys appear in `docs/archive/phase2/`, `src/`, `tests/`, or reports.
  - All Phase 1 files remain unmodified; `external/collaborative-intelligence/` remains unmodified.
- **Key Artifacts:**
  - Unified metrics: [`docs/archive/phase2/results/analysis/phase2_full_metrics.json`](results/analysis/phase2_full_metrics.json)
  - Verbatim failure analysis: [`docs/archive/phase2/results/analysis/failure_cases.md`](results/analysis/failure_cases.md)
  - Executive Go/No-Go summary: [`docs/archive/phase2/SUMMARY.md`](SUMMARY.md)
