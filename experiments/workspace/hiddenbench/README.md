# HiddenBench 单席位工作区实验

[53 道留出题的六组对照和来源核验诊断](../ci_cue/README.md) · [与 CI 的联合结果](../../../docs/reports/CI_HiddenBench_cue.md)　使用两轮讨论，固定共同初投和被测者发言前缀，单独报告。

在仓库根目录运行。题库与提示词已随项目保存，无需安装上游包。默认所有席位使用 `deepseek-v4.1-flash-1214`、low，复用根目录的 `llm.toml` 和余额监测。Exec 使用 Docker Desktop 的 Linux 容器和已有的 `socialexec-ci:py312` 镜像。镜像缺失时先执行 `uv run --no-sync python -X utf8 -m socialrsi build-image`。

## 常用命令

只有 `hiddenbench run` 发起计费实验。下方的余额降幅是示例，单位取决于网关。达到阈值时运行器停止接纳新调用，已发出的请求仍可产生费用。重复同一运行命令可跳过已完成的局。若因达到额度而暂停，续跑时需要调高相对初始余额的累计阈值。修改输出上限、模型、题目、组别或轮数时换一个 run ID。

```powershell
# 零调用预览
uv run --no-sync python -X utf8 -m socialrsi hiddenbench preview

# 可选接线试跑，1 题、1 种子、4 组，各讨论 2 轮。与 15 轮实验分开保存
uv run --no-sync python -X utf8 -m socialrsi hiddenbench run --run-id hb_smoke4_8k --limit 1 --seeds 0 --rounds 2 --max-balance-drop 1

# 12 题、24 个开场、96 局，默认并发 4
uv run --no-sync python -X utf8 -m socialrsi hiddenbench run --run-id hb_pilot96_8k --max-balance-drop 10
uv run --no-sync python -X utf8 -m socialrsi status runs/hiddenbench/hb_pilot96_8k
uv run --no-sync python -X utf8 -m socialrsi hiddenbench summary --run-id hb_pilot96_8k
```

可选的扩展对照如下。若已经跑过 96 局，用单独的运行编号配合 `--arms structured_single structured_all` 只跑新增的 48 局。两个运行目录分别汇总。以下六组命令会从头跑 144 局。

```powershell
uv run --no-sync python -X utf8 -m socialrsi hiddenbench run --run-id hb_six144_8k --arms base skill notes exec structured_single structured_all --max-balance-drop 10
uv run --no-sync python -X utf8 -m socialrsi hiddenbench run --run-id hb_full24_8k --full-profile --max-balance-drop 1
```

## 分配与干预

- 从 65 题中固定选出开发题 2、14，按种子 1701 再抽 1 道手工或改编题和 9 道生成题。分类按上游数据是否含出题理由字段推断。默认只运行这 12 题，另外 53 题须显式选择 `--split holdout`。开发题用于检查难度、协议与成本。
- 默认种子为 0、1。每题的随机种子为题号 × 10000 加命令行种子。按题和种子序号轮换被测席位。组间共享席位、事实分配、事实顺序和发言顺序，初投和讨论各自生成。原生讨论 15 轮，默认四组共 6,392 个原生回合，额外工具调用和重试另计。
- Base 全员原生。Skill 只给被测席位加通用策略。Notes 在 Skill 上开放跨轮私有文件。Exec 再加隔离 Python。初投均禁用工具，讨论和终投可使用对应组的工具。每次回复最多 6 次模型调用、12 次工具调用，[单次输出上限](../../../configs/workspace.yaml)默认 8192 token，含推理。投票要求 JSON，格式无效最多尝试 3 次，仍无效则该局报错。
- Structured-Single 只提醒被测席位交流证据并提出质疑。Structured-All 对全员干预，固定两轮讨论后终投。两组采用项目改编的提示，后者单列，不能解释为等预算的单席位增益。Full Profile 仅做全员可见全部事实的独立初投，使用 Base。

## 结果

`runs/hiddenbench/<run-id>/` 中的 `frozen_manifest.json` 保存方案、文件指纹和各开场哈希，`episodes.jsonl` 保存逐局成绩，`transcripts/` 保存供离线复核的事实分配、初终投、讨论和私有工具事件。文件含席位私有材料，不能直接作为公开对话或盲审输入。包含重试在内的实际请求用量见 `requests.jsonl`。

汇总中的 `exec_vs_notes` 是被测席位终投主比较，`delta_pp` 为百分点差。按相同题目和种子配对，核对席位与事实哈希，题内平均后按题重抽 2,000 次。只完成部分任务时仅汇总已有配对，先检查 completed 与 expected。另报各组平均席位正确率、严格多数、讨论增益和 Exec 对 Skill。四席中两票正确不算严格多数。全信息差距需用相同题目和种子的隐藏组终投平均正确率减全信息组初投平均正确率。

保留官方选项顺序。本版未做选项位置平衡，不能排除选项位置偏差。协议参考[固定版本模拟器](https://github.com/Yassellee/HiddenBench_ICML/blob/3be6ca16973e4fb751ffc0dfb7eb11f2d28335d1/src/hiddenbench/simulator.py)，[题库、提示词与 MIT 许可](../../../resources/benchmarks/hiddenbench/)来自同一提交。代码分为[环境适配器](../../../src/socialrsi/adapters/benchmarks/hiddenbench.py)、[席位策略](../../../src/socialrsi/agents/hiddenbench.py)和[实验编排](../../../src/socialrsi/experiments/hiddenbench.py)。
