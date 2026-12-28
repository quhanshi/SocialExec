# 复算通用 Skill 的开发对照

[实验解读](README.md) · [实际 Skill](SKILL.md) · [对照方案](../../../src/socialrsi/experiments/socialexec_skill/PLAN.md) · [运行入口](../../../src/socialrsi/experiments/socialexec_skill/README.md)

## 只用报告核对

项目根目录下运行下列命令即可。第一个命令只需要 Python 标准库，不访问模型、Docker、账户或私有记录。第二个命令运行独立实验入口的 12 项本地测试，使用模拟计费服务。

```powershell
$report = 'reports/SocialExec_20261224/skill_paired'
.venv/Scripts/python.exe -B -X utf8 "$report/tools/recheck.py"
.venv/Scripts/python.exe -B -X utf8 -m unittest socialrsi.experiments.socialexec_skill.test_study socialrsi.experiments.socialexec_skill.test_finish
```

`recheck.py` 从 CSV 重新汇总开局、主终分、程序使用、失败和费用。它还检查首次分歧前的本席观察指纹、初始程序建议和两组共同经历的结果，按原样在内存中生成结果页并核对文件字节与哈希。正常复核无须传 `--build`。

## 从原始回执重放

以下步骤需要本批私有运行目录和本机原有的两份容器镜像。`$run` 设为本批封存的 pair01 目录，`$out` 设为新建的本地输出目录。下面的命令不发起付费模型请求。未收到模型确认的动作不会进入环境。

```powershell
$mod = 'socialrsi.experiments.socialexec_skill.study'
.venv/Scripts/python.exe -B -X utf8 -m $mod status $run
.venv/Scripts/python.exe -B -X utf8 -m $mod replay $run
.venv/Scripts/python.exe -B -X utf8 "$report/tools/extract.py" $run $out
```

对每条轨迹，复核器从同一原生开局开始，重建提示并按分组、局号、本席手数、重试序号和完整请求指纹寻找答复。确认结果与原始记录逐字节一致，逐次核对所有成功计费的答复，没有额外询问模型。模型写出的函数只在断网容器内执行。未通过校验的路径只重现到原来的失败位置。

导出器核对每条实际请求的系统指令是否符合分组，检验两组初始可见输入相同，并确认没有把之前批次的请求纳入本次计费。A 使用原版提示。B 在模型每次决策的系统消息末尾加两个换行及 `SKILL.md` 去掉首尾空白后的全文。`data/receipt.json` 中的 guide 是后者 UTF-8 编码的 SHA-256。镜像、初始程序、每份开局、实验入口和代码版本的组合指纹也在回执中。

回放证明的 SHA-256 为 `01508fa17124e34bef7f57def030c5a700805f41949fd7f964a3514fdb177311`。原始入口和修订入口分别离线重放，证明字节完全相同。修订后的 [offline_check.py](../../../src/socialrsi/experiments/socialexec_skill/offline_check.py) 仅在离线核对时识别本次冻结的完整清单和修复日志后的指定入口摘要，其他清单字段全部逐一比对。实际生成或恢复仍要求当前代码的完整清单严格匹配。

## 表格口径

- [覆盖](data/coverage.csv) 含计划内所有轨迹。首条可见输入摘要与开局摘要相同的对照才能配对。展示 16 位摘要，私有回放使用完整指纹。
- [失败记录](data/failures.csv) 仅列未完成路径最后一手的三次答复类别。trial 从 0 起。长度用尽、未生成 JSON、额外顶层字段、错误嵌套和其他校验失败分别记录。
- [逐局表](data/games.csv) 包含所有有终分的路径。得分和行为主表再限定在两个方向均有终分的共同开局。submitted 统计可解析的代码或安装请求，包含被拒的尝试。install 只计校验通过并切换到不同代码的提交。swap 为切回上一版本，reset 为恢复到初始版本。
- [逐手表](data/actions.csv) 中 control 是本手是否询问过模型，program 是最终是否执行当前程序，二者可同时为 1。初始版为 0。revised_exec 包括运行新版后返回 None、沿用初始程序的情况。rule_branch 表示运行新函数且返回了覆盖字段。effect 要求程序实际出手且动作或概率相对同一局面下的初始程序发生变化。change_move 只计实际动作变化，reuse_move 进一步要求这手未再调用模型。manual_change 是模型手动改变当时有效程序的建议。convert 是模型把花火中的提示或弃牌改成出牌。手数按本席决策次序排列。
- [汇总](data/summary.json) 中 source 按 A/B 顺序描述首次行动分歧，base_move 表示所选行动与该局面初始动作相同，program 表示程序改动，manual 表示手动改动。相同开局首次分歧以后，两组可能进入不同局面。common_forecasts 仅比较分歧前、双方动作相同且两份预测都适用于实际动作的手数，按揭晓的 0/1 回应计算概率均方误差。共同前缀有选择性，该统计只供诊断。所有游戏的分值、单位和事件定义都分别保留。
- [新函数改成出牌的记录](data/play_overrides.csv) 只包含模型新程序实际把初始动作改成出牌的手。按当时已知的候选颜色、点数和公开进度，核对可出牌型数量。这项局后诊断只读取已有的本席消息，不在游戏中拦截动作。表中 next_edit 给出下次切换版本的本席手数。
- [计费表](data/billing.csv) 包含未完成路径与格式重试，ni、no 为服务回执的输入、输出 token 数，usd 按该项目原有路由系数分摊，逐次舍入到 8 位小数。总额以余额差核对。peak_guard 是在途预留和保守计费占用的峰值，不能当作实际扣款。原始提示、回答、函数、账号和密钥均未随报告发布。

每个开局每组仅运行一次。估计按开局配对，逐个去掉底局时会一并去掉对应席位和搭档的所有记录。此检查考察单一底局对均分的影响，没有把相关手数当作独立样本。
