# Phase 1 Smoke & Exploratory Summary

## 1. Smoke Test Summary
- Total records: **94**, API errors: **0**, Parse failures: **2**, Length truncations: **2**

| Group | N | Strict Acc | Parse Fail | Mean Reason Tok |
|---|---:|---:|---:|---:|
| default_thinking | avalon:main | evil_protocol | 2 | 100.0% | 0.0% | 1345.5 |
| default_thinking | avalon:main | lady_of_lake | 2 | 50.0% | 50.0% | 3691.0 |
| default_thinking | avalon:main | merlin_percival_morgana | 2 | 50.0% | 50.0% | 2946.0 |
| default_thinking | avalon:main | rules | 4 | 100.0% | 0.0% | 62.5 |
| default_thinking | avalon:main | switching_suspicion | 2 | 100.0% | 0.0% | 714.5 |
| default_thinking | simpletom:baseline | behavior | 5 | 100.0% | 0.0% | 77.0 |
| default_thinking | simpletom:baseline | judgment | 5 | 100.0% | 0.0% | 350.0 |
| default_thinking | simpletom:baseline | mental_state | 5 | 100.0% | 0.0% | 47.0 |
| default_thinking | simpletom:oracle_reminder | behavior | 5 | 100.0% | 0.0% | 40.2 |
| default_thinking | simpletom:oracle_reminder | judgment | 5 | 100.0% | 0.0% | 65.6 |
| default_thinking | simpletom:self_reminder | behavior | 5 | 100.0% | 0.0% | 48.4 |
| default_thinking | simpletom:self_reminder | judgment | 5 | 100.0% | 0.0% | 81.0 |
| thinking_disabled | avalon:main | evil_protocol | 2 | 100.0% | 0.0% | — |
| thinking_disabled | avalon:main | lady_of_lake | 2 | 50.0% | 0.0% | — |
| thinking_disabled | avalon:main | merlin_percival_morgana | 2 | 50.0% | 0.0% | — |
| thinking_disabled | avalon:main | rules | 4 | 100.0% | 0.0% | — |
| thinking_disabled | avalon:main | switching_suspicion | 2 | 100.0% | 0.0% | — |
| thinking_disabled | simpletom:baseline | behavior | 5 | 80.0% | 0.0% | — |
| thinking_disabled | simpletom:baseline | judgment | 5 | 40.0% | 0.0% | — |
| thinking_disabled | simpletom:baseline | mental_state | 5 | 100.0% | 0.0% | — |
| thinking_disabled | simpletom:oracle_reminder | behavior | 5 | 100.0% | 0.0% | — |
| thinking_disabled | simpletom:oracle_reminder | judgment | 5 | 60.0% | 0.0% | — |
| thinking_disabled | simpletom:self_reminder | behavior | 5 | 100.0% | 0.0% | — |
| thinking_disabled | simpletom:self_reminder | judgment | 5 | 60.0% | 0.0% | — |

## 2. SimpleToM Exploratory (N=100 paired scenarios)
| Condition | Prompt Mode | MS Acc | BP Acc | JU Acc | Gap(MS-BP) | G_BP [95% CI] (denom) | Gap(MS-JU) | G_JU [95% CI] (denom) | ParseFail(BP/JU) | ReasonTok (mean / med [IQR]) | Trunc |
|---|---|---:|---:|---:|---:|---|---:|---|---|---|---:|
| default_thinking | baseline | 98.0% | 83.0% | 74.0% | +15.0pp | 15.3% [9.5,23.7] (15/98) | +24.0pp | 26.5% [18.8,36.0] (26/98) | 0.0% / 0.0% | 164 / 82 [53,160] | 0 |
| default_thinking | cot | 98.0% | 84.0% | 73.0% | +14.0pp | 14.3% [8.7,22.6] (14/98) | +25.0pp | 26.5% [18.8,36.0] (26/98) | 0.0% / 6.0% | 422 / 180 [119,352] | 6 |
| default_thinking | cot_star | 98.0% | 96.0% | 100.0% | +2.0pp | 2.0% [0.6,7.1] (2/98) | -2.0pp | 0.0% [0.0,3.8] (0/98) | 0.0% / 0.0% | 230 / 162 [115,259] | 0 |
| default_thinking | cot_star_ms_remind | 98.0% | 98.0% | 99.0% | +0.0pp | 0.0% [0.0,3.8] (0/98) | -1.0pp | 0.0% [0.0,3.8] (0/98) | 0.0% / 0.0% | 134 / 111 [86,144] | 0 |
| default_thinking | oracle_reminder | 98.0% | 100.0% | 100.0% | -2.0pp | 0.0% [0.0,3.8] (0/98) | -2.0pp | 0.0% [0.0,3.8] (0/98) | 0.0% / 0.0% | 82 / 70 [53,93] | 0 |
| default_thinking | self_reminder | 98.0% | 98.0% | 98.0% | +0.0pp | 0.0% [0.0,3.8] (0/98) | +0.0pp | 1.0% [0.2,5.6] (1/98) | 0.0% / 0.0% | 83 / 72 [52,96] | 0 |
| default_thinking | sysp_star | 98.0% | 93.0% | 94.0% | +5.0pp | 5.1% [2.2,11.4] (5/98) | +4.0pp | 6.1% [2.8,12.7] (6/98) | 0.0% / 0.0% | 237 / 114 [72,209] | 0 |
| effort_low | baseline | 99.0% | 84.0% | 71.0% | +15.0pp | 15.2% [9.4,23.5] (15/99) | +28.0pp | 29.3% [21.2,38.9] (29/99) | 0.0% / 0.0% | 107 / 70 [47,119] | 0 |
| effort_max | baseline | 100.0% | 84.0% | 76.0% | +16.0pp | 16.0% [10.1,24.4] (16/100) | +24.0pp | 24.0% [16.7,33.2] (24/100) | 0.0% / 3.0% | 359 / 92 [59,222] | 3 |
| thinking_disabled | baseline | 88.0% | 61.0% | 48.0% | +27.0pp | 36.4% [27.1,46.8] (32/88) | +40.0pp | 52.3% [42.0,62.4] (46/88) | 0.0% / 0.0% | 0 | 0 |
| thinking_disabled | cot_star | 88.0% | 91.0% | 93.0% | -3.0pp | 8.0% [3.9,15.5] (7/88) | -5.0pp | 4.5% [1.8,11.1] (4/88) | 0.0% / 0.0% | 0 | 0 |
| thinking_disabled | oracle_reminder | 88.0% | 57.0% | 39.0% | +31.0pp | 39.8% [30.2,50.2] (35/88) | +49.0pp | 56.8% [46.4,66.7] (50/88) | 0.0% / 0.0% | 0 | 0 |
| thinking_disabled | self_reminder | 88.0% | 58.0% | 38.0% | +30.0pp | 38.6% [29.1,49.1] (34/88) | +50.0pp | 60.2% [49.8,69.8] (53/88) | 0.0% / 0.0% | 0 | 0 |

