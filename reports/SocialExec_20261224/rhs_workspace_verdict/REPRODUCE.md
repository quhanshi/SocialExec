# 复算与文件说明

整批已封存。打开 [index.html](index.html) 即可离线看结果。数据、样式、脚本都在页面内。模型写的函数按文本展示。浏览器不执行它们。页面底部的文件链接需保留同级目录。

## 最小复核

在本报告目录执行以下命令。只需 Python 3.10 或更高版本的标准库。请关闭 Python 的断言优化。无需模型、密钥、Docker 或项目包。

```powershell
python -B -X utf8 check.py
```

脚本复核 `proof.csv` 清单中每个文件的长度和 SHA-256、封存时固定的计划及执行文件、计费、逐手收益、交还时机、两版结算、请求和回答摘要、256 个固定评分、40 次去重选择、两种观察范围和三种长度的原生续局。输入来自随包的本地记录。这个检查可以发现文件变化，无法独立验证外部服务的模型身份或账户余额。

## 在 SocialRSI 中复算

从包含本报告的项目根目录启动。使用本项目已有虚拟环境。四条脚本都不调用模型、不启动容器，也不执行模型生成的函数。

```powershell
$report = 'reports/SocialExec_20261224/rhs_workspace_verdict'
foreach ($entry in 'check.py','audit.py','analyze.py','render.py') {
    .venv/Scripts/python.exe -B -X utf8 (Join-Path $report $entry)
    if ($LASTEXITCODE -ne 0) { throw "$entry failed" }
}
```

- `audit.py` 从每一步的公开前缀重建 202 个实际请求并核对摘要。逐条复核同一局面的两种请求只差 `paired_results`，检查按开局复用相同输入、真实分支共享前史和回执。出包前另与原始请求和已解析回答比对。
- `analyze.py` 用 `data/` 的固定记录重算本批 CSV。`render.py` 生成本地页面。已有文件须逐字节一致，否则写入器拒绝覆盖。四份以 `prior_` 开头的旧批诊断表单独保存。
- `data/manifest.json` 记录计划、组件、对局输入及传输文件指纹。`CLOSED` 记录该清单的摘要。`proof.csv` 覆盖交付文件，自身除外。不要转换文件换行符。如需调整分析，请在新副本中另存输出。
- `protocol/` 仅以文本保留本批调度、预算、回执和试运行流程。项目原有的外部访问模块 `gateway_fixed.py` 只保留散列。包内不含密钥、余额、账户配置、原始请求库或可直接启动的付费入口。`data/wallet.json` 只保留变动额和对账差值。回执原始金额合计约 0.38546 美元，按本次两种回执名称分别估计扣款后，和账户实际减少的 0.39332562 美元相符。费用以账户差额为准。

## 复核工作区执行

本批已在本地断网 Docker 中逐手复放 88 条路径，2,928 手与 374 次接管全部对上。24 个原生局重新初始化并逐手核实收益。重做这层验证需要项目现有 RHS 环境、TomSup 1.4.1、`socialexec-ci:py312` 镜像和 `reports/SocialExec_20261220/p80/programs/p03.json`。P03 的工作区摘要见 `support.py`。不要把模型函数移到宿主进程直接执行。

- `component/track.py` 在对手出手前登记两个版本，在下一手用已揭晓动作结算。`component/monitor.py` 仅按当前版的 `two8` 条件触发。`component/seat.py` 管理自动行动与版本交换，`component/revise.py` 检查和运行本局修订函数。`workspace.py` 将这些预制脚本放进座位的临时工作区。宿主没有按得分强制选择程序。
- `pipeline_test.py` 使用确定性的假回答检查机制和副本。`replay.py` 用真实记录重放工作区、同一前缀的备选程序和原生互动续局。`longer.py` 只为合成路径补足八手，并逐项验证与原观察期重合的部分。两者都从原先固定的 `pairs.json` 出发。
- `sequential.py` 还需要上一批 `reports/SocialExec_20261224/rhs_workspace_revision/data/baseline.jsonl`。它按真实时间顺序逐次替换当手动作、再替换后续规则，检验净分能否从 P03 恢复到本批真实整局。`prior.py` 与 `continuation.py` 作为独立入口时只用于上一批 C 的历史诊断，依赖该批已封存的 `games.jsonl`。它们不参与本批在线决策。

## 读表约定

| 问题 | 主要依据 |
| --- | --- |
| 每次看到什么，模型选了什么 | `data/games.jsonl`、`data/copies.jsonl`、`tables/decisions.csv` 和 `tables/matched_choices.csv` |
| 决策有多少，分叉前如何去重 | `tables/matched_exposure.csv` 和 `tables/matched_summary.csv` |
| 两个候选在相同后续历史上的预测 | `data/paired.jsonl`、`data/tail_fixed.jsonl` 和 `tables/window_summary.csv` |
| 新增回退与其他改写的差别 | `tables/selection_windows.csv` 和 `tables/selection_summary.csv` |
| 原生对手响应后的分差 | `tables/native_continuations.csv`、`tables/continuation_summary.csv` |
| 真实整局和固定历史 | `tables/native_pairs.csv`、`tables/fixed_points.csv`、`tables/fixed_pairs.csv` |
| 核对版本、费用、请求数与复放 | `data/manifest.json`、`data/billing.json`、`data/wallet.json`、`data/audit.json` 和 `data/replay.json` |

`path` 标记具体对局或合成分支，`id` 由开局和显示成绩的请求摘要组成。同一个复核点分叉前可对应两个 `path`。`registered` 表示原观察期，`extend_fixed_only` 表示事后补足合成序列的敏感性分析。`extra_back` 表示隐藏时没有选前版、显示时选前版。`both_back` 表示两边都选前版。`other_change` 表示两份回答写了不同函数。`all` 包含程序相同的复核点。上述分组根据实际生效的版本识别。

净分差统一用显示减隐藏，正数更好。预测误差差值也用显示减隐藏，负数更好。MSE 计算 (p − q)²，Brier 计算 (p − y)²。p 是对手选 1 的预测概率，q 是本地评分使用的事前真实概率，y 是揭晓的 0 或 1。固定前史中的建议不改变观察。原生互动续局的 `gain` 固定当手动作，`combined` 另允许当手动作随副本改变。窗口重叠时不能把它们的分数相加解读为整局收益。

本地计分材料包括对手、种子、真实概率和合成分支。这些字段没有进入模型输入。对外只发送本席角色、已揭晓动作及得分、任务提示、本局预测与核对记录和模型当局写的函数与状态。初始 P03 在模型输入中以空函数槽表示。
