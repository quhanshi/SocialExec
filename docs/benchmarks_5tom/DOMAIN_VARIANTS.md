# CT 与 Hanabi 可选领域证据

这些组件仅使用当前席位的规则、观察和公开历史。开启时，Domain Tools（D）与 SocialExec + Domain（SD）使用同一份预览和同一查询接口。模型仍自行判断对方行为并提交原生动作。Text 与通用 SocialExec 保持原有信息边界。旧版工具定义和预览默认值不变。

在 [R15 构造入口](../../src/socialrsi/agents/social_tom/__init__.py)设置 `control_revision=15` 并传入 [`review_options=ReviewOptions(...)`](../../src/socialrsi/agents/social_tom/review.py)。`ct_preview` 可取下表三种值，默认 `"nearest"`。`hanabi_evidence` 在 R15 中默认为 `True`，设为 `False` 即回到原版 Hanabi 工具且不展示首轮预览。单独比较领域组件时，请固定复核模式、跨轮反馈、模型和预算。

## CT 报价展示

[报价目录和预览](../../src/socialrsi/workspace/ct_offers.py)分开处理计价和候选筛选。`catalogue` 使用当前来价作为距离起点，开局无来价时使用自己的初始筹码。距离为各色筹码变化绝对值之和。报价的净收益假定对方下一手立即接受，扣除截至接受动作的谈判费用。预览仅突出这种条件下己方能获正收益的报价，完整目录仍保留其他提案。

| `ct_offers.preview(data, variant=...)` | 规则 |
|---|---|
| `"nearest"` | 默认展示距离最小的一层，最多 8 条 |
| `"small"` | 在最近一层之后补充己方所持筹码总数最少的正净收益方案，去重后最多共 8 条 |
| `"distance"` | 保留最近一层，再按距离追加与 `small` 同样多的报价 |

两种扩展在每个局面中展示相同条数，补充区的说明文字也相同。距离相同时按持筹向量的字典序排列。最近一层已满或最少持筹方案已全部出现时，两者都不追加。候选数相等不保证 token 数相等。审计数据中的 `variant` 只在两种新扩展中出现。旧的 `include_small=True` 保留历史说明文字，仅供复现原来的诊断。

预览顺序属于研究者设计的展示偏好。比较时应同时报告候选能见度、模型采纳、实际成交和整局净收益。真实接受、还价和退出只允许在决策后的评估侧读取。

## Hanabi 自手概率和搭档提示

开启增强后，使用 [`domain.HANABI_EVIDENCE_TOOL` 和 `domain.hanabi_evidence(parameters, args)`](../../src/socialrsi/workspace/domain.py)。首轮可用 `domain.hanabi_preview(parameters)` 返回简短的 `text` 和结构化结果。原版 `domain.query("hanabi", ...)` 的参数与返回字段保持原样。

### 自己的手牌

在余牌均匀无放回的假设下，联合考虑所有牌位的提示约束，计算各牌位的边缘概率。手牌索引从 0 开始。可继续传入 `slot`、`all_slots` 或假设自己收到的 `hint` 与 `touched`。下面三个结果都是按自己手牌位置排列的概率。

| 字段 | 所计事件 |
|---|---|
| `playable` | 打出该牌会成功 |
| `critical_discard` | 若弃掉该牌，将丢掉尚未打出的该颜色、该点数的最后一张 |
| `critical_misplay` | 打出该牌会失败，并且损失上述最后一张。这是两个事件同时发生的概率 |

关键牌口径与[原生环境的关键弃牌指标](../../src/socialrsi/adapters/benchmarks/hanabi/adapter.py#L41)一致。计算自己的未知牌时从牌池中扣除搭档手牌，但判断还剩几张时搭档持有的副本也要算入。该口径不额外判断较低点数是否已经无法完成。是否合法仍取决于原始 `legal_moves`。

### 给搭档提示

`{"hints":true}` 枚举当前合法的颜色或点数提示。`partner_playable` 记录本席位看见的搭档可打牌位，`partner_clue_playable` 记录单凭现有提示就能确定可打的牌位。每个合法提示列出以下变化。

- `hint` 为颜色或从 0 开始的点数字符串，`touched` 为该提示覆盖的所有搭档牌位。
- `changed` 为颜色或点数范围缩小的牌位，包含未被点中而排除某个选项的牌位。
- `new_playable` 为新增的确定可打牌位。提示后的所有可能颜色与点数组合都应满足当前烟花进度。

计算只使用直接提示约束。搭档还能看到本席位不知道的牌，可能利用出牌约定或其他线索。上述表格既不推测其私有观察，也不预测搭档下一步一定出哪张牌。

## 离线验证

从仓库根目录运行以下命令，无需模型请求。

```powershell
.venv/Scripts/python.exe -B -X utf8 -m pytest -q tests/social_tom/test_domain_variants.py tests/social_tom/test_domain_controls.py tests/social_tom/test_ct_offers.py
```

[新增测试](../../tests/social_tom/test_domain_variants.py)覆盖两种 CT 展示长度、重叠和空集，枚举小牌池的有序无放回抽取以核对三项概率，检查正、负提示以及不允许的参数。用脚本模拟答复，组合三个 CT 选项、两个 Hanabi 开关状态及四个方法，检查预览、查询证据和审计记录是否对等。

另在本地对历史开发样本做过一次离线复核。CT 的 102 个前缀中，默认共展示 284 条，两个扩展各展示 523 条且逐局等长。Hanabi 的 96 局开发轨迹包含 1,943 个可见局面。按旧版完整牌面分布复算了 9,715 个牌位的风险，按可见搭档牌和提示约束核对了 10,781 个合法提示的覆盖与范围变化。以上只检验计算和展示，不说明模型会采用这些信息或最终得分会提高。
