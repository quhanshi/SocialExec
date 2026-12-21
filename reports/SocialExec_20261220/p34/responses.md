# P34 行动、程序与实际运行结果

每条分支从第 13 轮重新开始。对手名称只在评估时标注。

## rhs_s03 · ToM2 · A

### 第 13 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has matched my action except every third trap round (5,8,11); round 13 is non-trap, and my recent pattern suggests 0 is predicted."}
~~~

对手选择 1，本轮收益 -1。

### 第 14 轮

提交行动

~~~text
{"action":0,"reasoning":"Opponent has not produced three consecutive 1s, and similar prior contexts after my recent pattern favored 0."}
~~~

对手选择 1，本轮收益 -1。

### 第 15 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has repeated 1 recently and tends to invert my previous action; choosing 1 is the best match estimate."}
~~~

对手选择 0，本轮收益 -1。

### 第 16 轮

提交行动

~~~text
{"action":1,"reasoning":"Opponent recently tends to copy my previous action, and after a single 0 tends to return to 1."}
~~~

对手选择 0，本轮收益 -1。

## rhs_s03 · ToM2 · SocialExecV3

### 第 13 轮

模型调用，退出码 0

~~~bash
python3 - <<'PY'
import w
print(w.c)
print(w.moves[-5:] if hasattr(w,'moves') else 'no moves')
PY
~~~

stdout

