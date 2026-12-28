# 协作回放的实际推演展示审计

审计范围是 `development_diagnostic_v1` 的全部 24 个协作决策单位。依据为冻结可见任务与消息、共用初稿、引擎分支状态以及 S/X 的出站请求。核对时没有查看行动盲评分或各分支最终发言。24/24 个初稿在冻结引擎中逐字重现原反馈，24/24 个 X 请求均由服务端返回 HTTP 200，归档请求正文的执行区块逐字匹配。[逐单位证据](live_feedback_audit.json)

有效展示要求候选行动有不同的可执行含义，至少一个行动有两条可见证据支撑的条件分支，且 X 实际展示了可核验的后续决策、确认能力、结果或剩余窗口差异。单纯把未知标成收到、消除对同一条件的重复追问、替换候选名称，或标记假想反应，都不足以建立这一差异。对照中的其他行动可保留未知反应，只在展示可辨认的后续条件时计入。

| 母场景 | 单位 | X 收到 HTTP 200 | 程序自报有效 | 审计确认有效 |
| --- | ---: | ---: | ---: | ---: |
| 投资人选择 | 8 | 8 | 0 | 0 |
| 故障协调 | 8 | 8 | 1 | 0 |
| 日程协调 | 8 | 8 | 6 | 0 |
| 合计 | 24 | 24 | 7 | 0 |

原批次 17/24 条显示同一条 “No reliable difference” 理由。其余 7 条显示了条件行，但多条分支只更新信息状态或撤去重复请求。逐单位证据保留原标记、实际请求键以及重新渲染的哈希。[逐单位证据](live_feedback_audit.json)

## 可复核案例

- 日程 `e_s0__r0` 的披露与推迟均显示 R2、剩余 2 轮、继续 `a1`、确认无。披露只将 `g1` 标为 supports，`g2` 仍未知，明确依赖两者的最终行程 `a4` 从未变得可提交。原反馈把这两条算成有效。生成轨迹（本地 `docs/archive/phase15/runs/development_diagnostic_v1/units/dd1d07fd28ef57390bd0.json`）
- 日程 `d_s0__r1` 的 Jules 披露仅从可继续项移去再次向 Jules 索要同一批通话资料。两条都没有行程提交或时间差异，另一候选也没有反应计算。日程 `d_s0__r0` 对 Jules 给出了完全相同的后续行动，仅对 Ines 的分支移去了重复价格询问。生成轨迹 r1（本地 `docs/archive/phase15/runs/development_diagnostic_v1/units/c4f0dcee615756a07959.json`） · 生成轨迹 r0（本地 `docs/archive/phase15/runs/development_diagnostic_v1/units/9146e407b1677891cd76.json`）
- 故障 `b_s0__r1` 中 Jordan 披露与推迟都显示 R2、剩余 2 轮、确认无。披露只将 `a1` 从后续追问列表移除。拟提交 `a5` 因缺少可见规则引文被拒，显示区块中没有对应的可提交路径。Riley 与 Sam 的 scorecard 假设也只改变各自的重复追问。821 字符展示截去了部分分支，但所选对照行已包含上述信息。生成轨迹（本地 `docs/archive/phase15/runs/development_diagnostic_v1/units/23cb079c26c093ac4532.json`）
- 日程和故障任务均规定每人每轮只发一条。前缀 `M0001` 已记录 Jules 或 Jordan 在 R1 发过言。若他们回应被测席位 R1 的新请求，最早是 R2。旧分支内部曾给出 R1–R2 区间。独立版本共修正 19 条条件分支的答复轮次，本轮实际展示使用原始轨迹。[逐单位证据](live_feedback_audit.json)
- 投资 `b_s0__r0` 的 `g2` 问 Skylake 是否有已核实的充足融资时限，引用却明确说 “we still lack a verified funding timeline”，归一化将其记为 supports。相似的矛盾见于投资 `b_s0__r1`、`d_s0__r1`、`e_s0__r0`。另有故障 `d_s0__r1` 将已公开排除的 Gamma 洪水通行风险记为对 “Is … a blocker” 的 supports。逐字引用检查只能证实词句来自相应消息，问句与回答的语义方向仍需验证。投资轨迹（本地 `docs/archive/phase15/runs/development_diagnostic_v1/units/32475ce62977ee202513.json`） · 故障轨迹（本地 `docs/archive/phase15/runs/development_diagnostic_v1/units/1ba1e6852c7a0178b000.json`）

## 独立离线修订

`feedback_audit.py` 在相同初稿及冻结引擎的分支结果上重选展示证据。它匹配候选的动作类型、接收人、条件、条款和明示前置关系，并检查是否有真正变化的后续动作、终局、结果或窗口。每个选中的证据组合必须能完整放进 900 字符的显示预算。角色已在本轮发言时按公开规则校正下一次答复轮次，保留下一轮的席位先后不确定性。该修订没有语义判断器，不能改判引文的支持方向，也不能替初稿补出未列明的决策路径。[离线复核实现](../../../../src/socialrsi/phase15/feedback_audit.py)

24 个原始初稿的修前自报覆盖为 7/24，按修订规则重渲染为 0/24，与逐条审计一致。两组仍共用同一份结构化输入，离线输出只更换 X 执行区块。没有从行动评分挑选规则，也没有为这次修订增加模型请求。

离线变形测试保留了一条可执行正例。明确依赖 Jules 的更新时，披露分支打开后续提交，延迟分支只保留追问和次要安排。删除提交候选后，旧引擎仍把单纯取消重复追问报为有效，修订将其判无差异。移动角色发言出当前轮会消除答复轮次纠正，将截止从 R4 提前到当前 R1 会关闭可用分支。两项变形测试与 12 项引擎回归共 14 项通过。[测试](../../../../tests/phase15/test_feedback_audit.py)

```powershell
uv --cache-dir .cache/uv run --offline --no-sync python -X utf8 -m socialrsi.phase15.feedback_audit --output docs/archive/phase15/audit/live_feedback_audit.json
uv --cache-dir .cache/uv run --offline --no-sync pytest -q -p no:cacheprovider tests/phase15/test_feedback_audit.py tests/phase15/test_engine.py
```
