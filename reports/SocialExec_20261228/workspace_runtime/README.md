# 工作区决策循环的离线核对

[设计稿](../../../docs/SocialExec_工作区运行时设计.md)提出把授权、交还与复核移入工作区。[loop.py](loop.py) 是这部分的可执行示例，只依赖 Python 标准库。它接收一手的策略接口和一个 `invoke` 函数。模型判断和提交前复核分别用 `Decision` 和 `Review` 表示，示例只实现即时二元反馈。没有改动正式运行入口。

## 原有整局记录

[verify.py](verify.py) 读取 `runs/socialexec_main_20261227` 的 `full` 记录、只读请求数据库和本地响应缓存。它按时间顺序重算交还、动作来源、授权、计数与计划状态，逐项核对草稿、最终动作、预测和提交反馈。原控制器只提供会话与输入构造等既有实现，交还判断与计数独立执行。消息或回答的摘要不符、回执缺失或未用完都会使检查失败。

| 核对项 | 本机结果 |
|---|---:|
| 整局数 / 本方行动数 | 208 / 6,100 |
| 全程无模型请求的行动 | 3,645 |
| 常规决策会话 / 其中由授权状态交还 | 2,455 / 604 |
| 提交前复核 / 其中改变草稿 | 38 / 36 |
| 计划信号 / 读文件操作 | 15 / 32 |
| 核对过的请求消息 / 全部请求 | 2,600 / 2,600 |

一次会话可能包含读文件或格式修复。一手也可以同时有决策和复核。604 次交还排除了首次和本来就由模型负责的机会，计划信号可与其他原因重合。

默认命令核对全部回答及其中 2,537 份请求的消息。另有 6 局花火的免费线路缓存只保存请求摘要，缺少原始观察。加 `--restore-hanabi` 后，利用本机已有的 `socialexec-hle:54e7959` 隔离镜像按历史动作还原观察，核对观察摘要、反馈和终局分数，补齐余下 63 份消息。没有重新采样模型。

**证据范围。** 检查给定历史策略建议、冻结检查结果、改选后的程序预测、既有回合记录和回答时的控制行为。原轨迹未改动策略，使用的操作只有 `Read`。这里没有重新生成策略、验证新版本对未走分支的选择，或估计开放运行时源码的收益。

## 最新 CT 动作比较

[check_comparison.py](check_comparison.py) 读取 `runs/socialexec_ct_compare_20261228` 下的工作区、固定输入包和 `checks.json`。它从已保存的评价与预测重组比较证据，核对已存原生增益校验记录。对三个固定草稿条件，检查 `ordinary → hint` 只改比较提示，`hint → computed` 只增加比较证据。追加评价函数之前的策略源码与原自测保持不变。

| 输入集 | 决策点 | 原建议与草稿不同 | 去重后动作数 |
|---|---:|---:|---:|
| 主样本 `primary` | 67 | 13 | 80 |
| 已筛选补充样本 `scope` | 16 | 16 | 32 |

补充样本和主样本有重叠。主样本的 13 个分歧点还分别经过原控制器与示例循环，两个实现复用同一决策会话协议。首份输入没有旧草稿和比较结果，脚本请求比较后，`full` 返回拒绝，`compare_actions` 只返回所请求的证据。逐份核对请求、回复、工具回执摘要和最终选择、预测、后续授权。检查中固定无冲突，使用已存计算结果，未运行新的候选评价或读取在线试验的回答。**主动调用由脚本指定，不能据此估计模型采用率或收益。**

## 复现

在仓库根目录运行。前两项回放和 CT 核对依赖本机已有的 `runs/` 数据。独立的 [test_loop.py](test_loop.py) 无需历史记录，覆盖同动作不同授权、原因合并、修订后刷新、复核改选、失准中断与失败。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261228.workspace_runtime.verify
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261228.workspace_runtime.verify --restore-hanabi
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261228.workspace_runtime.check_comparison
.venv/Scripts/python.exe -B -X utf8 -m pytest -q -p no:cacheprovider reports/SocialExec_20261228/workspace_runtime/test_loop.py reports/SocialExec_20261228/ct_compare/test_compare.py tests/social_tom/test_socialexec_main.py
```

最后一条命令在本机通过 72 项测试，含原控制器的隔离执行、修订、旁路、延迟反馈和动作比较。原控制器的测试覆盖现有实现，示例未实现这些功能的完整迁移。所有命令均无付费请求。

核对依据为 2026 年 12 月 28 日工作树。为方便辨别并行修订，记录关键文件的 SHA-256 前 12 位。

| 文件 | 摘要 |
|---|---|
| [controller.py](../../../src/socialrsi/experiments/socialexec_main/controller.py) | `27603e7c83f4` |
| [revision.py](../../../src/socialrsi/experiments/socialexec_main/revision.py) | `101cdf522df4` |
| [action_comparison.py](../../../src/socialrsi/experiments/socialexec_main/action_comparison.py) | `4fc0d89fda21` |
| [decide.py](../ct_compare/decide.py) | `0826d0d4b6be` |
| [uptake.py](../ct_compare/uptake.py) | `5c2789e95b23` |
