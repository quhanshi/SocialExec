from socialrsi.workspace.components import compare, distinguish, sensitivity
from socialrsi.workspace.coverage import coverage


def test_partial_replies_and_missing_observations():
    replies = {"a": ["a", "short"], "b": ["b", "short"], "c": None}
    results = distinguish(replies, ["ask", "verify"],
                          lambda w, a: replies[w] if a == "ask" else w, str)
    assert results["ask"] == dict(pairs=3, conflicts=1, unknown=2, witnesses=[("a", "b", "short")])
    assert results["verify"] == dict(pairs=3, conflicts=0, unknown=0, witnesses=[])
    assert distinguish("ab", ["ask"], lambda *_: [], lambda _: 1)["ask"]["pairs"] == 0


def test_recompute_old_evidence_and_isolate_mutations():
    records = [["a", 1], ["b", 0], ["a", 2]]

    def decide(entries):
        result = dict(entries).get("a")
        entries[0][1] = -1
        return result

    assert sensitivity(records, decide, {2: ["a", 3]}) == {
        "baseline": 2, "without": [2, 2, 1], "replaced": {2: 3}}
    assert records[0] == ["a", 1]


def test_compare_evaluates_every_combination():
    assert compare([1, 2], iter([3, 4]), pow) == {1: {3: 1, 4: 1}, 2: {3: 8, 4: 16}}


def test_empty_pairs_and_unknown_coverage_do_not_imply_success():
    assert "No modeled pair" in coverage(distinguish("ab", ["ask"], lambda *_: "ok", lambda _: 1))
    review = coverage(distinguish("ab", ["x", "y"], lambda *_: None, str))
    assert "tie" in review and "unresolved" in review and "Zero conflicts depend" not in review


def test_named_evidence_preserves_keys_and_caller_data():
    records = {"one": 2, "two": 3}
    result = sensitivity(records, lambda entries: sum(entries.values()), {"two": 5})
    assert result == {"baseline": 5, "without": {"one": 3, "two": 2}, "replaced": {"two": 7}}
    assert records["two"] == 3
