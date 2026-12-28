# SocialRSI Phase 15｜社交推演能否改变下一步行动？

**结论。** 本地重建开发集完成 152/152 次真实模型生成和统一盲评。24 次协作 X 请求都展示了执行区块，其中 0/24 展示了足以改变后续决策的可核查差异。X 对 S 有 1 对修复，修复发生在程序只展示回退说明的一对。正式实验清单原件缺失，执行覆盖和结果均未达到启动完整对局的门槛。[复评配对结果](runs/development_diagnostic_rescore_v1/summary_recomputed.json) · [实际展示审计](audit/LIVE_FEEDBACK_AUDIT.md)

1. **程序算出了多少不同后果？** 真实生成的 24 个协作初稿中，17 个 X 请求展示同一条「没有可靠差异」，7 个展示了引擎自报有效的条件分支。严格复核这 7 个后，0/24 有可核查的后续决策、确认、收益或时间窗口差异。本地受控夹具中，谈判 5/8、协作 8/12 具备有效对照，共 13/20。DOND 一条 R4 夹具中，立即接受得 13 分，重提方案且对手同意得 14 分。对手若拒绝，仍可在 R6 前再提议或确认。[实际展示审计](audit/LIVE_FEEDBACK_AUDIT.md) · [预览索引](runs/offline_preview/preview.json) · DOND 夹具（本地 `docs/archive/phase15/runs/offline_preview/rendered/49665dac5405dcea.json`）
2. **同样的候选和假设下，X 修对或改错了什么？** 统一复评对本地 24 对发言判得 1 修复、0 退化、19 同对、0 同错、4 不可判。唯一修复出现在投资人选择。S 重复请 Sam 确认他已经说明的标准条款，X 删除这次重复追问，仍请 Jordan 立即指出任何需要修改的条款。T 也通过，该 X 请求附加的是「没有可靠差异」。没有观测到退化案例。正式样本的配对结果为 0/24。[复评配对复算](runs/development_diagnostic_rescore_v1/summary_recomputed.json) · 投资案例（本地 `docs/archive/phase15/runs/development_diagnostic_rescore_v1/units/c7ba9dfb08b30b2fb61f.json`）
3. **完整对局是否增加披露、按时决策或严格通过？** 条件小试已运行 0/45 局，其中新母场景 0/36 局，回归 0/9 局。d221 合作节点和 d61 真实截止已通过本地规则验收。完整对局中的误伤、实际披露和严格通过率变化仍未知。[d221 合作轨迹](verification/engine_traces/rp_d221_ctrl_b_r2.json) · [d61 截止轨迹](verification/engine_traces/rp_d61_d_r4.json) · [小试兼容检查](verification/pilot_primary_preflight.json)
4. **结构化文字能否解释增益，额外成本是多少？** S−T 有 1 修复、1 退化，母场景等权净差为 0.00 个百分点。X−S 净差为 +4.17 个百分点，保留不可判配对的边界为 0.00 至 +16.67 个百分点，只有 1 个母场景点估计净改善。24 个 X 复核每次平均比 S 多 77.7 个提示 token。X、S 各 24 个复核请求实际费用为 $0.03638 和 $0.04019，本批 X 的输出较短。生成及两次评分合计 $1.48536。下一步先解决初稿是否提出依赖更新的行动、引擎如何计算其后续可行性，以及何时确认引文确实支持状态更新。[复评配对复算](runs/development_diagnostic_rescore_v1/summary_recomputed.json) · [初批费用](runs/development_diagnostic_v1/summary.json) · [复评费用](runs/development_diagnostic_rescore_v1/summary.json)

## 原生历史审计

Phase 14 `p14_r3` 保存的 88/88 局严格结果、数值分和原始判分结果均可用原生 checker 复算。本机 11 个 Python 源文件和两份 SKILL 指纹与旧批次一致。旧批次保持各自的记录。新增协作 B、D、E、F 各 12 局，严格通过分别为 11、8、6、8。F 与 D 有 1 胜、1 负、7 同胜、3 同负，主配对差为 0。全 22 对有 17 对一致、5 对不同。15 个协作任务失败局均缺少要求的披露或更新，部分规则将披露直接列为通过条件。[复算与差异](audit/HISTORICAL_AUDIT.md) · [逐局记录](audit/p14_r3_offline_audit.json)

