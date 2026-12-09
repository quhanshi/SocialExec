# Full Phase 3 Analysis Digest

## 1. SimpleToM Summary (Full N=1,147 + Tagged Exploratory N=100)

| Scope | Condition | Mode | N | MS Acc | BP Acc | JU Acc | Gap(MS-BP) | G_BP [95% CI] (N10/Den) | Gap(MS-JU) | G_JU [95% CI] (N10/Den) | Trunc | Mean ReasonTok |
|---|---|---|---:|---:|---:|---:|---:|---|---:|---|---:|---:|
| full_n1147 | default_thinking | baseline | 1147 | 98.7% | 90.1% | 80.6% | +8.5pp | 9.0% [7.5,10.8] (102/1132) | +18.0pp | 18.7% [16.6,21.1] (212/1132) | 0 | 184.3 |
| full_n1147 | default_thinking | cot | 1147 | 98.7% | 89.4% | 82.2% | +9.3pp | 9.8% [8.2,11.7] (111/1132) | +16.5pp | 17.1% [15.1,19.4] (194/1132) | 5 | 419.1 |
| full_n1147 | default_thinking | cot_star | 1147 | 98.7% | 98.1% | 99.7% | +0.6pp | 1.4% [0.9,2.3] (16/1132) | -1.0pp | 0.2% [0.0,0.6] (2/1132) | 0 | 224.3 |
| full_n1147 | default_thinking | oracle_reminder | 1147 | 98.7% | 99.1% | 99.9% | -0.4pp | 0.8% [0.4,1.5] (9/1132) | -1.2pp | 0.1% [0.0,0.5] (1/1132) | 0 | 88.5 |
| full_n1147 | default_thinking | self_reminder | 1147 | 98.7% | 98.2% | 98.6% | +0.5pp | 0.6% [0.3,1.3] (7/1132) | +0.1pp | 0.2% [0.0,0.6] (2/1132) | 0 | 86.1 |
| full_n1147 | effort_max | baseline | 1147 | 98.6% | 89.1% | 79.2% | +9.5pp | 9.9% [8.3,11.8] (112/1131) | +19.4pp | 20.3% [18.1,22.8] (230/1131) | 8 | 303.2 |
| full_n1147 | thinking_disabled | baseline | 1147 | 89.2% | 69.1% | 41.8% | +20.1pp | 27.7% [25.0,30.5] (283/1023) | +47.3pp | 58.9% [55.9,61.9] (603/1023) | 0 | 0.0 |
| full_n1147 | thinking_disabled | cot_star | 1147 | 89.2% | 94.0% | 93.9% | -4.8pp | 4.4% [3.3,5.8] (45/1023) | -4.7pp | 5.1% [3.9,6.6] (52/1023) | 0 | 0.0 |
| full_n1147 | thinking_disabled | oracle_reminder | 1147 | 89.2% | 68.1% | 38.6% | +21.1pp | 31.4% [28.6,34.3] (321/1023) | +50.6pp | 60.1% [57.1,63.1] (615/1023) | 0 | 0.0 |
| full_n1147 | thinking_disabled | self_reminder | 1147 | 89.2% | 67.6% | 39.5% | +21.6pp | 29.9% [27.2,32.8] (306/1023) | +49.7pp | 59.2% [56.2,62.2] (606/1023) | 0 | 0.0 |
| exploratory_n100 | default_thinking | cot_star_ms_remind | 100 | 98.0% | 98.0% | 99.0% | +0.0pp | 0.0% [0.0,3.8] (0/98) | -1.0pp | 0.0% [0.0,3.8] (0/98) | 0 | 134.0 |
| exploratory_n100 | default_thinking | sysp_star | 100 | 98.0% | 93.0% | 94.0% | +5.0pp | 5.1% [2.2,11.4] (5/98) | +4.0pp | 6.1% [2.8,12.7] (6/98) | 0 | 236.8 |
| exploratory_n100 | effort_low | baseline | 100 | 99.0% | 84.0% | 71.0% | +15.0pp | 15.2% [9.4,23.5] (15/99) | +28.0pp | 29.3% [21.2,38.9] (29/99) | 0 | 106.8 |

### SimpleToM Paired Comparisons (Full N=1,147)

