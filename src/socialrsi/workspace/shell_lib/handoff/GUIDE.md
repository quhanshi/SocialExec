# 按上一手公开回应交还控制权

这是捉迷藏开发实验用的可选组件。工作区仍用原有的 `strategy.advise(c, moves, memory)` 做预测并给出动作。符合条件时，组件暂停自动出手一轮。下一轮用新历史重算。模型是否改规则由调用方式决定，本次实测仅允许回答一个动作。

## 最小用法

从项目根目录创建一个尚未行动的 RHS S4 座位。调用端只装入文件。

```python
from socialrsi.workspace.handoff import preload
from socialrsi.workspace.initial import InitialWorkspace

template = InitialWorkspace.read("reports/SocialExec_20261220/p80/programs/p03.json", "rhs")
preload(agent, template, mode="miss")
```

现有 S4 会在工作区运行 `policy.py`。返回动作字典就直接执行。返回文本则作为本席的私有凭据交给模型，S4 记录 `abstain`。没有新增外层仲裁器。请勿把带有 `handoff.json` 的工作区复制给另一局或另一席。

## 文件分工

- `monitor.py` 只核对上轮提前登记的预测和当前新揭晓的回应。`miss` 在错一次后交还，`three` 需要连续三次错误，`periodic` 在连续自动出手八次后交还，`never` 从不交还。后两项是实验对照。
- `seat_rhs.py` 负责调用策略、提取 `evidence["pred"]`、读取本席公开历史、写入本席 `handoff.json`。其中 `before` 和 `after` 保证同一轮重跑不会累计两次。`last` 保留本手的候选动作及回执，便于本席检查。回执不包含本轮对手动作。
- 策略版本、监测模式或轮次不连续会清空此前的预测链。模型接管当手的程序候选值不会计入下一次预测错误。即使程序输了，没有明确预测也不会因此触发。`periodic` 的定期调用不要求有预测。
- 若用于异步或交替行动任务，调用方必须将事前预测与实际执行的动作和随后真正揭示的回应对应。可用 `applies=False` 排除不适用的条件预测。此处仅实现同时出手的 RHS 适配，切勿直接把他人暗牌或评测标签当作 `observed`。

工作区命令本身失败时保留原有 S4 的异常处理机制。错误、手动接管和预测不符是三类不同事件。部署时为新的实验变体单独保存策略及组件版本摘要，避免复用原版 S4 的实验标识。
