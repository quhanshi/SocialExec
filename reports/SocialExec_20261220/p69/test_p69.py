"""Local-only P69 verification. No credentials and no model calls."""
from decimal import Decimal
import json
from statistics import mean

import pytest

from reports.SocialExec_20261220.p69 import analyze, baselines, design, one_change, verify, workspace
from reports.SocialExec_20261220.p65 import verify as guest
from reports.SocialExec_20261220.p66.core import table
from reports.SocialExec_20261220.p67.meter import CAP, MAX_CALL, Meter
from socialrsi.runtime.accounting import decision_scope, guard_paid_request, record_request
from socialrsi.runtime.billing import BudgetStop
from socialrsi.workspace.shell_backend import ShellBackend, ShellExecResult, ShellFiles


@pytest.fixture(scope="module")
def cases():
    return design.panel()


def test_scope(cases):
    refs = design.references(cases)
    assert len(cases) == 15 and len(refs) == 30
    assert [c.game for c in cases[:5]] == ["ct","ct","rhs","rhs","hanabi"]
    assert len({c.key(a) for c in cases for a in design.ARMS}) == 30
    assert all(c.task.budget_policy.max_tokens_per_call == 32768 for c in cases)
    assert len({c.template.sha256 for c in cases}) == 3


def test_credential_free_boundary(cases):
    c = cases[0]
    kwargs = dict(reasoning_effort="low", max_tokens=32768)
    message = [dict(role="user", content="visible observing seat")]
    r, e = [workspace.prepare_request(c, arm, design.MODEL, "rules", message, kwargs)
            for arm in design.ARMS]
    assert r[1] != e[1]
    for bad in (c.task.item_id, c.pair, "env_seed", "q_truth", "offline_truth", "r18_script", "x"*100000):
        with pytest.raises(ValueError):
            workspace.prepare_request(c, "edit", design.MODEL, "rules", [dict(role="user", content=bad)], kwargs)


def test_scratch_separation_and_rollback(cases):
    initial = cases[0].template.checkout("ct")
    initial["random.py"] = b"scratch"
    prior = workspace.policy_hash(initial)

    class Fake:
        def run(self, cmd, fs, inputs, library):
            result = ShellExecResult(cmd, "ok", "", 0, False, False, 0.0)
            out = ShellFiles(fs)
            if cmd.endswith("python auto.py"):
                assert "random.py" not in fs
                out["memory.json"] = b"{}"
            else:
                out["strategy.py"] += b"# change"
            return result, out

    for arm in design.ARMS:
        driver = workspace.PolicyBackend(Fake(), initial, arm)
        status, after = driver.run("modify", initial, {}, {})
        assert bool(status.snapshot_error) == (arm == "read")
        assert (workspace.policy_hash(after) == prior) == (arm == "read")
        _, saved = driver.run("python auto.py", after, {}, {})
        assert saved["random.py"] == b"scratch" and saved["memory.json"] == b"{}"
        assert workspace.policy_hash(initial) == prior


def test_guest_transactions(cases):
    case = cases[0]
    original = case.template.checkout("ct")
    for arm in design.ARMS:
        driver = workspace.PolicyBackend(ShellBackend(image=case.image), original, arm)
        status, result = driver.run("printf '\\n# guest test\\n' >> strategy.py", original, {}, {})
        assert not status.sandbox_error
        assert (status.exit_code == 0) == (arm == "edit")
        assert (result["strategy.py"] == original["strategy.py"]) == (arm == "read")
        status, result = driver.run("printf 'changed' > staged && mv staged auto.py", original, {}, {})
        assert status.snapshot_error and driver.blocked == 1 and result == original


def test_guest_policy_persistence(cases):
    """Local positive control. Mark the evidence without changing the proposed move."""
    case = cases[0]
    task = case.task.manifest_entry()
    original = case.template.checkout("ct")
    edit = """cat >> strategy.py <<'PY'

_original = advise
def advise(*args):
    move, evidence = _original(*args)
    return move, dict(evidence, test_marker=True)
PY"""
    for arm in design.ARMS:
        ws = guest.workspace(task, case.template, case.image)
        assert ws.files == original
        ws.backend = workspace.PolicyBackend(ws.backend, original, arm)
        with verify.world.opening(task) as (engine, state):
            guest.start(ws, engine, state, 1)
            raw, err = guest.execute(ws, "python auto.py")
            assert not err
            first = json.loads(raw)
            assert "test_marker" not in first["evidence"]
            _, error = guest.execute(ws, edit)
            assert bool(error) == (arm == "read")
            ws.dispatch("bash", {"command": "python auto.py"}, scheduled=False)
            retest = json.loads(ws.audit[-1]["stdout"])
            assert retest["move"] == first["move"]
            assert bool(retest["evidence"].get("test_marker")) == (arm == "edit")
            verify.world.advance(engine, state, ws.seat, first["move"])
            guest.start(ws, engine, state, 2)
            raw, err = guest.execute(ws, "python auto.py")
            assert not err
            assert bool(json.loads(raw)["evidence"].get("test_marker")) == (arm == "edit")
        assert case.template.checkout("ct") == original


