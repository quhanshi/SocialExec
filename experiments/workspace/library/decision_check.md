# 如何让程序检验一次协作决定

备选提示，尚未运行模型实验。保留原有 Exec 工具权限。用它替换 [首轮强制执行提示](../../../scripts/ci_library_check.py)中要求实际调用 Python 的部分。单独测试下方示例，便于区分示例与提示本身的影响。首轮对比时各组保留相同的 GUIDE。若要测试跨轮时机，在另一批统一放开轮次。

## 可直接使用的英文提示

```text
Use private_run_python when a small check could change your next action.
Identify one condition that would make your current plan wrong. If only a
teammate knows it, ask for the missing observation. Do not invent it.

When a check is useful, separate observed inputs from assumptions. Write a
short rule that derives a result from those inputs. Run it on the current
case and one plausible change. Print the result for each and the specific
conflict or evidence behind any difference. A stable result is fine.
Never encode a preferred answer in a label or print a predetermined verdict.

Use the result to keep, revise, or defer your action. Treat simulated
replies as possibilities. If there is nothing useful to test, act directly.
Keep the check private and follow the original public response format.
```

## 可选的单个示例

模型只需学习如何把输入和规则分开。示例里的时间、人物、冲突类型都不属于正式任务，不能直接当成场景事实。

```text
Example: a teammate says both sessions are covered. Can one interpreter
cover both? Times below are minutes. The second end time is uncertain.
```

```python
from itertools import combinations

def conflicts(slots):
    return [(a, b, min(y, v) - max(x, u))
            for (a, x, y), (b, u, v) in combinations(slots, 2)
            if max(x, u) < min(y, v)]

for end in (60, 75):
    print(end, conflicts([("briefing", 30, 45), ("demo", 45, end), ("support", 65, 90)]))
```

```text
At 60 there is no overlap. At 75, demo and support overlap by 10 minutes.
Ask when the demo actually ends and who covers the overlap if it runs late.
Do not claim it will run late.
```

## 判断改进发生在哪里

1. 从已有日志抽取需要决策的节点，保留当时可见的材料。先由复核者标注能否程序化检查、哪些输入可变、有没有只能靠队友提供的事实。不要向模型提供隐藏标签或标准答案。
2. 固定模型版本、推理档、开场和可用预算。分别比较原强制提示、只放开强制、放开并给新提示、再加示例。对无法计算的节点也计入分母，记录是否及时追问。用相同要求的文字检查组区分形成计划与运行程序的作用。
3. 对适合验证的节点，复核者保留一个未展示的输入变化。能按同一规则重算，且能给出可核对的冲突、反例或约束，才算完成有效检查。改变无关名字不应改变实质判断。合理的稳定结论也可以通过。不要把模拟回复当成外界证据。
4. 报告每个适合验证的节点中有效检查的比例、无需计算时的多余调用、关键事实披露、错改对和对改错、严格通过及成本。多种子先在场景内配对。需要归因于输出时，固定同一段程序和调用前缀，分支显示或隐藏回执。
5. 如要定位模型能力，用同样的题面、工具和提示让两个模型分别从零建模，再给双方同一份结构化输入和待补全的函数。另给双方同一份正确回执检验行动采纳。跨模型差距只支持该配置下的能力差异，无法单独归因于参数量。

[现有 111 局代码审计](../../../docs/reports/CI_code_audit.md) · [Gemini 沙箱复核](../../../docs/reports/Gemini_sandbox_review.md)
