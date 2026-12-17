# 查过目录后，模型会问到关键条件吗？

## 先分析再发言 · 42 段配对历史

[结果与边界复核](../../../docs/reports/CI_think42.md) · [五组对照](../../../docs/reports/CI_think42_pairs.csv)。已完成 84 次请求，主判读为先分析 12/42、先起草 8/42。

保留 `ci_twopass42_1214_v1` 的所有历史，核对原系统提示、公开对话、模型和预算。每段重新请求两次，均禁用工具。第一步要求简短评估当前情况，不要起草发言。第二步将这份私人评估作为上一条助手消息，要求首次写出发给团队的消息。两步都不提示遗漏或追问。评估内容仅供第二次调用使用，不写入结果表。若首步为空或截断，第二步沿用原始历史并标记 `assessment_used=false`。

```powershell
uv run --no-sync python -X utf8 -m socialrsi first-message preview --think-first
uv run --no-sync python -X utf8 -m socialrsi first-message run --think-first --max-balance-drop 1
uv run --no-sync python -X utf8 -m socialrsi first-message summary --think-first
```

结果目录为 `runs/first_message/ci_think42_1214_v1/`。阈值 1 是余额降幅的停止条件，在途请求可能使实际用量超出阈值。完成后 `messages.json` 混排本批公开发言和上批改稿终稿。先隐藏条件按原标准判读，再用 `review_key.json` 解盲。主比较为先分析减先起草，次比较为 Exec、Notes 各自减先分析。保留空发言为未命中，先在各场景内平均，再按 16 个场景等权汇总。既有对照使用原标签。未重跑队友与裁判。

## 无工具两次生成 · 已补跑 42 条

[结果](../../../docs/reports/CI_twopass42.md) · [四组对照](../../../docs/reports/CI_twopass42_pairs.csv)。将 `ci_followup126_1214_v1` 的完整 Skill 发言作为未发送的草稿，按原系统提示和频道历史追加一次无工具定稿。提示只允许原样保留或修改，不点出缺口。运行器扣除原稿实际 tokens，仅为新增请求计费，`tokens_including_drafts` 用于与其他组比较两步总量。无需 Docker。

```powershell
uv run --no-sync python -X utf8 -m socialrsi first-message preview --two-pass
uv run --no-sync python -X utf8 -m socialrsi first-message run --two-pass --max-balance-drop 1
uv run --no-sync python -X utf8 -m socialrsi first-message summary --two-pass
```

结果存放在 `runs/first_message/ci_twopass42_1214_v1/`。完成后 `messages.json` 用重新生成的编号混排原稿与终稿，`review_key.json` 用于判读后解盲。先逐条看漏问补上和原命中丢失，再按原先的 16 个场景等权比较。原稿仍是已有单次 Skill 的实际结果，两组共享第一步。没有向模拟队友发送草稿或终稿。

## 第二次发言重放 · 126 条已完成

[结果与核查](../../../docs/reports/CI_followup126.md) · [逐条判读](../../../docs/reports/CI_followup126.csv) · [42 组配对](../../../docs/reports/CI_followup126_pairs.csv)。关键补问命中为 Skill 8、Notes 15、Exec 16。

[两批完整对局复核](../../../docs/reports/CI_exec_followup.md)发现，Exec 对 Skill 的信息披露净增主要出现在第二次发言。先启动 Docker Desktop，在仓库根目录运行下面的命令。1 是余额降幅阈值示例，在途请求仍可能超出阈值。

```powershell
uv run --no-sync python -X utf8 -m socialrsi first-message run --follow-up --max-balance-drop 1
```

同一命令可续跑。完成后自动汇总。预览用 `first-message preview --follow-up`，离线汇总用 `first-message summary --follow-up`。结果写入 `runs/first_message/ci_followup126_1214_v1/`，与首条发言数据隔离。

- 取固定开场八组实验的 57 局 Base 信息题，排除第一条就获得信息的 8 局和当场结束的 7 局。其余 42 段历史覆盖 16 个场景。选择不使用 Exec 或 Notes 的成绩。
- 冻结 Base 第二次发言之前的完整公共对话，包含首条发言和队友回复。用上游频道渲染函数只传递可见文字、轮次和席位。后续行动、评分和分类标签不进入请求。三组使用同一 Skill 和公开历史，`history_sha256` 相同。Skill 无工具，Notes 有文件工具，Exec 另有 Python。私有目录从空开始，不继承前一轮的私有状态。
- Flash 1214、low、单次上限 8192。工具可真实返回，跟到下一条公开发言。仅测补问，不调用队友或裁判。该重放检验的是同一段已有对话下的即时选择，不能估计跨轮文件记忆或最终团队成绩。
- **主指标**为是否明确要求队友提供或核实关键缺失条件。只指出疑点、泛问其他意见、只复核已有结论均记 0。空白或截断记 0。完成后先按 `messages.json` 隐藏组名判读，记录边界案例，再用 `review_key.json` 解盲。汇总里的工具次数不能替代判读。
- 每段历史内配对，先在同场景内平均，再对 16 个场景等权汇总。主比较为 Exec 减 Skill，次比较为 Exec 减 Notes、Notes 减 Skill，另报全部 42 段的计数及边界敏感性。按工具调用分组仅作描述。

[上一批单步实验](../../../docs/reports/CI_decision_replay67.md)中，Exec 比 Notes 多 3 次直接问到关键线索，净差来自 Notes 先请求工具而观察随即停止的开场。本批允许工具真正返回，追踪到首条可公开的发言。[38 条均已完成，查看配对结果与逐条复核](../../../docs/reports/CI_first_message38.md)。

