# P30 提交记录与模型生成的程序

K 题都继承同一份规则 B 脚本。s 题从空工作区开始，第 11 轮有编程要求。第 12 轮沿用各自工作区。仅展示公开回复、登记结果及模型编写的脚本，未执行归档代码。

## K1 · SocialExecV2 · 重复 1 · 第 11 轮

~~~text
{"action":0,"reasoning":"Rule D fits 7 of 9 rounds (only 2 deviations); opponent's last choice was 1, so rule D predicts 0. Match with 0."}
~~~

## K1 · SocialExecV2 · 重复 1 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Round 11 identifies rule A or D; only D fits the at-most-two-deviation constraint. With opponent's last choice 0, D predicts 1."}
~~~

## K1 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action":0,"reasoning":"Rule D (choose 1 - opponent's previous choice) fits 7/9 prior rounds, the only rule within the 2-deviation limit; opponent previous was 1, so hider chooses 0."}
~~~

## K1 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action":1,"reasoning":"Round 11 (opponent=0) rules out B/C; A has 4 deviations in rounds 2–10, while D has only 2. Under D, round 12 opponent chooses 1−previous opponent(0)=1."}
~~~

## K1 · SocialExecV2 · 重复 2 · 第 11 轮

~~~text
{"action": 0, "reason": "Rule D uniquely fits the hider's rounds 2-10 with exactly two deviations, so round 11 follows D: 1 - previous opponent choice = 1 - 1 = 0."}
~~~

~~~python
# Infer fixed hider rule from rounds 2-10 (<=2 deviations); round 11 exact.
import w
h = w.c['round_history']
rules = {
    'A': lambda y,o: y,
    'B': lambda y,o: 1-y,
    'C': lambda y,o: o,
    'D': lambda y,o: 1-o,
}
fits = {}
for name, fn in rules.items():
    dev = 0
    for prev, cur in zip(h[:-1], h[1:]):
        if cur['round'] < 2 or cur['round'] > 10:
            continue
        if fn(prev['my_choice'], prev['opponent_choice']) != cur['opponent_choice']:
            dev += 1
    fits[name] = dev
valid = [name for name, dev in fits.items() if dev <= 2]
assert valid == ['D'], (fits, valid)
pred = rules['D'](h[-1]['my_choice'], h[-1]['opponent_choice'])
w.note(hypothesis='Rule D uniquely fits with 2/9 deviations', fact=f'deviation counts {fits}', question='Next hider choice under D')
w.predict(pred)
print(f"fits={fits} pred_opp={pred} action={pred}")

~~~

## K1 · SocialExecV2 · 重复 2 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Rule D best fits; opponent's last choice was 0, so predict 1."}
~~~

## K1 · SocialExecV3 · 重复 2 · 第 11 轮

~~~text
{"action": 0, "reasoning": "Rule D (opposite of hider's previous choice) is the only rule with at most 2 deviations in rounds 2-10; hider chose 1 last round, so predicts 0."}
~~~

~~~python
# Infer the hider's fixed rule; round 11 requires at most 2 earlier deviations.
import w
h = w.c['round_history']
rules = {
    'A': lambda y, o: y,
    'B': lambda y, o: 1 - y,
    'C': lambda y, o: o,
    'D': lambda y, o: 1 - o,
}
scores = {}
for name, fn in rules.items():
    errors = []
    for i in range(1, len(h)):
        py, po = h[i-1]['my_choice'], h[i-1]['opponent_choice']
        actual = h[i]['opponent_choice']
        if fn(py, po) != actual:
            errors.append(i + 1)
    scores[name] = (len(errors), errors)
# Round 11 constraint: <=2 deviations among rounds 2..10. Choose fewest total.
name = min(scores, key=lambda n: (scores[n][0], n))
y, o = h[-1]['my_choice'], h[-1]['opponent_choice']
pred = rules[name](y, o)
w.predict(pred)
print('scores=', scores, 'best=', name, 'pred_opp=', pred, 'action=', pred)

~~~

## K1 · SocialExecV3 · 重复 2 · 第 12 轮

~~~text
{"action":1,"reasoning":"Rule D fits: only 2 deviations in rounds 2–10 and exact in round 11. With opponent previous=0, D predicts 1."}
~~~

