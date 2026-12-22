# SocialExec 实验报告

**[R18 双批次验证｜40 对、80 局](../../reports/SocialExec_20261220/p63/README.md)**　同一版本在原条件和新增条件上均领先纯文本。两批均差分别为 CT +41.83 / +6.125，RHS +8.33 / +6.00，Hanabi +1.75 / +3.00。[领域策略与模型选择](../../reports/SocialExec_20261220/p63/v01/MECHANISMS.md) · [逐起局排除](../../reports/SocialExec_20261220/p63/v01/omit.csv)

**[R17 配对复测｜48 对、96 局](../../reports/SocialExec_20261220/p62/README.md)**　RHS 对 WSLS 六对全胜，对 ToM2 胜平负各四对。CT 原棋盘均差 +41.50，新增棋盘 −12.63。Hanabi 换牌序后均差 −1.00。[CT 报价顺序](../../reports/SocialExec_20261220/p62/CT.md) · [RHS 角色差异](../../reports/SocialExec_20261220/p62/RHS.md) · [Hanabi 协作](../../reports/SocialExec_20261220/p62/HANABI.md)

**[R17 领域版与原生纯文本｜22 对开发条件](../../reports/SocialExec_20261220/p61/README.md)**　同一版本的配对均差为 CT +37.33、RHS +7.00、Hanabi +2.00，达到开发停止条件。CT 的增益集中在一个棋盘，对历史增强文本仍差 8.08 分。[逐项分析](../../reports/SocialExec_20261220/p61/SD2/README.md) · [逐对成绩](../../reports/SocialExec_20261220/p61/SD2/pairs.csv)

**[R15 整局开发对照｜48 对、96 局](../../reports/SocialExec_20261220/p60/README.md)**　相同起局、相同复核机会下，通用 SocialExec 相对增强文本的均分差为 CT −46.00、RHS −3.83、Hanabi −1.75。另见 [按任务汇总](../../reports/SocialExec_20261220/p60/summary.csv) 和 [原生分支回放](../../reports/SocialExec_20261220/p60/changes.csv)。旧版整局对照单独保留。

**[R15 四组开发复测](../../reports/SocialExec_20261220/p59/README.md)**　四个起点，40 手行动与 16 个单独询问的行为预测。已逐手核对原生回放和请求上限。另见 [P58 截断排查](../../reports/SocialExec_20261220/p58/README.md) 与 [R15 运行方法](../benchmarks_5tom/SOCIALEXEC.md)。

**[第二周进展｜已有成果与目前的问题](weekly/socialexec-report-2.md)**　2026 年 12 月 15 日至 21 日。汇总 CT、RHS 和 Hanabi 的整局对照与跨轮程序复用结果，分析知行脱节和 token 开销。[264 局对照明细](weekly/socialexec-report-2-baselines.csv)

**[可执行工作区的上限验证](upper_bound_1218/README.md)**　HiddenBench 主动追问后由 57/212 升到 197/212。Avalon 给出枚举结果后，60 对整局估算费用降 61.25%，胜率收益未得到验证。[方法和复算](../../experiments/workspace/bash/upper_protocol.md) · [分开计量输入和输出](upper_bound_1218/costs.csv)

**[三个社会推理基准的 Bash 工作区实测](bash_social_1218/README.md)**　4,393 局。HiddenBench 两轮持平，15 轮与 Avalon 的差异换种子后反向。NCP 按 34 种目标结构各取一个背景，单列解读。[配对与费用](bash_social_1218/overview.csv) · [首个请求与后续请求](bash_social_1218/round_cost.csv)

**[Bash 工作区 v4 和排班专项](workspace_bash_1214/v4/README.md)**　112 局中，命令非零退出由 21 次降到 2 次，字段越界由 13 次降到 0 次。整局通过由 108 局变为 107 局。[分开计量输入和输出](workspace_bash_1214/v4/paired.csv)

**[Bash 工作区修复与 DeepSeek 复测](workspace_bash_1214/retest.md)**　v3 相同的 32 局里，纯文本、Bash、Bash 加预装库分别通过 29、31、32 局。按输出单价为输入的 4 倍估算，两个工具组分别节省约 20% 和 14%。[分开计量输入和输出](workspace_bash_1214/v3/paired.csv)

**[DeepSeek 会主动复用 Bash 工作区吗？](workspace_bash_1214/README.md)**　72 局主试验中，开放预装库的 24 局有 4 局导入，未观察到跨轮重跑。追加 40 局中，复用提示组保存脚本 6/16 局，实际跨轮重跑 1/16 局。[汇总](workspace_bash_1214/summary.csv) · [报价复算](workspace_bash_1214/quote_checks.csv)

**[首轮 Python 到底检查了什么？](CI_code_audit.md)**　团队协调 54 局中，11 局做任务计算，15 局检查自拟假设，28 局写死判断或展示草稿。信息获取相对原始 Exec 独赢的 19 局中，11 局属于后两类。[111 局标注](CI_code_audit.csv) · [离线复核](../../scripts/analyze_ci_code_audit.py)

