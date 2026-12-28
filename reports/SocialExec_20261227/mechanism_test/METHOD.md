# 如何核对五项开发测试

从仓库根目录运行。需要本机原始实验账本、已缓存镜像和花火规则引擎。下面均使用已保存的模型回复或直接运行冻结程序，不会发起付费请求。具体信息边界见[实验计划](PLAN.md)和[新旧版本对照](SHADOW.md)。

## 1. 初始工作区

[generate.py](generate.py)读取先前筛选的五个 RHS 工作区，用现有的精确文本编辑器应用模型返回的两个文件补丁。旧版本保留。额外的花火检查方法单独验证，不改变原选动作函数。程序都经过静态校验，放在断网的原项目容器里执行。[screen.py](screen.py)使用原有原生适配器和预算外的纯程序局。开发筛选轨迹和复核轨迹按内容留档。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.generate verify
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.screen
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.screen old
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.generate verify separate
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.screen separate
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.alignment
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.screen example
```

换序只改 `rows` 的候选次序，合法动作集合、当前观察和所有已揭晓反馈不变。动作平局可能合法地依赖次序，因此把检查结果和源码、显式兜底计数一同解释。[模型修订示例](rhs_revision.diff.txt)展示 B_pure 的实际修改。

[alignment.py](alignment.py)截取运行器传给程序的实际候选，核对样例。只在离线对照中把候选行内的动作解包成旧程序自测假设的整数，得到同一手的参考动作。该手完成后继续使用原始历史。另用 `screen example` 给仅有样例的修订重新筛选，在冻结后的 50 个条件中独立打到终局。两项是补充诊断。

## 2. 触发前后分开核验

```powershell
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.warn scan
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.warn both verify
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.warn continuations
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.skill verify first
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.coverage
```

[warn.py](warn.py)先在已冻结的 24 局全部观察上核对每步可见信息摘要、真实反馈和终局。原轨迹触发点做同局面普通和证据复核。整局组在动作改变前只接受与原始请求逐字匹配的回执，改变后只按新前史决策。触发后未被实际走到的旧复核只用于固定局面诊断，不计入新整局的调用。完整轨迹费用和本次新付费回执分开计算。

[coverage.py](coverage.py)对每步可见状态里的所有合法候选调用检查函数。只在返回完整的检查结果之后，评分端才用原生环境当时的牌和烟花进度判定能否成功出牌。对实际选中的每次出牌，再用引擎反馈核对。其他候选只判断单手结果，未推演整局。各组共用开局和部分前史，分组单列。

## 3. 计划和预测

```powershell
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.gap prepare
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.gap verify 33
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.gap results
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.shadow prepare
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.shadow forks 8
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.shadow verify 8
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.shadow results
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.modules
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261227.mechanism_test.summary
```

[gap.py](gap.py)恢复旧开发集的计划和实际前序动作。模型看到的是目标、本人已知判断、规则、可见记录和当前合法动作。诊断版本显示原始对象的位置、事件和各合法提示的影响。没有给出危险对象真值、分支标签、切换标记或未来动作。只有原计划有效的路径使用命中指标，转向路径使用规则引擎核验的新目标实际保全率和旧提示误用率。同一副牌的多次登记合并为同一组重采样。比例按起点报告，配对统计同时给出每副牌等权的差值。

[shadow.py](shadow.py)对每个时刻只传入之前的两方行动。直接从两份模型文件调用预测函数，使用已揭晓的共同历史计算回放。选择保留或回退后核对文件内容哈希。每一种原生选择的后果由两条预先独立运行的原生路径查得。模拟对手真实行动概率只在评分阶段使用。

[modules.py](modules.py)是查看初步结果后添加的离线对照。把旧预测函数的函数体移入新预测函数，保留新签名、原始自测和四个动作相关函数。该组合的原始自测失败，未安装进被测系统。只在隔离环境中对 48 局重放前 25 轮，核对第 26 轮公开状态后继续至终局。模型选版本的比较仅覆盖其中 16 局。

## 4. 费用与审计

[common.py](common.py)和[summary.py](summary.py)复用项目的原账号绑定、互斥锁、请求哈希、请求预扣、回执和余额核验。账本保存在本机 `runs/mechanisms_20261227`，原始回复和密钥不进入报告。完成阶段的余额变化与回执估算一致后，才可封存并按剩余额度扩展。所有阶段累计受本次新增 1.68 美元与整轮 5 美元约束。核对时检查所有成功请求的模型名、温度省略、32,768 上限、推理档位、计费和任务归属。

[分阶段费用](costs.csv)只统计本轮新付费的请求。列 `ni` 是输入，`no` 是包含推理的全部输出，`reason` 是输出中的推理量。验证费不另加到整局分数表。[分组明细](cost_by_arm.csv)中 `shadow_native` 是 `shadow` 的子集。一次决策或一次文件修订如有多次请求，则先合并同一任务同一决策点的输出，再统计中位数。其他表中 `old` 代表先前的授权版本。差值按独立开局聚类，用固定种子重采样 10,000 次。同一副牌有多个计划时，先把配对差在副牌内取平均，再让每副牌等权。
