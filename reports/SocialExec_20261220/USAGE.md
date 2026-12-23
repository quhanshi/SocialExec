# 运行与用量快照

读取于 2026-12-20T07:55:21+08:00。覆盖表中所有实际发出的请求，含重试和已中止的早期批次。并发写入期间，进度和请求账本可能有数秒偏差。完成数以运行器为准，有效计分以严格核验为准。

共 52,200 次请求，成功 52,171 次，失败 29 次，限流 0 次。已知输入 224,763,930、输出 95,569,726 tokens，输出中包括 87,880,082 推理 tokens。29 次用量未知，其中 HTTP 已接受但中断的有 27 次。

缓存仅覆盖明确上报的 26,683 次请求，其中 88,763,648 / 123,098,671 输入 tokens 命中缓存。其余请求的命中情况未知。提前收尾试验仅记新增请求，共用的前半段只在原组记一次。

同一账户从首次记录到最低观测值累计下降 66.0905 美元。最后一次账户记录在 2026-12-20T07:55:18+08:00。可能包括其他用量和结算延迟。共有 52,171 次成功请求缺少单价，无法把账户变化精确分摊到各组。

| 运行 | 计数单位 | 状态 | 完成 / 计划 | 运行中 | 请求失败 | 输入 | 输出 |
|---|---|---|---:|---:|---:|---:|---:|
| craft_ac_screen_pair_utf8_v2 | 局 | incomplete | 0 / 2 | 0 | 2 | 17,648 | 22,613 |
| craft_ac_screen_pair_utf8_v3 | 局 | completed | 2 / 2 | 0 | 1 | 482,751 | 307,206 |
| ct_as012_screen_p3 | 局 | completed | 96 / 96 | 0 | 7 | 2,729,357 | 1,625,117 |
| hanabi_as012_screen_p3 | 局 | completed | 96 / 96 | 0 | 7 | 21,421,857 | 21,357,313 |
| rhs_as012_screen_p3 | 局 | completed | 48 / 48 | 0 | 6 | 7,389,036 | 3,346,507 |
| socialexec_p3 | 决定 | completed | 270 / 270 | 0 | 6 | 3,384,270 | 1,917,660 |
| rhs_s12_fixed_screen_v1 | 局 | completed | 24 / 24 | 0 | 0 | 6,946,034 | 1,875,831 |
| ct_as01234_screen_p4 | 局 | completed | 144 / 144 | 0 | 0 | 6,295,581 | 2,743,530 |
| hanabi_as01234_screen_p4 | 局 | running | 37 / 144 | 13 | 0 | 22,847,187 | 8,829,304 |
| rhs_as01234_screen_p4 | 局 | completed | 72 / 72 | 0 | 0 | 17,568,004 | 5,267,139 |
| first_computation_p3 | 决定 | completed | 52 / 52 | 0 | 0 | 125,667 | 222,715 |
| trials_empty_p4 | 决定 | completed | 120 / 120 | 0 | 0 | 1,980,137 | 852,458 |
| trials_history_p4 | 决定 | completed | 120 / 120 | 0 | 0 | 2,772,153 | 736,965 |
| hanabi_s0456_screen_p5 | 局 | running | 57 / 96 | 15 | 0 | 33,756,820 | 12,123,198 |
| rhs_s0456_screen_p5 | 局 | completed | 48 / 48 | 0 | 0 | 7,800,272 | 3,006,611 |
| trials_brief_p4 | 决定 | completed | 120 / 120 | 0 | 0 | 2,385,325 | 754,345 |
| trials_backtest_p6 | 决定 | completed | 120 / 120 | 0 | 0 | 2,369,585 | 681,053 |
| ct_s047_screen_p7 | 局 | completed | 72 / 72 | 0 | 0 | 3,085,784 | 1,187,222 |
| rhs_s047_screen_p7 | 局 | completed | 36 / 36 | 0 | 0 | 8,670,634 | 2,729,700 |
| trials_receipts_p8 | 决定 | completed | 120 / 120 | 0 | 0 | 1,118,197 | 839,752 |
| trials_fields_p9 | 决定 | completed | 120 / 120 | 0 | 0 | 1,958,137 | 702,514 |
| rhs_s0vvb_screen_p10 | 局 | completed | 36 / 36 | 0 | 0 | 8,684,475 | 2,697,497 |
| automatic_review_p11 | 续局 | completed | 19 / 19 | 0 | 0 | 181,370 | 39,279 |
| hanabi_recall_p12 | 决定 | completed | 120 / 120 | 0 | 0 | 590,257 | 619,810 |
| hanabi_s0th_eh_screen_p13 | 局 | running | 62 / 72 | 10 | 0 | 35,331,726 | 14,168,492 |
| rhs_s48_screen_p14 | 局 | completed | 24 / 24 | 0 | 0 | 8,397,841 | 1,950,862 |
| hanabi_closeout_p15 | 决定 | completed | 108 / 108 | 0 | 0 | 777,158 | 307,306 |
| rhs_s49_screen_p16 | 局 | completed | 24 / 24 | 0 | 0 | 10,354,949 | 2,083,598 |
| hanabi_effort_p17 | 决定 | completed | 240 / 240 | 0 | 0 | 1,384,383 | 651,813 |
| ct_s04_low_screen_p18 | 局 | completed | 48 / 48 | 0 | 0 | 1,441,973 | 794,728 |
| ct_s04_none_screen_p18 | 局 | completed | 48 / 48 | 0 | 0 | 364,120 | 33,927 |
| hanabi_after_tool_p19 | 决定 | completed | 120 / 120 | 0 | 0 | 1,455,907 | 500,708 |
| ct_b21_low_screen_p20 | 局 | completed | 60 / 60 | 0 | 0 | 695,335 | 592,953 |

