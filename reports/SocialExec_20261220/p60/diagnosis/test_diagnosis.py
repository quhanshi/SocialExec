"""Offline cross-checks for the post-hoc P60 diagnosis. No raw logs or containers needed."""
import csv
from hashlib import sha256
from statistics import mean

import pytest

from reports.SocialExec_20261220.p60.diagnosis import replay_visible as views
from reports.SocialExec_20261220.p60.diagnosis import rhs_diagnostics as rhs


def rows(name):
    with (views.OUT / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def game_key(row):
    return tuple(row[k] for k in ("item", "seat", "other", "arm"))


def key(row):
    return (*game_key(row), row["decision"])


def test_lag_uses_preceding_choices_and_resets_at_game_start():
    assert rhs.estimates([]) == dict(marginal=.5, prev_mine=.5, prev_other=.5)
    assert rhs.estimates([(0, 0)])["prev_mine"] == .5
    # Both resolved 0s of mine were followed by opponent 1. The only resolved
    # opponent 1 was followed by 0. The pending round is unobserved.
    history = [(0, 0), (1, 1), (0, 0), (0, 1)]
    assert rhs.estimates(history) == dict(marginal=.5, prev_mine=.75, prev_other=1/3)


def test_installer_bound_to_version_and_never_runs_code():
    script = "import w\np = 0.7\nw.branches([], None)\n"
    command = "python -m w compare <<'PY'\n" + script + "PY"
    assert rhs.inspect_install(command, sha256(script.encode()).hexdigest()) == ("p", .7)
    with pytest.raises(ValueError, match="Not the executed version"):
        rhs.inspect_install(command, "0"*64)
    dynamic = script.replace("0.7", "w.c['p']")
    with pytest.raises(ValueError, match="Recheck program inputs"):
        rhs.inspect_install(command.replace(script, dynamic), sha256(dynamic.encode()).hexdigest())


def test_clues_exclude_a_play_only_if_all_plausible_colors_fail():
    info = {"plausible_colors": ["B", "R"], "plausible_ranks": [4]}
    view = {"own_card_knowledge": [info], "fireworks": {"B": 3, "R": 4}}
    play = {"action_type": "PLAY", "card_index": 0}
    assert views.play_check(view, play, [.4]) == (0, .4, False)
    info["plausible_colors"] = ["B"]
    assert views.play_check(view, play, [0]) == (0, 0, True)
    assert views.play_check(view, {"action_type": "DISCARD"}, []) == (None, None, None)


def test_revisions_link_to_original_branch_outcomes():
    changes = {key(r): r for r in rows("../changes.csv")}
    ct = rows("ct_revisions.csv")
    assert {key(r) for r in ct} == {k for k in changes if k[0].startswith("ct_")}
    priced = [r for r in ct if r["arm"] == "S" and r["two_reply_break_even"]]
    assert len(priced) == 3
    losses = []
    for r in priced:
        certain = "draft" if r["draft"] != "propose" else "final"
        offer = "final" if certain == "draft" else "draft"
        p = float(r["two_reply_break_even"])
        assert p * int(r[offer+"_if_accepted"]) + (1-p) * int(
            r["other_withdraws_after_proposal"]) == pytest.approx(int(r[certain+"_if_accepted"]))
        original = changes[key(r)]
        losses.append(float(original["terminal_score_after"]) - float(original["terminal_score_before"]))
    assert sorted(losses) == [-601, -549, -499]

    hanabi = rows("hanabi_decisions.csv")
    assert len(hanabi) == 854
    assert {key(r) for r in hanabi if r["changed"] == "True"} == {
        k for k in changes if k[0].startswith("hanabi_")}
    impossible = [r for r in hanabi if r["final_impossible_by_clues"] == "True"]
    assert len(impossible) == 9 and all(r["lost_life_own"] == "True" for r in impossible)
    new = [r for r in impossible if r["arm"] == "S" and r["draft_impossible_by_clues"] != "True"]
    assert len(new) == 5
    assert all((changes[key(r)]["life_before"], changes[key(r)]["life_after"]) == ("0", "-1") for r in new)


def test_tables_and_alerts_match_original_hands():
    tables = rows("rhs_tables.csv")
    versions = rows("rhs_versions.csv")
    assert len(tables) == 140 and len(versions) == 6
    for v in versions:
        seq = [r for r in tables if r["version"] == v["version"]]
        assert all(x["p_one"] == v["p_one"] for x in seq)
        assert (seq[0]["top_hit"], seq[1]["top_hit"]) == ("1", "0")
        assert sum(int(x["top_hit"]) for x in seq[1:]) == int(v["reuse_hits"])
    totals = {(r["group"], r["sample"]): r for r in rows("rhs_baselines.csv")}
    for r in totals.values():
        assert int(r["draft_hits"]) + int(r["fixed_by_review"]) - int(r["harmed_by_review"]) == int(r["actual_hits"])
    summary = totals["all", "S_with_table"]
    for field, metric in [("p_one", "table_brier"), ("prev_mine", "prev_mine_brier")]:
        assert mean((float(t[field]) - int(t["actual_other"]))**2 for t in tables) == pytest.approx(float(summary[metric]))
    alerts = rows("alerts.csv")
    assert len(alerts) == 26
    assert all(r["previous_top_hit"] == "0" and r["previous_action_hit"] == "1" and
               r["top_hit"] == r["draft_hit"] == "1" and r["changed_script"] == "0" for r in alerts)
    assert sum(r["next_same_version"] == "1" for r in alerts) == 25
    assert sum(r["next_top_hit"] == "0" for r in alerts) == 24


def test_engine_probabilities_used_only_to_rescore_fixed_actions():
    original = {game_key(r): r for r in rows("../games.csv") if r["game"] == "rhs"}
    scores = rows("rhs_conditional.csv")
    assert len(scores) == len(original) == 24
    for row in scores:
        assert int(row["score"]) == float(original[game_key(row)]["score"])
        assert float(row["final_expected"]) + float(row["realized_minus_expected"]) == pytest.approx(int(row["score"]))
        assert float(row["final_expected"]) - float(row["draft_expected"]) == pytest.approx(
            float(row["local_change_expected"]))
    tom = [r for r in scores if r["other"] == "ToM2"]
    def gap(metric):
        return sum((1 if r["arm"] == "S" else -1) * float(r[metric]) for r in tom)
    assert gap("score") == -30
    assert gap("final_expected") == pytest.approx(-8.4434, abs=.0001)