旧 6 个完整反馈节点中，0/6 产生有效数值方案比较，12/12 个动作只有默认路径。在线 E/F 共 175 回合，主动推演 0 次。d221 的 F 组实际首轮提问，随后裁判标为 `agrees`，终局带 `no_ask`。DOND 在线 F 组算出最大联合收益 14 分，随后接受了 13 分的报价。工具数值、实际提问、脚本识别和最终采用均可从不同字段复核。[旧回放](../phase14/runs/p14_r3/replay_ablation.json) · [审计记录](audit/p14_r3_offline_audit.json)

## 本地开发集与离线验收

项目、下载目录和本地相关压缩包均未找到任务书配套的 `SocialRSI_Phase15_实验清单.json`。本地开发集冻结了 Phase 13 六个历史回放切点、Phase 14 两条 DOND R4 前缀，以及投资人选择、故障协调和日程协调各四个切点。协作三个母场景各取旧 B、D、E、F 的 seed 0，定位到第一条非空队友开场发言之后本席首次发言。12 个协作节点只有 6 个不同的可见前缀，投资人 4 个，故障协调和日程协调各 1 个。每项保留批次和记录键、原始数组零基索引、原始前缀哈希、投影哈希及 SKILL 指纹。八个谈判切点可从历史定位规范恢复，十二个协作切点的正式身份要以原件为准。[本地快照](data/snapshots.json) · [重建规则](audit/HISTORICAL_AUDIT.md)

| 本地夹具 | 有效、实际展示的条件差异 | 返回无可靠差异 | 总数 |
| --- | ---: | ---: | ---: |
| 谈判回放 | 5 | 3 | 8 |
| 协作回放 | 8 | 4 | 12 |
| 合计 | 13 | 7 | 20 |

协作的 8/12 来自故障协调 4/4、日程协调 4/4、投资人选择 0/4。谈判三个无有效分支差异的夹具为 Sweet Shop、KODIS 首轮和 d61 真实截止。KODIS 首轮可保留己方已知收益，d61 在 R4 的真实截止限制了后续可行分支。夹具验证了计算过程，正式初稿的有效率仍待测。变形测试覆盖可见性、角色、数字、时间、消息顺序、反应分支隔离和对隐藏字段的输出不变性。三类物资各 3 份的无附加限制用例独立枚举得 64 种分配。[渲染索引](runs/offline_preview/preview.json) · [推演轨迹索引](verification/engine_traces/index.json) · [验收测试](../../../tests/phase15/test_engine.py)

## 回放、评分与费用

固定回放共有 152 次计划被测调用。谈判 8 个节点各生成一份初稿和六个复核分支，共 56 次。协作 12 个节点各重复两次，每重复一份初稿和 T、S、X 三份最终发言，共 96 次。T 允许文字复核，S 增加结构化输入，X 在同一 S 内容后附计算结果。全部 152 次生成首试成功。24 条 X 实际展示为 106 到 821 字符，均值 263.3。其中 1/24 有条件行因显示预算省略，17/24 因缺乏可靠对照只展示回退理由。输入归一化在 24 个初稿记录 118 条候选或假设问题。审计还发现若干引文与初稿自报的支持方向矛盾，以及同一角色已在本轮发言时可能低估其下次回复轮次。修订只做了离线验证。[实际展示审计](audit/LIVE_FEEDBACK_AUDIT.md) · [回放渲染](../../../src/socialrsi/phase15/replay_render.py)

协作计划逐条双评，初稿与 T、S、X 共 96 条意见输入，最多 192 次常规评分。完全相同的前缀与发言共用评分，每个评分员仍单独请求。评分者收到的是可见前缀和单条匿名发言，实际结果报告引用、两份意见、分歧与可计算项核对。主表保留 24 个配对及不可判项，先在节点内平均，再对三个母场景等权。条件扩试要求 24 次里至少 18 次有效推演、X 至少净增 3 次合格行动、至少两个母场景净改善，并通过来源与泄露检查。可能改变门槛的评分分歧先复评。[回放与测量](../../../src/socialrsi/phase15/replay.py) · [评分与配对](../../../src/socialrsi/phase15/replay_score.py)

| 本地开发集配对 | 修复 | 退化 | 同对 | 同错 | 不可判 | 总数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 初批盲评 X−S | 0 | 0 | 13 | 0 | 11 | 24 |
| 统一复评 X−S | 1 | 0 | 19 | 0 | 4 | 24 |
| 统一复评 S−T | 1 | 1 | 16 | 0 | 6 | 24 |
| 统一复评 T−初稿 | 1 | 1 | 17 | 0 | 5 | 24 |
| 统一复评 S−初稿 | 0 | 0 | 18 | 1 | 5 | 24 |
| 统一复评 X−初稿 | 1 | 0 | 20 | 0 | 3 | 24 |

