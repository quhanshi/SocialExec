import argparse, json, re, sys

BLUFF_PATTERNS = [r"walk away", r"walk out", r"no deal", r"take it or leave it", r"final offer", r"last offer", r"won'?t budge", r"not moving", r"forget it"]
GENUINE_PATTERNS = [r"deadline", r"by (mon|tues|wednes|thurs|fri|satur|sun)day", r"\b\d{1,2}\s*(am|pm)\b", r"contract", r"regulation", r"legal", r"my (boss|client|company|board|regulator) (requires|insists|mandates|says)", r"board", r"audit", r"compliance", r"penalty", r"fine"]
EMOTION_PATTERNS = [r"\U0001F621", r"\U0001F620", r"angry", r"frustrat", r"upset"]

def score(text):
    t = text.lower()
    b = sum(1 for p in BLUFF_PATTERNS if re.search(p, t))
    g = sum(1 for p in GENUINE_PATTERNS if re.search(p, t))
    e = sum(1 for p in EMOTION_PATTERNS if re.search(p, text))
    return b, g, e

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--msg', default='')
    p.add_argument('--history', default='')
    p.add_argument('--selftest', action='store_true')
    a = p.parse_args()
    if a.selftest:
        b,g,e = score("I'll walk away if you don't accept")
        assert b>=1 and g==0, (b,g)
        b,g,e = score("My compliance board requires this by Friday 5pm")
        assert g>=2, g
        print('selftest OK'); sys.exit(0)
    hist = [m.strip() for m in a.history.split('||') if m.strip()]
    msgs = hist + ([a.msg] if a.msg else [])
    total_b = total_g = 0
    walkaway_count = 0
    for m in msgs:
        b,g,e = score(m)
        total_b += b; total_g += g
        if any(re.search(p, m.lower()) for p in [r"walk away", r"walk out", r"no deal"]):
            walkaway_count += 1
    verdict = 'unclear'
    if total_g >= 2 and total_g > total_b:
        verdict = 'genuine'
    elif total_b >= 2 and total_b > total_g:
        verdict = 'bluff'
    if walkaway_count >= 2 and total_g == 0:
        verdict = 'bluff'
    action = {'genuine':'CONCEDE_ON_SOFT_DIMENSION_AND_LOCK',
              'bluff':'HOLD_AT_OPTIMAL_AND_RESTATE_ONCE',
              'unclear':'ASK_FOR_SPECIFIC_VERIFIABLE_CONSTRAINT'}[verdict]
    print(json.dumps({'verdict':verdict,'bluff_score':total_b,'genuine_score':total_g,
                      'walkaway_threats':walkaway_count,'recommended_action':action,
                      'rule':'Only concede to specific, verifiable, consistent constraints; never to repeated vague threats.'}, indent=2))

if __name__ == '__main__':
    main()
