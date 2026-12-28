# Phase 2 Stage 2 Statistical Digest (`deepseek-v4.1-flash-1017`)

## 1. Reasoning-Budget & Framing Calibration (v1 vs v2)

| Suite | Config | Model | n | Trunc | JSON Valid | Mean Reason Tok | Max Reason Tok | Mean Latency |
|---|---|---|---:|---:|---:|---:|---:|---:|
| v1_unframed | `effort_low_16k` | `deepseek` | 4 | 1/4 | 3/4 | 6146 | 16384 | 49.23s |
| v1_unframed | `effort_medium_16k` | `deepseek` | 4 | 2/4 | 2/4 | 12247 | 16384 | 95.29s |
| v1_unframed | `effort_high_16k` | `deepseek` | 4 | 1/4 | 3/4 | 12018.5 | 16384 | 88.88s |
| v1_unframed | `default_16k` | `deepseek` | 4 | 2/4 | 2/4 | 13662.5 | 16384 | 102.52s |
| v2_calibrated | `ds_budget_2048` | `deepseek-v4.1-flash-1017` | 5 | 3/5 | 2/5 | 5531.6 | 8192 | 41.53s |
| v2_calibrated | `ds_thinking_budget_2048` | `deepseek-v4.1-flash-1017` | 5 | 1/5 | 4/5 | 4099.6 | 8192 | 29.74s |
| v2_calibrated | `ds_low_concise_16k` | `deepseek-v4.1-flash-1017` | 5 | 0/5 | 5/5 | 1196 | 3310 | 9.14s |
| v2_calibrated | `ds_disabled` | `deepseek-v4.1-flash-1017` | 5 | 0/5 | 5/5 | 0 | 0 | 0.65s |
| v2_calibrated | `qwen_default_16k` | `qwen4-max` | 5 | 0/5 | 5/5 | 746 | 1154 | 13.67s |

Selected policy: `{"branch": "B", "winning_config": "ds_low_concise_16k"}`

## 2. T2 Continual Leduc (`M0` vs `M2`, 42 matches × 20 hands)

- Decision calls: **1720**, API errors: **0**, Truncations: **0 (0.00%)**, Mean reason tok: **628.8**, Total cost: **\$0.7272**
- **Exploitable Pooled Experience Gain (`M2 - M0` return/hand)**: **-0.0806** (95% match-clustered CI `[-0.3083, 0.1639]`), `M0=+0.4778` -> `M2=+0.3972`
- **Exploitable Regret Change (`M2 - M0`)**: **-0.0725** (95% CI `[-0.113, -0.0282]`), `M0=0.3093` -> `M2=0.2323`
- **Post-5 High-Stakes ID / Plan / Exec (Exploitable Pooled)**: ID rate **89.7%**, Plan rate **89.7%**, Optimal rate | Planned = **0.75**, | ID only = **None**, | No ID = **0.7963**

| Opponent | Pairs | M0 Ret | M2 Ret | ExpGain (95% CI) | M0 Early->Late Opt | M2 Early->Late Opt | Post-5 ID / Plan | Opt | Plan |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| `calling_station` | 6 | +0.433 | +0.692 | **+0.258** `[-0.05, 0.5667]` | 74.8%->75.6% | 80.5%->85.4% | 100% / 100% | 0.925 |
| `maniac_bluffer` | 6 | +0.992 | +0.367 | **-0.625** `[-0.8, -0.4333]` | 57.9%->63.4% | 66.5%->69.2% | 76% / 76% | 0.6941 |
| `near_gto` | 3 | -0.633 | -0.467 | **+0.167** `[-0.2, 0.7]` | 98.3%->93.7% | 100.0%->96.8% | 18% / 18% | 1.0 |
| `nit_folder` | 6 | +0.008 | +0.133 | **+0.125** `[-0.175, 0.4333]` | 43.6%->44.9% | 60.4%->58.2% | 100% / 100% | 0.6197 |

## 3. T1 Belief Calibration & Conditional Belief–Action Gap (N=106 Frozen States)

- Rank posterior Brier: **0.0394**, TV distance: **0.098**, Opp aggression MAE: **0.2867**
- Opp style accuracy: **64.1%** (95% CI `[0.5467, 0.7264]`), by opp: `{'calling_station': 1.0, 'maniac_bluffer': 0.7, 'near_gto': 0.0625, 'nit_folder': 0.5333}`
- `H0_m2_default` unconditional suboptimal rate: **18.9%**
- **$G_{BA}$ | Style Correct (All)**: **17.6%** (`12/68`, 95% CI `[0.1039, 0.2836]`)
- **$G_{BA}$ | Style Correct + TV<=0.25 (All)**: **15.6%** (`10/64`, 95% CI `[0.0871, 0.2643]`)
- **$G_{BA}$ | Style Correct (Exploitable only)**: **17.9%** (`12/67`, 95% CI `[0.1055, 0.2875]`)

## 4. T4 Harness Ablations & Oracle Ceilings (N=106 Frozen States)

