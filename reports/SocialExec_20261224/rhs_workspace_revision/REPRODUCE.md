# 复核、数据与边界

[返回研究记录](README.md) · [打开交互报告](index.html)

## 最小复核

解压后直接用浏览器打开 `index.html`。图表不加载任何外部资源。所有模型生成的函数以文本显示。

在解压目录中使用 Python 3.11 或更高版本。下面的校验只用标准库，不联网，不执行模型函数，也不依赖项目环境。

```powershell
python -B -X utf8 check.py
```

校验文件清单、启动前固定的版本、两组原生逐手得分、16 对前史的分叉与 256 个预测、请求指纹、账单及逐次还原。成功时打印 `OK | native pairs 12 | fixed pairs 16 | predictions 256 | 2928 turns | USD 0.61285273`。`proof.csv` 记录其余所有文件的 SHA-256 和字节数。

## 在 SocialRSI 仓库中复算

从仓库根目录执行。下面几条不启动 Docker，不连接推理服务，不需要 API 密钥。

```powershell
$report = "reports/SocialExec_20261224/rhs_workspace_revision"
.venv/Scripts/python.exe -B -X utf8 "$report/check.py"
.venv/Scripts/python.exe -B -X utf8 "$report/offline.py"
.venv/Scripts/python.exe -B -X utf8 "$report/analyze.py"
.venv/Scripts/python.exe -B -X utf8 "$report/render.py"
```

`offline.py` 从每席公开历史重建消息，以请求摘要比对每次首发和重试。校验先前动作、上一手明确预测、交还条件、函数指纹、分支复用与模型答案摘要。原账本封存前另以完整请求体和实际回答核过一次。`analyze.py` 和 `render.py` 使用已保存的数据复算表格与交互报告。文件已存在时只接受完全相同的字节，不会覆盖同名的不同产物。

### 断网执行核验

需先有仓库配置的 TomSup 1.4.1 隔离环境、Docker 和本机镜像 `socialexec-ci:py312`。本批镜像标识为 `sha256:13b17740058fba4900bcf2207822cc87f9bc14123887bf6b5b28c0ca56313e66`。程序参照在 `reports/SocialExec_20261220/p80/programs/p03.json`。工作区内容摘要为 `851b7891b1a9e1598a7d897cde1068b35f127344ae4282b84969f714925611c4`。初始程序不随本包分发。

```powershell
.venv/Scripts/python.exe -B -X utf8 "$report/smoke.py"
.venv/Scripts/python.exe -B -X utf8 "$report/replay.py"
.venv/Scripts/python.exe -B -X utf8 "$report/counterfactual.py"
.venv/Scripts/python.exe -B -X utf8 "$report/telescoping.py"
```

- `smoke.py` 检查容器只有回环接口、有效 Linux capabilities 为零，并验证安装、非法导入、概率越界、沿用和撤销。
- `replay.py` 重新执行 88 条实测路径和 12 局 P03 参照，逐项比对原始动作、预测、触发、工作区状态、新旧程序预测和修订结果。回放使用已归档的模型回答，不调用服务。
- `counterfactual.py` 在本地 TomSup 中按相同种子还原 36 局，再从 C 每个版本变更点开始，保持当时模型出手不变，让新旧版本分别打最多 8 手。无后续接管。`common_window.py` 另依据工作区原触发器对这些本地记录截取两边都仍可自动行动的回合。
- `telescoping.py` 逐次加入真实接管动作和修订。使用模型回答的那一手以前，模拟前缀必须与真实前缀一致。每次计算暂不发生后续接管的完整余局。新旧版本前 8 手须与上一项本地对照完全一致，最后一个续局必须与真实整局每手相同。
- `component/evidence.py` 是单独的事后诊断，未在实测中挂载。它只接收同一版本的两种事前概率及揭晓结果。`diagnostic.py` 固定真实 C 历史和接管时机评估这个选择规则。不能据此推断运行新机制后的真实整局分数。

工作区执行使用仓库的 `DockerCodeActSession`，只在临时容器加载初始策略和模型生成的函数。函数只能读公开历史副本和当前 P03 概率。先做语法检查和试运行，执行限制为允许的 Python 子集、2,400 个 ASCII 字符及跟踪事件上限。容器提供隔离。请勿在宿主机直接运行归档中的模型函数。

## 数据索引

