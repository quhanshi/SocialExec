"""V4 named rules. Appended only to the unified V4 guest session."""
__all__.append("test")


def test(rules, *, use, checks=()):
    """One named registration. Optional checks are (name, argument tuple, expected)."""
    import __main__
    from hashlib import sha256
    from pathlib import Path
    import re

    path = _work / "auto.py"
    marker = _work / ".socialexec-forecast.json"
    if Path(getattr(__main__, "__file__", "")).resolve() != path:
        raise ValueError("Submit your Python using python -m w <<'PY' or run /work/auto.py")
    if marker.exists():
        marker.unlink()
        raise ValueError("Call w.test once with all rules and one use=name")
    if not isinstance(rules, dict) or not 1 <= len(rules) <= 10 or not all(
        isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,16}", k) and callable(v)
        for k, v in rules.items()
    ):
        raise ValueError("Give 1-10 functions with short names (1-16 letters, digits, _ or -)")
    if len({id(fn) for fn in rules.values()}) != len(rules):
        raise ValueError("Give each function a single name")
    source = path.read_bytes()
    if source.startswith(b"# w.use="):
        use = source.splitlines()[0][8:].decode("ascii")
    if use not in rules:
        raise ValueError(f"Unknown rule {use!r}. Choices: {list(rules)}")
    for name, args, expected in checks:
        got = rules[name](*deepcopy(args))
        if type(got) is not type(expected) or got != expected:
            raise ValueError(f"Check failed for {name}: got {got!r}, expected {expected!r}")

    def evaluate(fn, view):
        if "round_history" in view:
            history = view["round_history"]
            return fn([r["my_choice"] for r in history], [r["opponent_choice"] for r in history])
        return fn(deepcopy(view))

    rows = {}
    skipped = []
    for name, fn in rules.items():
        past = []
        for before, _ in trials[-64:]:
            try:
                past.append(evaluate(fn, before))
            except IndexError:
                # Never score a missing observation as a hit or as a miss.
                skipped.append(name)
                past.append(None)
        rows[name] = {"value": evaluate(fn, c), "past": past}
    if skipped:
        print("IndexError skipped on past views:", {k: skipped.count(k) for k in rules if k in skipped})
    value = rows[use]["value"]
    if type(value) not in (str, int):
        raise ValueError(f"{use} must predict now. Return None only to skip unavailable views.")
    event = dict(version=sha256(source).hexdigest(), round=c["round"], value=value,
                 primary=use, candidates=rows, primary_function=True)
    marker.write_text(json.dumps(event, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    return value