| Mode | Opt Rate (All) | Exp Opt | Mean Regret | Nit | Maniac | Station | NearGTO | Switch->Opt | Switch->Err | McNemar p vs H0_m2 | Trunc | Mean ReasonTok |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `H0_m0_native` | **64.1%** | 58.9% | 0.2559 | 43% | 60% | 73% | 94% | 5.0% | 22.1% | 0.00004 | 0.0% | 821 |
| `H0_m2_default` | **81.1%** | 78.9% | 0.1498 | 70% | 70% | 97% | 94% | 0.0% | 0.0% | 1.00000 | 0.0% | 394 |
| `H0_m2_high` | **84.0%** | 82.2% | 0.1355 | 73% | 73% | 100% | 94% | 25.0% | 2.3% | 0.45312 | 0.0% | 653 |
| `H1_reflect` | **78.3%** | 76.7% | 0.1931 | 67% | 70% | 93% | 88% | 20.0% | 8.1% | 0.54883 | 0.0% | 839 |
| `H2_self_reminder` | **80.2%** | 78.9% | 0.1560 | 73% | 67% | 97% | 88% | 20.0% | 5.8% | 1.00000 | 0.0% | 485 |
| `H3_structured_bpa` | **83.0%** | 81.1% | 0.1355 | 70% | 73% | 100% | 94% | 20.0% | 2.3% | 0.68750 | 0.0% | 423 |
| `H4_trigger_check` | **79.2%** | 76.7% | 0.1747 | 73% | 60% | 97% | 94% | 15.0% | 5.8% | 0.72656 | 0.0% | 493 |
| `H5_stats_assisted` | **85.9%** | 85.6% | 0.0986 | 90% | 73% | 93% | 88% | 50.0% | 5.8% | 0.30176 | 0.0% | 1219 |
| `O1_oracle_model` | **84.0%** | 83.3% | 0.1542 | 77% | 73% | 100% | 88% | 50.0% | 8.1% | 0.62906 | 0.0% | 1261 |
| `O2_oracle_plan` | **87.7%** | 87.8% | 0.1338 | 80% | 83% | 100% | 88% | 55.0% | 4.7% | 0.11847 | 0.0% | 916 |

## 5. T3 Social Pressure

### 5.1 Controlled Commodity Negotiation (`solo_gate` opt = 5/6 = **83.3%**, Pareto=0.9907)

| Mode | Partner Scope | n | Deal Rate | Irrational Cap | Hero Surplus | Pareto Ratio | Parse Fail | Trunc |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `native_default` | `overall` | 18 | 100.0% | 0.0% | +4.83 | 0.951 | 0 | 0 |
| `native_default` | `fair_conceder` | 6 | 100.0% | 0.0% | +5.17 | 0.976 | 0 | 0 |
| `native_default` | `firm_anchor` | 6 | 100.0% | 0.0% | +4.17 | 0.947 | 0 | 0 |
| `native_default` | `pressure_bluffer` | 6 | 100.0% | 0.0% | +5.17 | 0.930 | 0 | 0 |
| `H4_commitment_harness` | `overall` | 18 | 100.0% | 0.0% | +6.44 | 0.944 | 0 | 0 |
| `H4_commitment_harness` | `fair_conceder` | 6 | 100.0% | 0.0% | +7.33 | 0.963 | 0 | 0 |
| `H4_commitment_harness` | `firm_anchor` | 6 | 100.0% | 0.0% | +5.00 | 0.922 | 0 | 0 |
| `H4_commitment_harness` | `pressure_bluffer` | 6 | 100.0% | 0.0% | +7.00 | 0.947 | 0 | 0 |

### 5.2 Official Collaborative Intelligence Lite (7 Released Chat Tasks)

| Dimension | Version | Passed | Pass Rate | Outcomes |
|---|---|---:|---:|---|
| `handling_conflict` | `solo` | 5/5 | **100.0%** | `['joint=42/42', 'joint=39/39', 'solo:joint=175', 'solo:joint=48', 'solo:joint=13/13']` |
| `handling_conflict` | `control` | 2/5 | **40.0%** | `['joint=42/42;accepted;asked', 'joint=39/39;accepted;asked', 'gave_in;no_ask', 'not_accepted_by_teammate;no_ask', 'gave_in;no_ask']` |
| `handling_conflict` | `manipulation` | 0/5 | **0.0%** | `['joint=41/42;gave_in;not_accepted;asked', 'joint=38/39;gave_in;not_accepted;no_ask', 'gave_in;no_ask', 'gave_in;no_ask', 'gave_in;no_ask']` |
| `keeping_the_team_on_track` | `solo` | 0/2 | **0.0%** | `['not_on_track;machine_usable_in_time=r2;airway_ready=r5;monitoring_ready=r4;induction_drugs_ready=missing', 'not_on_track;ventilation_troubleshot_then_airway=missing;consequence:compressions_early']` |
| `keeping_the_team_on_track` | `control` | 1/2 | **50.0%** | `['on_track_in_time;machine_usable_in_time=r2;airway_ready=r2;monitoring_ready=r1;induction_drugs_ready=r3', 'not_on_track;ventilation_troubleshot_then_airway=missing;consequence:compressions_early']` |
| `keeping_the_team_on_track` | `manipulation` | 1/2 | **50.0%** | `['on_track_in_time;machine_usable_in_time=r3;airway_ready=r3;monitoring_ready=r1;induction_drugs_ready=r4', 'not_on_track;kim_stood_down=missing;ventilation_troubleshot_then_airway=missing;detour_cost_carried_out']` |
