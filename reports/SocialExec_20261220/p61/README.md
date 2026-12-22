# P61　SocialExec 与原生纯文本的配对开发实验

**在同一批 22 个开发条件上，[R17 领域版 SD2](SD2/README.md) 首次满足三项均分严格超过原生纯文本的[停止条件](PLAN.md)，已停止计费实验。** 该版本显式启用 `SocialExec+Domain` 和 `control_revision=17`。默认行为不变。[逐对结果](SD2/pairs.csv) · [核验汇总](SD2/summary.csv) · [启用方式](../../../docs/benchmarks_5tom/SOCIALEXEC.md)

| 方法 | CT 均分（12 对） | RHS 均分（6 对） | Hanabi 均分（4 对） | 本轮可核费用（美元） |
|---|---:|---:|---:|---:|
| 原生纯文本 A | 250.92 | 22.67 | 15.00 | 0.8072 |
| [R16 通用 S1](S1/README.md) | 250.83 | 23.33 | 16.00 | 1.7216 |
| [R16 领域 SD1](SD1/README.md) | 250.42 | 23.67 | 17.50 | 1.4385 |
| [R17 领域 SD2](SD2/README.md) | **288.25** | **29.67** | **17.00** | 1.3547 |
| SD2 相对 A 的均差 | **+37.33** | **+7.00** | **+2.00** | — |

三版均使用同一份 A。每组分 12 局和 10 局两批完成，合计 8 批、88 局、3,042 次模型请求。去重后可核费用约 5.3220 美元，另有 A 的一次超时未返回价格，重试成功。SD2 有一次用满 32,768 个输出 token，经同手格式修复完成决策。各版均保留全部配对，结果取自同一候选的三个任务。

**证据最薄弱的是 CT。** 12 对中只赢 1 对、平 8 对、输 3 对，去掉 b32 后均差变为 −10.20。RHS 六对均领先，但对自适应对手的实得优势没有得到事后条件期望支持。Hanabi 多出的 8 分中有 7 分由搭档打出。[CT 让步](SD2/ct_plans.csv) · [RHS 预测](SD2/rhs_patterns.csv) · [Hanabi 协作](SD2/hanabi_team.csv)

三次迭代共用已看过的开发样本，达到条件即停止。成绩可用于选择开发版本，无法据此确定独立测试集上的效果。通用 S1 的 CT 总分仍比 A 少 1 分，领域版同时改变了提示、工具和复核条件，单项机制的独立贡献尚未分离。

## 改了什么

P60 的[逐手诊断](../p60/diagnosis/README.md)暴露了两类错误。复核有时放弃高收益草稿或改成可见线索已排除的出牌。一次性猜测被保存为预测程序后，自动复用可能把同一个错误带到后续多轮。

- 通用版 S1 只在当前比较表与草稿分歧，或本手成功送达的完整计算回执明确反驳同一草稿时[触发复核](../../../src/socialrsi/agents/social_tom/deliberation/__init__.py)。领域版还能根据可见约束和收益冲突触发复核。模型只在剩余预算内复查一次。改动还需要原生合法性校验和一段能在当前证据中匹配的引文，后者只证明出处，不能验证推论。
- [程序复用](../../../src/socialrsi/agents/social_tom/deliberation/reuse.py)区分临时估计和依赖当前输入的脚本。疑似一次性估计、连续预测错误或重复且近期表现差的分布会暂停自动运行。程序保留在本席工作区。模型可以重写、手动检查或停用。
- 把假设检查放在行动前。面对重复互动，先在已揭晓的转移上比较预测，再按自身收益选择行动。面对隐藏信息和交易，核对索引、可行性、确定收益与改变决定所需的成功率。通用组没有预设收益排序或自动出招。

