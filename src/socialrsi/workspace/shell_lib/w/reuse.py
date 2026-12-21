"""V4.4 conveniences. Selection is unambiguous only for a single submitted candidate."""
n = c.get("round")
__all__.append("n")
_test_checked = test


def test(rules, *, use=None, checks=()):
    if use is None and isinstance(rules, dict):
        if len(rules) == 1:
            use = next(iter(rules))
        elif len(rules) > 1:
            raise ValueError("Select the primary explicitly with w.test(rules, use='NAME').")
    return _test_checked(rules, use=use, checks=checks)
