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
