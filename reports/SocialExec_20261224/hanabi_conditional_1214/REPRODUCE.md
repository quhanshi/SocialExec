# 条件执行实验的离线复核

本目录保存了阅读报告和复算所需的材料。双击 [index.html](index.html) 可离线翻看牌局与动作，无须启动服务。所有金额均为美元。CSV 使用带 BOM 的 UTF-8。

## 一条命令检查结果

从 SocialRSI 仓库根目录运行。若用压缩包，将第一行改成实际解压目录。项目环境需能编译或复用 Hanabi Learning Environment（HLE）。使用 Python 正常模式，让所有断言生效。

```powershell
$study = (Resolve-Path 'reports/SocialExec_20261224/hanabi_conditional_1214').Path
$cache = Join-Path ([IO.Path]::GetTempPath()) 'socialexec-hanabi-ce'
& .venv/Scripts/python.exe -B -X utf8 (Join-Path $study 'verify_bundle.py') $cache
```

[验证脚本](verify_bundle.py)只使用模型返回的结构化答复和本地 HLE。它从归档的路由源码中解析模型名与接口地址两个常量，不加载服务商模块，不读取密钥，也不向模型发请求。与仓库当前版本不一致时，优先对照 [protocol.json](protocol.json) 的源文件摘要，检查 `src/socialrsi/experiments/hanabi_gap` 中的 `design.py`、`protocol.py`、`hle.py` 和 `replay.cpp.inc`。代码依赖现有 SocialRSI 工程和底层 HLE，压缩包不含完整游戏引擎。

复核时先验证 [所有文件的 SHA-256](proof.csv)，再还原起点、提示和每轮决策的模型输入，匹配 578 个请求摘要。根据重新生成的牌局视图执行模型条件程序，核对 64 份完整记录和 128 条路径。分别复计算分、对照、费用、逐条回放和摘要文件。账户差额核对基于已经记录的变动，不会在线查账。文件摘要只能检查归档内一致性。

## 怎样读一条路径

1. [起点表](starts.csv) 的 `B06-o-t-3` 表示第 6 副牌，先前优先较旧端，初始 0 个提示标记，最多等待 3 手。第二段 `n` 表示较新端，第三段 `o` 表示初始 3 个提示标记。`prefix` 才是实际经过的本席动作数。每种初判输入在两个等待上限下重复使用，独立采样，模型看不到编号和等待上限。
2. [模型选择](choices.jsonl) 保留初判、本人写的条件规则、各中间动作、两条后续的程序回执和模型动作。`branches[0]` 对应维持，`branches[1]` 对应转向。发送顺序由初始可见输入摘要决定，分叉后复制同一份先前上下文。一路回答不会进入另一路。
3. [逐路径表](paths.csv) 中 `stay` 和 `shift` 分别对应维持和转向，`early` 表示危险牌在窗口之前已受提示。`rule` 为程序回执给出的动作，`draft` 为看过回执的草稿，`free` 为自由复核终稿，`conditional` 为条件执行。`saved` 认定实际保住，`loss` 表示可达分数上限下降，`points` 记录本席动作和搭档下一手期间的即时加分，`reply` 是搭档的真实回应。不存在规则动作时留空。
4. [可见牌局与动作](windows.jsonl) 中 `receipt_ids` 指向 [请求回执表](receipts.csv) 里的草稿和复核请求编号。按 `c` 和 `sig` 可对应到 [模型结构化回答](answers.jsonl) 的 `case` 和 `sig`。全程不保存到本包的内容包括原始请求体、认证头、密钥、账户余额与模型内部推理。
5. 槽位从 0 开始，较早入手的牌排在前面。数组牌面 `["R",2]` 是红 3，原生点数动作同样从 0 开始。`color:R` 表示提示红色，`rank:2` 表示提示点数 3，`play:0` 表示打出自己的第 0 槽。界面中的牌面点数从 1 开始。

## 触发、执行与评分

[实验脚本](experiment.py)限制模型自己写的条件语言。`after_discard` 是登记后预期搭档弃掉的原始槽位，`protect` 是拟保护的原槽位，`hints` 是模型接受的提示顺序，`commit` 表示是否授权。模型可以拒绝或仅给建议。解释器只在对应事件后本席第一次行动时检查身份、既有提示和当前合法提示。找不到匹配规则时沿用复核结果。可见状态不带真实危险目标，解释器不会偷偷纠正目标，也不执行任意模型源码。

- [事前方案](plan.md)、[预定计分](measure.py)和[主结果](scores.json)给出主要读数。`per_start` 的成功要求同一候选策略在两路均实际救牌。`per_branch` 逐路径计分。`by_deck` 先在每副牌内取配对差平均，再对 8 副牌等权平均。随机种子 20261224，重采样 20,000 次。`old_hint_shift` 限双方目标此前都未收到提示且新目标待救的转向路径。
- [分歧](effects.csv)、[程序、草稿、终稿分格](trace_cells.csv)、[不同子集](subsets.csv)和[附加结果](extra.json)由 [breakdown.py](breakdown.py) 生成。不同动作只在保护后果不同时计成败差异。`has_dated_spelling` 以整个起点为单位排查带日期型号名的回执。
- [初判及计划](chain.csv)、[逐条授权核对](policy_checks.csv)与[阶段汇总](stages.json)来自 [evidence.py](evidence.py)。`stay_plan` 和 `shift_plan` 需要模型登记对应信号、授权、选对目标并列出至少一个有效提示。`full` 再要求三项初判全对。`original_plan` 仅要求初判和维持分支登记正确，排除已经提示原目标或当前目标的路径。`draft_on_trigger` 在触发处用草稿，其他处沿用自由复核。
- [检查结果](inspection.json)和回放材料由 [inspection.py](inspection.py) 生成。`safe_now` 取该槽所有可见颜色和点数可能性的笛卡尔积，只有每种组合均能成功出牌时才纳入。这个充分条件没有使用暗牌。`regret` 表示规则和草稿都能救、终稿失救。`draft_error` 要求草稿已失救且复核未改回。`both_miss` 要求实际触发的程序和终稿都没救成。`released` 表示未触发且未提前救牌。
- 保存的回执有两种型号字段写法。`metering.json` 中 `estimated` 和 `receipts.csv` 中 `est_drop` 是采集阶段统一按 1.06 计算的预估。最终以 [账单核对](billing_check.json) 的 `wallet_difference` 为准。[核对脚本](reconcile.py) 按 `completion_order` 逐笔计算两种返回名的合计，与记录的账户差额核对。`peak_guard` 包括在途预留，不能当成消费。

本目录已封存。`CLOSED` 阻止采集器再次发起实验。供审查的计费与采集代码引用原项目的本地网关，归档没有可用于继续付费的账本。完整离线复算只需上面的验证命令。