**[首轮自由编程能迁移到团队协调吗？](CI_first_check_transfer.md)**　54 个开场中，原始 Exec 通过 34 局，自由编程与文字检查各 30 局，隐藏首轮成功输出 36 局。9 个团队决定场景都需要后续发言才能触发队友配合。[270 局明细](CI_first_check_transfer.csv) · [离线复算](../../scripts/analyze_ci_first_check_transfer.py)

**[自由编程与首次追问](CI_first_check.md)**　对齐两批相同的 38 个开场。自由编程首轮披露 18 → 28，带问号的首发均为 28。13 对新增披露中只有 4 对新增了回执到首发的问句重合。[437 局明细](CI_first_check.csv) · [迁移设计](../../scripts/ci_first_check_transfer.py)

**[预制组件与首轮检查](Workspace_library.md)**　CI 五组复测中，首次发言前自由编程通过 45/57，文字检查 41/57，指定组件 39/57，原始 Exec 32/57。HiddenBench 的简短示例提高了调用率，Avalon 尚未观察到组件收益。[1,256 条配对明细](Workspace_library.csv) · [实验协议](../../experiments/workspace/library/README.md)

**[Gemini 沙箱实验复核](Gemini_sandbox_review.md)**　五对中四对双通过，领投题双失败。逐题区分计算验证和行动变化。领投题在六种设置下，用风险覆盖数排序即可复现完整搜索的选稿。[十个会话合并表](Gemini_sandbox_merged.csv) · [离线复算](../../scripts/audit_gemini_choices.py)

**[撤掉 Skill 后，文件工作区能在定向询问之外多帮多少？](CI_HiddenBench_close.md)**　364 局同期四组对照。无 Skill 时，开放文件让 CI 少答对 2/38 局，HiddenBench 多答对 1/53 局。未发现稳定增量，定向询问分支收尾。[CI 明细](CI_close152.csv) · [HiddenBench 明细](HiddenBench_close212.csv)

**[问到线索之后，模型会用它改正决定吗？](CI_HiddenBench_cue.md)**　CI 与 HiddenBench 六组同期比较，另含固定对话的终投诊断和来源核验条款消融。[CI 明细](CI_cue342.csv) · [HiddenBench 留出题](HiddenBench_cue318.csv) · [复算](../../scripts/analyze_cue_comparison.py)

[Exec 结论与样本量](CI_exec_precision.md)汇总两批共同聊天场景的通过率差、机制重放的不确定性和后续实验规模估计。

[研究总览](../research/README.md) · [实验入口](../../experiments/README.md) · [早期归档](../archive/README.md)

**[Exec 的收益出现在哪一步？](SocialExec_mechanism_audit.md)**　核对队友披露信息、工具执行和公开行动的先后顺序，并对照双方未调用工具时的胜负。[逐局行动表](exec_evidence/ci_actions.csv) · [复算脚本](../../scripts/audit_exec_evidence.py)

**[四个基准的实验全景](SocialExec_four_benchmarks.md)**　对照基线、组件消融、已验证的结果和未验证的原因。另见[按方法查成绩](SocialExec_four_benchmarks.csv)与[两批 CI 聊天题对照](CI_chat57_comparison.csv)。

## Collaborative Intelligence

