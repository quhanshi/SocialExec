# 核对结果与复跑记录

## 直接查看

打开同目录的 [index.html](index.html) 即可离线切换任务、开局、交还和改版。主表使用 12 个差值的算术平均值。两局第一次选出不同行动后，后续轨迹可不同。逐手表中的初始建议始终在新版这一步真正面对的局面上计算。

## 从公开的汇总文件复算

在本报告目录执行 `python -B tools/recheck.py`。只用 Python 标准库，不需要任何密钥、模型或游戏环境。脚本验证清单哈希、同开局差值、交还时机、调用数和总费用。

| 文件 | 适用范围 |
|---|---|
| [data/protocol.json](data/protocol.json) | 抽样、程序和开局哈希、镜像版本及费用上限。开局取自既有 Program 清单，因此元数据中的原始 arm 字段为 Program |
| [data/pairs.csv](data/pairs.csv) | 每个编号对应一个独立运行的初始程序与一个自主授权版本。差值为新版减初始版 |
| [data/turns.csv](data/turns.csv) | 新版每一手的来源、动作、双方版本事前预测、随后揭晓的结果和计数器 |
| [data/invoices.csv](data/invoices.csv) | 逐次回执、模型返回名、令牌、终止原因和请求报价。未含请求内容 |
| [data/replay.json](data/replay.json) | 36 个已复现的编号及完整新版结果的 SHA-256 |
| [data/summary.json](data/summary.json) | 分任务核算和费用核验结果 |

`turns.csv` 的 `review` 为空表示没有向模型请求。`start` 为首次，`manual` 为主动保留手动模式，`eight_auto` 和 `two_misses` 为程序中途交还。程序执行由 `program` 表示，后续授权由 `delegate_next` 表示。`active` 和 `previous` 为空时表示该版缺失或本手不能评分。`reviewed_active`、`reviewed_previous` 为本次决策前的可比历史误差，`preference_n` 为比较使用的样本数。`summary.json` 中 `adopted` 统计手动出手与当手程序建议不同的次数。

## 完整离线重放

本次代码位于项目根目录下的 `src/socialrsi/experiments/socialexec_loop`。私有运行目录包含原始请求与本局回复、模型写的函数、缓存和余额快照，未复制进本报告。使用原始目录时，先检查模型和容器不会产生新请求。以下脚本的 replay 分支完全使用 SQLite 缓存和断网镜像。

```powershell
$run = 'C:\Users\ASUS\Documents\Codex\2026-12-23\docs-research-md-monitor-3-16\work\unified_1224\run01'
$report = 'reports/SocialExec_20261224/socialexec_loop_three'
.venv/Scripts/python.exe -B -m socialrsi.experiments.socialexec_loop status $run
.venv/Scripts/python.exe -B -X utf8 "$report/tools/complete.py" replay $run
.venv/Scripts/python.exe -B -X utf8 "$report/tools/audit.py" $run
```

用项目虚拟环境从仓库根目录执行。完整重放依赖原有 screen 数据、冻结初始程序、镜像和本机 Docker。代码会从开局重新执行两组共 72 局，逐条比对本局回复的输入指纹和完整终局数据。上次原生环境测试日志出现过已有容器桥接代码的文件流关闭提示，8 个断网与模拟测试均通过。复跑后已核实没有运行中的容器。

## 特例与账目

- 主程序按三次格式尝试上限运行。D10 的第三条回复带有服务格式标记，触发严格字段拒绝。这一局使用本目录 `tools/complete.py` 的只移除 type=json_object 元数据规则。它对第三次回复生效，未改变授权或动作，首手函数哈希在移除前后保持一致。额外处理被单独记录在原账本中。该批请使用上面的重放命令，以便读取这条兼容规则。
- 只有版本提交后才会从下一条公开反馈核对。终局也结算最后一手。独立检查重新计算了事件、交还、版本和输入历史，并核对模型程序的动作是否被执行。捉迷藏离线真实概率只用于赛后诊断。
- 本次使用一个计费路由。先按每张回执记录报价，再用本项目历次账户对账口径复核本轮余额差。返回名 deepseek-v4.1-flash-1214 按报价的 1.06 倍估算，deepseek-v4-1-flash-261214 按报价估算，每张四舍五入到美元小数第 8 位。这是本次实测核算口径，不对供应商长期价格作假设。最终费用取账户余额变动。余额返回的小数转换尾差须小于 0.0000000001 美元，且两次余额稳定、36 组逐局重放通过、无未决请求才能封账。原始差额保存在 `unrounded_wallet_change`。
- 36 个授权开发开局均已结束，本批已封账。未使用的预算不会自动发起新实验。
