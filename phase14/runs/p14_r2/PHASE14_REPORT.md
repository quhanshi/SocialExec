# Phase 14 Analysis Report — `p14_r2`

- Valid deduplicated episodes: **88** (logged errors: 0)

## 1. Transfer Mother Scenarios (Primary Equal-Weighted Metric)

| Arm | Episodes | Passes | Equal-Weighted Pass Rate |
|---|---:|---:|---:|
| `B_notes` | 12 | 7 | 0.5833 |
| `D_exec` | 12 | 8 | 0.6667 |
| `E_tools` | 12 | 7 | 0.5833 |
| `F_full` | 12 | 9 | 0.7500 |

- **F − D** = `0.0833` | **E − B** = `0.0` | **F − E** = `0.1667` | **D − B** = `0.0834`
- Exploratory DiD `(F−D) − (E−B)` = `0.0833`

## 2. Old 8 Hard Scenarios (`seed 2`) & Check Conditions

| Slice | B_notes | D_exec | E_tools | F_full | F − D | E − B |
|---|---:|---:|---:|---:|---:|---:|
| All 8 old hard | 6/8 | 5/8 | 2/8 | 1/8 | `-0.5` | `-0.5` |
| Excl d421 (7) | 5/7 | 5/7 | 2/7 | 1/7 | `-0.5714` | `-0.4286` |
