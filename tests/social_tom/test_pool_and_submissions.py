"""Finite-pool reference checks and offline submission evidence."""
from collections import Counter
from itertools import permutations, product
import json
import random
import runpy

import pytest

from socialrsi.analysis.program_submissions import submission_kind
from socialrsi.agents.social_tom.workspace_c import classify_bash_command
from socialrsi.workspace.shell import GUEST

pool = runpy.run_path(str(GUEST / "w" / "pool.py"))
marginals = pool["marginals"]
allocations = pool["allocations"]


def test_allocations():
    assert list(allocations([2, 0, 1], 2)) == [(1, 0, 1), (2, 0, 0)]
    assert len(list(allocations([2, 3, 1, 0, 2]))) == 72
    assert list(allocations([0, 0], 1)) == []
    with pytest.raises(ValueError):
        allocations([1, -1])


def test_pool_computation_requires_a_call():
    assert classify_bash_command("python -c 'from w.pool import marginals as m; print(m(counts, opts))'") == "task_computation"
    assert classify_bash_command("python -c 'import w.pool as p; print(p.allocations(bounds))'") == "task_computation"
    assert classify_bash_command("python -c 'from w.pool import marginals; print(c)'") == "print_history_only"


def test_probabilities_match_physical_draws():
    rng = random.Random(804)
    for _ in range(80):
        counts = {k: rng.randrange(3) for k in "abc"}
        allowed = [[rng.choice("abcd") for _ in range(4)] for _ in range(rng.randrange(5))]
        items = list(Counter(counts).elements())
        hands = [h for h in permutations(items, len(allowed))
                 if all(x in choices for x, choices in zip(h, allowed))]
        if not hands:
            with pytest.raises(ValueError, match="No assignment"):
                marginals(counts, allowed)
            continue
        actual = marginals(counts, allowed)
        assert len(actual) == len(allowed)
        for i, slot in enumerate(actual):
            expected = Counter(h[i] for h in hands)
            assert slot == pytest.approx({k: n / len(hands) for k, n in expected.items()})


def test_full_pool_and_contradictions():
    counts = {(c, r): n for c in "RYGWB" for r, n in enumerate([3, 2, 2, 2, 1])}
    slots = marginals(counts, [list(product("RYGWB", range(5)))] * 5)
    assert all(s["R", 0] == pytest.approx(3 / 50) for s in slots)
    assert all(s["W", 4] == pytest.approx(1 / 50) for s in slots)
    assert marginals({"a": 2, "b": 1}, [["a"], ["a", "b"]])[1] == {"a": 0.5, "b": 0.5}
    for invalid in [-1, 2.3, True]:
        with pytest.raises(ValueError, match="nonnegative"):
            marginals({"a": invalid}, [["a"]])


@pytest.mark.parametrize("cmd,kind", [
    ("""echo '{"action":"withdraw"}'""", "literal"),
    ("""cd /work && python3 -c "import json; a={'action':'withdraw'}; print(json.dumps(a))" """, "literal"),
    ("python - <<'PY'\nimport json\nprint(json.dumps({'action':'withdraw'}))\nPY", "literal"),
    ("""python -c "import json; print(json.dumps(choices[0]))" """, "expression"),
    ("""python -c "import json; a={'action':'withdraw'}; a=pick(); print(json.dumps(a))" """, "expression"),
    ("python check.py", "script"),
    ("if [ ! -f check.py ]; then\ncat > check.py <<'PY'\nprint(action)\nPY\nfi\npython check.py", "script"),
    ("python -c 'invalid", "unknown"),
    ("echo '{}'", "unknown"),
])
def test_submission_syntax(cmd, kind):
    row = {"command": cmd, "stdout": json.dumps({"action": "withdraw"})}
    assert submission_kind([row]) is None
    assert submission_kind([{**row, "submission": "rejected"}]) is None
    assert submission_kind([{**row, "submission": "accepted"}]) == kind



@pytest.mark.parametrize("command", [
    """cd /work && printf '%s' '{"action_type":"PLAY","card_index":4}'""",
    r"""printf '%s\n' '{"action_type":"PLAY","card_index":4}'""",
    """cd /tmp && python3 -c 'import json; print(json.dumps({"action_type":"PLAY","card_index":4}))'""",
    """cd /tmp && python - <<'PY'
import json
a={"action_type":"PLAY","card_index":4}
assert a in moves
print(json.dumps(a))
PY""",
])
def test_prior_unknown_fixed_outputs(command):
    row = {"command": command, "submission": "accepted", "stdout": '{"action_type":"PLAY","card_index":4}'}
    assert submission_kind([row]) == "literal"
    assert submission_kind([{**row, "stdout": '{"action_type":"PLAY","card_index":3}'}]) == "unknown"


@pytest.mark.parametrize("command", [
    """printf '%s' "$choice" """,
    """printf '%s%s' '{"action":' '1}'""",
    """printf '%s' '{"action":true}'""",
    """echo '{"action":1}' && false""",
    """echo '{"action":1}' > file""",
])
def test_unmatched_or_unsupported_output_remains_unknown(command):
    assert submission_kind([{"command": command, "submission": "accepted", "stdout": '{"action":1}'}]) == "unknown"


@pytest.mark.parametrize("field,origin", [
    ("1 - c['last']", "computed"),
    ("1 - trials[-1][1][-1]['choice']", "computed"),
    ("1 - moves[-1]['choice']", "computed"),
    ("trials[-1][0]['choice']", "unresolved"),
    ("1", "fixed"),
])
def test_trial_policy_context_and_global_move_sources(field, origin):
    from socialrsi.analysis.program_submissions import submission_evidence

    body = ("import json\nfrom w.trials import c, moves, trials\n"
            "def choose(c):\n    return {'action': " + field + "}\n"
            "print(json.dumps(choose(c), allow_nan=False))\n")
    entry = {"command": "python policy.py", "stdout": '{"action":1}', "submission": "accepted"}
    assert submission_evidence([entry], {"policy.py": body}) == ("script", origin)