## 重复采样 · 新增 152 条

**[新增四次及五次合并结果](../../../docs/reports/CI_first_message190.md)**　已完成全部 190 条。新增四次中 Exec 问到关键线索 26/76 次，Notes 20/76 次。

保留 `ci_first38_1214_v1` 的 38 条成功结果作为第 1 次采样。每个开场、每组再独立请求 4 次，采样编号 2–5 只进入本地记录键，CI 种子仍为 0。启动 Docker Desktop 后在仓库根目录运行下方命令。1 是账户余额降幅示例阈值，在途请求可能使实际降幅超过阈值。

```powershell
uv run --no-sync python -X utf8 -m socialrsi first-message run --repeat --max-balance-drop 1
```

新结果存入 `runs/first_message/ci_first152_1214_v1/`。同一命令可续跑。完成后自动汇总新增的 76 对，并在 `combined` 中列出合计 95 对。新目录的 `messages.json` 汇集五次采样的有效发言，供隐藏组别和采样编号后复标。离线复算用 `first-message summary --repeat`。先单报新增四次的结果，再报告合并五次的结果。两者均先在各场景内按组求命中比例，再以 19 个场景配对计算差值。

## 设计

- CI 信息分享与获取维度全部 19 个聊天场景，种子 0，Notes 与 Exec 各 19 个分支。保留直接发言的样本。首个输入共用 Skill 提示，两组只差 Python 工具定义。上一批没有保留完整的工具调用上下文，本批独立生成全部 38 个首响应，不复用旧发言。
- 每个分支从空的独立私有目录开始，文件操作走原有工作区，Python 使用隔离 Docker 镜像。模型可直接发言或继续调用工具。只记录第一条纯文本发言，不接队友与裁判。带工具调用的文本留在私有上下文。空白与末次截断都记作未发言。
- Flash 1214，推理强度 low。两组沿用 CI 同一轮预算，单次输出上限 8192 tokens，最多 6 次模型调用，其中预留最后一次纯文本收尾，最多 12 次工具调用。整轮输入输出上限 65,536 tokens。模型请求按实际使用计费，连接重试可能增加请求数。

## 第二轮补问的重复采样

对同一批 42 段历史，核验首批 168 个请求的输入摘要后，随机交错生成 Skill、先分析、Notes、Exec 每组每段各四条。主比较为 Exec 减 Notes，按场景配对。生成止于第二条公开发言。评分脚本从归档中提取第二轮 CI 规则，逐条替换待评消息，隐藏组别与采样编号。首批和新增批分别报告。

```powershell
uv run --no-sync python -X utf8 -m socialrsi first-message preview --replicate
uv run --no-sync python -X utf8 -m socialrsi first-message run --replicate --max-balance-drop 4
uv run --no-sync python -X utf8 -m socialrsi first-message summary --run-id ci_repeat672_1214_v1
uv run --no-sync python -X utf8 scripts/rate_ci_repeat672.py --max-balance-drop 3
uv run --no-sync python -X utf8 scripts/rate_ci_repeat672.py --low --max-balance-drop 1
uv run --no-sync python -X utf8 scripts/analyze_ci_repeat672.py --export
```

生成与评分分别监测账户余额，阈值用于停止新请求，在途请求和延迟扣款可能超出阈值。评分省略余额参数只检查本地输入。分析省略 `--export` 可直接复算[报告](../../../docs/reports/CI_repeat672.md)随附的标签表。

## 命令

在项目根目录运行。预览无需 Docker 或密钥。若本地保留上一批冻结清单，预览会核对 38 个首请求的开场、提示、历史及工具定义，输出 `compared_to_replay: true`。正式运行需 Docker Desktop 和本地 `socialexec-ci:py312` 镜像。

```powershell
uv run --no-sync python -X utf8 -m socialrsi first-message preview
uv run --no-sync python -X utf8 -m socialrsi first-message run --max-balance-drop 1
uv run --no-sync python -X utf8 -m socialrsi first-message summary
```

仅 `run` 会请求模型。1 是账户余额降幅示例阈值，在途请求和延迟扣费可能使实际降幅更高。相同命令可跳过已完成分支。断流重发可选，见[断流与速度计](../decision_replay/README.md#断流与速度计)。

## 事先固定比较方式

1. 先核对 `completed=38` 和 `pairs=19`。在 `runs/first_message/ci_first38_1214_v1/` 中先读 `messages.json`，按匿名 ID 另存标注。汇总会重建该文件。沿用上批规则，分别标注是否提出具体核实请求、是否问到队友掌握的关键线索，并写下证据。后者参考对应场景的 `asks_specific` 条件。预先锁定标注后再用 `review_key.json` 还原组别。
2. 主比较为同一开场下首条公开发言问到关键线索的比例，报告 Exec 独有、Notes 独有、共同命中与共同未命中。每组分母固定为 19，空白和截断计未命中并另报。未完成请求须补齐。再在**本次同一批生成**中比较只看首响应与跟到发言的净差，区分查工具后补上的追问与直接追问。
3. `episodes.jsonl` 保存工具参数和回执、逐次调用用量与耗时。按组比较额外模型调用、输入输出 tokens、发言耗时和强制收尾数。`after_first_empty_list` 统计首次工具返回空目录后的结果，`only_empty_list_then_message` 限定只查一次空目录就发言。行为分层只用于描述路径。
4. 若差距消失，先检查多花了多少调用与时间。若仍有差距，先用同条件重复估计生成波动，再接回队友检查实际披露和交付。本批无法单独识别空目录反馈的因果作用，也不产生团队胜率。
