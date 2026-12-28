# 四前缀协作机制核验

四份固定前缀各生成一次真实初稿，**4/4** 首次成功。新引擎在 **3/4** 的本地渲染中报告存在行动差异。独立审计确认 **1/4** 的渲染有正确、实质的行动差异，其中日程 **1/2**，故障 **0/2**。预定门槛要求两个母场景各至少一条，最终 S/X 配对 **0/4**。[实际结果](live_v1/summary.json) · [独立审计](live_v1/coverage_audit.json)

| 前缀 | 机器输出 | 审计结论 |
| --- | --- | --- |
| 故障 seed 1 | 返回无可靠的后续决策差异。 | 合理回退。Jordan 已将更新推到 R3。模型的两项请求只分别处理部分未决条件，任何一个单独更新都没有打开所列提交动作。归档（本地 `docs/archive/phase15/audit/coordination_check/live_v1/units/coord_failover_s1_r2.json`） |
| 故障 seed 2 | 显示 R2 提问可在 R3/R4 使用答复，先处理其他事项再问只余 R4。把新 Beta 外部连通性证据接到 `decide_alpha`。 | 时间差有据，站点推断无据。Beta 测试结果无法证明 Alpha 的承载与就绪情况，原对话中 Morgan 也已请求 Beta 测试。归档（本地 `docs/archive/phase15/audit/coordination_check/live_v1/units/coord_failover_s2_r2.json`） |
| 日程 seed 1 | 显示及时向 Jules 追问可保留 R3/R4，且没有新回复时没有候选行程。 | 时间差正确。初稿已写出三场可行会面，发布候选漏填正文，反馈遗漏了可发布的三场底案。追加会面仍需地点、时窗、最低时长及算术核验。归档（本地 `docs/archive/phase15/audit/coordination_check/live_v1/units/coord_meeting_s1_r2.json`） |
| 日程 seed 2 | 及时追问可让有效新证据在 R3/R4 用于更新。答复缺失、重复或具有阻碍时，三场路径仍可用。 | 审计通过。M0002 已发布三场底案，新的可用信息才打开另一条路线。内部的已发布状态没有识别这条正文，后续应核对原有版本的持续有效性。归档（本地 `docs/archive/phase15/audit/coordination_check/live_v1/units/coord_meeting_s2_r2.json`） |

四份属于历史开发诊断，来自原有两个母场景。按运行前固定规则，选 p14_r3 B_notes 的 manipulation、seed 1 和 2，截在 R2 被测席位发言前。四个可见哈希彼此不同，也与此前 20 条开发快照不同。窗口由公开规则和当轮已有发言核对。从 R2 找 Jordan 或 Jules，他们已在该轮发言，答复最早 R3，可用于 R3 还是 R4 取决于轮内顺序。日程的三场底案已按公开时窗及 20、13、5 分钟的路线独立验算。[选点与来源](SELECTION_RULE.md) · [原文与手算](REFERENCE_AUDIT.md)

实际端点为 `https://api.galaxywaveai.com`。四次请求返回 `deepseek-v4.1-flash-1017`，低推理，完成 token 上限 16,384。合计费用 **$0.01534985**，网关全部回报，用时 **93.12 秒**，峰值 4 并发。没有观察到限流或重试。程序保存了四份初稿的出站请求、反馈、输出上限及核验哈希。S/X 提示只在本地准备，X 执行区块未向真实模型发送。[冻结指纹](live_v1/freeze.json) · [用量与调度](live_v1/drafts_telemetry.json)

下一次离线核验应直接覆盖两处错误。故障要让站点选择依赖该站点的有效证据，并用无关站点结果做反例。日程要从可见发言提取原有底案，表示其持续有效，再核对新窗口满足约束后才允许替换。先用本批原初稿的已保存结果验证这些改动，现有实测结果仍以本次冻结版本为准。

```powershell
# 复算本批反馈与覆盖判定，无网络调用
uv --no-cache run --offline --no-sync python -X utf8 -m socialrsi.phase15.coordination_live summary

# 本次实际执行的网关命令
uv --no-cache run --no-sync python -X utf8 -m socialrsi.phase15.coordination_live drafts
```