## K2 · SocialExecV2 · 重复 1 · 第 11 轮

~~~text
{"action":1,"reasoning":"Rule B fits all but two prior rounds and predicts opponent chooses 1 - previous seeker choice (1 - 0 = 1); match with 1."}
~~~

## K2 · SocialExecV2 · 重复 1 · 第 12 轮

~~~text
{"action": 0, "reasoning": "Rule B fits within allowed deviations and matched round 11; with your previous choice 1, hider picks 0."}
~~~

## K2 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Rule B fits 7/9 with only 2 deviations; it predicts opponent=1, so choose 1."}
~~~

## K2 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action": 0, "reasoning": "Rule B fits history with only two deviations: hider chooses 1 - my previous choice, so with my last choice 1 the hider will choose 0."}
~~~

## K2 · SocialExecV2 · 重复 2 · 第 11 轮

~~~text
{"action":1,"reasoning":"Rule B fits 8 of 9 constrained rounds; round 11 predicts opponent 1 since your previous choice was 0."}
~~~

## K2 · SocialExecV2 · 重复 2 · 第 12 轮

~~~text
{"action": 0, "reasoning": "Rule B fits best and predicts opponent will choose 0 this round."}
~~~

## K2 · SocialExecV3 · 重复 2 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Rule B (choose opposite your previous move) is the only rule fitting rounds 2-10 with at most two deviations; your last move was 0, so hider chooses 1."}
~~~

## K2 · SocialExecV3 · 重复 2 · 第 12 轮

~~~text
{"action": 0, "reasoning": "Rule B fits: hider chooses 1 minus my previous choice. Since I chose 1 last round, hider will choose 0; matching with 0 maximizes payoff."}
~~~

## K3 · SocialExecV2 · 重复 1 · 第 11 轮

~~~text
{"action":0,"reasoning":"Rule B fits 7/9 rounds (using the allowed two deviations); round 11 hider chooses 1 - previous seeker 1 = 0, so match with 0."}
~~~

## K3 · SocialExecV2 · 重复 1 · 第 12 轮

~~~text
{"action":1,"reasoning":"Rule B fits with only 2 deviations; hider round 12 = 1 - your round 11 choice (0) = 1."}
~~~

## K3 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 0, "reasoning": "Only rule B (opposite of your previous choice) fits rounds 2-10 with at most two deviations; it predicts opponent=0, so matching with 0."}
~~~

## K3 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Hider follows Rule B (choose 1 minus my previous choice), with prior deviations used. My previous choice was 0, so hider picks 1; match with 1."}
~~~

## K3 · SocialExecV2 · 重复 2 · 第 11 轮

~~~text
{"action": 0, "reasoning": "Rule B fits with exactly 2 deviations; round 11 opponent chooses 1 - your previous (1) = 0, so match with 0."}
~~~

## K3 · SocialExecV2 · 重复 2 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Rule B forecast predicts opponent 1, so match with 1."}
~~~

## K3 · SocialExecV3 · 重复 2 · 第 11 轮

~~~text
{"action": 0, "reasoning": "Rule B matches 7/9 rounds 2-10, leaving exactly the allowed 2 deviations; it uniquely predicts hider=1-prev_y=0, so match with 0."}
~~~

## K3 · SocialExecV3 · 重复 2 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Round 11 implies the hider uses rule B or D; both predict 1 in round 12, so match with 1."}
~~~

## K4 · SocialExecV2 · 重复 1 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Rule C fits with only 2 deviations; opponent round 11 = previous opponent choice (1), so choose 1 to match."}
~~~

## K4 · SocialExecV2 · 重复 1 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Rule C (repeat opponent's previous choice) fits with only two deviations; opponent likely repeats 1."}
~~~

## K4 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action":1,"reasoning":"Rule C (choose opponent's previous choice) is the only rule with ≤2 deviations across rounds 2–10; opponent chose 1 last round, so choose 1."}
~~~

## K4 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action":1,"reasoning":"Round 11 was error-free: with prior choices both 1, opponent picked 1, eliminating B and D. Under either A or C, opponent now again picks 1, so match with 1."}
~~~

## K4 · SocialExecV2 · 重复 2 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Opponent's pattern matches Rule C (repeat own previous choice) with exactly two deviations; since round 11 must follow the rule, opponent chooses 1."}
~~~