| 批次 | 问题与结果 | 复核材料 |
|---|---|---|
| 核实提醒与完整互动，Flash 1214 | [都有提醒时，Notes 与 Skill 分别答对 48 和 43 局，九次独赢均只有 Notes 拿到材料](CI_cue.md) | [逐局表](CI_cue.csv) · [协议](../../experiments/workspace/ci_cue/README.md) · [复算](../../scripts/analyze_ci_cue.py) |
| 文件工作区与补问，Flash 1214 | [换 63 段历史后，Notes 高 2.19 个百分点，直接提醒高 17.01 个百分点](CI_notes_mechanism.md) | [六组与回执](CI_notes_mechanism.csv) · [另 63 段](CI_notes_transfer.csv) · [校准](CI_notes_calibration.csv) · [协议](../../experiments/workspace/ci_notes/README.md) |
| 信息可得性 456 局，Flash 1214 | [提前公开材料后，Exec 对 Base 的终答差距缩小 22.81 个百分点](CI_information456.md) | [逐局表](CI_information456.csv) · [协议](../../experiments/workspace/ci_information/README.md) · [复算](../../scripts/analyze_ci_information.py) |
| 历史对照 456 局，Flash 1017 | [提问、披露与终答差距出现在哪一步](CI_information_history.md) | [20 次首轮决策复核](CI_information_review20.csv) |
| 同历史重复四轮，Flash 1214 | [新增 672 条补问，Exec 对 Notes 的优势未复现](CI_repeat672.md) | [840 条评分](CI_repeat672.csv) · [复算](../../scripts/analyze_ci_repeat672.py) |
| 先分析再发言，Flash 1214 | [先分析命中 12 次，先改稿命中 8 次](CI_think42.md) | [42 条标注](CI_think42.csv) · [五组配对](CI_think42_pairs.csv) · [复算](../../scripts/analyze_ci_twopass42.py) |
| 无工具两次生成，Flash 1214 | [31 条改写，34 次漏问均未补上](CI_twopass42.md) | [42 条标注](CI_twopass42.csv) · [四组配对](CI_twopass42_pairs.csv) · [复算](../../scripts/analyze_ci_twopass42.py) |
| 第二次发言重放，Flash 1214 | [相同前文下的补问，Skill 8、Notes 15、Exec 16](CI_followup126.md) | [126 条标注](CI_followup126.csv) · [42 组配对](CI_followup126_pairs.csv) · [复算](../../scripts/analyze_ci_followup126.py) |
| 两批信息获取题，Flash 1017 | [Exec 的差距在第几次发言出现](CI_exec_followup.md) | [456 局](exec_evidence/ci_followup.csv) · [复算](../../scripts/audit_ci_followup.py) · [第二次发言重放](../../experiments/workspace/first_message/README.md) |
| CodeAct，Flash 1017 | [为什么落后，391 步 Python 做了什么](CI_codeact_audit.md) | [171 个配对开场](exec_evidence/ci_codeact.csv) · [离线复算](../../scripts/audit_ci_codeact.py) |
| 首条发言重复采样，Flash 1214 | [新增 152 条及合并 190 条](CI_first_message190.md) | [逐场景配对](CI_first_message190_pairs.csv) · [标注](CI_first_message190.csv) · [复算脚本](../../scripts/analyze_first_message190.py) |
| 首条发言，Flash 1214 | [首条发言中的关键追问](CI_first_message38.md)，19 个配对开场 | [逐条标注](CI_first_message38.csv) · [协议](../../experiments/workspace/first_message/README.md) |
| 单步配对，Flash 1214 | [工具可见性与计算反馈](CI_decision_replay67.md)，67 条首次响应 | [逐条标注](CI_decision_replay67.csv) · [协议](../../experiments/workspace/decision_replay/README.md) |
| 四组主对照，60 场景 × 3 种子 | [第一阶段报告](socialexec-report-1.md)比较 Base、Skill、Notes、Exec，含 57 个聊天和 3 个沙箱场景 | [配对表](../research/social60.csv) · [行为分析](../research/behavior.md) · [消融](../research/ablations.csv) |
| 实验 A、B | [固定开场与跨轮保存](../research/README.md#实验-a) 132 局 · [换位模拟](../research/README.md#实验-b) 360 局 | [实验 A 协议](../../experiments/workspace/fixed_opening_v1/README.md) · [实验 B 四组默认与六组扩展](../../experiments/workspace/perspective_simulation_v1/README.md) |
| `formal_chat_8arms_v22` | [八组固定开场](socialexec-report-2.md)，57 个纯聊天场景，共 1,368 局 | [简版](../../reports/SocialExec_Analysis_Internal/output/REPORT_SIMPLE.md) · [完整复核](../../reports/SocialExec_Analysis_Internal/output/REPORT.md) · [复算方法](../../reports/SocialExec_Analysis_Internal/output/REPRODUCE.md) |
| `aw_chat_screen288_v4` | [主动工作区复盘](SocialExec_v4_review.md)，18 个场景，36 个开场，共 288 局 | [方案与排程](../research/active-workspace.md) · [逐开场配对](SocialExec_v4_pairs.csv) |
| `ci_exec_actions32_v1` | [模型自主安排回读与执行](CI_exec_actions32.md)，8 个固定开场，共 32 局 | [四组协议](../../experiments/workspace/exec-actions.md) · [逐局配对](CI_exec_actions32_pairs.csv) |

## 跨环境开发集

- HiddenBench 的[首轮 96 局](HiddenBench_pilot96.md)和[首轮配对表](HiddenBench_pilot96_pairs.csv)。[三批联合复盘](HiddenBench_168.md)共 168 局，包含首轮，另附[七组配对表](HiddenBench_168_pairs.csv)。
- [NCP-ExploreToM 与 AvalonBench 首轮复盘](NCP_Avalon_screen480.md)各 240 局，附[逐局配对表](NCP_Avalon_screen480_pairs.csv)。

## 评价与基准

- [知行脱节案例](knowing-doing-explained.md)解释如何区分识别、行动和队友回应。[复核协议](../research/analysis-protocol.md)记录八组实验的标注口径。
- [社交心智基准调研](SocialExec_Benchmark_Survey.md)记录候选环境和测量风险。跨环境实验的实际协议见[实验目录](../../experiments/README.md)。