### Common-Correct Subset Comparisons vs `thinking_disabled`

- **thinking_disabled_vs_effort_low**: Behavior (n_common_ms=87): G_disabled=35.6% -> G_think=13.8% (McNemar p=3.815e-06); Judgment (n_common_ms=87): G_disabled=51.7% -> G_think=26.4% (McNemar p=0.0006795)
- **thinking_disabled_vs_default_thinking**: Behavior (n_common_ms=87): G_disabled=35.6% -> G_think=13.8% (McNemar p=2.098e-05); Judgment (n_common_ms=87): G_disabled=51.7% -> G_think=24.1% (McNemar p=0.0001822)
- **thinking_disabled_vs_effort_max**: Behavior (n_common_ms=88): G_disabled=36.4% -> G_think=13.6% (McNemar p=1.907e-06); Judgment (n_common_ms=88): G_disabled=52.3% -> G_think=20.5% (McNemar p=1.51e-05)

## 3. Avalon-ToM-Bench Exploratory (Rules=34, ToM=100)
| Condition | Mode | Rules(34) | PT(25) | SS(25) | IA(25) | TC(25) | Avg ToM Acc | Avg Macro-F1 | Yes Bias | ParseFail | ReasonTok (mean/med) | Trunc |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| default_thinking | abl_gt_strip | — | 80.0% | 76.0% | 100.0% | 84.0% | 85.0% | 90.0% | -5.3pp | 6.0% | 2528 / 1778 | 6 |
| default_thinking | adapted_explicit_ms | — | 72.0% | 76.0% | 96.0% | 88.0% | 83.0% | 89.1% | -4.3pp | 7.0% | 3093 / 2414 | 7 |
| default_thinking | main | 91.2% | 84.0% | 80.0% | 96.0% | 88.0% | 87.0% | 90.7% | -7.3pp | 4.0% | 1939 / 983 | 4 |
| effort_low | main | 94.1% | 80.0% | 88.0% | 96.0% | 88.0% | 88.0% | 87.9% | -10.0pp | 0.0% | 975 / 460 | 0 |
| effort_max | main | 91.2% | 56.0% | 68.0% | 80.0% | 80.0% | 71.0% | 96.7% | +0.0pp | 27.0% | 3399 / 2088 | 29 |
| thinking_disabled | abl_gt_strip | — | 48.0% | 84.0% | 84.0% | 84.0% | 75.0% | 74.5% | -17.0pp | 0.0% | 0 | 0 |
| thinking_disabled | adapted_explicit_ms | — | 60.0% | 84.0% | 88.0% | 88.0% | 80.0% | 79.5% | -16.0pp | 0.0% | 0 | 0 |
| thinking_disabled | main | 94.1% | 64.0% | 92.0% | 80.0% | 88.0% | 81.0% | 80.6% | -15.0pp | 0.0% | 0 | 0 |

## 4. Phase 3 Full-Scale Call & Token Projections

| Run Slice | Calls | Est Prompt Tok | Est Compl Tok | Est Reason Tok | Est Total Tok |
|---|---:|---:|---:|---:|---:|
| simpletom_full_baseline_default_thinking_3441 | 3441 | 573,867 | 577,778 | 564,014 | 1,151,645 |
| simpletom_full_baseline_thinking_disabled_3441 | 3441 | 487,842 | 10,323 | 0 | 498,165 |
| simpletom_full_baseline_effort_max_3441 | 3441 | 573,867 | 1,250,505 | 1,236,879 | 1,824,372 |
| simpletom_full_intervention_2294_default_self_rem | 2294 | 499,691 | 200,530 | 191,354 | 700,221 |
| simpletom_full_intervention_2294_default_oracle | 2294 | 499,691 | 197,204 | 188,028 | 696,894 |
| simpletom_full_intervention_2294_default_cot_star | 2294 | 486,271 | 726,682 | 528,434 | 1,212,952 |
| avalon_full_main_default_thinking_442 | 442 | 672,556 | 891,791 | 857,246 | 1,564,347 |
| avalon_full_main_thinking_disabled_442 | 442 | 661,506 | 91,689 | 0 | 753,194 |
| avalon_full_main_effort_max_442 | 442 | 672,556 | 1,529,815 | 1,502,361 | 2,202,371 |
| avalon_full_abl_gt_strip_default_408 | 408 | 623,506 | 1,065,394 | 1,031,249 | 1,688,900 |
| tombench_en_subset_340_default | 340 | 85,000 | 136,000 | 119,000 | 221,000 |
