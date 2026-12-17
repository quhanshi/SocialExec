# 关键信息提前公开后，Exec 的终答优势还剩多少？

2026-12-16，CI 机制实验。沿用已研究的 19 个信息获取聊天场景，固定每个场景的 3 个开场，四种方法各有两种条件，共 456 局。模型及队友使用 Flash 1214，推理档位 low，被测互动请求上限由 `configs/workspace.yaml` 读取。仅更换被测席位的策略与工具。

- **原始分散条件**保持 CI manipulation 脚本，队友按对话决定是否披露。
- **提前公开条件**在冻结开场回放完、被测席位第一次行动前，向公共频道追加一次脚本队友的 `record.private_facts[seat]` 原文。空频道用事件替代空白占位。其他席位的私有记录不变。事件不包含答案键、分类标准或评语。此后的模型队友及终答看到更新后的频道，脚本队友仍按原规则行动，可能再次披露或坚持原立场。

**主指标**为官方 checker 的被测席位终答正确性，按场景先平均三个种子，再等权汇总。主比较为（分散下 Exec 减 Base）减去（提前公开下 Exec 减 Base）。正值表示提前公开后差距缩小。按场景整体重采样求 95% 区间，配对符号翻转求双侧 p。其余对照为探索性分析。仅分散条件报告原生严格通过率，追加事件不代替脚本的披露标志。

同时检查两种条件是否存在天花板、触发锁定、空回复或截断。新事件还会改变上下文长度、信息显著性和后续发言，所以即使差距缩小，也不能精确估计信息获取的因果贡献比例。

先跑回文题和疏散中心种子 0 共 16 局，检查八种组合、开场一致性、事件位置和终答可解析性。协议不变时计入总样本，其余 440 局按开场分块随机交错执行。启动前用 `preview` 比较各配对首请求。生成命令中的余额降幅阈值用于停止新请求，实际扣费可能因在途请求与延迟入账超过阈值。

```powershell
uv run --no-sync python -X utf8 scripts/ci_information.py preview
uv run --no-sync python -X utf8 scripts/ci_information.py run --stage pilot --max-balance-drop 1
uv run --no-sync python -X utf8 scripts/ci_information.py run --stage main --max-balance-drop 5.5
```

实际主批提交了 343 局后，先等在途对局完成，再沿用同一冻结清单和账户余额基准续跑。剩余 97 局含一次流中断。为避免 1800 万累计 token 限额在一局中途阻断请求，续跑时将其调至 2300 万。单次生成、单个回合与美元阈值均不变。若从头运行主批，可直接使用以下命令替代上面的主批命令。

```powershell
uv run --no-sync python -X utf8 -c "from scripts.ci_information import ci, plan, RUNS; print(ci.execute(plan('main'), run_id='ci_info_main_1214_v1', runs_root=RUNS, fixed_openings=True, max_balance_drop=5.5, max_tokens=23000000, concurrency=24, max_concurrency=40))"
```

本地原始轨迹放在 `runs/ci_information/` 下。使用 `uv run --no-sync python -X utf8 scripts/analyze_ci_information.py --export` 核对两个清单、公开记录与终答，导出逐局表。省略 `--export` 可从仓库内的表格离线复算。使用 `--history` 可复算旧批的[披露与终答对照](../../../docs/reports/CI_information_history.md)。