| 文件 | 内容 |
|---|---|
| `PLAN.md`、`data/manifest.json`、`CLOSED` | 实测前的方案、版本固定记录和本批关闭标志。清单中的金额以十亿美元分之一计 |
| `pairs.json`、`design.py` | 16 对新前史及本地生成、计分规则，种子 820249。`p03` 是一对合成前史的编号，和程序名 P03 无关 |
| `data/baseline.jsonl` | 旧批次已验证的初始程序独立参照，来源为 `reports/SocialExec_20261224/rhs_workspace_handoff/dev/native_baseline.jsonl` |
| `data/games.jsonl` | 88 条路径。每步包含公开历史摘要、程序输出、实际建议、模型当手回答、函数字面文本、版本变化及揭晓事件 |
| `data/receipts.jsonl`、`data/audit.json` | 312 次尝试的摘要、费用、实际返回模型、输出长度、重试、复用与完整性检查。无原始配置和密钥 |
| `data/amendment.json`、`data/meter.json`、`data/reconciled.json` | 断连续跑记录、峰值和扣款对账。未知费用不会当作零费用 |
| `data/native_local.jsonl`、`data/sequential.jsonl`、`data/guest_replay.json` | 仅本地使用的概率真值、续局、逐次还原和复跑统计 |
| `tables/turns.csv`、`tables/edits.csv` | 每条路径每手与每次版本变更。合成两支在分叉前有相同记录，不可相加当成两次独立决策 |
| `tables/native_*.csv`、`tables/performance.csv`、`tables/api.csv` | 原生对局、过程指标与账单回执汇总 |
| `tables/fixed_*.csv`、`tables/leave_one_out.csv` | 逐时点、逐前史、分组误差、程序与复核的差值和逐一剔除分析 |
| `tables/shadow_*.csv`、`tables/continuation*.csv`、`tables/common_window.csv` | 相同历史下的新旧预测、允许后续互动分叉的续局、双方仍可自动行动的共同轮次 |
| `tables/attribution.csv`、`tables/sequential.csv` | 原生对局的首次分歧和逐次还原。正数表示获得更多分数 |
| `tables/frozen_*.csv` | 事后固定历史检查。只作选型诊断 |

## 读数注意事项

1. 所有分数来自程序。原生净分采用环境返回的 ±1。固定历史的本方动作来自日志，建议动作不会改变日志。`logged_choice` 与 `action` 因此可能不一致。`correct` 在固定路径中只是用实际对手出手核对当时建议。
2. 合成路径的第 `s` 轮首次出现不同对手选择。预测第 `s` 轮时前缀仍相同，第 `s+k` 轮开始前恰好看过 `k` 条分叉后的反馈。评分采用 k = 2、4、6、8。固定路径的完整轨迹表各自保留共享前缀，正式比较只使用上述四个时点。
3. 预测为对手选 1 的概率。MSE 为 `(p−q)²` 的均值，Brier 为 `(p−y)²` 的均值。q 是事后本地可见的真实概率，y 是实际揭晓的 0 或 1。P03 只有方向与可靠度，概率按可靠度和预测方向换算，开局明确预测用 0.60 可靠度，无明确预测时计 0.50 并单列覆盖。模型接管时使用实际回答的概率。修订给出 0.50 时保留原动作，不登记方向预测。`explicit` 表示有显式数值，`program_explicit` 指接管前的程序。`automatic` 为 1 表示使用自动建议。
4. `fixed_summary.csv` 的 `better/equal/worse` 按各前史平均 MSE 计算。`both_auto` 和 `both_explicit` 属于按实际执行情况划分的子集。`fixed_attribution.csv` 中 `old_edit` 表示在收到第一条分叉后反馈前写入的当前版本，`new_edit` 表示收到至少一条后写入。分组没有随机分配。
5. `shadow_summary.csv` 中 `step` 是修改后第 k 手，`through` 汇总后续至多 k 手，`through_complete` 只包括有完整 k 手可看的一组窗口。`edits.csv` 中相对 P03 的自动行动统计按每个版本实际在位区间截取，旧版对照窗口则最多 8 手，允许跨越下一次修改。二者分母不同。
6. `protocol/*.py.txt` 只保存本次请求、预算和恢复代码的原文供审计，不提供可直接启动付费任务的入口。实际密钥、钱包余额、原账本、项目初始程序源码和受限配置未打包。服务回执与钱包差额分开保留。单条计费按该模型以往对账的 1.06 倍估算，并逐条四舍五入到小数点后八位。最终以余额变化为准。
7. 请求 250 在第 22 手遇到 `RemoteProtocolError`。同一账本继续保留完整 0.10 美元预留。两次余额一致后，请求 310 使用和 250 完全相同的正文。续跑只限该对 C 组，前缀复用原回答，未替换已成功数据。原始尝试保留未确认状态。两次推理耗尽输出上限后，只提高同一请求的最大输出。没有额外评委模型。
