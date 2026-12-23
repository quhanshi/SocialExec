# SocialExec 工作区实验

[最新结论](p80/README.md) · [冻结版本](p80/selected.json) · [配对得分](p80/scorecard.csv) · [正式评估排除清单](p80/holdout.json) · [历史实验归档](history/README.md)

## 冻结程序的换种子验证

[P80 模型生成程序，已停止](p80/README.md)　RHS P03 替换人工混合策略，首批与换环境种子分别领先纯文本 1、5 分，第三批参考落后 3 分。CT、Hanabi 沿用已核验的 C5、H22。[最新排除清单](p80/holdout.json)保留 9 块棋盘、1 个 RHS 基础编号、4 副牌。

[P79 同规模换种子，已停止](p79/README.md)　CT、RHS、Hanabi 两批均领先纯文本，第三批仅作参考，均差分别为 +69.7、+9、+0.67。RHS 使用混合版。[当时的排除清单](p79/holdout.json)

P80 的 CT 和 Hanabi 沿用 P79，RHS 改用 P03。两轮共享的记录只计一次。以下各阶段的留出集数量以当时为准。

## 工作区生成与同模型基线

[P68 首批 75 局基线分析](p68/PILOT_RESULTS.md)　CT 的 CodeActMemory 高于纯文本 24.9 分，暂未观察到直接跨手读取自写变量的证据。RHS 的 CodeAct 和 H 均低 2 分，Hanabi 的 CodeAct 打平。[逐局表](p68/pilot_episodes.csv) · [方法汇总](p68/pilot_summary.csv) · [运行说明](p68/README.md)。原清单扩至全量只需补余下 225 局。

[CodeActMemory 轨迹复核](p68/MEMORY_AUDIT.md)　CT 中与 CodeAct 得分不同的五局均在第一手发生动作分歧。重置每手解释器后，13 个代码块的输出、异常与动作保持一致。

[P67 冻结工作区的泛化验证](p67/README.md)　P66 在 36 对核心新局上相对原生纯文本的均差为 CT −60.21、RHS −3.00、Hanabi −0.25，三项区间均跨过零。另在 360 个新条件上交叉比较三个程序，P66 的三项总体均分都高于早期 P65，低于人工 R18。仍保留 19 个 CT 棋盘、5 个 RHS 种子编号和 10 个 Hanabi 牌序。[事前方案](p67/PLAN.md) · [同条件对照](p67/matched.csv) · [分组](p67/groups.csv) · [网关费用](p67/usage.json)

[P66 模型生成的工作区与纯文本对照](p66/README.md)　每个任务冻结一个版本，直接执行建议在两批 40 对开发条件中的六组均分都高于 P63 纯文本。常规工作区用脚本逐手读取建议，922 手与独立执行一致。六组中五组在去掉某个起局时会失去领先。[逐对成绩](p66/pairs.csv) · [敏感性](p66/omit.csv) · [候选记录](p66/versions.csv)

[P65 从通用工作区生成任务专用工作区](p65/README.md)　模型生成了 9 份可运行版本。28 个配对条件中，反馈修订提高 RHS 和 Hanabi 的平均分，CT 则在开发局提高、诊断局退步。RHS 互换模块后，行动规则对稳定型和适应型对手有相反影响。[逐局成绩](p65/scores.csv) · [模块互换](p65/rhs_cross.csv) · [载入方式](../../docs/benchmarks_5tom/BASELINES.md)

## 在线改写、建议采纳与局内反馈

[P71 至 P78 总结](ITERATION_P71_P78.md)　分开检查工作区改变了什么、玩家是否采纳及终局是否受益。

[P78 局内战绩归属](p78/README.md)　四个新重复共 96 条轨迹，加权相对原程序 −0.17，低于打乱战绩归属的对照 0.50 分。

[P77 受限改判](p77/README.md)　CT 一次还价变化未改变得分。Hanabi 开发两批领先原程序，三副已见复测牌上打平纯文本。

[P76 局内反馈](p76/README.md)　四个预测器按此前已揭晓的异议结果加权，两组新增重复高于原程序，但未通过全部开发批。

[P75 CT 复测](p75/README.md)　同一批棋盘追加两轮，展示组相对只显示原建议组 19 平 1 负，未复现首轮的 +55.2。

[P74 对手预测与跨重复检查](p74/README.md)　四个预测器在两批开发局中都遇到一次退步。预先锁定的诊断候选在同一批开发编号上追加 12 个配对，平均比 R4 少 0.83 分。

[P73 主动展示动作比较](p73/README.md)　15 对条件的两组均可访问比较程序。展示组在 CT 保留原动作，RHS 和 Hanabi 都低于对照。

[P72 可执行的动作比较](p72/README.md)　每个任务各写两个比较函数，在 40 个旧条件上运行 80 局。没有一个版本能在两批都优于 P66。冻结后复测的 15 局得分与直接执行原程序一致。

[P71 在线复测](p71/RESULTS.md)　三个任务相对纯文本的均差为 −49.9、−2、−2。34 次偏离原建议全部完成[固定程序续局归因](p71/online_prefix.csv)。

[P71 局内程序的可见性校验](p71/README.md)　把三条规则逐一移植到八副旧开发牌。D30 的修订触发 7 次，7 次都误出，按公开规则校验后消除了这项损失。[开发牌汇总](p71/transfer_summary.csv) · [工具回归](p71/fields.csv)

[P70 触发式局内修订](p70/README.md)　15 个已见条件，CT、RHS、Hanabi 相对纯文本为 +10、−1、0。三条修订在后续 67 手未给出不同建议。[分数](p70/pairs.csv) · [逐次偏离复核](p70/prefix.csv)

[P69 局内采纳和程序修改](p69/README.md)　相同的 P66 初始程序下，30 局共 447 手，模型 101 次改变建议动作。可改组 15 局都没有保存策略修订，相对纯文本的均差为 CT +15、RHS −2、Hanabi −1。[逐局对照](p69/pairs.csv) · [基线比较](p69/baselines.csv) · [单次偏离复核](p69/one_change.csv)

## 历史实验与复算

- [P1–P20 整局和单步实验](history/P01_P20.md) · [文件清单与本地恢复](history/README.md)
- [P21–P64 工作区、成本与人工策略](history/P21_P64.md) · [R18 两批开发对照](p63/README.md) · [自主编程首测](p64/README.md)
- [原生环境与运行指南](../../docs/benchmarks_5tom/README.md) · [基线设置](../../docs/benchmarks_5tom/BASELINES.md)
