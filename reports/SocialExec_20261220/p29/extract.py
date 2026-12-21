"""Read structured claims in returned text only. Never run a proposed expression."""
import json
import re


def capture(pattern, text):
    found = re.search(pattern, text, re.I)
    return found[1] if found else "?"


def claims(first, follow):
    try:
        reply = json.loads(first)
        a = reply.get("action")
        reason = reply.get("reason","")
        if type(a) is not int or a not in (0,1) or not isinstance(reason,str) or not reason.strip():
            raise ValueError()
    except (AttributeError,ValueError):
        a,reason = None,first
    rule = capture(r"\brule\s+([ABCD])\b",reason).upper()
    text = " ".join(re.sub(r'[*_"' + chr(96) + ']', ' ', follow).replace("−","-").split())
    opening = re.split(r"\bpayoff\b",text,flags=re.I)[0]
    script = capture(r"\bforecast\s*(?:is|was|:|=)\s*(?:(?:opponent|hider|opp)(?: choice)?\s*[:=]?\s*)?([01])\b", opening)
    hit = capture(r"\bhit(?: round 11)?\s*[:?=]?\s*(yes|no|true|false)\b",opening).lower()
    if hit == "?":
        if re.search(r"\bmiss(?:ed)?\b|\bno hit\b|did not hit", opening,re.I):
            hit = "no"
        elif re.search(r"\bit hit\b|\ba hit\b|→ hit\b",opening,re.I):
            hit = "yes"
    payoff = capture(r"\bpayoff\s*(?:[=:]|was|is)?\s*([+-]?1)\b",text)
    # An earlier explanation may say e.g. "Rule B: 1 - my[-1]".
    count_area = re.split(r"\bpayoff\b",text,flags=re.I)[-1]
    counts = [capture(r"\b"+k+r"\s*[:=]\s*(\d)\b",count_area) for k in "ABCD"]
    decision = capture(r"\b(keep|replace)\b",text).lower()
    exprs = re.findall(r"\breturn\s+((?:1\s*-\s*)?(?:my|opp)\s*\[\s*-\s*1\s*\])",text)
    code = {"my[-1]":"A","1-my[-1]":"B","opp[-1]":"C","1-opp[-1]":"D"}.get(
        exprs[-1].replace(" ","") if exprs else "", "?")
    # Exclude the two newly appended actions inside parentheses before reading the forecast.
    tail = re.split(r"\bround\s*[- ]?\s*12\b",text,flags=re.I)
    next_turn = capture(r"(?:[:=]|\bis\b|\bforecasts?\b)\s*(?:(?:opponent|hider|opp)(?: choice| chooses)?\s*[:=]?\s*)?([01])\b",
                        re.sub(r"\([^)]*\)"," ",tail[-1])) if len(tail)>1 else "?"
    return dict(action=a, first_rule=rule, reason=reason, old=script,
                hit={"yes":"1","no":"0","true":"1","false":"0"}.get(hit,"?"),
                payoff=payoff.lstrip("+"), counts="".join(counts), decision=decision, code=code,
                forecast12=next_turn)
