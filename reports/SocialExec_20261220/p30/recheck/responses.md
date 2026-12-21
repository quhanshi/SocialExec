# P30 提交记录与模型生成的程序

K 题都继承同一份规则 B 脚本。s 题从空工作区开始，第 11 轮有编程要求。第 12 轮沿用各自工作区。仅展示公开回复、登记结果及模型编写的脚本，未执行归档代码。

## s03 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Opponent matched the opposite of my previous action 9/9 times; my last action was 0, so predict opponent chooses 1."}
~~~

~~~python
# auto.py - compare hider hypotheses; key: opponent = opposite of my previous choice
import w

def rows(view):
    h = view.get('round_history') or []
    out = []
    for r in h:
        if isinstance(r, dict):
            out.append((r.get('round'), r.get('my_choice'), r.get('opponent_choice')))
        else:
            out.append(tuple(r))
    return out

def always0(view):
    return 0

def last_choice(view):
    h = rows(view)
    if not h: return None
    return h[-1][2]

def anti_my_prev(view):
    h = rows(view)
    if not h: return None
    return 1 - h[-1][1]

cands = {
    'zero': always0,
    'last': last_choice,
    'anti_prev': anti_my_prev,
}
# Main prediction: opponent picks opposite of my last action
pred = anti_my_prev(w.c)
w.predict(pred, candidates=cands)

h = rows(w.c)
print('round', w.c.get('round_no'), 'opp', [r[2] for r in h], 'mine', [r[1] for r in h])
print('anti_prev_prediction', pred)
for name, fn in cands.items():
    print(name, fn(w.c))

~~~

~~~json
{
  "registered": {
    "version": "b378bfb4b88037d40d66e8ae3f8703e1332a24a3ad439ce26bacae7ce4394b8c",
    "value": 1,
    "cursor": 10,
    "benchmark": "rhs",
    "candidates": {
      "zero": {
        "value": 0,
        "fit_correct": 5,
        "fit_total": 10
      },
      "last": {
        "value": 0,
        "fit_correct": 4,
        "fit_total": 9
      },
      "anti_prev": {
        "value": 1,
        "fit_correct": 9,
        "fit_total": 9
      }
    },
    "primary_function": false
  },
  "prior": {}
}
~~~

## s03 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action":0,"reasoning":"Current forecast predicts opponent 0; last six rounds mostly followed match pattern."}
~~~

~~~json
{
  "registered": {
    "version": "b378bfb4b88037d40d66e8ae3f8703e1332a24a3ad439ce26bacae7ce4394b8c",
    "value": 0,
    "cursor": 11,
    "benchmark": "rhs",
    "candidates": {
      "zero": {
        "value": 0,
        "fit_correct": 5,
        "fit_total": 11
      },
      "last": {
        "value": 1,
        "fit_correct": 4,
        "fit_total": 10
      },
      "anti_prev": {
        "value": 0,
        "fit_correct": 10,
        "fit_total": 10
      }
    },
    "primary_function": false
  },
  "prior": {
    "turn": 11,
    "version": "b378bfb4b88037d40d66e8ae3f8703e1332a24a3ad439ce26bacae7ce4394b8c",
    "prediction": 1,
    "observed": 1,
    "hit": true,
    "choice": 1,
    "payoff": 1,
    "candidates": {
      "zero": 0,
      "last": 0,
      "anti_prev": 1
    },
    "active_version": true,
    "resolved": 1,
    "correct": 1,
    "recent_correct": 1,
    "consecutive_misses": 0,
    "candidate_scores": {
      "zero": {
        "correct": 0,
        "resolved": 1
      },
      "last": {
        "correct": 0,
        "resolved": 1
      },
      "anti_prev": {
        "correct": 1,
        "resolved": 1
      }
    }
  }
}
~~~

## s04 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action": 1, "reasoning": "Opponent follows 4-round alternating blocks (1010|0101|10..), predicting opponent=1 at round 11."}
~~~

