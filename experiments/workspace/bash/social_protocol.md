# 三基准实盘对照

2026 年 12 月 18 日，首轮方案在正式请求前确定。[入口](social_run.py) · [席位](social_seat.py) · [NCP 结构抽样](goal_shapes.py)

## 比较

DeepSeek V4.1 Flash 1214，low。只干预被测席位，保持原提示与输出协议。每次响应上限 8192 token，单轮累计 60000，每轮最多 8 次 Bash。三套基准分别报告，不汇总胜率。接线测试各用独立开发开局，指定首次调用，排除在成绩之外。

| 组 | 可用环境 | 额外复核提示 |
| --- | --- | --- |
| A | 纯文本 | 无 |
| B | Bash、Python 和跨轮文件 | 无 |
| C | B 加预装 w | 无 |
| D | 纯文本 | 有 |
| E | C | 与 D 相同 |

主比较为 C 减 A，衡量完整环境的自选使用效果，包含接口说明、工作区和调用机会。E 减 D 检查同一复核提示下的增量，C 减 B 检查提供 w 及入口说明的影响。复核提示按场景提醒缺失证据、隐含身份假设或行动后信念，均不要求使用工具。无额外通用 Skill。主比较按开局配对，报告独赢、独输和按开局重抽的 95% 区间。探索性任务不合并，不将有调用的子组当作随机干预。

## 开局与结果

- HiddenBench 53 个 holdout 题，5 组，265 局。沿用本项目此前两轮协议和历史的 53 个固定前缀。初投及第一次被测席位发言前的其他人发言完全相同。随后真实讨论，并让全员独立终投。主指标为被测成员终投正确，另看团队严格多数、纠错与改错。该题库在仓库中已有历史实验，不能称作全新未见测试。复用前缀没有本轮新增模型用量。
- Avalon 60 个 holdout 开局，5 组，300 局。沿用 5 人公开组队投票、无讨论的协议。被测普通忠臣以外为规则智能体。主指标为好人获胜。另看好人完成 3 次任务、纯好人提名及有效组队票。身份、暗票和刺杀结果仅进入离线评分。
- NCP-ExploreToM 34 种留出目标结构，每种选一个场景，4 组，136 局，省略 B。主指标为结束时全部目标满足。另看中途达标后丢失、子目标丢失及原生调用。保留目标类型、否定、可见性、信念层级和实体共指关系，消去同类型实体编号、背景名称和子目标顺序。170 条留出样本正好对应 34 种结构各 5 个背景。仅作机制检查，不能外推到独立来源或未见推理规则。

## 追加复测和反馈诊断

首轮运行期间另定以下探索性检查，区分原主对照、重复运行和离线决策节点。

1. HiddenBench 和 Avalon 追加种子 1、2、3，限 A、C 两组。[复测入口](social_repeat.py)先生成 159 份共享开场。HiddenBench 轮换被测席位，洗牌事实，按原历史前缀生成流程运行到该席位第一次发言之前。Avalon 固定开局，将环境种子增加 1000 倍重复编号。每个种子 226 局。先对同题或同开局的配对差值取平均，再按题或开局重抽，另报仅含新增种子的结果。
2. [反馈诊断](social_feedback.py)从各波 A 的历史中重建 HiddenBench 被测席位终投，及 Avalon 第一次有已完成任务可供观察的三人提名。没有此类提名的对局不纳入提名诊断，不按原答案对错筛选。原决定作为草稿。比较文字复核、展示程序及执行状态、展示同一程序及运行反馈。程序由模型根据可见信息独立编写，一次执行，不预设算法。后两种条件各生成两次独立决定，随机化五次复核顺序。比较两次可见与两次隐藏的平均正确率。同时检查相同条件的重复决策波动。保留报错、空输出和无效决定，另列成功执行且有输出的子组。主指标为终投答对或提名全部为好人。该诊断不修改实盘成绩，也不代表重跑全局的胜负。

