# SocialExec 工作区运行时验收

[运行时设计](../../../docs/SocialExec_工作区运行时设计.md) · [生产入口](../../../src/socialrsi/experiments/socialexec_main/controller.py) · [整局环境驱动](../../../src/socialrsi/experiments/socialexec_main/episode.py)

## 核对结果

重构前的参照版本为 `debd350`。以下离线核对均通过。真实模型测试另见[重构后的 14 局小测](SMOKE.md)和[新增 116 局的扩大配对实验](expanded/README.md)。

| 核对方式 | 覆盖 | 结果 |
|---|---|---|
| 重新运行原生环境、真实隔离程序和冲突检查，只复用历史模型回答 | 默认组 208 局，另在小测的 6 个条件上复查接管范围提示组 | 完整记录逐局一致 |
| 固定程序输出和模型回答，单独核对新循环 | 6,100 次本席行动、2,600 条消息和回复 | 3,645 手无需请求，604 次自动交还，38 次冲突复核中 36 次改选，与旧记录一致 |
| 检查可选动作比较的提示、权限及回执 | 同一批 13 处分歧，分别使用两种配置 | 26 次脚本指定的会话摘要一致 |
| 用 Docker 重新计算[条件期望诊断](../ct_expected_value/probe.py)，执行原生续局 | 主样本 67 条，补充样本 16 条，合计 29 条有两项候选 | 83 行与[原表](../ct_expected_value/native_probe.csv)一致。两组样本有重叠 |
| 启用 Docker 的相关测试 | 宿主、工作区、并发选项、计费与报告脚本 | 清理前后均为 239 项通过 |

另外把范围扩到 `tests/social_tom`。Windows 受限环境首次运行 1,104 项，其中 1,043 项通过、57 项按条件跳过、4 项失败。给旧工作区用例提供本机 Docker 后该项通过。另三项需要 Linux 的执行后端选择逻辑，放到无网络、只读的 Linux 容器后全部通过。保留原有平台检查和断言。两个测试集合有重叠，不能把通过数相加。

## 如何复核

从仓库根目录运行。核对整局需要本机的 `runs/socialexec_main_20261227` 原始记录、只读请求数据库、响应缓存以及原生环境。CT 动作比较另需 `runs/socialexec_ct_compare_20261228` 中已保存的工作区和输入包。所有命令都使用已有回答，不读取模型密钥，也不会补发请求。

```powershell
# 真实执行冻结策略与冲突检查，只复用模型回答。需要本机 Docker。
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main verify --arm full --group all --workers 3
.venv/Scripts/python.exe -B -X utf8 -m socialrsi socialexec-main verify --arm scope --cases C025 C026 F003 F004 R003 R004 --workers 3

# 不启动 Docker。原生重放 CT 和 RHS，花火只检查回答摘要。
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261228.workspace_runtime.verify

# 包含上述 CT 和 RHS，再用本机 socialexec-hle:54e7959 隔离镜像重放全部花火。
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261228.workspace_runtime.verify --restore-hanabi

# 独立核对 CT 动作比较、权限与脚本指定的工具调用。
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261228.workspace_runtime.check_comparison
```

相关测试使用本机已有的隔离镜像。下面的环境开关仅用于当前 PowerShell 会话。

```powershell
$env:LOOP_DOCKER_TESTS = "1"
.venv/Scripts/python.exe -B -X utf8 -m pytest -q -p no:cacheprovider tests/social_tom/test_socialexec_main.py tests/social_tom/test_socialexec_expectation.py tests/social_tom/test_socialexec_options.py tests/test_runtime_harness.py tests/test_policy_file.py reports/SocialExec_20261228 reports/SocialExec_20261227/main/test_analyze.py
```

## 整局等价性

[verify.py](verify.py) 以重构前提交 `debd350` 对应的 `full` 记录为参照。下表列出原记录规模，便于检查覆盖率。

| 复核范围 | 整局 | 本席行动 | 需比对的请求消息 |
|---|---:|---:|---:|
| CT 与 RHS | 136 | 3,503 | 1,606 |
| 花火 | 72 | 2,597 | 994 |
| 三项合计 | 208 | 6,100 | 2,600 |

环境从原开局重新运行。每次本席行动都经过生产版 `decide`，环境提交它返回的动作，再由 `settle` 处理实际反馈。验证器只替换两种外部计算，分别是初始程序和冻结检查的已存输出，以及当时模型的原始回复。它不会把历史最终动作强塞给环境，也不会把保存的上一步记录注入后续历史。

每次请求先核对顺序、消息和回复摘要，免费线路按当时保存的请求体摘要核对。每手结算后逐字段核对记录，包括观察摘要、交还原因、授权与计数、动作来源、预测、计划、工具回执和反馈。最后核对整局记录、终局原因与得分。记录有差异、回执缺失或未用完都会导致核对失败。无 Docker 时，花火仅核对已存回答摘要，单列在 `answer_only`，不计入重放场次。

**验证边界**　这批整局记录中有 32 次 `Read`，没有修改程序。第一项核对重新执行了真实策略，第二项专门隔离控制流程。候选安装、延迟反馈和异常恢复另有构造测试。重放无法衡量新机制的得分收益。

## CT 动作比较

[check_comparison.py](check_comparison.py) 从保存的评价和预测还原动作比较结果，并核对当时的原生得分增益记录。主样本有 67 个可出手条件，补充样本有 16 个，两个样本有重叠。固定草稿条件下，`ordinary → hint` 只改变提示，`hint → computed` 只增加计算结果。

在主样本的 13 处分歧上，脚本指定同一项比较请求，分别经过默认配置和启用 `compare_actions` 的配置。默认配置应拒绝该操作，启用后只返回所请求的证据。合计 26 次会话的消息、回复和工具回执摘要应与 `debd350` 一致。该检查不能估计模型自发调用工具的频率或收益。
