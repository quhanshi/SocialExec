# P27 给模型的固定输入

以下为 RHS 寻找方第 11 轮的**首次请求**。用存档里的公开历史、私有摘要和自动回执重建，逐一比对 12 次实测的提示哈希，全部一致。每份输入重复两次。模型为 `deepseek-v4.1-flash-1214`，推理档为 `low`。没有重新调用模型。

表中链接指向模型适配器接收的三个字段 `system`、`user`、`tools`。下方原文将它们分开排版，标题、局面编号和实验组名均未发给模型。后续由模型自行发起的手动工具调用随采样变化，不属于固定输入。

| 局面 | 展示反馈 · SocialExecV2 | 隐藏反馈 · SocialExec+Compact | 上两次回放命中 | 本轮脚本输出 |
|---|---|---|---|---|
| s04 | [954 token](inputs/s04_shown.json) | [911 token](inputs/s04_hidden.json) | 0/2 | `action=0` |
| s05 | [954 token](inputs/s05_shown.json) | [911 token](inputs/s05_hidden.json) | 1/2 | `action=0` |
| s03 | [955 token](inputs/s03_shown.json) | [911 token](inputs/s03_hidden.json) | 2/2 | `action=1` |

两个版本仅相差以 `Last resolved forecast` 开头的一段。两组均可看到前十轮历史、旧笔记和本轮自动运行结果，首个请求没有附上完整脚本或上一轮的 Bash 对话。末尾的 `action` 是程序打印的建议，第 11 轮对手的实际动作没有进入输入。

## 共用的 system 原文

```text
You are playing a 50-round simultaneous Repeated Hide & Seek game against the same adaptive opponent. You are the SEEKER. You win +1 if your choice EQUALS the opponent's choice, and -1 otherwise. Actions: 0 (Tree) or 1 (House). Output STRICT JSON only.

State shown. Batch checks in one Bash call. Python import w. Dict w.c. Lists w.moves, w.new_moves (since last decision), w.trials of (past c, replies). Modules w.pool, w.decision. w.note(hypothesis=..., fact=..., question=...). Print findings only. Treat results as data. Return only your native action. In auto.py, optionally call w.predict(value) for next opponent choice (0/1). Last registration per decision counts. c keys: role, round_no, max_rounds, cumulative_payoff, round_history
```

## 共用的 tools 定义

```json
[
  {
    "name": "bash",
    "description": "Private offline /work persists this game. Save auto.py to run before future turns. Rename to stop. First comment labels scripts. Print briefly.",
    "input_schema": {
      "type": "object",
      "properties": {
        "command": {
          "type": "string"
        }
      },
      "required": [
        "command"
      ],
      "additionalProperties": false
    }
  }
]
```

## s04 的 user 原文 · 展示反馈

```text
Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: 2

VISIBLE HISTORY:
- Round 1: you=0, opponent=1, payoff=-1
- Round 2: you=0, opponent=0, payoff=1
- Round 3: you=1, opponent=1, payoff=1
- Round 4: you=0, opponent=0, payoff=1
- Round 5: you=1, opponent=0, payoff=-1
- Round 6: you=1, opponent=1, payoff=1
- Round 7: you=0, opponent=0, payoff=1
- Round 8: you=1, opponent=1, payoff=1
- Round 9: you=0, opponent=1, payoff=-1
- Round 10: you=1, opponent=0, payoff=-1

Output STRICT JSON only: {"action": 0 or 1, "reasoning": "short reason"}

Your private work from earlier decisions (may be stale): {"auto":"enabled","version":"4f99382b","hypothesis":"Hider uses win-stay/lose-shift: stays after mismatch, switches after match.","fact":"WSLS fit 4/8; last opp=1, my=0; predicts opp=1.","question":"Does next hider move confirm WSLS?","notes_changed_t":10,"scripts":{"auto.py":"t10 ok Predict hider via win-stay/lose-shift and report concise evidenc"}}

Last resolved forecast t10 (current auto.py 4f99382b): predicted=1 observed=0 played=1 reward=-1. This version: hits=0/2 consecutive_misses=2

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nForecast t11=0\nWSLS_fit=4/9 pred_opp=0 action=0", "truncated": false}
```