3. [长讨论](social_long.py)单列 HiddenBench 15 轮协议，沿用同一批共同初票及首次发言前缀，后续重新生成。种子按 0、1、2、3 的顺序，各 53 题 × A、C 两组，按可用时间运行完整波次。主要比较两组终投，另看团队多数、不同阶段的实际使用、相对两轮的变化和成本。讨论时长之间的差包含独立生成的随机差异。长讨论加入时间晚于首批两轮成绩，属于探索性复测。

4. [重复读取诊断](social_note.py)在首轮发现大量命令重复显示当前记录之后提出。只给 C 的被测席位增加一句说明，指出文件同步已见信息、没有额外线索或模拟器，建议用 Bash 计算或维护可复用状态，避免重复打印。先在三个基准的种子 0 上复测，再在 HiddenBench 和 Avalon 的其他种子上复测。原 A、C 与新增条件分时运行。优先报告与原 C 相比的调用、输入、输出及估算费用，核对结果是否同时受损。此组不能拆分这句话中各部分的单独贡献。

5. [写程序阶段的思考模式](social_direct.py)只在反馈诊断中把写程序的请求切换到关闭思考。其余请求仍为 low，保留 8192 输出上限和相同程序题面。动机是首批 89 个节点有 62 次写程序的输出用满上限。按相同上下文比较能否得到有效输出，单独复核可见和隐藏条件。此项仅检查生成过程和反馈，不能推断关闭思考后实盘表现更好。

6. [Avalon 独立复测](avalon_follow.py)在首四个种子 C 比 A 多赢 9/240 后确定。固定增加 12 个规则队友随机种子，重复编号 4 至 15，每个种子均含全部 60 个 holdout 开局，A 和 C 各一次，按开局内配对再跨开局取平均。整批 720 对，一次性规划，不依显著性提前停跑。主指标为好人胜率。三次任务成功、被测方提名、投票、实际工具使用和费用作为解释。新增数据只改变随机性，没有增加角色排列和场景数量，单列该批结果。与前四个种子合并的结果仅作描述。

7. [Avalon 票型说明](social_typed.py)在关闭写代码阶段的思考后，130 个三人提名中有 55 次对列表调用字典方法。追加检查这 130 个原始决策，只在程序作者的提示末尾增加一句 `votes is a list of five integers indexed by player ID (votes[0] through votes[4]).`。主指标为与关闭思考组配对的正常执行且有输出率。另看列表属性错误与展示执行结果对提名的作用。复核决定、隐藏对照和文本对照仍重新采样。分时运行，不能完全排除模型采样变化。

8. [固定讨论后重投](social_revote.py)在 15 轮对照中观察到 C 比 A 少答对 12 题次后提出。锁定 424 份完整讨论，每份由同一席位分别在纯文本、全新 C 工作区下独立终投，随机化先后。只给原本可见的历史，不带原终投、答案或之前的私有文件。交叉两类讨论来源和两类终投权限，分别比较同讨论内改变权限，以及相同权限下改变讨论来源的平均差值。先在每题内跨种子取均值，再按题重抽。结果不能估计私有文件延续的价值，也不能把讨论差异归因到某个具体发言。

9. 最后两项复现均固定种子 4、5、6、7，独立于发现差异的 0 至 3。第一项在 [HiddenBench](confirm_long.py) 原 53 题上延续席位轮换、重新洗牌事实，按 15 轮生成 212 份共享开场和 424 局新讨论。主比较为被测席位 C 减 A 的终投正确率。第二项在 [Avalon](confirm_typed.py) 新种子的全部 A 组轨迹上，用与第 7 项相同的条件抽取第一次符合要求的三人提名。主比较为全部符合条件的提名节点中，同一程序的展示反馈减隐藏反馈。两项均按题或开局取均值后重抽，不按成绩筛选或调整样本量。复现只检验同一题库换随机性，对其他题型或模型的推断仍受限。

10. [Avalon 说明复测](confirm_note.py)在第 4 项结果汇总后追加。固定种子 4、5、6、7 各 60 局，G 原句不变，基线复用第 6 项同开局同种子的 A、C。主比较是 G 减 C 的好人胜率，按开局重抽。G 减 A、工具使用及用量为次要比较。两批都按分时干预解释。

## 操作与复核

```powershell
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/social_run.py preview
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/social_run.py smoke --stop-at 2026-12-18T08:55:00+08:00
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/social_run.py run --stop-at 2026-12-18T08:55:00+08:00
```