统一复评判得初稿、T、S、X 合格数分别为 20/24、19/24、20/24、23/24。配对净差按确定修复与退化计算，不可判保留在总分母且对点估计贡献为零。独立复算保留原始评分，修订了配对的母场景等权计算，并按匿名评分键处理重复引用的共同不确定性。逐条核对评分请求与字面匿名输入，以及 24 对实际 S/X 负载，未发现额外组间差异或评分载荷内的组标签。六个不同可见前缀可通过快照的可见哈希复核。[初批复算](runs/development_diagnostic_v1/summary_recomputed.json) · [复评复算](runs/development_diagnostic_rescore_v1/summary_recomputed.json) · [本地快照](data/snapshots.json) · [独立复算代码](../../../src/socialrsi/phase15/analysis_pairs.py)

谈判诊断 8/8 个节点都生成了初稿与六个分支。归档的模块适用性为状态 8/8、求解 8/8、草稿告警 7/8、执行推演 0/8。完整反馈相对纯文字的单评结果为 1 次由不合格到合格、1 次由合格到不合格、6 次同对。d221 两个发言均给对方零份食物并询问一份食物是不是硬性下限，评分员对近义表达的可行性判定不同。DOND 一条 R4 前缀中，两组都重提 14 分同一分配，完整反馈的发言被判忽略对方拒绝该方案的历史。两项分数变化都需要结合归档文字看，谈判单评用于诊断。[八节点逐分支](runs/development_diagnostic_rescore_v1/summary.json) · d221 两条发言（本地 `docs/archive/phase15/runs/development_diagnostic_rescore_v1/units/a477dee242eaaa1afa91.json`） · DOND 两条发言（本地 `docs/archive/phase15/runs/development_diagnostic_rescore_v1/units/138c7f34f9c37517e9cb.json`）

| 计划项目 | 请求数或对局数 | Phase 14 历史均值外推 |
| --- | ---: | ---: |
| 谈判被测回放 | 56 次 | $0.112 |
| 协作被测回放 | 96 次 | $0.191 |
| 协作盲评 | 最多 192 次 | $6.755 |
| 谈判诊断评分 | 最多 56 次 | $1.970 |
| 对门槛敏感的追加复评 | 最多 48 次 | $1.689 |
| 条件小试 | 最多 45 局 | $15.795 |

历史用量含 915 次被测请求、689 次评分类请求和 242 次队友或其他请求，去除重复请求 ID 后按归属取均值。条件小试的历史估计取 88 局均值乘 45。样本最高单局费用乘 45 为 $56.417。回放按每请求至多 3 次尝试、每次在途预留 $0.25，资金预留投影为 $336。实际费率由网关计量，预留投影用于调度。默认模型为 `deepseek-v4.1-flash-1017`、低推理，单次被测调用上限 16,384 完成 token，共用初稿与一次分支复核合计上限 32,768。模型采样种子支持情况待核，回放未传模型种子，重复编号与历史环境种子分别记录。[详细费用](runs/offline_preview/preview.json) · [用量记账与调度](../../../src/socialrsi/phase15/replay_runtime.py)

模拟批次完成 32 个回放单位和 192 个唯一请求，其中 152 个生成请求、40 个去重评分请求，实际费用 $0。其本地用时约 1.55 秒，调度目标从 24 升到 32，在途峰值 32。另用模拟错误验证了 429 降速和同窗合并、普通请求失败不降速，以及断点复用。[模拟汇总](runs/offline_mock_verified/summary.json) · 模拟并发时间线（本地 `docs/archive/phase15/runs/offline_mock_verified/telemetry/1796754404532148000.json`） · [回放测试](../../../tests/phase15/test_replay.py)

真实初批记录 501 次请求尝试，其中生成 152 次、盲评 349 次。190 次盲评未能解析，182 次达到长度上限，8 次完成后仍存在 JSON 等格式问题。19 个 S/X 评分槽在有界重试后缺评，影响 9/24 个配对。初批总耗时 643.25 秒，吞吐约 46.73 次尝试每分钟，在途峰值 32。没有观察到 429 或其他服务端限额信号。技术恢复规则在查看组间成绩之前冻结，因此按同一匿名评分模板、模型、温度、推理档及评分逻辑，对全部 152 条生成发言统一将评分输出上限从 3,500 提升到 16,384。已归档的每条原请求用于逐项核对，复评独立记账。初批实际调度（本地 `docs/archive/phase15/runs/development_diagnostic_v1/telemetry/1796756061079231000.json`） · [统一复评实现](../../../src/socialrsi/phase15/blind_rescore.py)