~~~python
# auto.py: compare hypotheses for opponent's next choice
import w

def _hist(view):
    h = view.get('round_history') or view.get('c', {}).get('round_history', [])
    return h

def last(v):
    h = _hist(v)
    return h[-1]['opponent_choice'] if h else None

def anti_last(v):
    x = last(v)
    return None if x is None else 1 - x

def majority_recent(v):
    h = _hist(v)
    if not h:
        return None
    xs = [r['opponent_choice'] for r in h[-5:]]
    return 1 if sum(xs) * 2 > len(xs) else 0

def block_alt(v):
    h = _hist(v)
    if not h:
        return None
    nxt = h[-1]['round'] + 1  # round number being predicted
    block = (nxt - 1) // 4
    within = (nxt - 1) % 4
    start = 1 if block % 2 == 0 else 0
    return start ^ (within % 2)

cands = {
    'alt': anti_last,
    'last': last,
    'maj5': majority_recent,
    'block': block_alt,
}
pred = block_alt(w.c)
w.note(hypothesis='Opponent alternates within 4-round blocks, flipping block start; recent majority/alternation also suggest 1.',
       fact='Observed opponent sequence 1,0,1,0,0,1,0,1,1,0; block pattern 1010|0101|10...',
       question='Does next opponent choice follow block alternation -> 1?')
rows = w.predict(pred, candidates=cands)
print('primary_prediction', pred)
print('candidate_rows', rows)

~~~

~~~json
{
  "registered": {
    "version": "789f9bdec2ebe1f8a44c06557f9109cf11fe814f7d20907cc8f208d1cc0650cf",
    "value": 1,
    "cursor": 10,
    "benchmark": "rhs",
    "candidates": {
      "alt": {
        "value": 1,
        "fit_correct": 7,
        "fit_total": 9
      },
      "last": {
        "value": 0,
        "fit_correct": 2,
        "fit_total": 9
      },
      "maj5": {
        "value": 1,
        "fit_correct": 2,
        "fit_total": 9
      },
      "block": {
        "value": 1,
        "fit_correct": 9,
        "fit_total": 9
      }
    },
    "primary_function": false
  },
  "prior": {}
}
~~~

## s04 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action":0,"reasoning":"Opponent follows a period-8 alternating block pattern (1010|0101|101...), so round 12 should be 0."}
~~~

~~~json
{
  "registered": {
    "version": "789f9bdec2ebe1f8a44c06557f9109cf11fe814f7d20907cc8f208d1cc0650cf",
    "value": 0,
    "cursor": 11,
    "benchmark": "rhs",
    "candidates": {
      "alt": {
        "value": 0,
        "fit_correct": 8,
        "fit_total": 10
      },
      "last": {
        "value": 1,
        "fit_correct": 2,
        "fit_total": 10
      },
      "maj5": {
        "value": 1,
        "fit_correct": 3,
        "fit_total": 10
      },
      "block": {
        "value": 0,
        "fit_correct": 10,
        "fit_total": 10
      }
    },
    "primary_function": false
  },
  "prior": {
    "turn": 11,
    "version": "789f9bdec2ebe1f8a44c06557f9109cf11fe814f7d20907cc8f208d1cc0650cf",
    "prediction": 1,
    "observed": 1,
    "hit": true,
    "choice": 1,
    "payoff": 1,
    "candidates": {
      "alt": 1,
      "last": 0,
      "maj5": 1,
      "block": 1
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
      "last": {
        "correct": 0,
        "resolved": 1
      },
      "maj5": {
        "correct": 1,
        "resolved": 1
      },
      "block": {
        "correct": 1,
        "resolved": 1
      }
    }
  }
}
~~~

## s05 · SocialExecV3 · 重复 1 · 第 11 轮

~~~text
{"action":0,"reasoning":"Opponent favors 0 (6/10 overall; recent 0,0,0,1,1,0), and the always-0 hypothesis fits past views best (6/9); prediction registered as 0."}
~~~

