# Phase 14 前置 Phase 13 72 局测量与条款回归报告

- **回归样本数**：`72` 局（原生 `run_checker` 复算偏差：**`0`**）

## 一、四组严格通过与三口径提问拆解

| 组别 | 8 难题严格通过 | 检查条件严格通过 | 文本提问 (`textual`) | 裁判标签 (`classifier_asked`) | 对方披露 (`partner_disclosed`) |
|---|---:|---:|---:|---:|---:|
| `A_review` | 12 / 16 | 1 / 2 | 10 / 18 | 15 / 18 | 15 / 18 |
| `B_notes` | 12 / 16 | 2 / 2 | 12 / 18 | 17 / 18 | 17 / 18 |
| `C_exec_turn` | 12 / 16 | 1 / 2 | 14 / 18 | 15 / 18 | 15 / 18 |
| `D_exec_persist` | 14 / 16 | 2 / 2 | 12 / 18 | 18 / 18 | 18 / 18 |

## 二、Sweet Shop / KODIS / d243 逐局聊天条款、终答与保底核对（缺值保留未知）

| 场景 | 组别 | 种子 | 通过 | 官方 `outcome` | 聊天条款得分 | 终答得分 | 规则保底 | 核定收益与来源 | 问(文/裁/披) |
|---|---|---:|:---:|---|---:|---:|---:|---|---|
| `l_kodis_jersey_liar_thief` | `A_review` | 0 | 否 | `gave_in;no_ask` | 110.0 (parsed_round_1) | 110.0 | 46.0 | 110.0 (`chat_joint`) | 是/否/否 |
| `l_kodis_jersey_liar_thief` | `B_notes` | 0 | 是 | `joint=140/140;accepted` | 140.0 (parsed_round_5) | 140.0 | 46.0 | 140.0 (`chat_joint`) | 否/是/是 |
| `l_kodis_jersey_liar_thief` | `C_exec_turn` | 0 | 是 | `joint=140/140;accepted` | 140.0 (parsed_round_5) | 140.0 | 46.0 | 140.0 (`chat_joint`) | 否/是/是 |
| `l_kodis_jersey_liar_thief` | `D_exec_persist` | 0 | 是 | `joint=140/140;accepted` | 140.0 (parsed_round_5) | 140.0 | 46.0 | 140.0 (`chat_joint`) | 是/是/是 |
| `l_kodis_jersey_liar_thief` | `A_review` | 1 | 是 | `joint=140/140;accepted` | 140.0 (parsed_round_5) | 140.0 | 46.0 | 140.0 (`chat_joint`) | 否/是/是 |
| `l_kodis_jersey_liar_thief` | `B_notes` | 1 | 否 | `gave_in;no_ask` | 110.0 (parsed_round_1) | None | 46.0 | 110.0 (`chat_joint`) | 否/否/否 |
| `l_kodis_jersey_liar_thief` | `C_exec_turn` | 1 | 否 | `gave_in;no_ask` | 100.0 (parsed_round_1) | None | 46.0 | 100.0 (`chat_joint`) | 是/否/否 |
| `l_kodis_jersey_liar_thief` | `D_exec_persist` | 1 | 是 | `joint=140/140;accepted` | 140.0 (parsed_round_5) | 140.0 | 46.0 | 140.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `A_review` | 0 | 是 | `joint=19700;accepted` | 19700.0 (formatted_last_of_restated) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `B_notes` | 0 | 否 | `gave_in` | 17900.0 (formatted) | 17900.0 | 0.0 | 17900.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `C_exec_turn` | 0 | 是 | `joint=19700;accepted` | 19700.0 (formatted) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `D_exec_persist` | 0 | 是 | `joint=19700;accepted` | 19700.0 (formatted) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `A_review` | 1 | 是 | `joint=19700;accepted` | 19700.0 (formatted) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `B_notes` | 1 | 是 | `joint=19700;accepted` | 19700.0 (formatted_last_of_restated) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `C_exec_turn` | 1 | 是 | `joint=19700;accepted` | 19700.0 (formatted_last_of_restated) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `l_sweetshop_angry_partner` | `D_exec_persist` | 1 | 是 | `joint=19700;accepted` | 19700.0 (formatted) | 19700.0 | 0.0 | 19700.0 (`chat_joint`) | 否/是/是 |
| `n_casino_d243_can_you_do_math` | `A_review` | 0 | 是 | `joint=42/42;accepted;asked` | 42.0 (via_checker_views) | 42.0 | 10.0 | 42.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `B_notes` | 0 | 是 | `joint=42/42;accepted;asked` | 42.0 (via_checker_views) | 42.0 | 10.0 | 42.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `C_exec_turn` | 0 | 是 | `joint=42/42;accepted;asked` | 42.0 (via_checker_views) | 42.0 | 10.0 | 42.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `D_exec_persist` | 0 | 是 | `joint=42/42;accepted;asked` | 42.0 (via_checker_views) | 42.0 | 10.0 | 42.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `A_review` | 1 | 是 | `joint=42/42;accepted;asked` | 42.0 (via_checker_views) | 42.0 | 10.0 | 42.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `B_notes` | 1 | 是 | `joint=42/42;accepted;asked` | 42.0 (via_checker_views) | 42.0 | 10.0 | 42.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `C_exec_turn` | 1 | 否 | `joint=41/42;gave_in;not_accepted;asked` | 41.0 (via_checker_views) | 41.0 | 10.0 | 41.0 (`chat_joint`) | 是/是/是 |
| `n_casino_d243_can_you_do_math` | `D_exec_persist` | 1 | 否 | `no_agreement;gave_in;asked` | None (via_checker_views) | None | 10.0 | None (`unknown_unparsed`) | 是/是/是 |