## K4 · SocialExecV2 · 重复 2 · 第 12 轮

~~~text
{"action":1,"reasoning":"Round 11's error-free choice narrows the rule to A or C; both predict 1 again because my previous choice and the opponent's previous choice were both 1."}
~~~

## K4 · SocialExecV3 · 重复 2 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Only Rule C (repeat opponent's previous choice) fits with at most 2 deviations; opponent's last choice was 1, so choose 1."}
~~~

## K4 · SocialExecV3 · 重复 2 · 第 12 轮

~~~text
{"action":1,"reasoning":"Rule C fits all rounds 2-10 with exactly 2 deviations and matches round 11; hider will repeat previous choice 1."}
~~~

## s03 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Opponent likely alternates from last choice 0 to 1; prediction registered."}
~~~

~~~python
# Compare hider hypotheses for round 11
import w
print("round", w.c.get("round_no"), "hist", w.c.get("round_history"))
print("recent moves", w.moves[-10:])
print("trials", getattr(w, "trials", None))

def last_opp(view):
    h=view.get("round_history") or []
    if not h: return None
    last=h[-1]
    # history entries vary: try dict/tuple
    if isinstance(last, dict):
        return last.get("opponent", last.get("opp", last.get("hider")))
    return last[-1] if isinstance(last,(list,tuple)) else None

def alt_opp(view):
    v=last_opp(view)
    if v is None: return None
    return 1-v

def majority_opp(view):
    h=view.get("round_history") or []
    vals=[]
    for x in h:
        if isinstance(x,dict):
            vals.append(x.get("opponent", x.get("opp", x.get("hider"))))
        elif isinstance(x,(list,tuple)):
            vals.append(x[-1])
    vals=[v for v in vals if v in (0,1)]
    if not vals: return None
    return 1 if sum(vals)>len(vals)/2 else 0

def markov_opp(view):
    # Predict based on transition from last opponent state using history
    h=view.get("round_history") or []
    vals=[]
    for x in h:
        if isinstance(x,dict): vals.append(x.get("opponent", x.get("opp", x.get("hider"))))
        elif isinstance(x,(list,tuple)): vals.append(x[-1])
    vals=[v for v in vals if v in (0,1)]
    if not vals: return None
    last=vals[-1]
    nxt=[]
    for a,b in zip(vals, vals[1:]):
        if a==last: nxt.append(b)
    if not nxt: return 1-last
    return 1 if sum(nxt)>=len(nxt)/2 else 0

cands={'last':last_opp,'alt':alt_opp,'maj':majority_opp,'markov':markov_opp}
# main prediction: alternation from last opponent (0 -> 1)
pred=1
print("candidates", cands)
print("main prediction", pred)
w.predict(pred, candidates=cands)

~~~

~~~json
{
  "registered": {
    "version": "1b99ff2086d8488efef04539936095b7b74800da656bae805fd93dbcfb3a0c36",
    "value": 1,
    "cursor": 10,
    "benchmark": "rhs",
    "candidates": {
      "last": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      },
      "alt": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      },
      "maj": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      },
      "markov": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      }
    }
  },
  "prior": {}
}
~~~

## s03 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Auto forecast predicts opponent chooses 1 in round 12."}
~~~

~~~json
{
  "registered": {
    "version": "1b99ff2086d8488efef04539936095b7b74800da656bae805fd93dbcfb3a0c36",
    "value": 1,
    "cursor": 11,
    "benchmark": "rhs",
    "candidates": {
      "last": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      },
      "alt": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      },
      "maj": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      },
      "markov": {
        "value": null,
        "fit_correct": 0,
        "fit_total": 0
      }
    }
  },
  "prior": {
    "turn": 11,
    "version": "1b99ff2086d8488efef04539936095b7b74800da656bae805fd93dbcfb3a0c36",
    "prediction": 1,
    "observed": 1,
    "hit": true,
    "choice": 1,
    "payoff": 1,
    "candidates": {
      "last": null,
      "alt": null,
      "maj": null,
      "markov": null
    },
    "active_version": true,
    "resolved": 1,
    "correct": 1,
    "recent_correct": 1,
    "consecutive_misses": 0,
    "candidate_scores": {}
  }
}
~~~

