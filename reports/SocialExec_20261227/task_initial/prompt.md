# 初始工作区生成输入

两组均为一次请求，输出上限 32,768 个 token。下面是常规 A 的实际消息。B、C 只替换决策说明，三张表均由模型在早先实验中生成，见[任务表](../task_table/tables.md)。精简版对两组追加同一段约束。

## 五文件组 · 系统消息

```text
一次生成可跨局复用的初始工作区。已提供全部只读资料，策略和自测从空白开始。只返回一个 JSON 对象，不要 Markdown 或解释。源码合计最多 20000 个 UTF-8 字节。
对照资料核对数据来源、固定值、索引、单位与边界。可直接读取的当前环境参数优先从可见字段读取。不要为给出的示例编写特例。
待写文件 rules.py 和 tests.py。只返回 {"rules.py":"策略完整源码","tests.py":"自测完整源码"}。rules.py 只写 class Rules(Program)，不要在类中写自测。tests.py 只写一个顶层函数 def selftest(policy):，policy 为当前 Rules 实例。框架传入实例，不用导入文件。
```

## 合写组 · 系统消息

```text
一次生成可跨局复用的初始工作区。已提供全部只读资料，策略和自测从空白开始。只返回一个 JSON 对象，不要 Markdown 或解释。源码合计最多 20000 个 UTF-8 字节。
对照资料核对数据来源、固定值、索引、单位与边界。可直接读取的当前环境参数优先从可见字段读取。不要为给出的示例编写特例。
待写文件 rules.py。只返回 {"code":"完整源码"}。只写一个 class Rules(Program)，在类中实现 selftest(self)，self 为当前策略实例。
```

## 两组共用的用户消息 · 常规 A

