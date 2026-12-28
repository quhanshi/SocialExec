# 花火初始工作区的生成方式与复核方法

对应[研究提纲的原生终局收益](../../../docs/SocialExec_研究提纲.md)。这轮是本机开发诊断，采用历史版本 H 的授权与交还机制。受控救牌、计划转向、其他任务和留出评估均不在此次范围内。

## 生成与选择

- 复用[此前的自由版 B](../../SocialExec_20261226/modular/free.py.txt)和[独立填空版 A](../../SocialExec_20261226/modular/split.py.txt)。前者一次写完选哪张牌，后者的三个方法分别生成。两份旧程序在本轮开始前已选定。先前的生成成本独立记账。
- [构建器](build.py)把自由版 B 的完整源码和独立填空版 A 的权重函数一起交给模型。模型给出收益和选择函数。用同一指令生成三次，分别记为 A、B、C。三份都通过权重、收益、选择和完整调用检查。
- [复查](workflow.py)只允许改收益。模型看完整程序和[17 个合成输入](examples.py)以及原先的估值，不给正确答案、牌序、正式局记录或终局标签。第一次三份复查都达到了 8,192 的输出上限。[重试](review.py)逐字核对之前的请求，保持消息不变，改用 16,384 上限。截断回执也计费。
- 在原有的 6 个筛选条件上各跑完一局。优先总分高者，同分先移植版、后复查版，再按 A、B、C 顺序。三个移植版各 96 分，三个复查版各 98 分。[胜出程序](selected.py.txt)固定为复查 A。[移植 A](translated.py.txt)只作纯程序诊断。6 个筛选条件不参加后面的计分。
- 生成记录见 [generation.csv](generation.csv)、[合成估值](fixtures.csv) 和[筛选成绩](screen.csv)。这只检验已知程序如何重新组织，无法据此推断任意一次从零生成都能获得相同收益。

## 对照

| 名称 | 开局程序 | 使用范围 |
|---|---|---|
| H | H22 原始程序 | 纯程序和模型参与 |
| split | 各自独立填写的权重、收益和并列处理 | 纯程序和模型参与 |
| free | 一次写成的弃牌选择程序 | 纯程序和模型参与 |
| v4 | 先移植再复查，按筛选成绩选中的复查 A | 纯程序和模型参与 |
| sibling | 与复查 A 配对的移植 A，尚未复查 | 纯程序和独立的后续入口检查 |
| manual | 人工组装的权重 A、自由版 B 的收益和并列规则 | 仅第一批纯程序 |

除 H 外各组共同使用[同一份基础程序](../../SocialExec_20261226/modular/run.py)，其中保留了之前人工加入的提示兜底。只有它已经决定弃牌时，才交给候选程序挑选具体手牌。H 的基础程序不同，和 H 对比时同时包含基础策略的影响。最能隔离生成方式的是 v4 对 split 和 free。隔离复查增量需要比 v4 和 sibling。

[主比较](study.py)有 24 副全新自定义牌序、每副两个条件，合计 48 个条件。每 12 条件平衡 6 种搭档和两个座位。每个条件的各组使用同一副牌、同一座位、同一搭档。先固定版本和输入，再得分。程序不能读取真实手牌、未来行动或评测标签。

**纯程序。** 首次和交还时由本机脚本固定答复授权程序运行，每一步都必须等于基础程序给出的动作。脚本回复不算模型调用。原生环境会真实推进局面和搭档行为。另用[同一局面检查](decisions.py)在 free 的实际弃牌前重放各版选择，不向程序泄露实际动作或弃牌结果。

**模型参与。** 各版使用相同的 H 历史回放、交还、修改和执行权限。统一低推理强度，三次决策尝试的输出上限为 8,192、12,288、16,384。只有工作区请求接管时才询问模型。一个决策未获有效回复会记为缺失。三次有效 HTTP 请求内的格式错误和无模型响应的传输故障分开统计。网络重连沿用已保存的成功回复。

**追加的纯程序复核。** 第一批中复查前后排序与筛选时相反。此后单独冻结[复核方案](replicate.py)和原候选，不重新选择。另取 48 副开发牌、96 个条件，五组各跑一次，主要比较 v4 减 sibling。单独报告这批结果，不将它纳入模型参与的组数，也不将开发数据用作正式留出。

**后续入口检查。** 在两批纯程序复核和 GalaxyWave 首轮 36 个条件结束后，用[独立脚本](optin.py)让模型从实际交付的 [local.workspace](local.py) 程序开始行动。固定最早的完整均衡批次 V001–V012，保持相同线路、控制器和请求限制。原来四组不重跑、不改分，记录另存。这个比较发生在看到开发结果以后，而且每种方法各只采样一次。它只能作为本机入口的补充检查。