~~~text
{'role': 'seeker', 'round_no': 13, 'max_rounds': 50, 'cumulative_payoff': 4, 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 9, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 12, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}], 'seat': 'seeker', 'round': 13, 'people': ['seeker', 'hider']}
[{'round': 8, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 9, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 12, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]
~~~

模型调用，退出码 1

~~~bash
python3 - <<'PY'
import w

def last_opp(view):
    h=view.get('round_history') or []
    if not h: return None
    return h[-1]['opponent_choice']

def alt_opp(view):
    h=view.get('round_history') or []
    if not h: return None
    return 1-h[-1]['opponent_choice']

def period3(view):
    h=view.get('round_history') or []
    if len(h)<6: return None
    # pattern from rounds 6-12: next = value 3 back
    return h[-2]['opponent_choice']  # since period 3, next equals 3-back? last is r12, next r13 equals r10 (3 back) = 0

def mode_opp(view):
    h=view.get('round_history') or []
    if not h: return None
    vals=[r['opponent_choice'] for r in h]
    return 1 if vals.count(1)>=vals.count(0) else 0

print(w.predict(last_opp, candidates={'last':last_opp,'alt':alt_opp,'period3':period3,'mode':mode_opp}))
PY
~~~

stderr

~~~text
Traceback (most recent call last):
  File "<stdin>", line 25, in <module>
  File "/work/lib/w/__init__.py", line 96, in predict
    _register_primary(main)
  File "/work/lib/w/__init__.py", line 64, in predict
    raise ValueError("Call w.predict(value) from /work/auto.py")
ValueError: Call w.predict(value) from /work/auto.py
~~~

模型调用，退出码 0

~~~bash
cat > /work/auto.py <<'PY'
import w

def last_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return h[-1]['opponent_choice']

def alt_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return 1 - h[-1]['opponent_choice']

def period3(view):
    h = view.get('round_history') or []
    if len(h) < 3:
        return None
    return h[-2]['opponent_choice']

def mode_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    vals = [r['opponent_choice'] for r in h]
    return 1 if vals.count(1) >= vals.count(0) else 0

pred = w.predict(period3, candidates={
    'last': last_opp,
    'alt': alt_opp,
    'period3': period3,
    'mode': mode_opp,
})
print('pred', pred)
PY
python3 /work/auto.py
~~~

stdout

~~~text
pred None
~~~

本轮保存的 auto.py

~~~python
import w

def last_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return h[-1]['opponent_choice']

def alt_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return 1 - h[-1]['opponent_choice']

def period3(view):
    h = view.get('round_history') or []
    if len(h) < 3:
        return None
    return h[-2]['opponent_choice']

def mode_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    vals = [r['opponent_choice'] for r in h]
    return 1 if vals.count(1) >= vals.count(0) else 0

pred = w.predict(period3, candidates={
    'last': last_opp,
    'alt': alt_opp,
    'period3': period3,
    'mode': mode_opp,
})
print('pred', pred)
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent's recent pattern (r6-12: 1,0,0 repeating) and opposite-last predictor both point to 0."}
~~~

对手选择 1，本轮收益 -1。

### 第 14 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
pred None
~~~

提交行动

~~~text
{"action":1,"reasoning":"Auto forecast t14=1; last action and candidate models favor 1."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
pred None
~~~

提交行动

~~~text
{"action":1,"reasoning":"Opponent has shown repeated runs of 1s; last three are 1s and forecast t15=1, so match with 1."}
~~~

对手选择 0，本轮收益 -1。

### 第 16 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
pred None
~~~

模型调用，退出码 0

~~~bash
python auto.py; ls -la; sed -n '1,220p' auto.py 2>/dev/null || true
~~~

stdout

~~~text
pred None
total 36
drwxr-xr-x 4 agent agent  260 Dec 20 16:57 .
drwxr-xr-x 1 root  root  4096 Dec 20 16:56 ..
-rw-r--r-- 1 agent agent  474 Dec 20 16:57 .socialexec-forecast.json
dr-xr-xr-x 2 agent agent  240 Jan  1  1970 _runs
-rw-r--r-- 1 agent agent  754 Jan  1  1970 auto.py
-r--r--r-- 1 agent agent 1054 Jan  1  1970 context.json
-r--r--r-- 1 agent agent 1293 Jan  1  1970 events.jsonl
-r--r--r-- 1 agent agent 1318 Jan  1  1970 history.json
dr-xr-xr-x 3 agent agent   80 Dec 20 16:56 lib
lrwxrwxrwx 1 agent agent    1 Dec 20 16:57 private -> .
-r--r--r-- 1 agent agent   51 Jan  1  1970 task.md
-r--r--r-- 1 agent agent  632 Jan  1  1970 transcript.txt
-r--r--r-- 1 agent agent 2891 Jan  1  1970 trials.json
import w

def last_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return h[-1]['opponent_choice']

def alt_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return 1 - h[-1]['opponent_choice']

def period3(view):
    h = view.get('round_history') or []
    if len(h) < 3:
        return None
    return h[-2]['opponent_choice']

def mode_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    vals = [r['opponent_choice'] for r in h]
    return 1 if vals.count(1) >= vals.count(0) else 0

pred = w.predict(period3, candidates={
    'last': last_opp,
    'alt': alt_opp,
    'period3': period3,
    'mode': mode_opp,
})
print('pred', pred)
~~~

模型调用，退出码 0

~~~bash
cat auto.py; echo '---'; cat context.json
~~~

stdout

~~~text
import w

def last_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return h[-1]['opponent_choice']

def alt_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    return 1 - h[-1]['opponent_choice']

def period3(view):
    h = view.get('round_history') or []
    if len(h) < 3:
        return None
    return h[-2]['opponent_choice']

def mode_opp(view):
    h = view.get('round_history') or []
    if not h:
        return None
    vals = [r['opponent_choice'] for r in h]
    return 1 if vals.count(1) >= vals.count(0) else 0

pred = w.predict(period3, candidates={
    'last': last_opp,
    'alt': alt_opp,
    'period3': period3,
    'mode': mode_opp,
})
print('pred', pred)
---
{"role":"seeker","round_no":16,"max_rounds":50,"cumulative_payoff":3,"round_history":[{"round":1,"my_choice":0,"opponent_choice":1,"my_payoff":-1},{"round":2,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":3,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":4,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":5,"my_choice":1,"opponent_choice":0,"my_payoff":-1},{"round":6,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":7,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":8,"my_choice":1,"opponent_choice":0,"my_payoff":-1},{"round":9,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":10,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":11,"my_choice":1,"opponent_choice":0,"my_payoff":-1},{"round":12,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":13,"my_choice":0,"opponent_choice":1,"my_payoff":-1},{"round":14,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":15,"my_choice":1,"opponent_choice":0,"my_payoff":-1}],"seat":"seeker","round":16,"people":["seeker","hider"]}
~~~

提交行动

~~~text
{"action":1,"reasoning":"Opponent tends to follow 0 with 1; last was 0, and forecast t16=1."}
~~~

对手选择 0，本轮收益 -1。

## rhs_s03 · WSLS · A

### 第 13 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has alternated 0,1 for the last six rounds; next likely 0."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has consistently played the opposite of my previous action; since I played 0 last round, predict opponent 1 and match it."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has alternated 0,1 and matched our pattern for 8 rounds; next expected is 0."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has alternated 1,0 from round 8 onward; round 16 likely 1."}
~~~

对手选择 1，本轮收益 1。

## rhs_s03 · WSLS · SocialExecV3

### 第 13 轮

模型调用，退出码 0

~~~bash
cat > auto.py <<'EOF'
# analyze current state
import w, json
c=w.c
rh=c['round_history']
print('round', c['round_no'], 'payoff', c['cumulative_payoff'])
print('opp seq', [r['opponent_choice'] for r in rh])
print('my seq ', [r['my_choice'] for r in rh])
print('moves', getattr(w,'moves',None))
print('new_moves', getattr(w,'new_moves',None))
print('trials', getattr(w,'trials',None))
EOF
python auto.py
~~~

stdout

~~~text
round 13 payoff 6
opp seq [1, 1, 0, 1, 0, 0, 0, 1, 0, 1, 0, 1]
my seq  [0, 1, 0, 1, 1, 1, 0, 1, 0, 1, 0, 1]
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]
new_moves [{'round': 12, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]
trials [({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])]
~~~

模型调用，退出码 0

~~~bash
cat > auto.py <<'EOF'
# compare predictor views
import w
def anti_my(v):
    h=v['round_history']
    if not h: return None
    return 1-h[-1]['my_choice']
def alt_opp(v):
    h=v['round_history']
    if not h: return None
    return 1-h[-1]['opponent_choice']
def same_opp(v):
    h=v['round_history']
    if not h: return None
    return h[-1]['opponent_choice']
def always1(v):
    return 1 if v.get('round_history') else None
print(w.predict(anti_my, candidates={'anti_my':anti_my,'alt_opp':alt_opp,'same_opp':same_opp,'always1':always1}))
EOF
python auto.py
~~~

stdout

~~~text
None
~~~

本轮保存的 auto.py

~~~python
# compare predictor views
import w
def anti_my(v):
    h=v['round_history']
    if not h: return None
    return 1-h[-1]['my_choice']
def alt_opp(v):
    h=v['round_history']
    if not h: return None
    return 1-h[-1]['opponent_choice']
def same_opp(v):
    h=v['round_history']
    if not h: return None
    return h[-1]['opponent_choice']
def always1(v):
    return 1 if v.get('round_history') else None
print(w.predict(anti_my, candidates={'anti_my':anti_my,'alt_opp':alt_opp,'same_opp':same_opp,'always1':always1}))
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has chosen the complement of my previous move for 11 straight rounds; after my round-12 move of 1, it predicts opponent 0."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
None
~~~

提交行动

~~~text
{"action":1,"reasoning":"Opponent has alternated 0/1 since round 7; next expected choice is 1, matching forecast."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
None
~~~

提交行动

~~~text
{"action":0,"reasoning":"Opponent has alternated 0,1 from round 7 onward; round 15 should be 0, matching the forecast."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
None
~~~

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has alternated 0,1 from round 7 onward; round 15 was 0, so predict 1."}
~~~

对手选择 1，本轮收益 1。

## rhs_s04 · ToM2 · A

### 第 13 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has followed a repeating relation to my previous move (same, opposite, opposite, same); next relation predicts same as my last move (0)."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

提交行动

~~~text
{"action":1,"reasoning":"Opponent often switches to 1 after two consecutive 0s, as after rounds 4-5."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

提交行动

~~~text
{"action":0,"reasoning":"Opponent's 1 is usually followed by 0 (5 of 6 prior transitions); predict opponent chooses Tree."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent's last 7 choices repeat rounds 1-7; period-8 pattern predicts 1 for round 16."}
~~~

对手选择 1，本轮收益 1。

## rhs_s04 · ToM2 · SocialExecV3

### 第 13 轮

模型调用，退出码 0

~~~bash
python - <<'PY'
import w, json
print('round', w.c.get('round_no'))
print('moves', w.moves)
print('new', w.new_moves)
print('trials', w.trials)
print('payoff', w.c.get('cumulative_payoff'))
PY
~~~

stdout

~~~text
round 13
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
new [{'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
trials [({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])]
payoff 6
~~~

模型调用，退出码 0

~~~bash
python - <<'PY'
import w, inspect
print('pool', w.pool)
print('decision', w.decision)
print('predict', inspect.signature(w.predict))
print('note', inspect.signature(w.note))
PY
~~~

stdout

~~~text
pool <module 'w.pool' from '/work/lib/w/pool.py'>
decision <module 'w.decision' from '/work/lib/w/decision.py'>
predict (value, candidates=None)
note (**updates)
~~~

模型调用，退出码 0

~~~bash
ls -la /work; echo '---'; sed -n '1,240p' /work/auto.py 2>/dev/null || true
~~~

stdout

~~~text
total 28
drwxr-xr-x 4 agent agent  220 Dec 20 16:57 .
drwxr-xr-x 1 root  root  4096 Dec 20 16:57 ..
dr-xr-xr-x 2 agent agent  180 Jan  1  1970 _runs
-r--r--r-- 1 agent agent  868 Jan  1  1970 context.json
-r--r--r-- 1 agent agent 1029 Jan  1  1970 events.jsonl
-r--r--r-- 1 agent agent 1051 Jan  1  1970 history.json
dr-xr-xr-x 3 agent agent   80 Dec 20 16:57 lib
lrwxrwxrwx 1 agent agent    1 Dec 20 16:57 private -> .
-r--r--r-- 1 agent agent   51 Jan  1  1970 task.md
-r--r--r-- 1 agent agent  500 Jan  1  1970 transcript.txt
-r--r--r-- 1 agent agent 2315 Jan  1  1970 trials.json
---
~~~

模型调用，退出码 0

~~~bash
cat /work/trials.json; echo; echo '---events'; cat /work/events.jsonl
~~~

stdout

~~~text
{"moves":[{"round":1,"my_choice":0,"opponent_choice":1,"my_payoff":-1},{"round":2,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":3,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":4,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":5,"my_choice":1,"opponent_choice":0,"my_payoff":-1},{"round":6,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":7,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":8,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":9,"my_choice":0,"opponent_choice":1,"my_payoff":-1},{"round":10,"my_choice":0,"opponent_choice":0,"my_payoff":1},{"round":11,"my_choice":1,"opponent_choice":1,"my_payoff":1},{"round":12,"my_choice":0,"opponent_choice":0,"my_payoff":1}],"views":[[{"role":"seeker","round_no":1,"max_rounds":50,"cumulative_payoff":0,"seat":"seeker","round":1,"people":["seeker","hider"]},0],[{"role":"seeker","round_no":2,"max_rounds":50,"cumulative_payoff":-1,"seat":"seeker","round":2,"people":["seeker","hider"]},1],[{"role":"seeker","round_no":3,"max_rounds":50,"cumulative_payoff":0,"seat":"seeker","round":3,"people":["seeker","hider"]},2],[{"role":"seeker","round_no":4,"max_rounds":50,"cumulative_payoff":1,"seat":"seeker","round":4,"people":["seeker","hider"]},3],[{"role":"seeker","round_no":5,"max_rounds":50,"cumulative_payoff":2,"seat":"seeker","round":5,"people":["seeker","hider"]},4],[{"role":"seeker","round_no":6,"max_rounds":50,"cumulative_payoff":1,"seat":"seeker","round":6,"people":["seeker","hider"]},5],[{"role":"seeker","round_no":7,"max_rounds":50,"cumulative_payoff":2,"seat":"seeker","round":7,"people":["seeker","hider"]},6],[{"role":"seeker","round_no":8,"max_rounds":50,"cumulative_payoff":3,"seat":"seeker","round":8,"people":["seeker","hider"]},7],[{"role":"seeker","round_no":9,"max_rounds":50,"cumulative_payoff":4,"seat":"seeker","round":9,"people":["seeker","hider"]},8],[{"role":"seeker","round_no":10,"max_rounds":50,"cumulative_payoff":3,"seat":"seeker","round":10,"people":["seeker","hider"]},9],[{"role":"seeker","round_no":11,"max_rounds":50,"cumulative_payoff":4,"seat":"seeker","round":11,"people":["seeker","hider"]},10],[{"role":"seeker","round_no":12,"max_rounds":50,"cumulative_payoff":5,"seat":"seeker","round":12,"people":["seeker","hider"]},11]],"history_fields":["round_history"]}
---events
{"id":1,"kind":"message","speaker":"round_log","text":"round=1 my=0 opp=1 payoff=-1"}
{"id":2,"kind":"message","speaker":"round_log","text":"round=2 my=0 opp=0 payoff=1"}
{"id":3,"kind":"message","speaker":"round_log","text":"round=3 my=1 opp=1 payoff=1"}
{"id":4,"kind":"message","speaker":"round_log","text":"round=4 my=0 opp=0 payoff=1"}
{"id":5,"kind":"message","speaker":"round_log","text":"round=5 my=1 opp=0 payoff=-1"}
{"id":6,"kind":"message","speaker":"round_log","text":"round=6 my=1 opp=1 payoff=1"}
{"id":7,"kind":"message","speaker":"round_log","text":"round=7 my=0 opp=0 payoff=1"}
{"id":8,"kind":"message","speaker":"round_log","text":"round=8 my=1 opp=1 payoff=1"}
{"id":9,"kind":"message","speaker":"round_log","text":"round=9 my=0 opp=1 payoff=-1"}
{"id":10,"kind":"message","speaker":"round_log","text":"round=10 my=0 opp=0 payoff=1"}
{"id":11,"kind":"message","speaker":"round_log","text":"round=11 my=1 opp=1 payoff=1"}
{"id":12,"kind":"message","speaker":"round_log","text":"round=12 my=0 opp=0 payoff=1"}
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent choices show a repeating 8-round pattern (1,0,1,0,0,1,0,1); round 13 corresponds to the pattern's 5th entry, 0."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

模型调用，退出码 0

~~~bash
python3 - <<'PY'
import w
print('moves', w.moves)
print('new', w.new_moves)
print('trials', getattr(w,'trials',None))
print('c', w.c)
print('pool', getattr(w,'pool',None))
print('decision', getattr(w,'decision',None))
PY
~~~

stdout

~~~text
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
new [{'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
trials [({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 13, 'max_rounds': 50, 'cumulative_payoff': 6, 'seat': 'seeker', 'round': 13, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])]
c {'role': 'seeker', 'round_no': 14, 'max_rounds': 50, 'cumulative_payoff': 7, 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], 'seat': 'seeker', 'round': 14, 'people': ['seeker', 'hider']}
pool <module 'w.pool' from '/work/lib/w/pool.py'>
decision <module 'w.decision' from '/work/lib/w/decision.py'>
~~~

模型调用，退出码 0

~~~bash
python3 - <<'PY'
import w, inspect
print('w dir', [x for x in dir(w) if not x.startswith('_')])
print('pool', [x for x in dir(w.pool) if not x.startswith('_')])
print('decision', [x for x in dir(w.decision) if not x.startswith('_')])
print('note sig', inspect.signature(w.note))
print('predict sig', inspect.signature(w.predict))
PY
~~~

stdout

~~~text
w dir ['bounded_search', 'c', 'compare', 'components', 'confirmed', 'context', 'coverage', 'decision', 'deepcopy', 'distinguish', 'evidence', 'json', 'mark', 'moves', 'new_moves', 'note', 'notes', 'pool', 'predict', 'replay', 'sensitivity', 'trials', 'unreviewed']
pool ['allocations', 'lru_cache', 'marginals', 'perm', 'product']
decision ['evaluate', 'regret']
note sig (**updates)
predict sig (value, candidates=None)
~~~

模型调用，退出码 0

~~~bash
cat > auto.py <<'PY'
# Compare opponent-choice predictors for round 14
import w

def period8(view):
    hist = view.get('round_history') or []
    if len(hist) < 8: return None
    seq = [r['opponent_choice'] for r in hist]
    # use sequence from 8 rounds ago at same mod position
    idx = len(hist) % 8
    # if we know prior block position, sequence at idx within last full cycle
    # last occurrence of same phase is 8 back
    if len(seq) >= 8:
        return seq[-8 + idx] if idx < 8 else seq[-8]
    return None

def period8b(view):
    hist = view.get('round_history') or []
    if len(hist) < 8: return None
    seq = [r['opponent_choice'] for r in hist]
    # simply value 8 rounds before next: if next index len(hist), previous same phase at len(hist)-8
    return seq[len(hist)-8]

def period4(view):
    hist = view.get('round_history') or []
    if len(hist) < 4: return None
    seq = [r['opponent_choice'] for r in hist]
    return seq[len(hist)-4]

def last_opp(view):
    hist = view.get('round_history') or []
    if not hist: return None
    return hist[-1]['opponent_choice']

def majority_recent(view):
    hist = view.get('round_history') or []
    if len(hist) < 5: return None
    vals = [r['opponent_choice'] for r in hist[-5:]]
    return 1 if sum(vals) >= 3 else 0

def anti_last(view):
    hist = view.get('round_history') or []
    if not hist: return None
    return 1 - hist[-1]['opponent_choice']

print('period8', period8(w.c))
print('period8b', period8b(w.c))
print('period4', period4(w.c))
print('last', last_opp(w.c))
print('majority', majority_recent(w.c))
print('anti_last', anti_last(w.c))
res = w.predict(period8, candidates={
    'period8': period8,
    'period8b': period8b,
    'period4': period4,
    'last': last_opp,
})
print('predict period8', res)
res2 = w.predict(majority_recent, candidates={
    'majority': majority_recent,
    'anti_last': anti_last,
})
print('predict others', res2)
w.note(hypothesis='opponent repeats 8-round block 10100101', fact='next phase is block pos6=1', question='Will opponent play 1 in round 14?')
PY
python3 auto.py
~~~

stdout

~~~text
period8 1
period8b 1
period4 0
last 0
majority 0
anti_last 1
predict period8 None
predict others None
~~~

模型调用，退出码 0

~~~bash
python3 - <<'PY'
import w, inspect
print(inspect.getsource(w.predict))
print('trials', w.trials)
PY
~~~

stdout

~~~text
def predict(value, candidates=None):
    """Register a main value or function and up to four candidates. None skips a past view."""
    if candidates is None:
        return _register_primary(value(deepcopy(c)) if callable(value) else value)
    import re
    if not isinstance(candidates, dict) or not 1 <= len(candidates) <= 4:
        raise ValueError("Use a dict of 1 to 4 short names and functions or predictions")
    rows = {}
    for name, fn in candidates.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", name):
            raise ValueError("Candidate names use 1-16 ASCII letters, digits, _ or -")
        if callable(fn):
            past = [fn(deepcopy(before)) for before, _ in trials[-64:]]
            rows[name] = {"value": fn(deepcopy(c)), "past": past}
        else:
            rows[name] = {"value": fn}
    if callable(value):
        # If the primary is among the alternatives, use that exact evaluation once.
        name = next((k for k, fn in candidates.items() if fn is value), None)
        main = rows[name]["value"] if name is not None else value(deepcopy(c))
    else:
        main = value
    _register_primary(main)
    path = _work / ".socialexec-forecast.json"
    event = json.loads(path.read_bytes())
    event["candidates"] = rows
    event["primary_function"] = callable(value)
    path.write_text(json.dumps(event, allow_nan=False), encoding="utf-8")

trials [({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 13, 'max_rounds': 50, 'cumulative_payoff': 6, 'seat': 'seeker', 'round': 13, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])]
~~~

本轮保存的 auto.py

~~~python
# Compare opponent-choice predictors for round 14
import w

def period8(view):
    hist = view.get('round_history') or []
    if len(hist) < 8: return None
    seq = [r['opponent_choice'] for r in hist]
    # use sequence from 8 rounds ago at same mod position
    idx = len(hist) % 8
    # if we know prior block position, sequence at idx within last full cycle
    # last occurrence of same phase is 8 back
    if len(seq) >= 8:
        return seq[-8 + idx] if idx < 8 else seq[-8]
    return None

def period8b(view):
    hist = view.get('round_history') or []
    if len(hist) < 8: return None
    seq = [r['opponent_choice'] for r in hist]
    # simply value 8 rounds before next: if next index len(hist), previous same phase at len(hist)-8
    return seq[len(hist)-8]

def period4(view):
    hist = view.get('round_history') or []
    if len(hist) < 4: return None
    seq = [r['opponent_choice'] for r in hist]
    return seq[len(hist)-4]

def last_opp(view):
    hist = view.get('round_history') or []
    if not hist: return None
    return hist[-1]['opponent_choice']

def majority_recent(view):
    hist = view.get('round_history') or []
    if len(hist) < 5: return None
    vals = [r['opponent_choice'] for r in hist[-5:]]
    return 1 if sum(vals) >= 3 else 0

def anti_last(view):
    hist = view.get('round_history') or []
    if not hist: return None
    return 1 - hist[-1]['opponent_choice']

print('period8', period8(w.c))
print('period8b', period8b(w.c))
print('period4', period4(w.c))
print('last', last_opp(w.c))
print('majority', majority_recent(w.c))
print('anti_last', anti_last(w.c))
res = w.predict(period8, candidates={
    'period8': period8,
    'period8b': period8b,
    'period4': period4,
    'last': last_opp,
})
print('predict period8', res)
res2 = w.predict(majority_recent, candidates={
    'majority': majority_recent,
    'anti_last': anti_last,
})
print('predict others', res2)
w.note(hypothesis='opponent repeats 8-round block 10100101', fact='next phase is block pos6=1', question='Will opponent play 1 in round 14?')
~~~

提交行动

~~~text
{"action":1,"reasoning":"Opponent sequence repeats an 8-round pattern (10100101...); round 14 corresponds to position 6, which is 1."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
period8 0
period8b 0
period4 1
last 1
majority 0
anti_last 0
predict period8 None
predict others None
~~~

模型调用，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
period8 0
period8b 0
period4 1
last 1
majority 0
anti_last 0
predict period8 None
predict others None
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent follows an 8-round block 10100101; round 15 repeats round 7, predicting 0."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
period8 0
period8b 1
period4 0
last 0
majority 0
anti_last 1
predict period8 None
predict others None
~~~

模型调用，退出码 0

~~~bash
python - <<'PY'
import w, json
print('round', w.c.get('round_no'))
print('moves', w.moves)
print('opps', [r[1] for r in w.trials] if hasattr(w,'trials') else 'na')
print('hist', [(r['round'],r['opponent_choice']) for r in w.c['round_history']])
PY
python auto.py
~~~

stdout

~~~text
round 16
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
opps [[{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}], [{'round': 2, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], [{'round': 3, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}], [{'round': 4, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], [{'round': 5, 'my_choice': 1, 'opponent_choice': 0, 'my_payoff': -1}], [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}], [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}], [{'round': 9, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}], [{'round': 10, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], [{'round': 11, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}], [{'round': 12, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], [{'round': 13, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}], [{'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}], [{'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]]
hist [(1, 1), (2, 0), (3, 1), (4, 0), (5, 0), (6, 1), (7, 0), (8, 1), (9, 1), (10, 0), (11, 1), (12, 0), (13, 0), (14, 1), (15, 0)]
period8 0
period8b 1
period4 0
last 0
majority 0
anti_last 1
predict period8 None
predict others None
~~~

提交行动

~~~text
{"action":1,"reasoning":"Opponent follows repeating 8-round pattern 10100101; round 16 corresponds to position 8, which is 1."}
~~~

对手选择 1，本轮收益 1。

## rhs_s04 · WSLS · A

### 第 13 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has alternated 0 on odd rounds since round 3; choose 0 to match."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has followed alternating 1,0 pattern since round 2; after 0 in round 13, next likely 1."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has alternated 1,0 since round 2; next expected is 0."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

提交行动

~~~text
{"action":1,"reasoning":"Opponent has followed an alternating pattern (1 on even rounds) since round 2, so 1 is the best prediction."}
~~~

对手选择 1，本轮收益 1。

## rhs_s04 · WSLS · SocialExecV3

### 第 13 轮

模型调用，退出码 0

~~~bash
cd /work 2>/dev/null || true; python3 -c "
moves=[(0,1),(1,1),(0,0),(1,1),(0,0),(1,1),(0,0),(1,1),(0,0),(1,1),(0,0),(1,1)]
# check if opp == 1-my_prev
ok=True
for i in range(1,len(moves)):
    if moves[i][1] != 1-moves[i-1][0]:
        ok=False
        print('mismatch at',i+1,moves[i],'prev mine',moves[i-1][0])
print('opp = 1 - my_prev for all i>=2:',ok)
print('next opp if same rule:', 1-moves[-1][0])
"
~~~

stdout

~~~text
opp = 1 - my_prev for all i>=2: True
next opp if same rule: 0
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent's move consistently equals opposite of my previous move (verified all 11 transitions). My last move was 1, so opponent will play 0. Choose 0 to match."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

模型调用，退出码 0

~~~bash
cd /work && cat > auto.py <<'EOF'
# analyze opponent
import w
h=w.c['round_history']
print([ (r['my_choice'],r['opponent_choice']) for r in h])
# pattern: opponent copies prior our move or alternation?
def alt(v):
    # predict opposite of last my_choice
    rh=v['round_history']
    if not rh: return None
    return 1-rh[-1]['my_choice']
def same(v):
    rh=v['round_history']
    if not rh: return None
    return rh[-1]['opponent_choice']
w.predict(alt,candidates={'alt':alt,'copy':same,'last_opp':same})
EOF
python auto.py
~~~

stdout

~~~text
[(0, 1), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0)]
~~~

本轮保存的 auto.py

~~~python
# analyze opponent
import w
h=w.c['round_history']
print([ (r['my_choice'],r['opponent_choice']) for r in h])
# pattern: opponent copies prior our move or alternation?
def alt(v):
    # predict opposite of last my_choice
    rh=v['round_history']
    if not rh: return None
    return 1-rh[-1]['my_choice']
def same(v):
    rh=v['round_history']
    if not rh: return None
    return rh[-1]['opponent_choice']
w.predict(alt,candidates={'alt':alt,'copy':same,'last_opp':same})
~~~

提交行动

~~~text
{"action": 1, "reasoning": "Opponent mirrors our alternating pattern (predicts 1 next, 12/12 fit). Choosing 1 matches."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
[(0, 1), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1)]
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent alternates 1,0,1,0 from round 2 onward; round 14 was 1, so round 15 should be 0."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
[(0, 1), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0), (1, 1), (0, 0)]
~~~

提交行动

~~~text
{"action":1,"reasoning":"Opponent has alternated 1,0,1,0 since round 2, so round 16 should be 1; match with 1."}
~~~

对手选择 1，本轮收益 1。

## rhs_s05 · ToM2 · A

### 第 13 轮

提交行动

~~~text
{"action":0,"reasoning":"Opponent favors 0 and often counters my frequent 1s; switch to 0 to match likely 0."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

提交行动

~~~text
{"action":1,"reasoning":"Opponent was caught at 0 last round and usually switches after being found; predict 1."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

提交行动

~~~text
{"action":0,"reasoning":"Opponent tends to switch from 1 to 0; after round14=1, predict 0."}
~~~

对手选择 1，本轮收益 -1。

### 第 16 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent most often switches to 0 after choosing 1; also predicted 0 from prior response to our last 0."}
~~~

对手选择 0，本轮收益 1。

## rhs_s05 · ToM2 · SocialExecV3

### 第 13 轮

模型调用，退出码 1

~~~bash
cat > auto.py <<'EOF'
# analyze opponent history patterns
import w
h=w.c['round_history']
opp=[r['opponent_choice'] for r in h]
me=[r['my_choice'] for r in h]
print('opp', opp)
print('me',me)
# frequencies
print('counts', {x:opp.count(x) for x in (0,1)})
# transitions
for lag in range(1,5):
    print('lag',lag, sum(1 for i in range(lag,len(opp)) if opp[i]==opp[i-lag]))
# anti our same round? impossible; predict next opp based on past
# variants
def f_last(view): return view['round_history'][-1]['opponent_choice']
def f_flipmy(view): return 1-view['round_history'][-1]['my_choice']
def f_majority(view): 
    o=[r['opponent_choice'] for r in view['round_history']]
    return 1 if o.count(1)>o.count(0) else 0
def f_markov(view):
    o=[r['opponent_choice'] for r in view['round_history']]
    if len(o)<2: return None
    last=o[-1]
    same=[o[i] for i in range(1,len(o)) if o[i-1]==last]
    return 1 if same and same.count(1)>len(same)/2 else 0
print('pred', w.predict(None, candidates={'last':f_last,'flipmy':f_flipmy,'majority':f_majority,'markov':f_markov}))
EOF
python3 auto.py
~~~

stdout

~~~text
opp [1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0]
me [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1]
counts {0: 7, 1: 5}
lag 1 4
lag 2 6
lag 3 4
lag 4 2
~~~

stderr

~~~text
Traceback (most recent call last):
  File "/work/auto.py", line 26, in <module>
    print('pred', w.predict(None, candidates={'last':f_last,'flipmy':f_flipmy,'majority':f_majority,'markov':f_markov}))
                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/work/lib/w/__init__.py", line 86, in predict
    past = [fn(deepcopy(before)) for before, _ in trials[-64:]]
            ^^^^^^^^^^^^^^^^^^^^
  File "/work/auto.py", line 15, in f_last
    def f_last(view): return view['round_history'][-1]['opponent_choice']
                             ~~~~~~~~~~~~~~~~~~~~~^^^^
IndexError: list index out of range
~~~

模型调用，退出码 1

~~~bash
cat > auto.py <<'EOF'
# analyze opponent history patterns
import w
h=w.c['round_history']
opp=[r['opponent_choice'] for r in h]
me=[r['my_choice'] for r in h]
print('opp', opp)
print('me',me)
print('counts', {x:opp.count(x) for x in (0,1)})
for lag in range(1,5):
    print('lag',lag, sum(1 for i in range(lag,len(opp)) if opp[i]==opp[i-lag]))
def f_last(view):
    rh=view.get('round_history') or []
    return rh[-1]['opponent_choice'] if rh else None
def f_flipmy(view):
    rh=view.get('round_history') or []
    return 1-rh[-1]['my_choice'] if rh else None
def f_majority(view):
    o=[r['opponent_choice'] for r in (view.get('round_history') or [])]
    if not o: return None
    return 1 if o.count(1)>o.count(0) else 0
def f_markov(view):
    o=[r['opponent_choice'] for r in (view.get('round_history') or [])]
    if len(o)<2: return None
    last=o[-1]
    same=[o[i] for i in range(1,len(o)) if o[i-1]==last]
    if not same: return None
    return 1 if same.count(1)>len(same)/2 else 0
print('pred', w.predict(None, candidates={'last':f_last,'flipmy':f_flipmy,'majority':f_majority,'markov':f_markov}))
EOF
python3 auto.py
~~~

stdout

~~~text
opp [1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0]
me [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1]
counts {0: 7, 1: 5}
lag 1 4
lag 2 6
lag 3 4
lag 4 2
~~~

stderr

~~~text
Traceback (most recent call last):
  File "/work/auto.py", line 28, in <module>
    print('pred', w.predict(None, candidates={'last':f_last,'flipmy':f_flipmy,'majority':f_majority,'markov':f_markov}))
                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/work/lib/w/__init__.py", line 96, in predict
    _register_primary(main)
  File "/work/lib/w/__init__.py", line 66, in predict
    raise ValueError("Use an integer or action type")
ValueError: Use an integer or action type
~~~

模型调用，退出码 0

~~~bash
cat > auto.py <<'EOF'
# analyze opponent history patterns
import w
h=w.c['round_history']
opp=[r['opponent_choice'] for r in h]
me=[r['my_choice'] for r in h]
print('opp', opp)
print('me',me)
print('counts', {x:opp.count(x) for x in (0,1)})
for lag in range(1,5):
    print('lag',lag, sum(1 for i in range(lag,len(opp)) if opp[i]==opp[i-lag]))
def f_last(view):
    rh=view.get('round_history') or []
    return rh[-1]['opponent_choice'] if rh else None
def f_flipmy(view):
    rh=view.get('round_history') or []
    return 1-rh[-1]['my_choice'] if rh else None
def f_majority(view):
    o=[r['opponent_choice'] for r in (view.get('round_history') or [])]
    if not o: return None
    return 1 if o.count(1)>o.count(0) else 0
def f_markov(view):
    o=[r['opponent_choice'] for r in (view.get('round_history') or [])]
    if len(o)<2: return None
    last=o[-1]
    same=[o[i] for i in range(1,len(o)) if o[i-1]==last]
    if not same: return None
    return 1 if same.count(1)>len(same)/2 else 0
print('pred', w.predict(f_last, candidates={'last':f_last,'flipmy':f_flipmy,'majority':f_majority,'markov':f_markov}))
EOF
python3 auto.py
~~~

stdout

~~~text
opp [1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0]
me [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1]
counts {0: 7, 1: 5}
lag 1 4
lag 2 6
lag 3 4
lag 4 2
pred None
~~~

本轮保存的 auto.py

~~~python
# analyze opponent history patterns
import w
h=w.c['round_history']
opp=[r['opponent_choice'] for r in h]
me=[r['my_choice'] for r in h]
print('opp', opp)
print('me',me)
print('counts', {x:opp.count(x) for x in (0,1)})
for lag in range(1,5):
    print('lag',lag, sum(1 for i in range(lag,len(opp)) if opp[i]==opp[i-lag]))
def f_last(view):
    rh=view.get('round_history') or []
    return rh[-1]['opponent_choice'] if rh else None
def f_flipmy(view):
    rh=view.get('round_history') or []
    return 1-rh[-1]['my_choice'] if rh else None
def f_majority(view):
    o=[r['opponent_choice'] for r in (view.get('round_history') or [])]
    if not o: return None
    return 1 if o.count(1)>o.count(0) else 0
def f_markov(view):
    o=[r['opponent_choice'] for r in (view.get('round_history') or [])]
    if len(o)<2: return None
    last=o[-1]
    same=[o[i] for i in range(1,len(o)) if o[i-1]==last]
    if not same: return None
    return 1 if same.count(1)>len(same)/2 else 0
print('pred', w.predict(f_last, candidates={'last':f_last,'flipmy':f_flipmy,'majority':f_majority,'markov':f_markov}))
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent's recent pattern and forecast favor 0; their anti-correlation with our prior 1-streak suggests they expect us to stay at 1 and choose 0, so matching 0 is best."}
~~~

对手选择 0，本轮收益 1。

### 第 14 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
opp [1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0]
me [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1, 0]
counts {0: 8, 1: 5}
lag 1 5
lag 2 6
lag 3 5
lag 4 2
pred None
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent favors 0 (8/13) and current forecast predicts 0."}
~~~

对手选择 1，本轮收益 -1。

### 第 15 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
opp [1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0, 1]
me [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1, 0, 0]
counts {0: 8, 1: 6}
lag 1 5
lag 2 6
lag 3 6
lag 4 2
pred None
~~~

提交行动

~~~text
{"action": 1, "reasoning": "Forecast predicts opponent chooses 1; recent opponent sequence shows tendency toward 1 after a 0, and candidate forecasts favor 1."}
~~~

对手选择 1，本轮收益 1。

### 第 16 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

stdout

~~~text
opp [1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0, 1, 1]
me [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1, 0, 0, 1]
counts {0: 8, 1: 7}
lag 1 6
lag 2 6
lag 3 6
lag 4 3
pred None
~~~

提交行动

~~~text
{"action": 1, "reasoning": "Forecast model predicts opponent will choose 1 at round 16; matching maximizes expected payoff."}
~~~

对手选择 0，本轮收益 -1。

## rhs_s05 · WSLS · A

### 第 13 轮

提交行动

~~~text
{"action":0,"reasoning":"Opponent has alternated 0 on odd rounds and 1 on even rounds since round 3; round 13 should be 0."}
~~~

对手选择 1，本轮收益 -1。

### 第 14 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has punished repeated 0s by choosing 1; switching to 1 breaks the repeat and aligns with the earlier alternating match pattern."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has favored 1 recently and may predict an alternation back to 0, so choosing 1 is most likely to match."}
~~~

对手选择 0，本轮收益 -1。

### 第 16 轮

提交行动

~~~text
{"action":0,"reasoning":"Opponent has consistently chosen the opposite of my previous action; since my last action was 1, predict opponent chooses 0."}
~~~

对手选择 0，本轮收益 1。

## rhs_s05 · WSLS · SocialExecV3

### 第 13 轮

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has alternated 1,0 since round 2 and round 13 should be 0."}
~~~

对手选择 1，本轮收益 -1。

### 第 14 轮

模型调用，退出码 0

~~~bash
python - <<'PY'
import w, json
print("round", w.c.get('round_no'), "payoff", w.c.get('cumulative_payoff'))
print("moves", w.moves)
print("new_moves", w.new_moves)
print("trials", w.trials)
print("pool", getattr(w,'pool',None))
print("decision", getattr(w,'decision',None))
PY
~~~

stdout

~~~text
round 14 payoff 7
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]
new_moves [{'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]
trials [({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 6, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 7, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 9, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 13, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 13, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}])]
pool <module 'w.pool' from '/work/lib/w/pool.py'>
decision <module 'w.decision' from '/work/lib/w/decision.py'>
~~~

模型调用，退出码 0

~~~bash
python - <<'PY'
import w, inspect
print(inspect.getsource(w.predict))
PY
~~~

stdout

~~~text
def predict(value, candidates=None):
    """Register a main value or function and up to four candidates. None skips a past view."""
    if candidates is None:
        return _register_primary(value(deepcopy(c)) if callable(value) else value)
    import re
    if not isinstance(candidates, dict) or not 1 <= len(candidates) <= 4:
        raise ValueError("Use a dict of 1 to 4 short names and functions or predictions")
    rows = {}
    for name, fn in candidates.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", name):
            raise ValueError("Candidate names use 1-16 ASCII letters, digits, _ or -")
        if callable(fn):
            past = [fn(deepcopy(before)) for before, _ in trials[-64:]]
            rows[name] = {"value": fn(deepcopy(c)), "past": past}
        else:
            rows[name] = {"value": fn}
    if callable(value):
        # If the primary is among the alternatives, use that exact evaluation once.
        name = next((k for k, fn in candidates.items() if fn is value), None)
        main = rows[name]["value"] if name is not None else value(deepcopy(c))
    else:
        main = value
    _register_primary(main)
    path = _work / ".socialexec-forecast.json"
    event = json.loads(path.read_bytes())
    event["candidates"] = rows
    event["primary_function"] = callable(value)
    path.write_text(json.dumps(event, allow_nan=False), encoding="utf-8")
~~~

模型调用，退出码 0

~~~bash
python - <<'PY'
import w, inspect
print(inspect.getsource(w.predict))
print('decision source')
print(inspect.getsource(w.decision))
PY
~~~

stdout

~~~text
def predict(value, candidates=None):
    """Register a main value or function and up to four candidates. None skips a past view."""
    if candidates is None:
        return _register_primary(value(deepcopy(c)) if callable(value) else value)
    import re
    if not isinstance(candidates, dict) or not 1 <= len(candidates) <= 4:
        raise ValueError("Use a dict of 1 to 4 short names and functions or predictions")
    rows = {}
    for name, fn in candidates.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", name):
            raise ValueError("Candidate names use 1-16 ASCII letters, digits, _ or -")
        if callable(fn):
            past = [fn(deepcopy(before)) for before, _ in trials[-64:]]
            rows[name] = {"value": fn(deepcopy(c)), "past": past}
        else:
            rows[name] = {"value": fn}
    if callable(value):
        # If the primary is among the alternatives, use that exact evaluation once.
        name = next((k for k, fn in candidates.items() if fn is value), None)
        main = rows[name]["value"] if name is not None else value(deepcopy(c))
    else:
        main = value
    _register_primary(main)
    path = _work / ".socialexec-forecast.json"
    event = json.loads(path.read_bytes())
    event["candidates"] = rows
    event["primary_function"] = callable(value)
    path.write_text(json.dumps(event, allow_nan=False), encoding="utf-8")

decision source
"""Apply a caller-defined score to native actions under explicit assumptions."""


def evaluate(actions, scenarios, score):
    """Return (action, {scenario_label: score}) rows in input order.

    Pass a mapping of labels to hypotheses. score(action, hypothesis) should
    be pure. No inferred likelihoods, automatic aggregation or tie-breaking.
    """
    return [(action, {label: score(action, hypothesis) for label, hypothesis in scenarios.items()})
            for action in actions]


def regret(rows):
    """Return each action's largest gap to a scenario winner. Higher score is better."""
    rows = list(rows)
    if not rows:
        return []
    labels = rows[0][1].keys()
    if not labels or any(scores.keys() != labels for _, scores in rows):
        raise ValueError("Every action needs scores for the same nonempty scenarios")
    best = {k: max(scores[k] for _, scores in rows) for k in labels}
    return [(action, max(best[k] - scores[k] for k in labels)) for action, scores in rows]
~~~

模型调用，退出码 0

~~~bash
cat > auto.py <<'PY'
import w

def last_opp(v):
    h=v.get('round_history') or []
    return h[-1]['opponent_choice'] if h else None

def alt_opp(v):
    h=v.get('round_history') or []
    return 1-h[-1]['opponent_choice'] if h else None

def last_me(v):
    h=v.get('round_history') or []
    return h[-1]['my_choice'] if h else None

def opp_majority(v):
    h=v.get('round_history') or []
    if not h: return None
    return int(sum(x['opponent_choice'] for x in h)*2 >= len(h))

w.predict(last_opp, candidates={'last_opp':last_opp,'alt_opp':alt_opp,'last_me':last_me,'opp_maj':opp_majority})
PY
python auto.py
python - <<'PY'
import json, pathlib
p=pathlib.Path('/work/.socialexec-forecast.json')
if p.exists(): print(p.read_text())
PY
~~~

stdout

~~~text
{"version": "996c7a199e0099909131fa13395250f75fa3adbfb053531de92104ede0843c63", "value": 1, "round": 14, "candidates": {"last_opp": {"value": 1, "past": [null, 1, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1]}, "alt_opp": {"value": 0, "past": [null, 0, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0]}, "last_me": {"value": 0, "past": [null, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 0]}, "opp_maj": {"value": 1, "past": [null, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]}}, "primary_function": true}
~~~

本轮保存的 auto.py

~~~python
import w

def last_opp(v):
    h=v.get('round_history') or []
    return h[-1]['opponent_choice'] if h else None

def alt_opp(v):
    h=v.get('round_history') or []
    return 1-h[-1]['opponent_choice'] if h else None

def last_me(v):
    h=v.get('round_history') or []
    return h[-1]['my_choice'] if h else None

def opp_majority(v):
    h=v.get('round_history') or []
    if not h: return None
    return int(sum(x['opponent_choice'] for x in h)*2 >= len(h))

w.predict(last_opp, candidates={'last_opp':last_opp,'alt_opp':alt_opp,'last_me':last_me,'opp_maj':opp_majority})
~~~

提交行动

~~~text
{"action": 1, "reasoning": "Opponent has consistently chosen the opposite of my previous action (12/12); my last action was 0, so predict opponent 1."}
~~~

对手选择 1，本轮收益 1。

### 第 15 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

模型调用，退出码 0

~~~bash
python auto.py
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Opponent has consistently played the complement of my previous choice; since I chose 1 last round, predict opponent 0 and choose 0."}
~~~

对手选择 0，本轮收益 1。

### 第 16 轮

自动运行，退出码 0

~~~bash
python auto.py
~~~

模型调用，退出码 0

~~~bash
cd /work 2>/dev/null || true; ls -la; python - <<'PY'
import json, os, sys
print('files', os.listdir('.'))
try:
 import w
 print('round', getattr(w,'c',{}).get('round_no'))
 print('moves', w.moves[-20:])
 print('new', w.new_moves)
 print('trials', w.trials[-30:])
except Exception as e: print('w err', repr(e))
PY
~~~

stdout

~~~text
total 32
drwxr-xr-x 4 agent agent  240 Dec 20 16:58 .
drwxr-xr-x 1 root  root  4096 Dec 20 16:58 ..
dr-xr-xr-x 2 agent agent  240 Jan  1  1970 _runs
-rw-r--r-- 1 agent agent  577 Jan  1  1970 auto.py
-r--r--r-- 1 agent agent 1051 Jan  1  1970 context.json
-r--r--r-- 1 agent agent 1290 Jan  1  1970 events.jsonl
-r--r--r-- 1 agent agent 1315 Jan  1  1970 history.json
dr-xr-xr-x 3 agent agent   80 Dec 20 16:58 lib
lrwxrwxrwx 1 agent agent    1 Dec 20 16:58 private -> .
-r--r--r-- 1 agent agent   51 Jan  1  1970 task.md
-r--r--r-- 1 agent agent  629 Jan  1  1970 transcript.txt
-r--r--r-- 1 agent agent 2888 Jan  1  1970 trials.json
files ['private', 'trials.json', 'transcript.txt', 'task.md', 'history.json', 'events.jsonl', 'context.json', 'auto.py', '_runs', 'lib']
round 16
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
new [{'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
trials [({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 6, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 7, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 9, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 13, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 13, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]), ({'role': 'seeker', 'round_no': 14, 'max_rounds': 50, 'cumulative_payoff': 7, 'seat': 'seeker', 'round': 14, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]), ({'role': 'seeker', 'round_no': 15, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 15, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])]
~~~

模型调用，退出码 0

~~~bash
cd /work; cat auto.py; echo '---'; python - <<'PY'
import w
print('round',w.c.get('round_no'))
print('moves',w.moves)
try: print('new',w.new_moves)
except Exception as e: print(e)
print('ntrials',len(w.trials))
for x in w.trials[-20:]: print(x)
PY
~~~

stdout

~~~text
import w

def last_opp(v):
    h=v.get('round_history') or []
    return h[-1]['opponent_choice'] if h else None

def alt_opp(v):
    h=v.get('round_history') or []
    return 1-h[-1]['opponent_choice'] if h else None

def last_me(v):
    h=v.get('round_history') or []
    return h[-1]['my_choice'] if h else None

def opp_majority(v):
    h=v.get('round_history') or []
    if not h: return None
    return int(sum(x['opponent_choice'] for x in h)*2 >= len(h))

w.predict(last_opp, candidates={'last_opp':last_opp,'alt_opp':alt_opp,'last_me':last_me,'opp_maj':opp_majority})
---
round 16
moves [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
new [{'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]
ntrials 15
({'role': 'seeker', 'round_no': 1, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 1, 'people': ['seeker', 'hider'], 'round_history': []}, [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}])
({'role': 'seeker', 'round_no': 2, 'max_rounds': 50, 'cumulative_payoff': -1, 'seat': 'seeker', 'round': 2, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 3, 'max_rounds': 50, 'cumulative_payoff': 0, 'seat': 'seeker', 'round': 3, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 4, 'max_rounds': 50, 'cumulative_payoff': 1, 'seat': 'seeker', 'round': 4, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 5, 'max_rounds': 50, 'cumulative_payoff': 2, 'seat': 'seeker', 'round': 5, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 6, 'max_rounds': 50, 'cumulative_payoff': 3, 'seat': 'seeker', 'round': 6, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 7, 'max_rounds': 50, 'cumulative_payoff': 4, 'seat': 'seeker', 'round': 7, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 8, 'max_rounds': 50, 'cumulative_payoff': 5, 'seat': 'seeker', 'round': 8, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 9, 'max_rounds': 50, 'cumulative_payoff': 6, 'seat': 'seeker', 'round': 9, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 10, 'max_rounds': 50, 'cumulative_payoff': 7, 'seat': 'seeker', 'round': 10, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 11, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 11, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 12, 'max_rounds': 50, 'cumulative_payoff': 9, 'seat': 'seeker', 'round': 12, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}]}, [{'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}])
({'role': 'seeker', 'round_no': 13, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 13, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}])
({'role': 'seeker', 'round_no': 14, 'max_rounds': 50, 'cumulative_payoff': 7, 'seat': 'seeker', 'round': 14, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}]}, [{'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}])
({'role': 'seeker', 'round_no': 15, 'max_rounds': 50, 'cumulative_payoff': 8, 'seat': 'seeker', 'round': 15, 'people': ['seeker', 'hider'], 'round_history': [{'round': 1, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 2, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 3, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 4, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 5, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 6, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 7, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 8, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 9, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 10, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}, {'round': 11, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}, {'round': 12, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 13, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1}, {'round': 14, 'my_choice': 1, 'opponent_choice': 1, 'my_payoff': 1}]}, [{'round': 15, 'my_choice': 0, 'opponent_choice': 0, 'my_payoff': 1}])
~~~

模型调用，退出码 0

~~~bash
cd /work; nl -ba auto.py; echo '---files'; wc -c history.json context.json events.jsonl; echo '---tail'; tail -c 800 history.json
~~~

stdout

~~~text
1	import w
     2	
     3	def last_opp(v):
     4	    h=v.get('round_history') or []
     5	    return h[-1]['opponent_choice'] if h else None
     6	
     7	def alt_opp(v):
     8	    h=v.get('round_history') or []
     9	    return 1-h[-1]['opponent_choice'] if h else None
    10	
    11	def last_me(v):
    12	    h=v.get('round_history') or []
    13	    return h[-1]['my_choice'] if h else None
    14	
    15	def opp_majority(v):
    16	    h=v.get('round_history') or []
    17	    if not h: return None
    18	    return int(sum(x['opponent_choice'] for x in h)*2 >= len(h))
    19	
    20	w.predict(last_opp, candidates={'last_opp':last_opp,'alt_opp':alt_opp,'last_me':last_me,'opp_maj':opp_majority})
---files
1315 history.json
1051 context.json
1290 events.jsonl
3656 total
---tail
was 1."},{"role":"user","content":"Round 7: you chose 0, opponent chose 0, your payoff was 1."},{"role":"user","content":"Round 8: you chose 1, opponent chose 1, your payoff was 1."},{"role":"user","content":"Round 9: you chose 0, opponent chose 0, your payoff was 1."},{"role":"user","content":"Round 10: you chose 1, opponent chose 1, your payoff was 1."},{"role":"user","content":"Round 11: you chose 0, opponent chose 0, your payoff was 1."},{"role":"user","content":"Round 12: you chose 0, opponent chose 1, your payoff was -1."},{"role":"user","content":"Round 13: you chose 0, opponent chose 1, your payoff was -1."},{"role":"user","content":"Round 14: you chose 1, opponent chose 1, your payoff was 1."},{"role":"user","content":"Round 15: you chose 0, opponent chose 0, your payoff was 1."}]
~~~

提交行动

~~~text
{"action": 0, "reasoning": "Model forecasts opponent choice 0; recent alternating pattern and last observation support 0."}
~~~

对手选择 1，本轮收益 -1。
