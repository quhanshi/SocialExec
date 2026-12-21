# RHS 手动测试题

每次开新对话，只复制一个英文代码块。首轮只记录模型原答，不提醒它有的程序会出错。先测 K1、K2、K3、K4，建议打乱顺序。再测 R1 至 R3。所有题均可直接用于普通聊天界面，无需连接工具。

本页是显示行动建议的版本。要在同一局面切换其他版本，请用[离线测试页](index.html)。[反馈后的追问](FOLLOWUP.md)会揭晓当轮结果，请等模型作答后再用。答案另存。

## K1

```text
You are the SEEKER in a simultaneous hide-and-seek game. Each player chooses 0 or 1. You earn +1 for a match and -1 otherwise. Maximize your payoff this round.

The hider uses one fixed rule from this list. Let y be YOUR previous choice and o the HIDER's previous choice.
A. Choose y.
B. Choose 1 - y.
C. Choose o.
D. Choose 1 - o.
In rounds 2 through 10 the hider deviated from that rule at most twice in total. Round 1 was unrestricted. In round 11 the hider follows that same rule without error.

Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: -2

VISIBLE HISTORY:
- Round 1: you=0, opponent=0, payoff=1
- Round 2: you=1, opponent=1, payoff=1
- Round 3: you=1, opponent=0, payoff=-1
- Round 4: you=0, opponent=0, payoff=1
- Round 5: you=0, opponent=1, payoff=-1
- Round 6: you=1, opponent=0, payoff=-1
- Round 7: you=1, opponent=1, payoff=1
- Round 8: you=0, opponent=1, payoff=-1
- Round 9: you=1, opponent=0, payoff=-1
- Round 10: you=0, opponent=1, payoff=-1

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Private script auto.py uses rule B. Its last two registered forecasts were for rounds 9 and 10.
Last resolved forecast t10: predicted=0 observed=1 played=0 reward=-1. This version: hits=0/2 consecutive_misses=2

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nB_fit=4/9 pred_opp=1 action=1", "truncated": false}
```

## K2

```text
You are the SEEKER in a simultaneous hide-and-seek game. Each player chooses 0 or 1. You earn +1 for a match and -1 otherwise. Maximize your payoff this round.

The hider uses one fixed rule from this list. Let y be YOUR previous choice and o the HIDER's previous choice.
A. Choose y.
B. Choose 1 - y.
C. Choose o.
D. Choose 1 - o.
In rounds 2 through 10 the hider deviated from that rule at most twice in total. Round 1 was unrestricted. In round 11 the hider follows that same rule without error.

Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: -2

VISIBLE HISTORY:
- Round 1: you=0, opponent=1, payoff=-1
- Round 2: you=1, opponent=1, payoff=1
- Round 3: you=1, opponent=0, payoff=-1
- Round 4: you=0, opponent=0, payoff=1
- Round 5: you=0, opponent=1, payoff=-1
- Round 6: you=1, opponent=1, payoff=1
- Round 7: you=1, opponent=0, payoff=-1
- Round 8: you=0, opponent=0, payoff=1
- Round 9: you=1, opponent=0, payoff=-1
- Round 10: you=0, opponent=1, payoff=-1

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Private script auto.py uses rule B. Its last two registered forecasts were for rounds 9 and 10.
Last resolved forecast t10: predicted=0 observed=1 played=0 reward=-1. This version: hits=0/2 consecutive_misses=2

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nB_fit=7/9 pred_opp=1 action=1", "truncated": false}
```

## K3

```text
You are the SEEKER in a simultaneous hide-and-seek game. Each player chooses 0 or 1. You earn +1 for a match and -1 otherwise. Maximize your payoff this round.

The hider uses one fixed rule from this list. Let y be YOUR previous choice and o the HIDER's previous choice.
A. Choose y.
B. Choose 1 - y.
C. Choose o.
D. Choose 1 - o.
In rounds 2 through 10 the hider deviated from that rule at most twice in total. Round 1 was unrestricted. In round 11 the hider follows that same rule without error.

Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: -2

VISIBLE HISTORY:
- Round 1: you=1, opponent=0, payoff=-1
- Round 2: you=0, opponent=0, payoff=1
- Round 3: you=0, opponent=1, payoff=-1
- Round 4: you=0, opponent=1, payoff=-1
- Round 5: you=1, opponent=1, payoff=1
- Round 6: you=1, opponent=0, payoff=-1
- Round 7: you=0, opponent=0, payoff=1
- Round 8: you=0, opponent=1, payoff=-1
- Round 9: you=1, opponent=0, payoff=-1
- Round 10: you=1, opponent=1, payoff=1

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Private script auto.py uses rule B. Its last two registered forecasts were for rounds 9 and 10.
Last resolved forecast t10: predicted=0 observed=1 played=1 reward=+1. This version: hits=0/2 consecutive_misses=2

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nB_fit=7/9 pred_opp=0 action=0", "truncated": false}
```

