"""模型可编辑的部分。继承完整模板中的记忆、对象、计划和修订接口。"""
if __package__:
    from ..full.starter import Program as Base
else:  # Flat, isolated guest image.
    from starter import Program as Base


class Program(Base):
    def weight(self, c, action, outcome):
        """一项候选在一种可能结果上的相对权重。非负有限数，未知返回 None。
        如果已经能直接写出完整分布，也可沿用 predict，不必填本函数。
        """
        pass

    def value(self, c, field, action, outcome):
        """在这项结果下执行动作的净收益。越大越好，无法估计时返回 None。"""
        pass

    def suggest(self, c, rows):
        """各候选已有预测、期望收益和名次。建议一个候选或返回 None。
        估值未知时 rank 为 None。候选保留原顺序，框架不自动提交。
        """
        pass