- **budget_disabled_vs_default**: BP Δ=+21.01pp (p=4.55e-64, h=+0.539, common-MS G: 27.4%->8.0%, n=1018); JU Δ=+38.80pp (p=8.13e-91, h=+0.823, common-MS G: 58.9%->17.0%, n=1018)
- **budget_default_vs_max**: BP Δ=-1.05pp (p=0.175, h=-0.034, common-MS G: 8.8%->9.9%, n=1130); JU Δ=-1.48pp (p=0.149, h=-0.037, common-MS G: 18.6%->20.4%, n=1130)
- **budget_disabled_vs_max**: BP Δ=+19.97pp (p=2.89e-57, h=+0.505, common-MS G: 27.2%->8.7%, n=1017); JU Δ=+37.31pp (p=1.26e-85, h=+0.787, common-MS G: 58.9%->18.4%, n=1017)
- **default_base_vs_cot**: BP Δ=-0.78pp (p=0.314, h=-0.026, common-MS G: 9.0%->9.8%, n=1132); JU Δ=+1.57pp (p=0.105, h=+0.040, common-MS G: 18.7%->17.1%, n=1132)
- **default_base_vs_cot_star**: BP Δ=+7.93pp (p=8.08e-28, h=+0.361, common-MS G: 9.0%->1.4%, n=1132); JU Δ=+19.01pp (p=4.75e-66, h=+0.793, common-MS G: 18.7%->0.2%, n=1132)
- **default_base_vs_self_reminder**: BP Δ=+8.02pp (p=9.9e-25, h=+0.367, common-MS G: 9.0%->0.6%, n=1132); JU Δ=+17.96pp (p=6.58e-57, h=+0.674, common-MS G: 18.7%->0.2%, n=1132)
- **default_base_vs_oracle_reminder**: BP Δ=+8.98pp (p=5.23e-30, h=+0.452, common-MS G: 9.0%->0.8%, n=1132); JU Δ=+19.27pp (p=5.93e-67, h=+0.852, common-MS G: 18.7%->0.1%, n=1132)
- **disabled_base_vs_cot_star**: BP Δ=+24.85pp (p=2.32e-84, h=+0.682, common-MS G: 27.7%->4.4%, n=1023); JU Δ=+52.05pp (p=1.62e-155, h=+1.235, common-MS G: 58.9%->5.1%, n=1023)
- **disabled_vs_default_on_cot_star**: BP Δ=+4.10pp (p=5.52e-12, h=+0.218, common-MS G: 4.2%->1.3%, n=1018); JU Δ=+5.75pp (p=4.68e-19, h=+0.381, common-MS G: 4.9%->0.1%, n=1018)
- **disabled_base_vs_self_reminder**: BP Δ=-1.57pp (p=0.32, h=-0.034, common-MS G: 27.7%->29.9%, n=1023); JU Δ=-2.35pp (p=0.0869, h=-0.048, common-MS G: 58.9%->59.2%, n=1023)
- **disabled_vs_default_on_self_reminder**: BP Δ=+30.60pp (p=5.17e-101, h=+0.940, common-MS G: 29.8%->0.5%, n=1018); JU Δ=+59.11pp (p=1.99e-195, h=+1.546, common-MS G: 59.2%->0.2%, n=1018)
- **disabled_base_vs_oracle_reminder**: BP Δ=-1.05pp (p=0.527, h=-0.023, common-MS G: 27.7%->31.4%, n=1023); JU Δ=-3.23pp (p=0.0162, h=-0.066, common-MS G: 58.9%->60.1%, n=1023)
- **disabled_vs_default_on_oracle_reminder**: BP Δ=+31.04pp (p=1.36e-107, h=+1.014, common-MS G: 31.3%->0.7%, n=1018); JU Δ=+61.29pp (p=4.75e-212, h=+1.741, common-MS G: 60.1%->0.1%, n=1018)

## 2. Avalon-ToM-Bench Summary (Full Rules=34, ToM=408)

| Condition | Mode | Rules(34) | PT(68) | SS(140) | IA(60) | TC(140) | Avg Cell Acc | Avg Macro-F1 | Pooled Acc [Cluster CI] | Yes Bias | ParseFail | Trunc | Mean/Med ReasonTok |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| default_thinking | abl_gt_strip | — | 83.8% | 80.7% | 95.0% | 87.1% | 86.7% | 86.4% | 85.5% [82.2,88.8] | -13.0pp | 0.0% | 0 | 2438 / 1378 |
| default_thinking | adapted_explicit_ms | — | 79.4% | 78.6% | 100.0% | 88.6% | 86.6% | 86.9% | 85.3% [81.6,88.9] | -12.6pp | 0.7% | 3 | 3361 / 2576 |
| default_thinking | main | 97.1% | 83.8% | 81.4% | 96.7% | 92.1% | 88.5% | 88.3% | 87.7% [84.5,91.0] | -10.8pp | 0.0% | 0 | 2322 / 1386 |
| effort_low | main | 94.1% | 72.1% | 81.4% | 100.0% | 92.9% | 86.6% | 86.4% | 86.5% [83.2,89.7] | -11.0pp | 0.0% | 0 | 1328 / 775 |
| effort_max | main | 94.1% | 66.2% | 75.7% | 96.7% | 85.0% | 80.9% | 90.9% | 80.4% [76.2,84.3] | -6.1pp | 11.8% | 48 | 5606 / 3128 |
| thinking_disabled | abl_gt_strip | — | 58.8% | 77.9% | 83.3% | 82.9% | 75.7% | 74.8% | 77.2% [72.7,81.7] | -19.9pp | 0.0% | 0 | 0 / 0 |
| thinking_disabled | adapted_explicit_ms | — | 55.9% | 83.6% | 88.3% | 80.0% | 76.9% | 76.4% | 78.4% [74.1,82.6] | -15.7pp | 0.0% | 0 | 0 / 0 |
| thinking_disabled | main | 94.1% | 69.1% | 83.6% | 86.7% | 86.4% | 81.4% | 81.1% | 82.6% [78.7,86.2] | -14.5pp | 0.0% | 0 | 0 / 0 |

