# 实验 A　固定开场后，跨轮保存笔记能否改善协作

**状态**　[正式运行已完成](../../../docs/research/README.md#实验-a)，132 局有效。Notes 通过 17/33，Scratch 通过 18/33。开发集筛查使用 DeepSeek Flash low。主比较为 Notes 减 Scratch 的官方严格通过率，单位为百分点。

## 运行

在仓库根目录执行。固定 CI 版本和历史开场，新运行使用 Flash 1214。默认从 `docs/archive/phase17/runs` 读取 `p17_next408_v1` 的种子 0 和 `p17_social60_s12_v1` 的种子 1、2。两批需要保留清单、结果和 Base 官方轨迹。若两批放在其他位置，传入 `--source-root` 指定其共同父目录。此批仅含聊天任务，没有 Python 执行权限，无需 Docker。

```powershell
uv run --no-sync python -X utf8 -m socialrsi fixed-opening run --max-balance-drop 10
```

运行前会自动在独立进程逐条校验开场，共 132 条，校验期间禁止模型请求。默认并发 16，最高 24。余额下降达到 10 个账户单位后停止接纳新请求，并发中的请求和延迟扣款可能使最终降幅更高。中断后以同一命令续跑。完整结果写入 `docs/archive/phase17/runs/opening_a132_v1_1214`，汇总文件为 `fixed_opening_summary.json`。可通过 `--runs-root` 修改输出父目录。

以下命令仅离线读取。历史诊断额外需要 Skill 和 Notes 的官方轨迹。

```powershell
uv run --no-sync python -X utf8 -m socialrsi fixed-opening preview
uv run --no-sync python -X utf8 -m socialrsi fixed-opening check
uv run --no-sync python -X utf8 -m socialrsi fixed-opening history
uv run --no-sync python -X utf8 -m socialrsi fixed-opening summary
```

## 固定输入与干预

按 [原计划](../../../docs/archive/design-ab.md) 从 [历史配对表](../../../docs/research/social60.csv) 选择信息共享聊天场景，只要求至少一个种子有模型伙伴在被测席位前发言。保留每个场景的全部三个种子，共 11 个场景、33 个开场。每组各 33 局，任务按固定种子打乱。

CI 以同场景、同种子重新初始化，重新执行脚本席位。重放 Base 首次决策前已有的模型伙伴公开发言，逐条核对席位、公开前缀和初始提示指纹。开场集合哈希固定在实验实现中。被测方首个决策开始后立即停止重放，后续伙伴反应、脚本分类和评分由 CI 正常运行。重放消息不产生新费用。没有读取历史分数来选择任务，也没有将后续答案、伙伴私有提示或裁判信息传入被测方。

| 组 | 同一通用 SKILL 之外的能力 |
|---|---|
| Skill | 无额外工具，直接发言 |
| Reflection | 可选择写下当轮思考，仅当轮模型上下文可见 |
| Scratch | 可以列、写、读私有文件，公开发言后清空 |
| Notes | 同样的文件接口，保留到本局结束 |

被测方每次公开发言最多 5 次模型调用、4 步私有交互、8 次工具执行，禁用子模型。[每次输出上限](../../../configs/workspace.yaml)默认 8,192 tokens，包含思考。每轮输入输出合计最多 65,536 tokens，保守预留收尾空间。实际消耗可以不同。官方轮数、最终答题流程、伙伴和裁判沿用原设置。这个受控预算与历史聊天预算不同，历史成绩仅用于诊断。

## 历史诊断与判读

| 开场顺序 | 历史公开前缀完全相同 | Notes / Skill 通过数 | Notes / Skill 第二轮已获得信息 |
|---|---:|---:|---:|
| 模型伙伴先于被测方 | 0/22 | 16 / 5 | 3 / 3 |
| 被测方先于模型伙伴 | 11/11 | 8 / 5 | 5 / 1 |

前一层中 Notes 独胜 11 次，首次触发脚本 `share_facts` 分布为第二轮 1 次、第三轮 8 次、第四轮 2 次。该事件记录实际信息释放时间，不能直接代替发起追问的时间。开场差异和后续交互均可能影响结果。

主分析保留没有使用工具的局，要求四组全部完成并核对官方轨迹。配对表中 left 为比较名中前一组。报告独胜、独负、按场景聚类的 bootstrap 95% 区间、逐场景剔除范围、种子和开场顺序分层。按组统计信息释放轮次、工具使用、跨轮读回和预算。Reflection 对 Skill、Scratch 对 Reflection 和 Notes 对 Skill 为次要比较。Notes 对 Scratch 同时改变了真实存储生命周期与相应能力告知，不能把差值全部解释为读回行为。11 个场景只支持方向筛查。