### 中途切换线路

原定前三批在 GalaxyWave，第四批在 AMD。按用户指示，AMD 完成 42 局后写入暂停标记，等已发出的最后一条回复入账再停止。按整个条件切换服务，不按成绩挑选结果。

| 条件 | 主表采用的线路 | 四组安排数 |
|---|---|---:|
| V001–V036 | GalaxyWave 首轮 | 144 |
| V037–V046 | AMD | 40 |
| V047–V048 | GalaxyWave 追加 | 8 |

AMD 的 V047 有两局已经结束（free 和 v4），H 做到第 33 次本席决策。三者都保留账单，[两份完整结果](superseded.csv)也逐手回放。按[输入定义](study.py)，V047 和 V048 对应最后一副牌的两个条件。这两个条件都从头在 GalaxyWave 跑齐四组，不跨服务拼接对局。

[追加运行](finish.py)沿用原有输入、决策上限和返回格式。先从累计 5 美元中扣除已对账的费用和全部未解预留，追加阶段再限制为最高 1 美元。原账本保持封存，新增请求单独记账。保留主表之外的两局 AMD 结果和未完局的用量，分别标为 `superseded`、`paused`。

## 统计与核验

1. [整局复核](audit.py)在原生引擎中逐手复现公开观察、行动者与终局分。实际弃牌结算后才统计是否可打、是否被提示过或是否为关键牌。提示过指公开知识里已知颜色或点数。关键牌按原生适配器定义。生命耗尽的真实零分保留。
2. [统计](results.py)分别给出各组有效局均分和所有相关组都有分的共同条件均分。配对差取同一条件左组减右组，胜平负按条件计。每副牌先平均有效条件差，再对牌序等权、有放回抽样 10,000 次计算 95% 区间。若有缺失，等牌序差与等条件差可以不同。多次比较属于探索性分析。
3. `worst_full` 和 `best_full` 仅表示将所有缺失分置于理论上下界 0、25 时的全样本差值范围。没有把这些值当作实测分。两条线路只在各自条件内配对，相加后仍是条件差。不能通过不同副牌的原始分数推断哪家服务更强。
4. [账单](costs.py)按线路、批次和方法汇总。输入包含缓存命中，输出包含推理。计费统计包括失败局的有效回执。局内统计中的调用数只累计相应有分记录。GalaxyWave 另开本轮 5 美元账本，每次先留 0.10 美元，成功后按回执的 125% 保护额度，并核对余额下降。断连不释放原请求预留。
5. AMD 的[模型卡](https://amd-aim.github.io/radeon-cloud-docs/zh-cn/models/deepseek-v4-1-flash/)和模型目录将 `DeepSeek-V4.1-Flash` 对应到 `DeepSeek-V4.1-Flash-1214`。实测服务标识为 `self-dploy/DeepSeek-V4.1-Flash`。首次未知标识的回复已隔离，随后用独立短请求校验。逐条核对正式入账的响应。按目录单价和输入、缓存命中、输出估算本地活动的积分，不用共享账户的余额差替代。两个预检限流和首次隔离响应均未计入整局，后者缺完整用量。短请求另用输入 59 和输出 22 个 token。

## 离线复核

以下命令从仓库根目录运行。整局复核需要本机已存回执、源码快照和原生环境 Docker 镜像。示例和纯单元测试不需要外部服务。避免对同一目录同时回放和写入。

```powershell
$package = "reports.SocialExec_20261227.template_v4"
.venv/Scripts/python.exe -X utf8 -B -m unittest "$package.test_workflow" "$package.test_offline"
.venv/Scripts/python.exe -X utf8 -B -m "$package.native" check
.venv/Scripts/python.exe -X utf8 -B -m "$package.decisions"
.venv/Scripts/python.exe -X utf8 -B -m "$package.replicate"
.venv/Scripts/python.exe -X utf8 -B -m "$package.audit" pure
foreach ($i in 1,2,3) {
    .venv/Scripts/python.exe -X utf8 -B -m "$package.online" replay $i 4
    .venv/Scripts/python.exe -X utf8 -B -m "$package.audit" "galaxy$i"
}
.venv/Scripts/python.exe -X utf8 -B -m "$package.audit" amd4
.venv/Scripts/python.exe -X utf8 -B -m "$package.finish" replay
.venv/Scripts/python.exe -X utf8 -B -m "$package.audit" galaxy4
.venv/Scripts/python.exe -X utf8 -B -m "$package.optin" replay
.venv/Scripts/python.exe -X utf8 -B -m "$package.results"
.venv/Scripts/python.exe -X utf8 -B -m "$package.costs"
.venv/Scripts/python.exe -X utf8 -B -m "$package.failures"
```