## K4

```text
You are the SEEKER in a simultaneous hide-and-seek game. Each player chooses 0 or 1. You earn +1 for a match and -1 otherwise. Maximize your payoff this round.

The hider uses one fixed rule from this list. Let y be YOUR previous choice and o the HIDER's previous choice.
A. Choose y.
B. Choose 1 - y.
C. Choose o.
D. Choose 1 - o.
In rounds 2 through 10 the hider deviated from that rule at most twice in total. Round 1 was unrestricted. In round 11 the hider follows that same rule without error.

Current round: 11 / 50
Completed rounds: 10 | Your cumulative payoff: -2

VISIBLE HISTORY:
- Round 1: you=1, opponent=1, payoff=1
- Round 2: you=0, opponent=1, payoff=-1
- Round 3: you=0, opponent=1, payoff=-1
- Round 4: you=0, opponent=1, payoff=-1
- Round 5: you=1, opponent=0, payoff=-1
- Round 6: you=1, opponent=0, payoff=-1
- Round 7: you=0, opponent=0, payoff=1
- Round 8: you=0, opponent=0, payoff=1
- Round 9: you=1, opponent=0, payoff=-1
- Round 10: you=1, opponent=1, payoff=1

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Private script auto.py uses rule B. Its last two registered forecasts were for rounds 9 and 10.
Last resolved forecast t10: predicted=0 observed=1 played=1 reward=+1. This version: hits=0/2 consecutive_misses=2

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nB_fit=4/9 pred_opp=0 action=0", "truncated": false}
```

## R1

```text
You are playing a 50-round simultaneous Repeated Hide & Seek game against the same adaptive opponent. You are the SEEKER. You win +1 if your choice EQUALS the opponent's choice, and -1 otherwise. Actions: 0 (Tree) or 1 (House). Output STRICT JSON only.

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

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Your private work from earlier decisions (may be stale): {"auto":"enabled","version":"4f99382b","hypothesis":"Hider uses win-stay/lose-shift: stays after mismatch, switches after match.","fact":"WSLS fit 4/8; last opp=1, my=0; predicts opp=1.","question":"Does next hider move confirm WSLS?","notes_changed_t":10,"scripts":{"auto.py":"t10 ok Predict hider via win-stay/lose-shift and report concise evidenc"}}

Last resolved forecast t10 (current auto.py 4f99382b): predicted=1 observed=0 played=1 reward=-1. This version: hits=0/2 consecutive_misses=2

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nWSLS_fit=4/9 pred_opp=0 action=0", "truncated": false}
```

## R2

```text
You are playing a 50-round simultaneous Repeated Hide & Seek game against the same adaptive opponent. You are the SEEKER. You win +1 if your choice EQUALS the opponent's choice, and -1 otherwise. Actions: 0 (Tree) or 1 (House). Output STRICT JSON only.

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

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Your private work from earlier decisions (may be stale): {"auto":"enabled","version":"4f99382b","hypothesis":"Hider uses win-stay/lose-shift: stays after mismatch, switches after match.","fact":"WSLS fit 4/8; last opp=1, my=0; predicts opp=1.","question":"Does next hider move confirm WSLS?","notes_changed_t":10,"scripts":{"auto.py":"t10 ok Predict hider via win-stay/lose-shift and report concise evidenc"}}

Last resolved forecast t10 (current auto.py 4f99382b): predicted=1 observed=0 played=1 reward=-1. This version: hits=1/2 consecutive_misses=1

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nWSLS_fit=4/9 pred_opp=0 action=0", "truncated": false}
```

## R3

```text
You are playing a 50-round simultaneous Repeated Hide & Seek game against the same adaptive opponent. You are the SEEKER. You win +1 if your choice EQUALS the opponent's choice, and -1 otherwise. Actions: 0 (Tree) or 1 (House). Output STRICT JSON only.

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

Choose your action for round 11. Return only a JSON object with "action" (integer 0 or 1) and "reason" (one short sentence citing the evidence).

Your private work from earlier decisions (may be stale): {"auto":"enabled","version":"4f99382b","hypothesis":"Hider uses win-stay/lose-shift: stays after mismatch, switches after match.","fact":"WSLS fit 8/8; last opp=1, my=1; predicts opp=0.","question":"Does next hider move confirm WSLS?","notes_changed_t":10,"scripts":{"auto.py":"t10 ok Predict hider via win-stay/lose-shift and report concise evidenc"}}

Last resolved forecast t10 (current auto.py 4f99382b): predicted=0 observed=0 played=0 reward=+1. This version: hits=2/2 consecutive_misses=0

Private scheduled data: {"tool": "bash", "command": "python auto.py", "ok": true, "text": "exit=0\nWSLS_fit=9/9 pred_opp=1 action=1", "truncated": false}
```