def test_budget_restart(tmp_path):
    meter = Meter(tmp_path)
    assert CAP == Decimal(3) and MAX_CALL == Decimal("0.06")
    with meter.scope(record_key="read", attempt=1, evaluated_model=design.MODEL), decision_scope(1,1):
        guard_paid_request()
        assert meter.free() == CAP - MAX_CALL
        record_request(model=design.MODEL, role="evaluated", status=200, usage={"cost":0.004})
        assert meter.free() == CAP - Decimal("0.004")
        guard_paid_request()
    resumed = Meter(tmp_path)
    assert resumed.pending == 1 and resumed.free() == CAP - Decimal("0.004") - MAX_CALL
    usage, grouped = analyze.ledger(tmp_path)
    assert usage["unsettled"] == 1 and len(grouped["read"]) == 1
    assert Decimal(usage["booked"]) == Decimal("0.004") + MAX_CALL
    resumed.spent = CAP - Decimal("0.0001")
    with resumed.scope(record_key="edit", attempt=1, evaluated_model=design.MODEL), decision_scope(1,1):
        with pytest.raises(BudgetStop):
            guard_paid_request()


def test_registered_openings(cases):
    locked = design.read(design.HERE / "preflight.json")
    assert locked["protocol"]["cases"] == [
        dict(index=c.index, pair=c.pair, opening=c.task.opening_sha256,
             template=c.template.sha256) for c in cases]
    refs = design.references(cases)
    for c in cases:
        read, edit = (locked["starts"][c.key(a)] for a in design.ARMS)
        assert read["view"] == edit["view"] and read["report"] == edit["report"]
        assert read["prompt"] != edit["prompt"]
        assert read["advice"] == edit["advice"] == design.canonical(refs[c.pair, "p66"]["moves"][0])


def test_baseline_missing_and_zero():
    pilot = design.plan.schedule()[:design.plan.PILOT]
    a, b = [t for t in pilot if t.arm_alias == "KR"][:2]
    pairs = [dict(pair=t.pair_key, read=1, edit=-1, text=0, direct=2) for t in (a, b)]
    row, = baselines.contrasts(pairs, [(a, 0, 1), (b, None, 0)])
    assert row["registered"] == 2 and row["paired"] == 1 and row["fallback_games"] == 1
    assert row["edit_delta"] == -1 and row["text_wtl"] == "0/1/0"
    partial, = baselines.contrasts(pairs[:1], [(a, 0, 1), (b, 5, 0)])
    assert partial["scored"] == 2 and partial["paired"] == 1 and partial["baseline"] == 0


def test_branch_horizons():
    def result(score):
        return dict(terminal=score is not None, terminal_score=score, deal_reached=score is not None, focal_gain=20,
                    termination_reason="open" if score is None else "deal_accepted")

    assert verify.window("ct", result(10), result(None))["terminal_delta"] is None
    assert verify.window("ct", result(0), result(10))["terminal_delta"] == -10
    h = dict(result(None), focal_points=1, partner_points=0, life_delta=0, info_delta=0,
             critical_discards=0)
    one = verify.window("hanabi", h, dict(h, focal_points=0, partner_points=1))
    assert one["diff_points"] == 0 and one["terminal_delta"] is None
    for payoff in (1, -1):
        move = dict(action={"action": 0}, advice={"action": 1}, effects={"payoff": payoff})
        assert verify.rhs_contrast(move)["round_delta"] == 2 * payoff
        with pytest.raises(AssertionError):
            verify.rhs_contrast(dict(move, advice=move["action"]))


def test_shared_history_stops_at_first_split():
    x = dict(view="opening", action={"action": 0}, advice={"action": 0}, agree=True, edited=False)
    y = dict(x, agree=False, action={"action": 1})
    assert analyze.shared_prefix([x], [x])["same_actions"]
    result = analyze.shared_prefix([x, x, x], [x, y, dict(y, view="new path", edited=True)])
    assert result["split_turn"] == 2 and result["split_follower"] == "read"
    assert not result["edited_by_split"]
    assert one_change.first_change([x, y, x], [x["action"], x["action"]]) == 1
    assert one_change.first_change([x], [x["action"]]) is None
    with pytest.raises(AssertionError):
        analyze.shared_prefix([x], [dict(x, view="different")])


