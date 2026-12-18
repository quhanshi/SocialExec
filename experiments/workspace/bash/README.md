# Bash 私有工作区 · Gemini R4 与 DeepSeek

## 上限验证

[参考程序、沟通干预与复算](upper_protocol.md) · [实测报告](../../../docs/reports/upper_bound_1218/README.md) · [离线回放](measure_upper.py) · [用量与可见信息审计](audit_upper.py)

## 三个社会推理基准

[对照方案与复核步骤](social_protocol.md) · [实盘结果和反馈诊断](../../../docs/reports/bash_social_1218/README.md) · [模型可见信息](social_seat.py) · [抽样与分组](social_run.py) · [用报告 CSV 复算](summarize_social.py)

## DeepSeek 自选试验

[v4 工作区复测](../../../docs/reports/workspace_bash_1214/v4/README.md) · [v2、v3 费用对照](../../../docs/reports/workspace_bash_1214/retest.md) · [初始结果](../../../docs/reports/workspace_bash_1214/README.md) · [任务与评分](pilot_cases.py) · [三组主试验](deepseek.py) · [复用提示对照](deepseek_reuse.py) · [离线复算](measure.py)

在仓库根目录执行以下命令。三条 preview 只生成计划。最后两条从本地记录复算。完整对照默认 v4，排班专项为 v5，历史批次可指定 v1、v2、v3。初始两条手抄报价复算用 `--version v1 --quote-checks`。

```powershell
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/deepseek.py preview
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/deepseek_reuse.py preview
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/deepseek_reuse.py preview --roster-only
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/measure.py --version v4
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/measure_ux.py
```

真实调用需配置模型、账单接口和本地 Docker 镜像。将第一条的 `preview` 换成 `smoke` 做两局指定操作检查，或把 `preview` 换成 `run` 执行相应批次。真实调用会计费，沿用已有目录时由批处理器核验冻结协议和已完成记录。

数据保存在 `runs/workspace_bash/`。已完成的完整对照为 `flash1214_v4`、`flash1214_reuse_v4`。后续把排班题的授权编号改为整数，在提示中显示列表首项。当前代码的完整批次使用 v5 后缀，连通性检查另加 `_smoke`。仅排班工具组的 24 局按 `--roster-only` 写入 `flash1214_roster_v5`，用 `measure_ux.py` 与 v3、v4 同题对照。只有另跑完整两批后才用 `measure.py --version v5`。

逐请求、逐轮、逐局和组别汇总分别记录输入、输出和推理 token。推理已含在输出内。按输入单价为 1 计算的费用单位为输入加上 4 倍或 5 倍输出。组间变化相对同批 A，单位通过成本按全组费用除以通过局数计算，包含失败局开销。实际账单另看网关报告。

## Gemini R4 冻结材料

[交接包](../../../docs/research/gemini-sandbox/SocialExec-Gemini-R4.zip) · [单文档备用](../../../docs/research/gemini-sandbox/SocialExec-Gemini-R4-single.md) · [主持说明](r4/START.md) · [评分规则](r4/rubric.md) · [沙箱内文档](../../../src/socialrsi/workspace/shell_lib/README.md)

## 交接

只向 Gemini 主持人上传 ZIP。平台不能解压时改传单文档。两者都含主持人材料。附上这段话。

> 你是 SocialExec R4 实验主持人。请按附件 START.md 操作。这轮只解包、核验文件并报告准备状态，不创建子会话。收到无附件的「开始 R4」后，先检查隔离，再独立完成四题九个会话的两轮试用、02 追加探测、工程检查和中文复核。保留原始命令、结果、错误、失败和未使用样本。无法核实的项目明确标记。最后给出通过、需修复或无法验证的结论，交付 SocialExec-R4-results.zip 和中文摘要。不要调用 DeepSeek。

等准备好，再单独发「开始 R4」，不带附件。R2 在上传当轮创建的会话曾自动继承完整附件。R4 共九个参试会话和一个隔离探测会话。A 自选，B 指定操作。04 增加省略入口示例的自选组 A0。02 第二轮改为不确定表述，另在答卷冻结后检查否定、疑问和撤回。四题分别检查回执、追问、认知回放和多条更新后重新选组。只用合成材料，不读取旧实验轨迹。主持人使用便携版 w 和平台自己的 Bash。本地容器的命令留档、输出上限和隔离机制由本地测试覆盖。

[R3 复核与反例](R3复核.md) · [冻结的 R3 原包](../../../docs/research/gemini-sandbox/SocialExec-Gemini-R3.zip) · [R4 详细用法](../../../src/socialrsi/workspace/shell_lib/guide.md)

## 本地复现

在仓库根目录，用项目虚拟环境运行以下命令。第一条需本机已存在 Docker 镜像 `socialexec-ci:py312`。第二条按当前库生成两份预览，写入 `runs/workspace_bash/handoff_preview`，保留已交付的 R4 原包。第三条含容器测试，若容器不可用应检查跳过项。

```powershell
.venv/Scripts/python.exe -X utf8 -B -m socialrsi.workspace.shell
.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/build_handoff.py
.venv/Scripts/python.exe -X utf8 -B -m pytest -q -rs tests/test_shell_backend.py tests/test_shell_workspace.py tests/test_shell_lib.py tests/test_shell_views.py tests/test_shell_handoff.py
```

