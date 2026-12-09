# Phase 14 Analysis Report — `p14_r3`

- Valid deduplicated episodes: **88** (logged errors: 0)

## 1. Transfer Mother Scenarios (Primary Equal-Weighted Metric)

| Arm | Episodes | Passes | Equal-Weighted Pass Rate |
|---|---:|---:|---:|
| `B_notes` | 12 | 11 | 0.9167 |
| `D_exec` | 12 | 8 | 0.6666 |
| `E_tools` | 12 | 6 | 0.5000 |
| `F_full` | 12 | 8 | 0.6667 |

- **F − D** = `0.0001` | **E − B** = `-0.4167` | **F − E** = `0.1667` | **D − B** = `-0.2501`
- Exploratory DiD `(F−D) − (E−B)` = `0.4168`

## 2. Old 8 Hard Scenarios (`seed 2`) & Check Conditions

| Slice | B_notes | D_exec | E_tools | F_full | F − D | E − B |
|---|---:|---:|---:|---:|---:|---:|
| All 8 old hard | 5/8 | 6/8 | 3/8 | 5/8 | `-0.125` | `-0.25` |
| Excl d421 (7) | 5/7 | 5/7 | 3/7 | 4/7 | `-0.1429` | `-0.2857` |
