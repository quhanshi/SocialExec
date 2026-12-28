# 用任务表 C 生成初始工作区的实际输入

[第一步的提示与三份任务表](tables.md) · [本次生成的源码](drafts/pure_tableC.py.txt)

以下是第二步首轮的两条完整消息。直接生成组删去 user 消息中的「决策说明」及其 JSON 段落，保留相同的规则、接口、兜底和自测要求。补测两组都在 user 消息末尾追加文末的文字。请求使用 `reasoning_effort=low`，`max_tokens=16384`，没有设置 temperature。

## system

```text
只返回一个 JSON 对象，code 字段是 class Rules(Program) 的完整 Python 源码。
```

## user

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
{"L1":"最终目标是最大化双人团队最终得分（0..25）；每成功打出一张当前颜色所需 rank 的牌使该颜色烟花数+1，完成一色得1个信息 token；累计第三次失误则本局得分为0。","L2":"行动类别为 PLAY、DISCARD、REVEAL_RANK、REVEAL_COLOR。PLAY/DISCARD 通常可选且受手牌与剩余行动约束；提示需消耗1个信息 token 且只能指向搭档。比较时优先避免第三次失误，其次看即时推进、信息收益与 token 平衡；无安全动作时在弃牌/提示间保留候选。","L3":"PLAY/DISCARD 的具体选项是 card_index；提示的具体选项是 rank 或 color（target_offset=1）。值得精算的是：可确定安全 PLAY 的牌、可低风险 DISCARD 的牌、能解锁搭档安全行动的提示；多张牌不确定时可合并为候选集合交给兜底规则。","L4":"直接读取 fireworks、discard_pile、deck_size、life_tokens、information_tokens、partner_hand、own/partner_card_knowledge 与 legal_moves。需估计隐藏牌分布、各候选 PLAY 的失误概率、弃牌损失、提示后搭档行为与剩余牌价值；后续可用实际 PLAY 成败、弃牌/提示后的搭档动作、得分与 token 变化验证这些估计。"}

请根据以上信息生成一份可跨局复用的初始程序。你决定跟踪哪些对象、对哪些候选做详细计算、怎样处理不确定性和并列。用本席能看到的信息工作。代码必须覆盖所有合法行动类别，不能仅读取某一类固定候选。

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
接口补充：c.history 中每项为 ('event', str(id), visible, {})，visible 含 id、player、move、misfire。
本轮只运行你编写的程序。框架会调用 seed、update、objects、matches、suggest 和 selftest；
无需实现的可用原有默认。若需要其他辅助计算，直接从 suggest 调用，不会自动填入预测或收益。
choose_fallback 已提供。只提交 Rules 这一个类，方法内不导入外部库。程序保持简洁，自测只使用自造数据。

```

## 补测追加内容

```text

附加实现约束（两组相同）
尽量控制在 60 至 90 行，目标源码不超过 6000 字节，优先写简单、可运行的实现，留足输出空间。
c 是对象，c.view、每个 row 和 action 都是字典。choose_fallback 是已提供的全局函数。
自测要用一致的模拟输入，让 rows、c.space、c.view['legal_moves'] 表示同一组动作。
无需输出解释、长注释或重复题目。请直接返回包含代码的 JSON。
```
