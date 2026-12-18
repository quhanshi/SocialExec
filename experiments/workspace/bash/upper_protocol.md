# 参考程序与信息获取上限验证

2026-12-18 · [实测报告](../../../docs/reports/upper_bound_1218/README.md) · [上一批实盘](../../../docs/reports/bash_social_1218/README.md)

## 检验范围

这里的“上限”指研究者提供可运行的参考程序，在指定条件下得到的可达水平。没有求解所有可能策略。假设、代码和对照来自已知任务及上一批失败轨迹。结果用于诊断，不能当作跨模型或新题库成绩。各项前后追加，运行前在独立目录冻结该项输入及代码。DeepSeek V4.1 Flash 1214，low，每次最多 8,192 输出 token。分支间重建消息，不共享私有对话或上一分支的答案。每条件单次采样，分支顺序随机。参考程序运行在本机 Python，按可见字段传参。调用不计模型 token，程序文本不塞进提示。

## 设计

1. [固定草稿](upper_play.py)复用 A 组轨迹和[原生决策重建](social_feedback.py)。HiddenBench 用两轮种子 0–3 的 212 个终投。Avalon 用种子 0–15 的 960 局中第一次在任务结果已公布后进行的三人提名，共 543 个节点。其余 417 局没有这种提名。草稿是该席位自己的原始决定，普通复核、方法复核、方法加计算结果共用一份草稿。主比较为结果减方法。无效回答保留计错。
2. [HiddenBench 检索](reference_hidden.py)按每位队友每句话相对本人材料及更早发言新出现的非停用词数量，选出一个原文片段，提示同一事实编号可能因人而异。只检索，不标注真假或正确选项。该项是固定历史下的具体参考方法，不能代表最优语义推理。
3. [HiddenBench 主动披露](upper_exchange.py)固定初票、事实分配、被测席位及此前公开发言，两轮讨论。对照为沿用原讨论的全新终投。追问组首轮由脚本列本人可见事实，请队友逐字补足缺失项，第二轮统一请求检查遗漏。队友正常生成。完整披露组只有每名队友收到问题后的第一次回复按本人事实与公开清单做文本差集，后续仍由模型生成。对同一份完整披露讨论另测一遍带公开摘录的终投。主比较为完整披露减追问。逐字披露量只对首次回复做规范化子串匹配，改述不计，不表示全部语义信息。固定发言可能超过原提示建议的一两句，属于有意干预。
4. [短追问对照](upper_list.py)在前一批出现大差距后追加。使用种子 4–7 的 212 份共享开场，复用初票与首次发言前缀，讨论长度固定为两轮，不加载旧终投。两个条件的第二轮相同。首轮分别请队友逐字引用别人可能没有的信息，或附上本人清单并请队友引用清单外信息。每名队友自由回应。对照包含参照措辞变化和清单，不单独估计字数效应。
5. [Avalon 身份枚举](reference_avalon.py)只读本人席位及公开事件。穷举六个坏人组合及每组两种梅林位置。检查失败任务至少含一名坏人，再加入整段历史使用同一个梅林的票型假设，最后加入任务总是被坏人破坏、坏人领队只带自己一个坏人、梅林组纯好人队并包含自己等假设。研究者已知规则智能体设计，明确在方法和结果组中提供这些强先验，未使用实际身份、暗票、随机种子或未来事件。普通忠臣的行为不受限。展示的是可行的三人队集合，非评分结果。
6. [独立策略实盘](upper_games.py)在相同 960 个开局上分别由三种程序控制普通忠臣。用支持候选队的组合数最多者提名，用支持率至少一半作为同意条件，平局用公开历史及席位哈希决定。三组分别只用失败约束、加票型、加完整行为假设。整局对比包含替换决策策略的影响。[全局模型复测](upper_live.py)在看到独立策略结果后追加。新种子 16，60 个开局，各两局。只给方法或再给参考计算结果，每一步都由模型实际决定，主指标好人获胜，次指标完成三次任务。两组同样允许一次格式修复。
7. [NCP 辅助测试](upper_ncp.py)沿用 34 种目标结构各一例。[规划器](reference_ncp.py)只解析初始英文题面，用共同观察的最后写入值近似一阶及二阶信念，优先展开路径长度加四倍未满足项较小的状态，最多展开 9,000 个状态，最多 25 步。先生成全部计划，随后用原生环境分别直接执行和让模型逐步决策。模型两组都拿到相同的推演方法，展示组还收到初始计划，可根据回执自行修改。无官方状态查询，无参考解，无搜索时调用原生评分器。唯一主要指标为结束时所有目标同时满足。与前两项分开解读。

## 按本地记录复算

依赖上一批实盘在本机的轨迹。新增目录为 `runs/workspace_bash/upper_*_1218_v1`。CSV 不含私有讨论文本。以下只运行离线参考策略、回放和计量，不调用付费网关。

```powershell
$dir = 'experiments/workspace/bash'
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_games.py"
.venv/Scripts/python.exe -X utf8 -B "$dir/measure_upper.py" --allow-partial
.venv/Scripts/python.exe -X utf8 -B "$dir/audit_upper.py"
.venv/Scripts/python.exe -X utf8 -B -m pytest -q tests/test_reference_upper.py tests/test_shell_social.py
```

[复算脚本](measure_upper.py)逐项核对冻结清单、模型请求用量、提示哈希、官方解析器和评分。每个节点先取配对差，再按原题或开局平均，按题或开局有放回重抽 10,000 次得到百分位区间。Avalon 每个开局的有效提名节点数不同，开局等权差值与直接用节点总数相除会有差异。区间未对多项探索性比较做校正。费用用输入加 4 或 5 倍输出估算。推理已含在输出中。

本次网关余额耗尽时短追问完成 180/212 对，NCP 模型对照完成 32/34 对。`--allow-partial` 仅允许这两项缺配对，缺项写入各自的 `_missing.csv`，未配对请求成本列为 `extra`。[审计脚本](audit_upper.py)从席位文件重算参考结果，直接回放 34 个初始计划，核对总用量并计算缺项对原始配对差的最坏和最好影响。全部补齐后可去掉该参数。

以下命令使用付费网关。重复运行用同名冻结目录续跑，不重新请求已完成项。可把子命令 `run` 换成 `preview` 只检查设计。

```powershell
$dir = 'experiments/workspace/bash'
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_play.py" av run --workers 30
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_play.py" hb run --workers 12
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_exchange.py" run --workers 10
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_ncp.py" run --workers 8
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_live.py" run --workers 18
.venv/Scripts/python.exe -X utf8 -B "$dir/upper_list.py" run --workers 16
```
