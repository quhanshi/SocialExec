# Phase 14 Analysis Report — `p14_full_v1`

- Valid deduplicated episodes: **88** (logged errors: 29)

## 1. Transfer Mother Scenarios (Primary Equal-Weighted Metric)

| Arm | Episodes | Passes | Equal-Weighted Pass Rate |
|---|---:|---:|---:|
| `B_notes` | 12 | 8 | 0.6667 |
| `D_exec` | 12 | 11 | 0.9167 |
| `E_tools` | 12 | 5 | 0.4167 |
| `F_full` | 12 | 10 | 0.8333 |

- **F − D** = `-0.0834` | **E − B** = `-0.25` | **F − E** = `0.4166` | **D − B** = `0.25`
- Exploratory DiD `(F−D) − (E−B)` = `0.1666`

## 2. Old 8 Hard Scenarios (`seed 2`) & Check Conditions

| Slice | B_notes | D_exec | E_tools | F_full | F − D | E − B |
|---|---:|---:|---:|---:|---:|---:|
| All 8 old hard | 6/8 | 6/8 | 8/8 | 5/8 | `-0.125` | `0.25` |
| Excl d421 (7) | 6/7 | 5/7 | 7/7 | 4/7 | `-0.1429` | `0.1429` |
