# DeepSeek 1214 实际生成的三份花火任务表

三次请求使用同一份提示，未传旧工作区、人工示范表、历史得分或指定的优化对象。下面逐项保留模型原答，字段名加上中文说明。复核时请把表中的策略判断当作模型提出的假设。

## 任务表 A

### L1　目标

最终目标是最大化两人团队最终得分（0..25），即所有颜色烟花进度之和。成功PLAY推进对应颜色并可能获得信息token；DISCARD获得token；提示消耗token；第三次误爆则团队得分为0。需在推进、信息获取、牌耗尽后的最后行动中权衡风险与收益，且队友未知，策略需依赖公开状态与可见知识。

### L2　行动类别

行动类别为PLAY、DISCARD、REVEAL_RANK、REVEAL_COLOR；可用性以legal_moves为准，提示类还受information_tokens限制，PLAY/DISCARD需选手牌索引。跨类别比较先排除导致第三次误爆或明显浪费的选项，再按预期最终得分比较：安全PLAY优先，其次高信息增益提示或低代价DISCARD；若证据不足，保留多个合法候选交给兜底策略。

### L3　具体选择

每类具体选项：PLAY选具体卡索引，重点是已知安全、能完成颜色或获token的牌；DISCARD选最无用/已知不可用/重复牌，避免丢掉关键牌；提示选rank或color及目标伙伴，影响伙伴可解信息量与token消耗。值得精算：安全PLAY概率、完成颜色收益、误爆风险、提示后伙伴可安全出牌的概率、弃牌机会成本；简单规则可直接决定明显安全动作。

### L4　计算与反馈

直接事实可读：fireworks、life_tokens、information_tokens、deck_size、discard_pile、partner_hand、own_card_knowledge、partner_card_knowledge、legal_moves、rank_copies、round/people。需估计：自己牌的合法候选分布、剩余副本、伙伴已知信息与可能行动、提示后行为、抽牌分布。可用后续反馈检验：出牌是否推进/误爆、伙伴下一动作、提示后其出牌或弃牌、公开弃牌与token变化、最终分数；预测某牌可安全出或提示后伙伴会出某色/rank可由这些反馈验证。首选精算当前可确定安全PLAY与第三次误爆风险，其次提示信息增益；无高置信候选时保留合法候选交兜底函数。

## 任务表 B

### L1　目标

最终目标是最大化两人团队最终得分（0..25）：各颜色烟花计数之和；成功PLAY推进对应颜色计数，完成颜色得信息token，第三次失误则最终0分。

### L2　行动类别

行动类别为PLAY、DISCARD、REVEAL_RANK、REVEAL_COLOR，仅legal_moves列出的可用；提示耗1信息token，弃牌得token，PLAY要求rank等于该色当前烟花计数否则失误。类别比较看即时得分/失误风险、生命与信息token、牌堆和终局行动数。

### L3　具体选择

具体选项：PLAY/DISCARD选card_index，提示选rank或color且target_offset=1。值得精算：可确定安全播放、可得分牌概率、弃牌安全性、提示对队友可行动牌的覆盖、终局抽牌后额外行动；首选安全播放与高收益提示，无确定时保留候选交兜底函数按风险/信息价值取舍。

### L4　计算与反馈

直接读取：fireworks、life_tokens、information_tokens、deck_size、discard_pile、partner_hand、own_card_knowledge、partner_card_knowledge、rank_copies、legal_moves、round、people。需估计：自己未知牌分布、队友知识/策略、抽牌分布、未来提示收益与失误风险。后续可用播放成功/失误、烟花推进、token变化、弃牌堆、抽牌及队友后续行动/提示检验这些估计。

## 任务表 C

### L1　目标

最终目标是最大化双人团队最终得分（0..25）；每成功打出一张当前颜色所需 rank 的牌使该颜色烟花数+1，完成一色得1个信息 token；累计第三次失误则本局得分为0。

### L2　行动类别

行动类别为 PLAY、DISCARD、REVEAL_RANK、REVEAL_COLOR。PLAY/DISCARD 通常可选且受手牌与剩余行动约束；提示需消耗1个信息 token 且只能指向搭档。比较时优先避免第三次失误，其次看即时推进、信息收益与 token 平衡；无安全动作时在弃牌/提示间保留候选。

### L3　具体选择

PLAY/DISCARD 的具体选项是 card_index；提示的具体选项是 rank 或 color（target_offset=1）。值得精算的是：可确定安全 PLAY 的牌、可低风险 DISCARD 的牌、能解锁搭档安全行动的提示；多张牌不确定时可合并为候选集合交给兜底规则。

### L4　计算与反馈

直接读取 fireworks、discard_pile、deck_size、life_tokens、information_tokens、partner_hand、own/partner_card_knowledge 与 legal_moves。需估计隐藏牌分布、各候选 PLAY 的失误概率、弃牌损失、提示后搭档行为与剩余牌价值；后续可用实际 PLAY 成败、弃牌/提示后的搭档动作、得分与 token 变化验证这些估计。

## 三次请求的输入原文

**system**

```text
只返回一份简短的四层任务分解表，标明哪些部分值得精算，以及哪些预测能从后续反馈验证。 只返回 JSON 对象，四个字段 L1、L2、L3、L4 的值各为一段简短的中文文本。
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