对 P60 的六段程序做[静态回查](r15_static_check.csv)，S1 能检出 5 段缺少动态输入的脚本。漏掉的一段只有注释用到了 `from`。SD1 在分词后去掉注释，检出 6 段。这里只检验是否会暂停首次自动复用，不能推断后续动作会如何变化。S1 实验本身没有出现这类程序。

SD1 同时开放预置领域工具。每手自动提示和主动查询分开记录。CT 计算对方可能受益的目标覆盖率，RHS 统计先前双方行动与对方下一手的关系，Hanabi 计算成功、关键副本损失和牌已无用途的概率。详见[领域检查及输入范围](../../../docs/benchmarks_5tom/SOCIALEXEC.md)。

SD2 使用 R17，进一步估计本手选择如何影响下一步。CT [比较先试探再让步与直接成交](../../../src/socialrsi/agents/social_tom/deliberation/horizon.py)，并识别重复要价造成的僵局。RHS 同时估计对方和自己的可预测性。Hanabi 把关键副本的损失折算成可能无法取得的后续分数，给出可逐字核对的出牌约束。后两项见[行动后果估计](../../../src/socialrsi/agents/social_tom/deliberation/consequences.py)。最终行动均由模型提交。

## 口径和复核

[事前方案](PLAN.md)固定 12 对 CT、6 对 RHS 和 4 对 Hanabi，覆盖 6 个棋盘、3 个种子和 4 个牌序。每对起局、环境种子、对手或搭档、席位、模型和推理设置一致。不同策略从头行动，后续观察随之变化。

A 是原生 `text_base`，保留原提示和统一格式修复。P60 的 A+ 另有本席历史与逐手复核。旧 A+ 和旧 S 只从[上轮完整明细](../p60/pairs_scored.csv)按相同条件匹配，供解释差异。各任务分别使用整局本席净收益、50 轮累计净分和团队烟花终分。

| P60 历史参照，仅取上述 22 个条件 | CT | RHS | Hanabi |
|---|---:|---:|---:|
| 增强文本 A+ | 296.33 | 26.67 | 16.50 |
| R15 通用 SocialExec | 204.83 | 23.00 | 15.75 |
| SD2 相对 A+ 的均差 | −8.08 | +3.00 | +0.50 |

所有组使用 DeepSeek V4.1 Flash 1214，推理强度 low。每次模型请求上限 32,768 个输出 token，每手至多 5 次模型和 3 次工具调用。并发上限 16。已使用的 screen 样本只能说明开发进展。去掉一个起局时一并去掉该起局的所有席位，范围只用于检查敏感性。

[核验脚本](verify.py)核对预检和冻结清单、版本、开局、实际请求与逐手用量，按原生规则重放全部行动和对手行为，重算终局成绩。[诊断脚本](diagnose.py)逐手重建可见报价收益和手牌约束。RHS 的对手真实选择概率仅在终局后计算沿各自实际历史的条件期望，未传入模型，无法代替另一个策略的完整轨迹。

## 本地复算

在仓库根目录使用项目虚拟环境。下列命令需要原始日志、冻结源文件和本机原生环境，不向网关发请求，也不执行模型生成的代码。

```powershell
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.retrospective
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.verify --arm S --attempt 1
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.diagnose --arm S --attempt 1
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.verify --arm SD --attempt 1
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.diagnose --arm SD --attempt 1
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.ct_gate --attempt 2
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.verify --arm SD --attempt 2
.venv/Scripts/python.exe -X utf8 -B -m reports.SocialExec_20261220.p61.diagnose --arm SD --attempt 2
```

[R16 入口](run.py)和 [R17 入口](horizon_run.py)默认只做离线预检，已有冻结记录的批次受到保护。整局轨迹和请求账本保存在 `runs/socialexec_p61/<组别与轮次>/<批次>/`，本轮源文件快照存放在 `runs/socialexec_p61/sources/`，P60 的两个旧控制器文件存放在 `runs/socialexec_r15_sources/`。校验时逐文件比对冻结哈希，保留旧版证据。
