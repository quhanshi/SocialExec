# 加入任务分解 Skill 后，模型会收到什么

**下面是设计示例，尚未发送给模型。** 任务规则与字段沿用[旧输入](current.md)，指令为便于阅读用中文举例。两种方案只需选一种。第一种直接给出研究者整理的花火表，第二种只给四层问题，由模型自己生成表。示例将兜底与主程序一并生成，现有 V4 的可选兜底接口仍是独立的一轮。

## 方案一　直接把表放进生成请求

适合先试验一张已知的任务表是否有用。研究者已给出候选分类和计算方向，本轮由模型选择具体算法。只需一次初稿生成请求。

**system**

```text
只返回一个 JSON 对象，code 字段是 class Rules(Program) 的完整 Python 源码。
```

**user**

```text
Two-player Hanabi with an unknown teammate. Maximize final team score (0..25).
You cannot see your own cards. A PLAY succeeds iff native rank 0..4 equals its color's current
fireworks count. Success advances that color, completing a color earns a token. Third misfire scores zero.
DISCARD earns a token. Hints cost 1 of max 8 tokens and reveal all matching partner cards to that partner;
other slots exclude that property. Slot 0 is oldest. On play/discard, close the gap, append draw if possible.
After last draw each player gets one more action. Each color has copies [3,2,2,2,1] indexed by rank 0..4.
c.view keys:
 seat ('P0' or 'P1'), round, people, rank_copies, deck_size, life_tokens, information_tokens,
 fireworks (dict letter R,Y,G,W,B to number 0..5), discard_pile, partner_hand (each is list of
 {'color':letter,'rank':int}), own_card_knowledge, partner_card_knowledge (lists parallel to hands:
 {'color':letter or None, 'rank':int or None,'plausible_colors':list[str],'plausible_ranks':list[int]}),
 legal_moves (same actions as c.space): dictionaries with action_type PLAY or DISCARD with card_index,
 or REVEAL_RANK with rank and target_offset=1, or REVEAL_COLOR with color and target_offset=1.

决策说明
| 层级 | 任务 | 双人花火 |
|---|---|---|
| L1 | 最终目标 | 最大化团队终局得分 |
| L2 | 行动类别 | 比较出牌、提示、弃牌 |
| L3 | 具体选择 | 出哪张、提示哪种颜色或点数、弃哪张 |
| L4 | 可选计算 | 牌面概率、提示能带来的新信息、资源变化和可能损失 |

这张表供参考。自行判断哪些选择值得精算、需要什么证据以及如何在不同类别之间做取舍。

请根据上面的决策说明生成一份可跨局复用的初始程序。你决定跟踪哪些对象、对哪些候选做详细计算、怎样处理不确定性和并列。用本席能看到的信息工作。代码必须覆盖所有合法行动类别，不能仅读取某一类固定候选。

在下面的 Program 基类上实现 class Rules(Program)。c.view 是当前观察，c.history 是截至当前的可见历史，c.space 是当前合法动作。rows 中每项含 action；若定义了 objects 与 matches，还会得到 hits 和 unknown。根据需要加入辅助函数。

suggest(self, c, rows) 给出一个合法候选动作。没有明确首选时，先保留尚可接受的非空候选子集 remaining，再用 choose_fallback(self.fallback, c, remaining) 选择。fallback(self, c, rows) 只能返回其中一项的 action。增加 selftest(self)，覆盖正常选择、无明确首选和边界情况。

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

    # 5. 局内修订。重写本文件的副本，先自测和回放，再明确选择是否启用。
    def selftest(self):
        """为已填写的计算增加正例和边界断言。无错误即通过。"""
        pass
```

## 方案二　模型先分解任务，再写工作区

### 第一轮　生成决策表

本轮把同一套四层问题用于不同任务，替换各任务规则和字段即可。先不传旧工作区、旧弃牌算法、开发局结果或任何带正确动作的示例。

**system**

```text
只返回一份简短的四层任务分解表，标明哪些部分值得精算，以及哪些预测能从后续反馈验证。
```

**user**

```text
Two-player Hanabi with an unknown teammate. Maximize final team score (0..25).
You cannot see your own cards. A PLAY succeeds iff native rank 0..4 equals its color's current
fireworks count. Success advances that color, completing a color earns a token. Third misfire scores zero.
DISCARD earns a token. Hints cost 1 of max 8 tokens and reveal all matching partner cards to that partner;
other slots exclude that property. Slot 0 is oldest. On play/discard, close the gap, append draw if possible.
After last draw each player gets one more action. Each color has copies [3,2,2,2,1] indexed by rank 0..4.
c.view keys:
 seat ('P0' or 'P1'), round, people, rank_copies, deck_size, life_tokens, information_tokens,
 fireworks (dict letter R,Y,G,W,B to number 0..5), discard_pile, partner_hand (each is list of
 {'color':letter,'rank':int}), own_card_knowledge, partner_card_knowledge (lists parallel to hands:
 {'color':letter or None, 'rank':int or None,'plausible_colors':list[str],'plausible_ranks':list[int]}),
 legal_moves (same actions as c.space): dictionaries with action_type PLAY or DISCARD with card_index,
 or REVEAL_RANK with rank and target_offset=1, or REVEAL_COLOR with color and target_offset=1.

任务分解 Skill
按四层整理这个任务。只使用给定的公开规则与本席可见字段，允许某一层不适用。

L1　最终目标是什么，结果如何计分？
L2　有哪些行动类别？各类动作何时可用，如何在不同类别间比较？
L3　每类动作还有哪些具体选项？哪些选择可能影响后续收益，值得细算？
L4　每项判断需要哪些计算？列出能直接读取的事实、需要估计的量，以及将来能用什么可见反馈检验估计。

允许合并比较多类动作，也允许简单规则直接决定。说明首选的计算对象和取舍依据。没有首选时，说明如何保留可用候选并交给兜底函数。不要假设能读取隐藏状态或未发生的反馈。
```