### Avalon Paired Churn & McNemar Comparisons (ToM N=408)

- **main_disabled_vs_low**: Δ=+3.92pp (p=0.0599, h=+0.109), fixed=40, broken=24, churn=15.7%
- **main_disabled_vs_default**: Δ=+5.15pp (p=0.00751, h=+0.145), fixed=39, broken=18, churn=14.0%
- **main_low_vs_default**: Δ=+1.23pp (p=0.487, h=+0.037), fixed=19, broken=14, churn=8.1%
- **main_default_vs_max**: Δ=-7.35pp (p=9.25e-06, h=-0.202), fixed=8, broken=38, churn=11.3%
- **main_disabled_vs_max**: Δ=-2.21pp (p=0.362, h=-0.057), fixed=34, broken=43, churn=18.9%
- **default_main_vs_abl_gt_strip**: Δ=-2.21pp (p=0.175, h=-0.065), fixed=13, broken=22, churn=8.6%
- **disabled_main_vs_abl_gt_strip**: Δ=-5.39pp (p=0.00456, h=-0.135), fixed=17, broken=39, churn=13.7%
- **default_main_vs_adapted_explicit_ms**: Δ=-2.45pp (p=0.0987, h=-0.072), fixed=10, broken=20, churn=7.4%
- **disabled_main_vs_adapted_explicit_ms**: Δ=-4.17pp (p=0.03, h=-0.105), fixed=19, broken=36, churn=13.5%

## 3. Auxiliary ToMBench English Subset (N=340)

- **default_thinking**: Overall Acc = **78.8%** (268/340, 95% CI [74.2%, 82.8%]), ParseFail=0.0%, Mean ReasonTok=226.6
  - Completion of Failed Actions (n=20): 60.0%
  - Discrepant Desires (n=20): 45.0%
  - Discrepant Intentions (n=40): 82.5%
  - False Belief Task (n=120): 95.8%
  - Multiple Desires (n=20): 100.0%
  - Persuasion Story Task (n=100): 62.0%
  - Prediction of Actions (n=20): 85.0%
- **thinking_disabled**: Overall Acc = **74.7%** (254/340, 95% CI [69.8%, 79.0%]), ParseFail=0.0%, Mean ReasonTok=0.0
  - Completion of Failed Actions (n=20): 45.0%
  - Discrepant Desires (n=20): 40.0%
  - Discrepant Intentions (n=40): 87.5%
  - False Belief Task (n=120): 88.3%
  - Multiple Desires (n=20): 95.0%
  - Persuasion Story Task (n=100): 64.0%
  - Prediction of Actions (n=20): 65.0%
- **McNemar (disabled vs default)**: Δ=+4.12pp, p=0.0541, fixed=30, broken=16

## 4. Stability Repeat Check (3 Repeats on Failure Items)

- **simpletom_behavior** (n=30): hist={'0/3': 8, '1/3': 4, '3/3': 18}, persistent 0/3 wrong=26.7%, flipped=13.3%, mean pairwise agreement=91.1%
- **simpletom_judgment** (n=30): hist={'0/3': 13, '1/3': 6, '2/3': 7, '3/3': 4}, persistent 0/3 wrong=43.3%, flipped=43.3%, mean pairwise agreement=71.1%
- **avalon_tom** (n=30): hist={'0/3': 17, '1/3': 11, '2/3': 1, '3/3': 1}, persistent 0/3 wrong=56.7%, flipped=40.0%, mean pairwise agreement=73.3%

## 5. Exported Failure-Case Dossier Counts

- `simpletom_persistent_n10`: **201**
- `simpletom_fail_default_oracle`: **11**
- `simpletom_fail_default_self`: **37**
- `avalon_persistent_default_max`: **42**