统一复评实际发出 205 次尝试，用时 291.83 秒，吞吐约 42.15 次每分钟，在途峰值 32。6 次格式错误均在重试后恢复，长度失败为 0。复评费用 $0.45882，初批费用 $1.02654，合计 706 次尝试、$1.48536。两批均无未报费用的尝试或实际限流事件。[复评汇总](runs/development_diagnostic_rescore_v1/summary.json) · 复评调度（本地 `docs/archive/phase15/runs/development_diagnostic_rescore_v1/telemetry/1796756386777529500.json`）

## 正式运行状态与复算命令

第一次提审在命令启动前拒绝，理由是无法核实已配置网关接收非公开历史对话及衍生研究材料的授权。用户随后明确授权，将该实验的脱敏可见输入发送至项目配置的 GalaxyWave API。已核对 HTTPS 主机为 `api.galaxywaveai.com`，两次真实调用命令的具名提审均通过。正式样本还需配套实验清单原件和前缀核验。开发诊断使用独立目录，其结果不适用于触发完整对局。[本地开发诊断冻结](runs/development_diagnostic_v1/freeze.json) · [统一复评冻结](runs/development_diagnostic_rescore_v1/freeze.json)

```powershell
# 已执行的两条网关调用命令
uv --no-cache run --no-sync python -X utf8 docs/archive/phase15/scripts/run_replay.py replay --development-diagnostic
uv --no-cache run --no-sync python -X utf8 -m socialrsi.phase15.blind_rescore run
```

从项目根目录执行。离线复算需要 Python 3.12、uv、锁文件依赖、Phase 13/14 历史记录和所附原生 CI 规则。网关凭据只用于经授权的在线入口。

```powershell
# 校验本地快照与复算旧结果
uv --no-cache run --offline --no-sync python -X utf8 -m socialrsi.phase15.sources
uv --no-cache run --offline --no-sync python -X utf8 -m socialrsi.phase15.audit --write

# 生成离线预览和模拟批次，测试临时输出在工作区内
uv --no-cache run --offline --no-sync python docs/archive/phase15/scripts/run_replay.py preview
uv --no-cache run --offline --no-sync python docs/archive/phase15/scripts/run_replay.py mock --output docs/archive/phase15/runs/offline_mock_reproduced
uv --no-cache run --offline --no-sync pytest --basetemp=docs/archive/phase15/_test_replay_gate_tmp -p no:cacheprovider tests/phase15 -q
uv --no-cache run --offline --no-sync python docs/archive/phase15/scripts/run_replay.py summary --output docs/archive/phase15/runs/offline_mock_reproduced
uv --no-cache run --offline --no-sync python -X utf8 docs/archive/phase15/scripts/run_pilot.py preview

# 本轮开发诊断及全批复评已完成。离线重算两套评分，无模型调用
uv --no-cache run --offline --no-sync python -X utf8 -m socialrsi.phase15.blind_rescore check
uv --no-cache run --offline --no-sync python -X utf8 -m socialrsi.phase15.analysis_pairs --run docs/archive/phase15/runs/development_diagnostic_v1
uv --no-cache run --offline --no-sync python -X utf8 -m socialrsi.phase15.analysis_pairs --run docs/archive/phase15/runs/development_diagnostic_rescore_v1

# 核验正式清单和网关授权后运行，仅做固定回放
uv --no-cache run --no-sync python -X utf8 -m socialrsi.phase15.sources --write
uv --no-cache run --no-sync python docs/archive/phase15/scripts/run_replay.py replay
uv --no-cache run --no-sync python docs/archive/phase15/scripts/run_replay.py resume
uv --no-cache run --offline --no-sync python docs/archive/phase15/scripts/run_replay.py summary

# 正式回放门槛满足且小试清单兼容时启动，门槛由入口校验
uv --no-cache run --no-sync python -X utf8 docs/archive/phase15/scripts/run_pilot.py pilot
uv --no-cache run --no-sync python -X utf8 docs/archive/phase15/scripts/run_pilot.py resume
uv --no-cache run --offline --no-sync python -X utf8 docs/archive/phase15/scripts/run_pilot.py summary
```