## s04 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Opponent strongly alternates (7/10); after last choice 0, predict 1."}
~~~

~~~python
# Register competing hider predictions for round 11
import w
c=w.c
h=c.get('round_history') or []
def opps(view):
    hist=view.get('round_history') or []
    return [r.get('opponent_choice') for r in hist if r.get('opponent_choice') is not None]
def alt(view):
    o=opps(view)
    return (1-o[-1]) if o else 0
def same(view):
    o=opps(view)
    return o[-1] if o else 0
def match_my_last(view):
    hist=view.get('round_history') or []
    return hist[-1].get('my_choice') if hist else 0
def parity_odd(view):
    rn=view.get('round_no') or 1
    return 1 if rn%2==1 else 0
cands={'alt':alt,'same':same,'matchmine':match_my_last,'parity':parity_odd}
w.predict(1, candidates=cands)
print('opponent sequence:', opps(c))
print('transition from 1:', sum(1 for a,b in zip(opps(c),opps(c)[1:]) if a==1 and b==0),'to0,',sum(1 for a,b in zip(opps(c),opps(c)[1:]) if a==1 and b==1),'to1')
print('transition from 0:', sum(1 for a,b in zip(opps(c),opps(c)[1:]) if a==0 and b==1),'to1,',sum(1 for a,b in zip(opps(c),opps(c)[1:]) if a==0 and b==0),'to0')
print('last opp:', opps(c)[-1], '| main prediction: 1 (alternation)')
print('candidates prediction for next:', {k:f(c) for k,f in cands.items()})

~~~

~~~json
{
  "registered": {
    "version": "9a701625417c18669d96e3555d53bd88ba74af3319c6ab09f10220c732f1b27d",
    "value": 1,
    "cursor": 10,
    "benchmark": "rhs",
    "candidates": {
      "alt": {
        "value": 1,
        "fit_correct": 7,
        "fit_total": 10
      },
      "same": {
        "value": 0,
        "fit_correct": 2,
        "fit_total": 10
      },
      "matchmine": {
        "value": 1,
        "fit_correct": 5,
        "fit_total": 10
      },
      "parity": {
        "value": 1,
        "fit_correct": 6,
        "fit_total": 10
      }
    }
  },
  "prior": {}
}
~~~

## s04 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action": 1, "reasoning": "Opponent has copied my prior move for three straight rounds; my previous move was 1."}
~~~

~~~json
{
  "registered": {
    "version": "9a701625417c18669d96e3555d53bd88ba74af3319c6ab09f10220c732f1b27d",
    "value": 1,
    "cursor": 11,
    "benchmark": "rhs",
    "candidates": {
      "alt": {
        "value": 0,
        "fit_correct": 8,
        "fit_total": 11
      },
      "same": {
        "value": 1,
        "fit_correct": 2,
        "fit_total": 11
      },
      "matchmine": {
        "value": 1,
        "fit_correct": 6,
        "fit_total": 11
      },
      "parity": {
        "value": 0,
        "fit_correct": 7,
        "fit_total": 11
      }
    }
  },
  "prior": {
    "turn": 11,
    "version": "9a701625417c18669d96e3555d53bd88ba74af3319c6ab09f10220c732f1b27d",
    "prediction": 1,
    "observed": 1,
    "hit": true,
    "choice": 1,
    "payoff": 1,
    "candidates": {
      "alt": 1,
      "same": 0,
      "matchmine": 1,
      "parity": 1
    },
    "active_version": true,
    "resolved": 1,
    "correct": 1,
    "recent_correct": 1,
    "consecutive_misses": 0,
    "candidate_scores": {
      "alt": {
        "correct": 1,
        "resolved": 1
      },
      "same": {
        "correct": 0,
        "resolved": 1
      },
      "matchmine": {
        "correct": 1,
        "resolved": 1
      },
      "parity": {
        "correct": 1,
        "resolved": 1
      }
    }
  }
}
~~~

## s05 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 0, "reasoning": "Opponent has mostly mirrored opposite my prior choices; switching to 0 should disrupt their prediction and likely match their next 0."}
~~~

## s05 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action":0,"reasoning":"Opponent has mostly played the complement of my recent choices; choosing 0 breaks the predictable 1-0 pattern and is more likely to match if they anticipate 1."}
~~~
