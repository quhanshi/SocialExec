# CI 单步配对实验

**模型在看到工具时就会改变提问，还是在拿到计算结果后才改变行动？** [历史轨迹](../../../docs/reports/SocialExec_mechanism_audit.md)中，一些关键问题在首次工具调用前已经问出。本轮分开检查两种可能同时存在的影响。[67 条均已完成，查看逐对分析](../../../docs/reports/CI_decision_replay67.md)。

| 比较 | 纳入条件 | 唯一改变的输入 | 首先看什么 |
|---|---|---|---|
| 工具可见性，57 次 | 信息分享与获取维度全部 19 个聊天场景，各用种子 0 | 固定 Skill 提示和历史。skill 无工具，notes 有私有文件工具，exec 再加 Python | 首次响应直接提出具体核实请求，还是先请求工具？主比较为 exec 与 notes |
| 计算反馈，10 次 | 旧八组实验中首轮第一个工具就是 Python 且成功返回非空输出的 5 个开场，涉及 3 个场景 | 同一程序作为私有草稿附在末条输入，code_only 隐去输出，code_output 显示当时的标准输出 | 新证据是否纠正了行动，或使原本合理的行动变差？ |

## 运行

在仓库根目录操作。需保留本地 CI 题库和 `runs/baselines_external_methods/formal_chat_8arms_v22` 的结果、私有轨迹及事件文件。沿用历史开场，校验计算样本的开场哈希。模型统一为 `deepseek-v4.1-flash-1214`，推理强度 low，单次上限 8192 tokens。固定打乱顺序，每个条件一次响应。无需 Docker，不执行旧代码或新工具请求，不向队友发送消息，不调用裁判。

```powershell
uv run --no-sync python -X utf8 -m socialrsi decision-replay preview
uv run --no-sync python -X utf8 -m socialrsi decision-replay run --max-balance-drop 1
uv run --no-sync python -X utf8 -m socialrsi decision-replay summary
```

仅 `run` 调用付费接口。1 是示例余额降幅阈值，按账户单位计，达到阈值停止接收新任务；在途请求与延迟扣款可能超出阈值。沿用同一运行编号可续跑。默认目录为 `runs/decision_replay/ci_decisions67_1214_v1/`。

## 断流与速度计

若出现 `StreamInterruptedError`，用上面的原命令续跑，保持同一运行编号和流式设置。程序按成功的记录键跳过已完成项。失败行留在日志中，不能用文件行数判断完成数。汇总以 `completed` 和 `expected` 为准。

已接收的流可能产生费用，默认不会自动重发。若接受重复计费风险，可在 PowerShell 中为本次运行临时打开重试。仅当异步请求已收到 HTTP 200、随后连接异常且没有返回用量时，允许一次额外的断线重发。重发前重新检查预算，丢弃残缺内容，保留两次请求的账目。正常结束但缺少结束标记的响应仍记为失败。

```powershell
$previous = $env:SOCIALEXEC_RETRY_STREAM_DISCONNECT
try {
    $env:SOCIALEXEC_RETRY_STREAM_DISCONNECT = '1'
    uv run --no-sync python -X utf8 -m socialrsi decision-replay run --max-balance-drop 1
} finally {
    $env:SOCIALEXEC_RETRY_STREAM_DISCONNECT = $previous
}
```

速度计 `avg/req 30s` 取近 30 秒内成功完成且有用量和时长的请求，以输出 token 总数除以请求耗时之和，包含首字等待。首个有效请求完成后才有读数。并发总吞吐量另看图表的 `total`。

## 如何判读

1. 先核对完成数 67。查看 `first_actions` 和 `paired_actions`，保留工具请求、截断和空响应在分母中。请求工具只表示推迟发言。不能只比较选择直接发言的两组。
2. 完整汇总会重建 `messages.json`。先按匿名 ID 另存标注，结合对应开场判断发言是否明确点出尚缺的变量，并请队友提供或核实它。泛泛邀请补充信息不计。计算样本另标关键结论正确、错误或证据不足，并记下理由。工具请求及截断没有可供评价的最终发言。
3. 标注冻结后，用 `review_key.json` 对回原始记录键。按开场列出新增和丢失的具体追问、纠正和误改。五个计算样本逐对复核，标明重复场景。旧模型自主选择的程序只能用于检验给定输出的作用，不能据此推断新模型主动计算的频率。
4. 若出现方向一致的具体改进，用新种子复核，再接回完整对话，跟踪回应、行动及团队成绩。若只改变工具请求率，先检查工具返回后的首条发言。小样本单步结果不能解释历史版本的胜率差异。
