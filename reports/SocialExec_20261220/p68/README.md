# P68　同模型基线的首批筛选与扩跑

沿用 [P67](../p67/README.md) 已经跑过纯文本的 60 个条件，逐局匹配旧的纯文本、P65、P66 和 R18 成绩。每个条件新增 5 个适用方法。首批共 75 局，全部完成后执行 `full` 只新增 225 局。两批都不启用 [P67 保留的其他起局](../p67/holdout.json)。

## 在 PowerShell 中运行

在仓库根目录执行。预览和查询只读取本地文件。实跑沿用本仓库的 `.venv`、`llm.toml` 和游戏依赖，需启动 Docker，并保留原有的 `socialexec-ci:py312` 和 `socialexec-hle:54e7959` 镜像。[基线说明](../../../docs/benchmarks_5tom/BASELINES.md) · [运行入口](../../../scripts/run_socialexec_baselines.py)

**首批筛选**。先预览，确认后再运行第二行。默认并发 16，Docker 并发 4，自动启动终端 monitor。

```powershell
.\.venv\Scripts\python.exe scripts\run_socialexec_baselines.py preview
.\.venv\Scripts\python.exe scripts\run_socialexec_baselines.py pilot --max-balance-drop 8
```

**查看进度**。可在另一个终端查询已落盘的局数和请求账目。首批跑完时，`state` 为 `pilot_complete`，`pilot_done` 为 75，`full_left` 为 225。

```powershell
.\.venv\Scripts\python.exe scripts\run_socialexec_baselines.py status
```

**按需暂停**。在另一终端执行下行，或在运行终端按一次 Ctrl+C，等待已经开始的对局收尾。暂停或有未完成任务时脚本以非零码返回。再次执行原命令会跳过完成局。

```powershell
.\.venv\Scripts\python.exe scripts\run_socialexec_baselines.py pause
```

**补到全量**。首批全部完成后，monitor 从 75/300 开始。若首批还缺局，`full` 会同时补齐缺局。全部完成后再执行相同命令，新增请求为零。

```powershell
.\.venv\Scripts\python.exe scripts\run_socialexec_baselines.py full --max-balance-drop 30
```

`8` 和 `30` 是示例阈值，可自行修改。`--max-balance-drop` 以这个目录第一次启动时的账户余额为基准，跟踪最大回撤。若首批已回撤 6，改成 30 后约有 24 的余量。同一账户的其他任务也可能消耗余量。余额轮询和在途请求会造成超出，不能把它当成严格费用上限。按实际需求设置 `--concurrency` 和 `--docker-concurrency`，终端不支持交互时自动输出文本进度。

## 哪些任务会复用

| 任务 | 首批条件 | 全量条件 | 首批新增局 | 扩跑新增局 | 任务专用方法 |
|---|---:|---:|---:|---:|---|
| CT | 10 | 40 | 50 | 150 | KR |
| RHS | 2 | 10 | 10 | 40 | Structured |
| Hanabi | 3 | 10 | 15 | 35 | Sherlock |
| 合计 | 15 | 60 | 75 | 225 | |

通用方法为 CodeAct、CodeActMemory、T 和 H。每个条件只加入本任务对应的专用方法。模型固定为 `deepseek-v4.1-flash-1214`，推理档位 `low`，每次请求的 `max_tokens=32768`，每步至多 5 次模型调用、3 次工具调用。局数与网关请求数分别记录。

[计划](plan.py) 依照 P67 的登记顺序选择首批。CT 取最前 5 个棋盘的双席，RHS 取第 1 个种子的双席，Hanabi 取前 3 副牌，分别搭配 IGGI、Piers、Internal。按整组起局取样，因此只保证三项合计恰好四分之一。首批适合筛查明显故障和大幅差异，尤其要避免用 RHS 的一个种子断言方法排名。若据此修改方法，后续报告应区分开发数据和独立验证数据。

- 保留整个 `runs/socialexec_p68/`。首跑写入全部 300 局的 `frozen_manifest.json`。后续按任务键检查 `episodes.jsonl`，核验开局、席位、对手、种子、重复编号、方法、轨迹摘要和原生分数。继续实跑前还会比对方法源码、实验配置和镜像。发生冲突时先恢复原目录和版本。
- 完成局不会因低分或动作解析失败被重抽。解析失败占已完成局数，在 `parse_failed` 中单列，不计入均分。技术错误可以重试。强制杀进程或触发预算停止时，尚未写完的局可能从头执行，已发出的请求仍计费。
- `requests.jsonl` 记录物理请求，含失败尝试。`progress.json` 是当前调度进度，`balance.json` 保留同一账户的累计回撤。使用 `status` 查看首批与全量两种分母。
- 同一目录一次只运行一个调度进程。要仅测试脚本和原生引擎，给各命令加 `--offline` 并去掉余额参数，使用独立目录 `runs/socialexec_p68_offline/`。离线脚本回复不参加正式比较。

## 结果

每次正常结束或暂停会写入 `runs/socialexec_p68/summary/`。也可在停止运行后单独重新校验和导出，不访问模型。

```powershell
.\.venv\Scripts\python.exe scripts\run_socialexec_baselines.py report
```

- `results.csv` 保存逐局结果，按同一 `pair_key` 和开局摘要附上 4 个既有对照。`delta_text` 是当前方法减同局纯文本。
- `pilot.csv`、`remainder.csv` 和 `full.csv` 分别展示首批、后续部分和合并进度，按任务与方法分组。先看 `planned`、`completed` 和 `scored`，再看配对均差、胜平负、去掉兜底局后的均差。
- `python_turns` 统计确实执行 Python 的决策回合。`model_calls` 是逻辑调用数，`requests` 是对应已完成任务的物理请求数。`accounted_usd` 是已知费用小计，结合 `unpriced_requests` 解读。未完成任务的费用也计入 `status` 的总账。
