# 固定接口文档的离线核验

修订号 13 适用于 CT、RHS。构造 `build_social_tom_agent(..., control_revision=13)` 时，两个可编程组读取[同一份 Markdown](../../../src/socialrsi/workspace/shell_lib/reference.md)，按任务和是否开放领域工具选择章节。系统消息只保留一份说明，替换旧版接口提示。局面、脚本状态和上轮反馈继续放在座位消息中。文档没有对手身份、预测概率或行动答案。修订号 12 和原默认入口保持不变。

用 [P55](../p55/README.md) 已完成的 43 手重建首问。CT 11 手、RHS 32 手的用户消息、可用工具和原动作的环境结算均与存档一致。Text 与 Domain Tools 的系统消息也相同。7 次自动比较复用了已记录的结果。未运行历史模型代码，未调用模型重新决策。

## 调用次数不变时的额外输入

| 任务和组别 | 手数 | 单份文档字符 | 携带文档的请求 | 相比原版估算新增输入 token |
|---|---:|---:|---:|---:|
| CT · SocialExec | 2 | 1,858 | 8 | 2,808 |
| CT · SocialExec + Domain | 3 | 2,105 | 13 | 5,499 |
| RHS · SocialExec | 8 | 1,552 | 25 | 8,760 |
| RHS · SocialExec + Domain | 8 | 1,693 | 19 | 8,183 |
| 合计 | 21 | — | 65 | 25,250 |

[逐手核算](prompts.csv)沿用项目的粗估方法，将系统提示序列化后的 UTF-8 字节数除以 3 向上取整，再求两版之差。首问合计增加约 8,498 token。工具调用后的无状态请求也要携带系统前缀，另增加约 16,752 token。另有 1 次格式修复只使用原生系统消息。估算没有扣除缓存命中，不能据此计算账单。

原先 30 次普通回执里，[12 次带有查源码或接口的命令标记](../p55/previews.csv)，集中在 6 手。另 15 手也会增加约 15,056 输入 token。命令可能同时在做计算，不能把整次调用都算作可节省的成本。下一步可用相同局面配对比较查接口次数、有效比较表、总请求数、未缓存输入、实际费用和原生得分。

## 本地复核

在仓库根目录运行。前两条分别查看 RHS 实际收到的文档、用公开表格检查统计。第三条重建首问，需要本机 P55 存档和对应基准依赖。

```powershell
.venv/Scripts/python.exe -B -X utf8 -c "from socialrsi.workspace.reference import render; print(render('rhs', domain=False))"
.venv/Scripts/python.exe -B -X utf8 -m pytest -q reports/SocialExec_20261220/reference
.venv/Scripts/python.exe -B -X utf8 -m reports.SocialExec_20261220.reference.verify
```

[离线复核脚本](verify.py) · [逐手统计测试](test_reference_accounting.py) · [注入和沙箱示例测试](../../../tests/social_tom/test_workspace_reference.py)