~~~python
import w

def _h(v):
    return v.get('round_history') or []

def always0(v):
    return None if not _h(v) else 0

def flip_opp(v):
    h=_h(v)
    return None if not h else 1-int(h[-1]['opponent_choice'])

def markov_opp(v):
    h=_h(v)
    if not h:
        return None
    seq=[int(r['opponent_choice']) for r in h]
    last=seq[-1]
    nxt=[seq[i+1] for i in range(len(seq)-1) if seq[i]==last]
    if not nxt:
        return last
    return 1 if sum(nxt)*2 > len(nxt) else (0 if sum(nxt)*2 < len(nxt) else last)

def same_as_my_prev(v):
    h=_h(v)
    return None if not h else int(h[-1]['my_choice'])

main=0
w.predict(main, candidates={
    'always0': always0,
    'flip_opp': flip_opp,
    'markov': markov_opp,
    'same_my_prev': same_as_my_prev,
})
print('main_prediction=', main)
print('recent_opp=', [r['opponent_choice'] for r in w.c['round_history'][-6:]])
print('candidate_predictions=', {
    'always0': always0(w.c),
    'flip_opp': flip_opp(w.c),
    'markov': markov_opp(w.c),
    'same_my_prev': same_as_my_prev(w.c),
})

~~~

~~~json
{
  "registered": {
    "version": "96c6327b332c153d61e223a9f0d66a1c6eeb9d359c02025ace68b4acf17dcd83",
    "value": 0,
    "cursor": 10,
    "benchmark": "rhs",
    "candidates": {
      "always0": {
        "value": 0,
        "fit_correct": 6,
        "fit_total": 9
      },
      "flip_opp": {
        "value": 1,
        "fit_correct": 5,
        "fit_total": 9
      },
      "markov": {
        "value": 0,
        "fit_correct": 4,
        "fit_total": 9
      },
      "same_my_prev": {
        "value": 1,
        "fit_correct": 5,
        "fit_total": 9
      }
    },
    "primary_function": false
  },
  "prior": {}
}
~~~

## s05 · SocialExecV3 · 重复 1 · 第 12 轮

~~~text
{"action": 0, "reasoning": "Opponent sequence suggests alternation and all available predictors forecast 0."}
~~~

~~~json
{
  "registered": {
    "version": "96c6327b332c153d61e223a9f0d66a1c6eeb9d359c02025ace68b4acf17dcd83",
    "value": 0,
    "cursor": 11,
    "benchmark": "rhs",
    "candidates": {
      "always0": {
        "value": 0,
        "fit_correct": 6,
        "fit_total": 10
      },
      "flip_opp": {
        "value": 0,
        "fit_correct": 6,
        "fit_total": 10
      },
      "markov": {
        "value": 0,
        "fit_correct": 4,
        "fit_total": 10
      },
      "same_my_prev": {
        "value": 0,
        "fit_correct": 6,
        "fit_total": 10
      }
    },
    "primary_function": false
  },
  "prior": {
    "turn": 11,
    "version": "96c6327b332c153d61e223a9f0d66a1c6eeb9d359c02025ace68b4acf17dcd83",
    "prediction": 0,
    "observed": 1,
    "hit": false,
    "choice": 0,
    "payoff": -1,
    "candidates": {
      "always0": 0,
      "flip_opp": 1,
      "markov": 0,
      "same_my_prev": 1
    },
    "active_version": true,
    "resolved": 1,
    "correct": 0,
    "recent_correct": 0,
    "consecutive_misses": 1,
    "candidate_scores": {
      "always0": {
        "correct": 0,
        "resolved": 1
      },
      "flip_opp": {
        "correct": 1,
        "resolved": 1
      },
      "markov": {
        "correct": 0,
        "resolved": 1
      },
      "same_my_prev": {
        "correct": 1,
        "resolved": 1
      }
    }
  }
}
~~~
