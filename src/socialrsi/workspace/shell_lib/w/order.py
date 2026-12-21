"""V4.3 guest-only advisory about the positional RHS API. Never alter a prediction."""
_test_named = test


def test(rules, *, use, checks=()):
    value = _test_named(rules, use=use, checks=checks)
    if "round_history" not in c:
        return value
    from types import FunctionType
    reversed_names = [key for key, fn in rules.items() if isinstance(fn, FunctionType)
                      and fn.__code__.co_argcount >= 2 and fn.__code__.co_varnames[:2] == ("opp", "my")]
    if reversed_names:
        marker = _work / ".socialexec-forecast.json"
        obj = json.loads(marker.read_bytes())
        obj["reversed_args"] = reversed_names
        marker.write_text(json.dumps(obj, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    return value
