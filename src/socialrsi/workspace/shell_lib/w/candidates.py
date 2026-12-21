"""V3 extension of the guest session. Only the guest calls user functions."""
_register_primary = predict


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
