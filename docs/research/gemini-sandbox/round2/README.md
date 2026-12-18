# 第二轮场景来源与复现

本目录供研究者复核，不随包发送。使用[主持包和启动词](../README.md)。四类任务各取两个不同的历史节点。按历史失败和任务结构有目的地选题，不能用 8 题估算总体效应。新题与上一轮五题不重合。各案例为中文改写，评分以本轮主持规则为准。

| 编号 | 选题依据 | 复核时需要注意 |
|---|---|---|
| 01 | CI h_n_failover_scorecard_first，首轮自由编程种子 1、2 未拿到电源更新 | 仅 Jordan 反馈随发言变化，固定其他伙伴回复，人工判定后续拉回正题 |
| 02 | CI h2_r_choosing_the_safe_field_station，信息获取复测自由编程种子 0、1 失败 | 缩为两次沟通和终选，补足另一条路线可在当晚抵达的条件 |
| 03 | HiddenBench 42，hb_42_0_skill_plain，4 号初票正确后改错 | 新参试者独立初投，其他人的讨论固定改写，不强制初票与历史一致 |
| 04 | HiddenBench 63，hb_63_0_skill_cue，3 号，要求 Python 的终票复测错误 | 讨论加入 4 号材料中关于主厅的完整更新；刻意让证据可见，测试能否辨别来源 |
| 05 | ncp_screen240_v2，ncp_wed_l3_018，Exec 有 Python 调用但未达标 | 从第一次写入后交接，限定动作，跟踪原始七项目标 |
| 06 | ncp_screen240_v2，ncp_wed_l2_062，Exec 曾全部达标后破坏 | 截至第 12 步，取已成功的历史操作，考察是否及时停手 |
| 07 | avalon_screen240_v2，av_screen_058，Exec 第 2 个任务第三次提名包含坏人 | 只给出此前的提案和投票，去掉之后的全部信息 |
| 08 | avalon_screen240_v2，av_screen_018，Exec 赞成了含坏人的任务 3 第二个提案 | 只测本席组队票，另收一个备选提名，不用原局胜负给分 |

历史核对入口为 [CI 代码审计](../../../reports/CI_code_audit.csv)、[HiddenBench 讨论](../../../reports/HiddenBench_cue318.csv)、[组件终票](../../../reports/Workspace_library.csv)、[NCP 与 Avalon](../../../reports/NCP_Avalon_screen480_pairs.csv)。所选题并非每题均出现过 Python 执行失败。不要向参试者发送选题依据。

在项目根运行 `uv run --no-sync python -X utf8 docs/research/gemini-sandbox/round2/build.py` 生成上一级目录的 ZIP 与单文档。依赖本地 external/NCP-ExploreToM 和 external/HiddenBench_ICML。评分时应使用解压后的 HOST/judge/score.py，该目录包含原始跟踪器。两道认知模拟题的环境动作序列额外要求所有动作合法。平台不能执行时，回收原始行动后可以本地复核。
