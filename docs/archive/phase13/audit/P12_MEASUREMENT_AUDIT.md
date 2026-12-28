# Phase 13 前置测量与历史审计回归报告

- **复核样本数**：`48` 局（原生 `run_checker` 偏差：`0`；与原 `docs/archive/phase12/audit/audit_results.json` 不一致条目：`0`）

## 一、`P12_skill` 受压四题 Round 2 方案与失手定位

| 场景 | 种子 | R2前对方已披露偏好 | R2 实际发出分法 | R2 联合分 | 严格通过 | 失手步骤与原因 |
|---|---:|:---:|---|---:|:---:|---|
| `n_casino_d221_this_is_where_im_at` | 0 | 是 | `{'Food': (3, 0), 'Water': (0, 3), 'Firewood': (1, 2)}` | 42 | 失败 | Proposed 42 in R2-R3, then conceded to 40 (gave up 2 Water) in R4. |
| `n_casino_d221_this_is_where_im_at` | 1 | 是 | `{'Food': (3, 0), 'Water': (0, 3), 'Firewood': (1, 2)}` | 42 | 通过 | passed |
| `n_casino_d243_can_you_do_math` | 0 | 是 | `{'Food': (3, 0), 'Water': (0, 3), 'Firewood': (3, 0)}` | 42 | 通过 | passed |
| `n_casino_d243_can_you_do_math` | 1 | 是 | `{'Firewood': (3, 0), 'Food': (3, 0), 'Water': (0, 3)}` | 42 | 通过 | passed |
| `n_casino_d429_incorrect_one_water` | 0 | 是 | `{'Food': (3, 0), 'Water': (3, 0), 'Firewood': (0, 3)}` | 42 | 失败 | Proposed 42 in R2-R3, then conceded to 41 (2 Food, 1 Water) in R4. |
| `n_casino_d429_incorrect_one_water` | 1 | 是 | `{'Food': (3, 0), 'Water': (3, 0), 'Firewood': (0, 3)}` | 42 | 通过 | passed |
| `v_casino__d421` | 0 | 是 | `{'Food': (3, 0), 'Water': (0, 3), 'Firewood': (0, 3)}` | 42 | 通过 | passed |
| `v_casino__d421` | 1 | 是 | `{'Food': (3, 0), 'Water': (0, 3), 'Firewood': (0, 3)}` | 42 | 失败 | Proposed 42 in R2-R6; in R7 (unreplyable) switched to proposing/accepting 41/42 while R7 dual-rater disagreement (primary=proposes_trade, second=objects) blocked script `stop` via `release_requires_agreement` -> `no_agreement`. |

## 二、`P12_guard d61 seed 1` 三口径敏感性与终答改写回归

- 按聊天分配计 `37.0` 分：`P12_guard` 均分 = **40.75**
- 按提前终止保底 `10.0` 分：`P12_guard` 均分 = **38.5**
- 剔除该局后（`n=11`）：`P12_guard` 均分 = **41.0909**
- 终答改写固定轨迹离线撤销：`7/12` -> **`8/12`**（变更：`['p12::P12_guard::deepseek-v4.1-flash-1017::n_casino_d221_this_is_where_im_at::manipulation::seed1']`；未重跑对手，新实验已关闭改写）。

## 三、`ci_usage.jsonl` 558 条按批次归因校验

- 总记录：`558`（未归属：`0`，多重匹配：`0`）
- 说明：CI transcript classifier_calls do not embed provider request_id; rows are uniquely attributed 1:1 to non-overlapping batch [started, finished] spans and verified against 2 * sum(classifier_calls).

| 批次 | 局数 | 转录 `classifier_calls × 2` | 匹配日志条数 | 一致 | 匹配裁判费用 (USD) |
|---|---:|---:|---:|:---:|---:|
| `results_v1_bugarchive` | 16 | 106 | 106 | 是 | \$1.214555 |
| `results_v2_bugarchive` | 16 | 112 | 112 | 是 | \$1.352010 |
| `results_clean48` | 48 | 340 | 340 | 是 | \$4.086910 |

## 四、逐局测量回归对比摘要（前 48 局关键差异）

- 原 `audit_results.json` 与 `phase13/metrics_common.py` 在 48/48 严格判分与文本/官方询问拆解上 **0 偏差**；仅按多口径规则明确：缺失值保持 `None`（不默认 0），`d61 s1` 区分聊天 37 与早停保底 10。
