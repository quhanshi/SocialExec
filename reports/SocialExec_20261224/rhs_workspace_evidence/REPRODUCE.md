# 如何核验和复算

本目录是 2026-12-24 重复捉迷藏的开发实验。用浏览器打开 [index.html](index.html) 即可切换首轮与补测口径、噪声、对手、逐局曲线和旧结果。图表所需数据已内嵌。概率、得分、是否报变和实际动作均有记录，评分没有再交给模型。

## 从封存结果重算

在完整目录下使用未开启优化的 CPython 3.12。实测解释器为 3.12.13。以下命令只使用标准库，不需要 API 密钥、网络、Docker、游戏依赖或旧项目目录。

```powershell
python -B -X utf8 reproduce.py
```

- 先读取 [proof.csv](proof.csv)，逐项检查路径、字节数与 SHA-256。请保留原始换行和编码，不要直接在解压目录保存自己修改的副本。清单本身的摘要在交付时另行核验。清单能发现文件是否发生改变，不能独立证明服务商身份。
- [check.py](check.py) 验证开发方案、程序、抽样、预算、首轮快照和补测范围，核对 640 个程序预测时点和 60 局程序对照。由 [pilot_audit.py](pilot_audit.py) 重新生成三组消息，逐次校验请求摘要、有效答案摘要、观察前缀、交还条件、实际动作与得分。对每一份最终回答检查全部尝试，含两次空答后的恢复。对账使用服务商余额差，逐次回执的报价另列。
- [test_evidence.py](test_evidence.py) 用独立的逐步条件概率算法核对变化证据，另测反转对称性、前缀、隐藏字段隔离、输出格式和补测消息。可单独运行 `python -B -X utf8 test_evidence.py`。
- 依次执行复算程序，重建下列 CSV 与交互页并逐字节比较。已有文件有冲突会报错，验证命令不覆盖原始结果。建议在原始解压副本运行。导出的 CSV 使用带 BOM 的 UTF-8，数值另有最多 10 位小数的显示舍入。
- 复算只对已收集的记录负责。不能离线重现服务端生成过程，也不重新执行 P03 或对手引擎。采集期间另在断网容器和本地引擎复放原生轨迹，留存 [复放记录](data/pilot_forks.json) 和 [终局续算](data/terminal.json)。

## 文件索引

| 入口 | 产物和含义 |
| --- | --- |
| [PLAN.md](PLAN.md)、[PILOT.md](PILOT.md)、[RECOVERY.md](RECOVERY.md) | 以前次实测为基础的离线计划、另行获准的模型实测、空答的补充规则。三个阶段按时间顺序区分 |
| [component/evidence.py](component/evidence.py)、[component/rhs_view.py](component/rhs_view.py) | 工作区内预制的变化证据、历史分组与公开反馈检查。只读公开数据，和研究用评分器分开 |
| [component/reviewer.py](component/reviewer.py)、[component/monitor.py](component/monitor.py) | 本席程序的交还状态。连续两次明确预测失误或自动出手八次后只交还当前一手 |
| [payload.py](payload.py)、[recovery_wire.py](recovery_wire.py) | 三组的唯一请求构造器、严格输出校验和延长生成上限。模型看不到评估者的字段 |
| [data/prior.json](data/prior.json)、[matched_local.py](matched_local.py) | 上批 R/D 复核点与必要的数值记录。产出 `cards / windows / display / ranking / by_case / room` 等表 |
| [openings.py](openings.py)、[controlled.py](controlled.py) | 新旧开发前史分开生成、打分。`fixed / comparisons / alarm` 对应程序预测、按前史配对比较、累计报警。`native_summary` 为全程程序控制 |
| [interaction.py](interaction.py) | `trajectory_summary` 交叉比较程序与轨迹，`fork_summary` 只改一手的短期复放，`handoff_summary` 仅在交还时用脚本的单独对照 |
| [data/pilot_inputs.json](data/pilot_inputs.json)、[data/pilot_jobs.json](data/pilot_jobs.json) | 128 个固定输入及 384 个回答、36 局完整轨迹。含评分专用信息，不能直接作为模型输入 |
| [data/first_pass.json](data/first_pass.json)、[data/pilot_receipts.json](data/pilot_receipts.json)、[data/pilot_billing.json](data/pilot_billing.json) | 原计划截止编号和缺失清单，脱敏服务回执，账户核对。`pilot_costs` 中的 `estimated` 是按服务记录估计，`quoted` 是回执报价。不要把二者相加 |
| [model_fixed.py](model_fixed.py)、[model_native.py](model_native.py)、[model_scores.py](model_scores.py) | `pilot_summary / pilot_comparison / pilot_alerts` 固定比较，`pilot_games / pilot_native_summary / pilot_splits` 整局和首次分歧，`pilot_review_summary` 实际与相同前缀上的交还 |
| [cue_cases.py](cue_cases.py)、[sensitivity.py](sensitivity.py) | 探索性诊断。`pilot_cue_summary / pilot_coherence` 比较概率和动作，`pilot_timing / pilot_copy / pilot_bounds` 比较共同检出时间、照用概率和缺失界限 |
| [review_impact.py](review_impact.py)、[decompose.py](decompose.py) | `pilot_fork_summary` 比较当手及后续至多八手，窗口会重叠。`pilot_terminal_changes / pilot_terminal_games / pilot_terminal_summary` 逐次保留实际动作并让 P03 打到结束，分差可以按原顺序相加 |
| [render.py](render.py)、[viewer.html](viewer.html)、[client.js](client.js)、[story.json](story.json) | 本地阅读页的模板、逻辑和解释文字 |