## 哪些整局还没落盘

用冻结任务键扣除已结束的局。包含尚未开始、在跑和仅有错误记录的局，解析失败但已有终局的记录不会列为缺局。表中不含单手和续局。同一批次若只剩一种对手，已完成条件的均值就可能偏向另一种对手。

| 运行 | 搭档或对手 | 方法 | 待结束局数 |
|---|---|---|---:|
| craft_ac_screen_pair_utf8_v2 | fixed_model_team | A | 1 |
| craft_ac_screen_pair_utf8_v2 | fixed_model_team | C | 1 |
| hanabi_as01234_screen_p4 | conservative_safe | A | 9 |
| hanabi_as01234_screen_p4 | conservative_safe | S0 | 9 |
| hanabi_as01234_screen_p4 | conservative_safe | S1 | 10 |
| hanabi_as01234_screen_p4 | conservative_safe | S2 | 10 |
| hanabi_as01234_screen_p4 | conservative_safe | S3 | 10 |
| hanabi_as01234_screen_p4 | conservative_safe | S4 | 9 |
| hanabi_as01234_screen_p4 | hle_simple | A | 8 |
| hanabi_as01234_screen_p4 | hle_simple | S0 | 8 |
| hanabi_as01234_screen_p4 | hle_simple | S1 | 9 |
| hanabi_as01234_screen_p4 | hle_simple | S2 | 8 |
| hanabi_as01234_screen_p4 | hle_simple | S3 | 9 |
| hanabi_as01234_screen_p4 | hle_simple | S4 | 8 |
| hanabi_s0456_screen_p5 | conservative_safe | S0 | 5 |
| hanabi_s0456_screen_p5 | conservative_safe | S4 | 9 |
| hanabi_s0456_screen_p5 | conservative_safe | S5 | 5 |
| hanabi_s0456_screen_p5 | conservative_safe | S6 | 6 |
| hanabi_s0456_screen_p5 | hle_simple | S0 | 3 |
| hanabi_s0456_screen_p5 | hle_simple | S4 | 4 |
| hanabi_s0456_screen_p5 | hle_simple | S5 | 3 |
| hanabi_s0456_screen_p5 | hle_simple | S6 | 4 |
| hanabi_s0th_eh_screen_p13 | conservative_safe | EH | 5 |
| hanabi_s0th_eh_screen_p13 | conservative_safe | S0 | 3 |
| hanabi_s0th_eh_screen_p13 | conservative_safe | TH | 2 |