后两条访问模型和本地 Docker，重新执行时指定未来截止时间。原始记录在 `runs/workspace_bash/social_1214_smoke_v1` 和 `runs/workspace_bash/social_1214_v1`。同一版本同目录续跑，按冻结清单核对源文件及开局。逐请求、逐轮和逐局核对输入、输出及其中的推理用量，另列失败尝试。费用只比较输入量加输出量乘 4 或 5 的估算，不代表实际网关账单。

下列为追加运行的依赖顺序，使用本地已配置模型及 Docker，涉及付费请求。运行时把 `$stop` 设为带时区的未来时刻。先完成原始试验及共同开场，再执行对应种子。开场 0 依赖历史目录 `runs/hiddenbench/hb_cue_prefix53_v1/transcripts`。只有补齐新种子的开场与实盘后，才能从该种子的 A 组抽取决策节点。

```powershell
$dir = 'experiments/workspace/bash'
$stop = '2026-12-18T08:55:00+08:00'
.venv/Scripts/python.exe -X utf8 -B "$dir/social_repeat.py" prefix --stop-at $stop
foreach ($i in 1..3) {
    .venv/Scripts/python.exe -X utf8 -B "$dir/social_repeat.py" repeat --seed $i --stop-at $stop
}
foreach ($i in 0..3) {
    foreach ($script in 'social_long','social_note','social_feedback','social_direct') {
        .venv/Scripts/python.exe -X utf8 -B "$dir/$script.py" run --seed $i --stop-at $stop
    }
}
.venv/Scripts/python.exe -X utf8 -B "$dir/avalon_follow.py" run --stop-at $stop
.venv/Scripts/python.exe -X utf8 -B "$dir/social_typed.py" run --stop-at $stop
.venv/Scripts/python.exe -X utf8 -B "$dir/social_revote.py" run --stop-at $stop
.venv/Scripts/python.exe -X utf8 -B "$dir/confirm_long.py" prefix --stop-at $stop
.venv/Scripts/python.exe -X utf8 -B "$dir/confirm_long.py" run --stop-at $stop
.venv/Scripts/python.exe -X utf8 -B "$dir/confirm_typed.py" run --stop-at $stop
.venv/Scripts/python.exe -X utf8 -B "$dir/confirm_note.py" run --stop-at $stop
```

本批 Avalon 新种子中有一局 A 因网关超时中断。常规续跑把当前余额作为从启动时累计计算的总下降上限，低于当时已累计的下降量，导致暂停。[单局恢复](resume_avalon.py)保留原始清单、模型、上下文、预算校验和计费台账，仅对该局用原始起点计算上限，新增余额下降上限为 1 美元。该脚本只用于这条历史记录。

以下步骤只读本地轨迹进行复算，写入[报告目录](../../../docs/reports/bash_social_1218/README.md)。不访问模型，不执行模型生成的程序。保留 `command_labels.csv` 供哈希匹配。离线复核需要原始运行目录，发布的 CSV 可直接做配对汇总。重新采样时，不同的自然对话可能产生不同数量的提名节点，`audit_social.py` 中的本批记录数和命令标注只适用于封存的这些轨迹。

```powershell
$dir = 'experiments/workspace/bash'
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_social.py" --smoke
foreach ($script in 'measure_social','measure_repeat','audit_commands','measure_long','measure_note','measure_feedback','measure_avalon_follow') {
    .venv/Scripts/python.exe -X utf8 -B "$dir/$script.py"
    if ($LASTEXITCODE -ne 0) { throw $script }
}
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_feedback.py" --direct
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_feedback.py" --typed
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_revote.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_confirm.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_feedback.py" --confirm
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_note.py" --confirm
.venv/Scripts/python.exe -X utf8 -B "$dir/audit_commands.py" --additional
.venv/Scripts/python.exe -X utf8 -B "$dir/audit_social.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/audit_round_cost.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/audit_opportunities.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/summarize_social.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/plot_social.py"
```

其中最后两条只需已有的报告 CSV 和 Python 标准库，重算主比较、HiddenBench 分来源结果和图。