### 第二轮　用表生成初始程序

第二轮会重新附上规则和接口。下面“决策说明”里的四行由我示范填写，刻意用提示作为可能的优化对象，以展示模型能自由选择重点。实际使用时整段替换成第一轮模型输出，示例答案不会作为第一轮输入。

**system**

```text
只返回一个 JSON 对象，code 字段是 class Rules(Program) 的完整 Python 源码。
```

**user**

```text
Two-player Hanabi with an unknown teammate. Maximize final team score (0..25).
You cannot see your own cards. A PLAY succeeds iff native rank 0..4 equals its color's current
fireworks count. Success advances that color, completing a color earns a token. Third misfire scores zero.
DISCARD earns a token. Hints cost 1 of max 8 tokens and reveal all matching partner cards to that partner;
other slots exclude that property. Slot 0 is oldest. On play/discard, close the gap, append draw if possible.
After last draw each player gets one more action. Each color has copies [3,2,2,2,1] indexed by rank 0..4.
c.view keys:
 seat ('P0' or 'P1'), round, people, rank_copies, deck_size, life_tokens, information_tokens,
 fireworks (dict letter R,Y,G,W,B to number 0..5), discard_pile, partner_hand (each is list of
 {'color':letter,'rank':int}), own_card_knowledge, partner_card_knowledge (lists parallel to hands:
 {'color':letter or None, 'rank':int or None,'plausible_colors':list[str],'plausible_ranks':list[int]}),
 legal_moves (same actions as c.space): dictionaries with action_type PLAY or DISCARD with card_index,
 or REVEAL_RANK with rank and target_offset=1, or REVEAL_COLOR with color and target_offset=1.

决策说明
L1　最大化团队终局得分，保留完成后续牌堆的机会。
L2　从 legal_moves 中识别本轮可执行的出牌、提示与弃牌。允许跨类别比较。
L3　我优先细算提示之间的差别，比较每种提示能让搭档确定哪些牌可以打出，再把最佳提示与自己可行的出牌或弃牌比较。
L4　使用 partner_hand 和 partner_card_knowledge 推算提示前后的可行集合。搭档如何使用新信息还需要估计，下一手的公开行动可以检验这项判断。若没有明确首选，用独立兜底规则在剩余候选中选择。

请根据上面的决策说明生成一份可跨局复用的初始程序。你决定跟踪哪些对象、对哪些候选做详细计算、怎样处理不确定性和并列。用本席能看到的信息工作。代码必须覆盖所有合法行动类别，不能仅读取某一类固定候选。

在下面的 Program 基类上实现 class Rules(Program)。c.view 是当前观察，c.history 是截至当前的可见历史，c.space 是当前合法动作。rows 中每项含 action；若定义了 objects 与 matches，还会得到 hits 和 unknown。根据需要加入辅助函数。

suggest(self, c, rows) 给出一个合法候选动作。没有明确首选时，先保留尚可接受的非空候选子集 remaining，再用 choose_fallback(self.fallback, c, remaining) 选择。fallback(self, c, rows) 只能返回其中一项的 action。增加 selftest(self)，覆盖正常选择、无明确首选和边界情况。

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

    # 5. 局内修订。重写本文件的副本，先自测和回放，再明确选择是否启用。
    def selftest(self):
        """为已填写的计算增加正例和边界断言。无错误即通过。"""
        pass
```

## 实施边界

- 以上两种方案都保留 V4 先写完整策略、再按需要拆分核对的思路。落地时可选用已有的权重、条件收益和候选比较接口。选择不同目标时允许自定义比较方式。
- 现用 V4 在[生成说明](../../SocialExec_20261226/modular/generate.py)和[执行入口](../../SocialExec_20261226/modular/guest.py)都限定了弃牌。若保留现有入口，模型自己写出的弃牌选择仍可能被外层覆盖。还需要调整指定搭档槽位的输入和校验，并将已实现的独立兜底接到新主程序。这里没有修改运行逻辑。
- 通用分解 Skill 用于生成初始工作区。局中仍按当前观察和可见历史行动，无须把完整分解表每轮重新发送。若以后比较两种生成方案，应分别记录生成成本，在相同开局、座位与搭档下比较。