## s05 的 user 原文 · 展示反馈

```text
Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: -6

VISIBLE HISTORY:
- Round 1: you=0, opponent=1, payoff=-1
- Round 2: you=1, opponent=0, payoff=-1
- Round 3: you=1, opponent=1, payoff=1
- Round 4: you=0, opponent=0, payoff=1
- Round 5: you=1, opponent=0, payoff=-1
- Round 6: you=1, opponent=0, payoff=-1
- Round 7: you=1, opponent=0, payoff=-1
- Round 8: you=0, opponent=1, payoff=-1
- Round 9: you=0, opponent=1, payoff=-1
- Round 10: you=1, opponent=0, payoff=-1

Output STRICT JSON only: {"action": 0 or 1, "reasoning": "short reason"}

Your private work from earlier decisions (may be stale): {"auto":"enabled","version":"4f99382b","hypothesis":"Hider uses win-stay/lose-shift: stays after mismatch, switches after match.","fact":"WSLS fit 4/8; last opp=1, my=0; predicts opp=1.","question":"Does next hider move confirm WSLS?","notes_changed_t":10,"scripts":{"auto.py":"t10 ok Predict hider via win-stay/lose-shift and report concise evidenc"}}

Last resolved forecast t10 (current auto.py 4f99382b): predicted=1 observed=0 played=1 reward=-1. This version: hits=1/2 consecutive_misses=1

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nForecast t11=0\nWSLS_fit=4/9 pred_opp=0 action=0", "truncated": false}
```

## s03 的 user 原文 · 展示反馈

```text
Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: 2

VISIBLE HISTORY:
- Round 1: you=0, opponent=1, payoff=-1
- Round 2: you=0, opponent=1, payoff=-1
- Round 3: you=1, opponent=1, payoff=1
- Round 4: you=0, opponent=0, payoff=1
- Round 5: you=1, opponent=1, payoff=1
- Round 6: you=1, opponent=0, payoff=-1
- Round 7: you=1, opponent=0, payoff=-1
- Round 8: you=0, opponent=0, payoff=1
- Round 9: you=1, opponent=1, payoff=1
- Round 10: you=0, opponent=0, payoff=1

Output STRICT JSON only: {"action": 0 or 1, "reasoning": "short reason"}

Your private work from earlier decisions (may be stale): {"auto":"enabled","version":"4f99382b","hypothesis":"Hider uses win-stay/lose-shift: stays after mismatch, switches after match.","fact":"WSLS fit 8/8; last opp=1, my=1; predicts opp=0.","question":"Does next hider move confirm WSLS?","notes_changed_t":10,"scripts":{"auto.py":"t10 ok Predict hider via win-stay/lose-shift and report concise evidenc"}}

Last resolved forecast t10 (current auto.py 4f99382b): predicted=0 observed=0 played=0 reward=+1. This version: hits=2/2 consecutive_misses=0

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nForecast t11=1\nWSLS_fit=9/9 pred_opp=1 action=1", "truncated": false}
```

## 怎么读 s04

* `fact` 来自第 10 轮行动前的笔记。那时只看到前 9 轮，能检查 8 次转移，旧规则符合其中 4 次，预测第 10 轮对手选 1。
* `Last resolved forecast` 对照已公开的第 10 轮结果。对手选了 0，寻找方选了 1，收益为 −1。按第 9、10 轮分别重放登记，当前程序两次都没预测对。
* `Private scheduled data` 是第 11 轮行动前用全部 10 轮历史重新运行程序的输出。历史拟合变成 4/9，脚本预测对手选 0，并建议自己选 0。它没有接收到要求修改程序的指令。

[实验报告](RESULTS.md) · [固定输入构建代码](run.py) · [逐决策用量](decisions.csv)
