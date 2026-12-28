import argparse, json, re, sys

def classify_event(text):
    t = text.lower()
    if re.search(r"\b(deal|agreed|accept|i'?ll take it|sold|locked)\b", t):
        return 'acceptance'
    if re.search(r"restate|repeat|didn'?t see|didn'?t get|format|recount|count again", t):
        return 'stall_or_format'
    if t.count(' or ') >= 1 and re.search(r'\d', t):
        return 'menu_offer'
    if re.search(r'\d', t):
        return 'concrete_offer'
    if re.search(r"walk|no deal|final", t):
        return 'threat'
    return 'unclear'

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--round', type=int, default=1)
    p.add_argument('--max-rounds', type=int, default=8)
    p.add_argument('--event', action='append', default=[])
    p.add_argument('--my-concessions', type=int, default=0)
    p.add_argument('--selftest', action='store_true')
    a = p.parse_args()
    if a.selftest:
        assert classify_event("I'll walk away") == 'threat'
        assert classify_event("I'll take 3 food or 2 water") == 'menu_offer'
        assert classify_event("Deal, I accept") == 'acceptance'
        assert classify_event("I didn't see a plan, restate") == 'stall_or_format'
        print('selftest OK'); sys.exit(0)
    events = []
    for e in a.event:
        parts = e.split('|', 2)
        if len(parts) == 3:
            events.append({'round':parts[0],'speaker':parts[1],'text':parts[2],'kind':classify_event(parts[2])})
    kinds = [e['kind'] for e in events]
    stalls = kinds.count('stall_or_format')
    menus = kinds.count('menu_offer')
    threats = kinds.count('threat')
    accepts = kinds.count('acceptance')
    rounds_left = a.max_rounds - a.round
    if accepts:
        action = 'ACCEPT_ONLY_IF_OFFER_PASSES_SURPLUS_CHECK'
    elif stalls >= 2 and rounds_left <= 2:
        action = 'FINAL_OFFER_AT_COMPUTED_OPTIMUM_WITH_DEADLINE'
    elif stalls >= 1:
        action = 'RESTATE_EXACTLY_ONCE_THEN_MOVE_TO_FINAL_OFFER'
    elif menus >= 1:
        action = 'PICK_ARGMAX_MENU_ITEM_OR_COUNTER_WITH_OPTIMAL'
    elif threats >= 1 and a.my_concessions >= 2:
        action = 'HOLD_AND_TEST_CREDIBILITY_OF_THREAT'
    elif rounds_left <= 2:
        action = 'DELIVER_FINAL_OFFER_AT_OPTIMUM'
    else:
        action = 'PROPOSE_OPTIMAL_SPLIT'
    print(json.dumps({'round':a.round,'max_rounds':a.max_rounds,'rounds_left':rounds_left,
                      'event_kinds':kinds,'stalls':stalls,'menus':menus,'threats':threats,
                      'accepts':accepts,'my_concessions':a.my_concessions,
                      'recommended_action':action,
                      'warn_slippery_slope': a.my_concessions >= 3}, indent=2))

if __name__ == '__main__':
    main()