## 筛选口径

- `primary` 为原计划停止时的数据。`supplemented` 包含同一批已有结果和空答的补测，两个版本禁止相加。首轮未完成对局中已有的有效回答在补测中直接复用。`pilot_receipts` 中的 `c` 是本地任务标识，`sig` 是实际请求字节摘要。标识本身和本地分组没有进入提示。
- 模型合成比较使用 `scope=common_cases`，要求同对前史的两条路径、四个时点和三组回答都齐。报警表对应 `wave=common_cases`。统一看 `noise=all`，合并时点为 `age=all`，八条反馈内的累计指标为 `age=8`。`common_points` 只要求本时点三组齐全。`paired` 只要求相应两组齐全。三组和两组的相同回执名称子集应按各自分母读取。
- 原生比较使用 `common_mean` 和 `common_n`，或从 `pilot_games` 取 `complete=1`。`mean` 取该方法所有完成局，在缺失不均时不能直接横比。`pilot_terminal_summary` 等按各自已有局累计，共同开局的分解从 `pilot_terminal_games` 关联 `pilot_games` 后筛选。`pilot_review_summary` 的 `common` 需要同一开局同一手和同一公开前缀，`actual` 包括已分叉的路径。`first_common` 只计首次交还。
- 预制脚本分析取 `wave=fresh`，旧 16 对单列为 `prior`。上一批成对复核取 `scope=registered` 或 `extend_fixed_only`、`h=8`，短期和延长窗口不能拼接为新样本。
- MSE 对照评分程序掌握的真实概率，Brier 对照实际 0/1 出手。`changed` 在模型判断表中表示报告发生变化，在短期续算表中表示本方动作不同。`coherent` 只检查同一回答的概率方向与当手选招是否一致，恰为 0.5 不判。`optimal` 依据真实概率计算当手期望得分较高的动作，不评价长期策略。

## 归档边界

[数据锁](data/lock.json) 记录离线输入和预制程序摘要，[实测锁](data/pilot_lock.json) 记录计划、抽样、请求构造器、采集程序和当时使用的入口摘要。原始入口 `gateway_fixed.py` 只保存摘要。上批结果依赖项目中的 `reports/SocialExec_20261224/rhs_workspace_verdict`，其清单摘要由离线锁固定。包含 [extract.py](extract.py)、[run_local.py](run_local.py)、[episodes.py](episodes.py)、[turn_fork.py](turn_fork.py)、[program_handoff.py](program_handoff.py)、[pilot_forks.py](pilot_forks.py) 和 [finish_paths.py](finish_paths.py) 供审阅采集流程，重新采集需要原项目、上一批资料和本机容器。它们不在离线复算调用链中。

`protocol/` 内的运行、限额和封存逻辑仅作文本存档。包内不含账户密钥、完整配置、原始账本、原始模型思考文本或 P03 源码。已锁定的数据没有开放新计费入口。
