# 新程序先旁路，再决定是否启用

本入口使用开发开局检验工作区的授权流程。RHS 每个种子分别扮演寻找者和躲藏者，对局由原生 ToM2 环境推进 50 手。默认选择先旁路，每次只取一个开发种子。项目原有入口保留各自的对照设置。

## 版本与行动权

- 模型提交函数后，工作区先做规则测试、当前观察预览和同局已结算历史的回放。每次交还至多三次模型回答。测试不出手。
- 在先旁路组 S，模型用当手的新票据启动 `shadow`。当前程序仍有行动权，候选版只记录预测和拟选动作。模型也可以手动行动。连续两次方向预测错误或连续八次程序行动会触发复核，候选版不会触发交还。
- 至少结算一手后，模型可在下次复核中选择 `promote`、`keep`、`drop` 或测试别的草稿。批准时不接受新代码或旧票据。工作区自动复测原样候选，确认成功后才换版。有警告须明确确认。复测失败保留原程序和候选，模型仍可手动行动。
- 启用后，上一个版本继续跟踪，可用 `back` 交换两个版本，也可用 `reset` 恢复初始程序。每局单独创建断网工作区，候选、版本、便签均不跨局。
- 自由组 F 允许当手直接 `install`，也能主动旁路。配对时，直到首次获得有效票据前，两组共用同一组模型回答。首次授权请求起各自继续。无草稿的对局计为配对平局，每个种子的两席在统计时应一起处理。

授权规则在 [guest/loop_seat.py](guest/loop_seat.py) 内。外层只检查输入边界、版本身份和实际动作，得分不会自动选择程序。候选的证据只来自本局可见历史。真实概率只在结算之后进入本地评测记录。

## 本机检查

预览和状态查询不读取密钥。已有外层隔离的 Linux 机器可以在仓库根目录运行 `bash scripts/setup_socialexec_linux.sh rhs`，在独立虚拟环境中安装依赖并演练，无需 Docker。用 `all` 同时检查三个任务。详见[Linux 沙箱运行指南](../../../../../docs/benchmarks_5tom/Linux沙箱.md)。

默认 Docker 路径沿用 Python 3.12、`socialexec-ci:py312` 镜像和 `.cache/rhs_tomsup_141` 中的 tomsup 1.4.1。跨任务测试还需 CT 上游和花火镜像，详见[环境说明](../../../../../docs/benchmarks_5tom/README.md)。

```powershell
$mod = 'socialrsi.experiments.socialexec_skill.shadow'
.venv/Scripts/python.exe -B -m $mod preview --mode paired --seeds 24
.venv/Scripts/python.exe -B -m $mod dry
$env:LOOP_DOCKER_TESTS = '1'
.venv/Scripts/python.exe -B -m pytest -q tests/social_tom/test_shadow_first.py
```

`dry` 默认在同一个 RHS 种子的两席各运行一对完整对局，使用本地脚本回答。`dry --benchmark all` 额外包含 CT 和花火各一对。可复用的 `runtime.episode(job, request)` 在三项原生开发任务中均支持先旁路。`game` 的开局清单仍只覆盖 RHS 的 24 个自定义开发种子，与 2026-12-25 的 48 对授权实验一致。

## 新批次与恢复

只有 `game` 会调用付费模型。它使用 [GalaxyWaveAI 显式凭据](../../socialexec_loop/README.md)，两组合计上限 3 美元，最多 16 个并发请求。模式可选 `shadow`、`free` 或 `paired`。以下是新建一批两席配对实验的调用示例，执行前须明确该批数据范围和预算。

```powershell
$run = 'runs/rhs-shadow-example'
.venv/Scripts/python.exe -B -m $mod game $run --mode paired --seeds 1 --max-usd 3
.venv/Scripts/python.exe -B -m $mod status $run
.venv/Scripts/python.exe -B -m $mod replay $run --workers 4
```

- 放入 `PAUSE` 文件会阻止新增请求。恢复时移走它，在原目录重复相同参数的 `game`。存在 `CLOSED` 时拒绝启动。代码、开局、账户或限额变更会阻止复用。未知扣款会保留预留额并停止。
- `status` 提供已完成数、有效配对分差、启用次数和请求账本。配对分差只统计两边均成功的开局，失败单列。原批次的 `rhs-first-shadow-1225-v1` 只允许查看和离线核对，禁止用新版追加付费请求。
- `replay` 只读数据库，在断网容器中重新执行已完成对局，逐条匹配请求字节及完整轨迹。部分批次会标明 `complete=false`。私有目录含原始提示、模型回答、便签和生成函数，请勿提交。