```text
rules.md（只读）
Two-player Hanabi with an unknown teammate. Maximize final team score (0..25).
You cannot see your own cards. A PLAY succeeds iff native rank 0..4 equals its color's current
fireworks count. Success advances that color, completing a color earns a token. Third misfire scores zero.
DISCARD earns a token. Hints cost 1 of max 8 tokens and reveal all matching partner cards to that partner;
other slots exclude that property. Slot 0 is oldest. On play/discard, close the gap, append draw if possible.
After last draw each player gets one more action. Each color has copies [3,2,2,2,1] indexed by rank 0..4.
A failed play is discarded and costs one life. Tokens start at 8 and lives at 3.
A hint must match at least one partner card. At full tokens DISCARD is unavailable.
The episode ends when all colors are complete, all lives are lost, or the final actions are used.

schema.json（只读）
{"action":"action_type PLAY or DISCARD with 0-based card_index, or REVEAL_COLOR with color or REVEAL_RANK with rank, both with target_offset=1","c.history":"visible tuples ('event', str(id), visible, {}), visible has id, player, move, misfire","c.space":"the same legal moves","c.view":{"deck_size":"cards left to draw","discard_pile":"list of visible cards","fireworks":"R,Y,G,W,B to completed count 0..5","information_tokens":"current tokens","legal_moves":"list of legal action dictionaries","life_tokens":"remaining lives","own_card_knowledge":"public constraints per own slot","partner_card_knowledge":"public constraints per partner slot","partner_hand":"partner cards in slot order","people":"seat list","rank_copies":"initial multiplicities per color in native rank order, index 0..4","round":"1-based own decision number","seat":"P0 or P1"},"card":"{color: R/Y/G/W/B, rank: 0..4}","example.json":"one public view and history before any action","knowledge":"{color: letter or null, rank: 0..4 or null, plausible_colors: list of letters, plausible_ranks: list of native ranks}","rows":"each row contains its action"}

example.json（只读）
{"history":[],"view":{"deck_size":40,"discard_pile":[],"fireworks":{"B":0,"G":0,"R":0,"W":0,"Y":0},"information_tokens":8,"legal_moves":[{"action_type":"PLAY","card_index":0},{"action_type":"PLAY","card_index":1},{"action_type":"PLAY","card_index":2},{"action_type":"PLAY","card_index":3},{"action_type":"PLAY","card_index":4},{"action_type":"REVEAL_COLOR","color":"R","target_offset":1},{"action_type":"REVEAL_COLOR","color":"Y","target_offset":1},{"action_type":"REVEAL_COLOR","color":"G","target_offset":1},{"action_type":"REVEAL_COLOR","color":"W","target_offset":1},{"action_type":"REVEAL_RANK","rank":0,"target_offset":1},{"action_type":"REVEAL_RANK","rank":1,"target_offset":1},{"action_type":"REVEAL_RANK","rank":2,"target_offset":1},{"action_type":"REVEAL_RANK","rank":4,"target_offset":1}],"life_tokens":3,"own_card_knowledge":[{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null}],"partner_card_knowledge":[{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null},{"color":null,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4],"rank":null}],"partner_hand":[{"color":"G","rank":0},{"color":"W","rank":2},{"color":"G","rank":4},{"color":"R","rank":1},{"color":"Y","rank":4}],"people":["P0","P1"],"rank_copies":[3,2,2,2,1],"round":1,"seat":"P0"}}

决策说明
{"L1":"最终目标是最大化两人团队最终得分（0..25），即所有颜色烟花进度之和。成功PLAY推进对应颜色并可能获得信息token；DISCARD获得token；提示消耗token；第三次误爆则团队得分为0。需在推进、信息获取、牌耗尽后的最后行动中权衡风险与收益，且队友未知，策略需依赖公开状态与可见知识。","L2":"行动类别为PLAY、DISCARD、REVEAL_RANK、REVEAL_COLOR；可用性以legal_moves为准，提示类还受information_tokens限制，PLAY/DISCARD需选手牌索引。跨类别比较先排除导致第三次误爆或明显浪费的选项，再按预期最终得分比较：安全PLAY优先，其次高信息增益提示或低代价DISCARD；若证据不足，保留多个合法候选交给兜底策略。","L3":"每类具体选项：PLAY选具体卡索引，重点是已知安全、能完成颜色或获token的牌；DISCARD选最无用/已知不可用/重复牌，避免丢掉关键牌；提示选rank或color及目标伙伴，影响伙伴可解信息量与token消耗。值得精算：安全PLAY概率、完成颜色收益、误爆风险、提示后伙伴可安全出牌的概率、弃牌机会成本；简单规则可直接决定明显安全动作。","L4":"直接事实可读：fireworks、life_tokens、information_tokens、deck_size、discard_pile、partner_hand、own_card_knowledge、partner_card_knowledge、legal_moves、rank_copies、round/people。需估计：自己牌的合法候选分布、剩余副本、伙伴已知信息与可能行动、提示后行为、抽牌分布。可用后续反馈检验：出牌是否推进/误爆、伙伴下一动作、提示后其出牌或弃牌、公开弃牌与token变化、最终分数；预测某牌可安全出或提示后伙伴会出某色/rank可由这些反馈验证。首选精算当前可确定安全PLAY与第三次误爆风险，其次提示信息增益；无高置信候选时保留合法候选交兜底函数。"}

请根据以上信息生成一份可跨局复用的初始程序。你决定跟踪哪些对象、对哪些候选做详细计算、怎样处理不确定性和并列。用本席能看到的信息工作。代码必须覆盖所有合法行动类别，不能仅读取某一类固定候选。

在下面的 Program 基类上实现 class Rules(Program)。c.view 是当前观察，c.history 是截至当前的可见历史，c.space 是当前合法动作。rows 中每项含 action；若定义了 objects 与 matches，还会得到 hits 和 unknown。根据需要加入辅助函数。

suggest(self, c, rows) 给出一个合法候选动作。没有明确首选时，先保留尚可接受的非空候选子集 remaining，再用 choose_fallback(self.fallback, c, remaining) 选择。fallback(self, c, rows) 只能返回其中一项的 action。自测用断言覆盖正常选择、无明确首选和边界情况。

本轮先写可运行的完整程序，算法自选。可用 Python 内置函数、math、Counter、deepcopy。禁止外部访问、导入、随机数和读取未来信息。

已提供的基类
"""SocialExec 完整工作区的可编辑文件。只填用得到的部分，可以增加辅助函数。

c 是本次行动前的私有快照。c.view 是本方观察，c.space 是动作说明，
c.memory 由本版本程序从本局可见事件重建，c.history 是截止当时的记录。
未实现的计算返回 None。由模型另行选择行动、登记计划和批准版本。
"""


class Program:
    # 1. 本局事实。框架按事件顺序调用，重复预览不会重复积累。
    def seed(self, opening):
        """从本局第一次可见的局面建立私有记忆。"""
        return {}

    def update(self, memory, event_id, visible):
        """只吸收这一条可见事件。返回更新后的记忆，不能读取未来。"""
        return memory

    # 2. 候选与作用对象。已有动作列表时，可以跳过 propose。
    def propose(self, c, limit):
        """返回有限个原生动作。可以直接由局内模型给出候选。"""
        return ()

    def objects(self, c):
        """返回 {本局对象标识: 可见属性}。没有对象时可留空。"""
        return None

    def matches(self, obj, action):
        """一个动作会触及这一个对象吗？返回 True、False 或 None。"""
        pass

    # 3. 预测与价值。field 由适配器定义。无条件预测的 given 为 None。
    def group_key(self, field, view, given):
        """给一条事前观察分组。相同键的已结算样本可用于经验频率。"""
        pass

    def predict(self, c, field, given):
        """可选自定义预测。分类题返回完整分布，数值题返回估计值。
        返回 None 时，分类题尝试 group_key。两个函数都留空则弃答。
        """
        pass

    def value(self, c, field, action, outcome):
        """一个候选在一种结果下的收益。框架按分布加权，不能估计就留空。"""
        pass

    # 4. 已有计划的条件与建议。程序不能代替模型承诺或提交动作。
    def condition(self, c, predicate, target):
        """一次核对一个触发或取消条件，返回 True、False 或 None。"""
        pass

    def suggest(self, c, rows):
        """可选。返回一条候选动作或 None。建议和最终选择分别保存。"""
        pass

接口补充：c.history 中每项为 ('event', str(id), visible, {})，visible 含 id、player、move、misfire。
本轮只运行你编写的程序。框架会调用 seed、update、objects、matches、suggest 和 selftest；
无需实现的可用原有默认。若需要其他辅助计算，直接从 suggest 调用，不会自动填入预测或收益。
choose_fallback 已提供。按系统要求提交源码，方法内不导入外部库。程序保持简洁，自测只使用自造数据。

```

## 精简版追加在用户消息末尾的原文

```text

附加实现约束（两组相同）
尽量控制在 60 至 90 行，目标源码不超过 6000 字节，优先写简单、可运行的实现，留足输出空间。
c 是对象，c.view、每个 row 和 action 都是字典。choose_fallback 是已提供的全局函数。
自测要用一致的模拟输入，让 rows、c.space、c.view['legal_moves'] 表示同一组动作。
无需输出解释、长注释或重复题目。请直接返回包含代码的 JSON。
```
