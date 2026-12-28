# CT 首个决策的候选动作比较

依照当前[研究提纲的行动比较与整局收益指标](../../../docs/SocialExec_研究提纲.md)，先检验把候选计算展示给模型，能否在已有的决策机会中提高起手选择的价值。维持程序、候选事实、交还和冲突复核条件。不写入任务策略，不把偏离建议本身设为新交还条件。

## 样本与对照

以[上次同线路复查](../../SocialExec_20261227/main/provider.csv)中 34 张棋盘的两个席位为准。67 个有决策机会的条件全部纳入。另一个条件在受评者出手前已终止，统计 68 条整局分数时保留，对所有组的配对差贡献为零。每个条件的原建议、原模型草稿、当时可见的证据和原始规则保持一致。两者相同时只计算一次。

- 原程序、原模型草稿均沿用已存动作。历史草稿作为起点，不作为新提示的同预算对照。
- 提示组在同一决策中要求说明可核验后果、他人的回应、失败风险和改选依据。
- 计算组使用完全相同的提示，在输入里加入模型所写评价函数对原建议和原草稿的计算结果。它可以选择任意合法动作。首个答案后不再追问，格式无效可修复。
- 普通复查组只去掉比较提示和计算结果，分离再次思考和提示的作用。优先完成提示组与计算组，再按剩余预算运行普通复查。
- 补充检查在另一种接管提示曾经改选的 16 个点上重复提示与计算对照，检查既有增益是否被保留。这些点按历史是否偏离程序选取，不能作为新的独立开局。

所有新请求使用同一付费服务和相同模型参数。模型只读动作发生前的信息。模型写的评价函数通过本机隔离运行，事后用本方原生计分核对计算，环境计分结果不回传给模型。首轮计算 80 项与附加 32 项均通过核对。

## 评分

只替换第一次决定，其后统一交回冻结程序，走到原生终局。相同动作复用同一个确定性后续。主要比较计算组减提示组，按开局等权并做 10,000 次开局配对重采样。另列普通复查、原草稿与原程序，报告决策点胜平负、相对原程序的增益和损失、保留的历史改选收益、是否引入新的损失、去掉单个棋盘后的差值范围、调用和费用。关注结论能否跨棋盘成立。这里检验具备计算结果时的选择质量，不能推断模型会主动调用该工具，也不能替代全程模型参与的整局评测。

当前开发记录已被多次分析。历史上有 13 个主样本首手分歧，须与其余 54 个原先一致的决策分开检查。评测后的任何新条件均另列为探索，不按结果重选模型回答。

补充的工具接入检查在主样本完成前确定。若完成上述对照后仍有足够预算，在历史分歧的全部 13 个起手上使用真实控制器，无历史草稿、无预先展示的计算结果，允许模型自行调用工具。单独报告它是否主动调用以及最终选了什么。该组按历史分歧选取，且模型有额外的调用机会，只用来检验工具实际使用情况。

## 离线核验

下方命令从仓库根目录运行，使用本机历史记录 `runs/socialexec_main_20261227` 和本轮 `runs/socialexec_ct_compare_20261228`。其中 `inputs` 和 `uptake` 需要本地 Docker，模型生成的 Python 仅在断网容器内执行。`verify` 按原始请求精确匹配本地回执，不会请求新的回答。脚本与数据都按本轮实验路径固定，查看 CSV 无需本机回执。

```powershell
$mod = "reports.SocialExec_20261228.ct_compare"
.venv/Scripts/python.exe -m "$mod.study" verify
.venv/Scripts/python.exe -m "$mod.inputs"
.venv/Scripts/python.exe -m "$mod.uptake" smoke
foreach ($tag in "primary", "scope") {
    $arms = @("hint", "computed")
    if ($tag -eq "primary") { $arms += "ordinary" }
    .venv/Scripts/python.exe -m "$mod.decide" verify --tag $tag --arms $arms
    .venv/Scripts/python.exe -m "$mod.playout" verify --tag $tag --arms $arms
    .venv/Scripts/python.exe -m "$mod.results" --tag $tag --arms $arms --final
    .venv/Scripts/python.exe -m "$mod.audit" --tag $tag
}
.venv/Scripts/python.exe -m "$mod.uptake" verify --workers 2
.venv/Scripts/python.exe -m "$mod.playout" verify --tag live --arms tool
.venv/Scripts/python.exe -m "$mod.results" --tag live --arms tool --final
.venv/Scripts/python.exe -m "$mod.audit" --tag live
```

[本轮评价函数](generated_method_0.txt)由模型追加到[既有程序](../../SocialExec_20261227/main/frozen/ct/rules.py)。`inputs` 核验每个候选与既有建议、预测、可见历史及本方原生效用的一致性。`playout` 逐步核验真实提交、反馈与终局。`audit` 另核验立即成交或退出时的分差和行动费用。三组的预测对应各自采取的动作，直接接受时没有预测事件，其余事件的 Brier 分数仅作描述。