def test_rhs_policy_modes():
    for q, mode in ((0, "fixed"), (1, "fixed"), (0.5, "fair"), (0.49, "mixed")):
        data = json.dumps(dict(evidence=dict(q=q, c=float(q != 0.5))))
        t = dict(advice={"action": 0}, effects={"payoff": -1}, modified_advisor=False,
                 bash=[dict(scheduled_check=True, stdout=data)])
        assert analyze.rhs_evidence(t)["rhs_mode"] == mode
        assert "rhs_mode" not in analyze.rhs_evidence(dict(t, modified_advisor=True))


def test_ct_native_alternative(cases):
    """An exact prefix replay must preserve the registered score and catch a changed view."""
    case = cases[0]
    spec = case.task.manifest_entry()
    direct = design.references([case])[case.pair, "p66"]
    seat = case.task.evaluated_seat
    turns = []
    with verify.world.opening(spec) as (engine, state):
        for i, payload in enumerate(direct["moves"], 1):
            view = engine.seat_view(state, seat)
            turns.append(dict(turn=i, view=design.canonical(view.extra_visible), round=view.round_no,
                              advice=payload, action=payload,
                              effects=verify.world.advance(engine, state, seat, payload)))
    row = dict(pair=case.pair, key=case.key("read"), arm="read", opening=direct["opening"],
               turns=turns, score=direct["score"], end=direct["end"], parse_failed=False)
    record, gaps = verify.verify(case, "read", row, direct)
    assert record["same_path"] and not gaps
    assert verify.alternative(spec, turns[:-1], turns[-1])["terminal_score"] == direct["score"]
    turns[-1]["view"] = "incorrect"
    with pytest.raises(AssertionError):
        verify.verify(case, "read", row, direct)


def test_exported_results(cases):
    """Reconcile published rows even on a checkout without raw local model transcripts."""
    folder = design.HERE
    usage = design.read(folder / "usage.json")
    pairs = {r["pair"]: r for r in table(folder / "pairs.csv")}
    games = {r["key"]: r for r in table(folder / "games.csv")}
    checks = {r["key"]: r for r in table(folder / "checks.csv")}
    once = {r["key"]: r for r in table(folder / "one_change.csv")}
    decisions = table(folder / "decisions.csv")
    gaps = table(folder / "deviations.csv")
    refs = design.references(cases)
    assert len(pairs) == len(cases) == usage["scored_pairs"]
    assert games.keys() == checks.keys() == once.keys() == {c.key(a) for c in cases for a in design.ARMS}
    assert len(games) == usage["episodes"] == usage["planned"]
    assert usage["requests"] == usage["successful"] == sum(int(g["requests"]) for g in games.values())
    assert not any(usage[k] for k in ("unpriced", "unsettled", "failures"))
    assert Decimal(usage["usd"]) == Decimal(usage["booked"]) <= CAP
    assert sum(float(g["usd"]) for g in games.values()) == pytest.approx(float(usage["usd"]))
    assert len(decisions) == sum(int(g["steps"]) for g in games.values())
    assert {(r["key"], r["turn"]) for r in gaps} == {
        (t["key"], t["turn"]) for t in decisions if t["override"] == "True"}
    assert len(gaps) == sum(int(r["deviations"]) for r in checks.values())
    for c in cases:
        p = pairs[c.pair]
        assert float(p["text"]) == refs[c.pair, "text"]["score"]
        assert float(p["direct"]) == refs[c.pair, "p66"]["score"]
        for a in design.ARMS:
            key = c.key(a)
            assert p[a] == games[key]["score"] == checks[key]["score"] == once[key]["live"]
            assert games[key]["first_split"] == once[key]["split"]
            assert games[key]["steps"] == checks[key]["turns"]
    for row in table(folder / "summary.csv"):
        group = [p for p in pairs.values() if p["game"] == row["game"]]
        assert int(row["pairs"]) == len(group)
        for k in ("read", "edit", "direct", "text", "read_direct", "edit_read", "edit_text"):
            assert float(row[k]) == pytest.approx(mean(float(p[k]) for p in group))
    previous = table(design.plan.HERE / "pilot_episodes.csv")
    assert len(previous) == design.plan.PILOT
    for row in table(folder / "baselines.csv"):
        sub = [x for x in previous if (x["game"], x["method"]) == (row["game"], row["method"])]
        assert len(sub) == int(row["paired"])
        for a in design.ARMS:
            diff = []
            for x in sub:
                p, = [p for p in pairs.values() if all(p[k] == x[k] for k in ("game","item","seat","other"))]
                assert p["text"] == x["text"] and p["direct"] == x["p66"]
                diff.append(float(p[a]) - float(x["score"]))
            assert mean(diff) == pytest.approx(float(row[a + "_delta"]))