另可运行 `.venv/Scripts/python.exe -X utf8 -B experiments/workspace/bash/audit_r3.py --current`。它校验冻结包和原脚本的哈希，再在离线 Docker 中用当前库比对 17 条 R3 记录，保留原始文件。兼容性检查也会重现旧脚本的关键词误判。

## R4 如何使用

新进程直接读取本席完整可见事件。结构化动作可以用 `matching_entries(person, room, after=2)` 取带编号的成功回执。搜索时若 `expand` 产生 `(动作, 后继状态)`，可用 `bounded_search(..., return_actions=True)` 取得动作元组。空元组表示已达目标，`None` 表示预算内未找到。旧版状态路径和 `entered` 的布尔返回值保留。

对消息先看原文，按实际编号标注。以下例子假设第 1 条只说已处理，第 2 条确认已签字。标注由读者给出，程序只检查已记录的判断。

```bash
python -c 'from w import *; print(unreviewed())'
python -c 'from w import *; mark(1, received=None); mark(2, signed=True)'
cat > check.py <<'PY'
from w import *
print(unreviewed(), evidence(), confirmed("received", "signed"))
PY
python check.py
```

若下一条消息明确确认收到，先运行原有 `python check.py` 看新增消息，再单独执行 `python -c 'from w import mark; mark(3, received=True)'`，随后重跑检查。不要把针对特定原文的一次性判断写死在复用脚本里。

- 每个编号保留一份标注，重新标注该行会替换整行判断。True、False、None 分别表示确认、否定、未知。`mark(4)` 表示已核对且无关。
- 同一条件取事件编号顺序中最后一次判断。只要还有未核对的消息，或任一所需条件缺失、未知、否定，`confirmed` 都返回 False。约束仅作用于调用该函数的程序。
- 私有文件 `.evidence.json` 在当前目录保存判断及来源摘要。沿用相同目录。原编号的来源、原文或席位变动时拒绝套用旧标注，应移开旧文件后重新核对。标注本身可能错，仍须核对 `evidence()` 里的说话人、原文和编号。

## 接口与边界

[ShellWorkspace](../../../src/socialrsi/workspace/shell.py) 每局每席新建一个实例。使用 [chat_view 或 ncp_view](../../../src/socialrsi/workspace/shell_views.py) 生成当轮输入。聊天输入必须在调用前完成权限过滤，不可传整局原始日志。NCP 调用方使用 `ncp_view(adapter.seat_view(state), NATIVE_ACTIONS)`，只从可见消息提取动作和相邻回执。保证轮次递增、提供完整前缀以保持事件编号稳定。

```python
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_views import chat_view

ws = ShellWorkspace(episode="demo", seat="Alex")
ws.begin_turn(**chat_view([{"seat": "Lee", "text": "Ready"}], round_no=1, seat="Alex"))
print(ws.dispatch("bash", {"command": "python -c 'from w import *; print(messages[-1])'"}))
```

可在已有私有工具循环中传入 `tools=[ws.tool]`、`allowed_tool_names={"bash"}` 和 `dispatch_tool=ws.dispatch`。创建实例时设置 `with_library=False` 可关闭预装库，保留相同的可见输入和私有目录。每轮初始化后可把 `ws.turn_hint()` 附在当前私有题面上，勿转发给其他席位。DeepSeek 用尽工具步数时，共用的私有工具循环会把本轮工具记录作为文字数据送入收尾请求，继续过滤 DSML 标记。

- 每次调用重建离线、无主机挂载、非 root 的容器，起点为 `/work`，`/work/private` 指向同一目录。普通文件、空目录和执行权限跨调用保留。进程、环境变量、当前目录变更、`/tmp`、`__pycache__` 和 `.pytest_cache` 不保留。Python 可导入脚本同目录的模块。若本地 `w.py` 与预装库重名，可用 `python -P` 优先加载预装库。
- 运行时刷新五份输入、`lib/` 和 `_runs/`，默认只读。试验中 `task.md` 为截至当轮的题目，`transcript.txt` 为题面中的可见记录，`events.jsonl` 是对应的结构化事件，`context.json` 包含当前身份、轮次和题面已有的费用、人数或容量参数，`history.json` 保存可见历史。其他接入方可用 `begin_turn(task=..., parameters=..., **view)` 提供已公开的题目和参数。
- `_runs/history.txt` 按轮次、调用序号、退出码记录命令，最多保留末尾 1 MiB。`_runs/previous.sh` 取上一轮最后一条正常退出、无警告且未引用 `_runs/` 的命令，可能只是查看文件。最近三次的命令、标准输出和错误在 `_runs/{last,prev,older}.{sh,out,err}`。可用 `bash _runs/last.sh` 重跑，运行时不自动执行。
- 普通非零退出保留源码和改动。Bash 默认开启 `pipefail`。每轮默认 8 次，每条命令 32 KiB、20 秒，标准输出和错误分别留档最多 64 和 16 KiB，模型预览为 1600 和 960 字符。
- 私有快照最多 480 个文件、共 12 MiB、每个 2 MiB。超时、超限或出现链接及特殊文件时回滚。基础设施失败直接报错，无宿主机执行回退。宿主通过 `ws.manifest()` 和 `ws.audit` 核对库版本、输入摘要、命令、输出和文件改动。
- 目前只为进入房间提供专用的类型检查和待办。拼写冲突必须改用精确名称。消息、假设、推演及动作回执分开处理。自然语言的含义和状态转移由模型定义。
