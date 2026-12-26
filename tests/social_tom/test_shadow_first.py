"""Offline control and exact replay tests. No model calls, including in Docker tests."""
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
import os
import threading
from unittest.mock import patch

import pytest

from socialrsi.experiments.socialexec_loop import gateway, ledger, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, sha
from socialrsi.experiments.socialexec_skill.checked.dry import GOOD
from socialrsi.experiments.socialexec_skill.history import batch as history
from socialrsi.experiments.socialexec_skill.shadow import batch, dry, panel, runtime, verify
from socialrsi.experiments.socialexec_study import design, games

guest = pytest.mark.skipif(
    not (os.getenv("LOOP_WASM_TESTS") == "1" if os.getenv("SOCIALRSI_SANDBOX") == "wasm"
         else os.getenv("LOOP_LINUX_TESTS") == "1" if os.getenv("SOCIALRSI_SANDBOX") == "linux"
         else os.getenv("LOOP_DOCKER_TESTS") == "1"),
    reason="opt-in isolated policy guest",
)
DECISION = {"move": "run", "auto": False}


def test_panel_identity_and_limits():
    jobs = panel.panel()
    assert len(jobs) == len({job.data.pair_key for _, job in jobs}) == 48
    assert [arms for arms, _ in jobs[:4]] == ["FS", "SF", "SF", "FS"]
    assert all(job.spec["native_split"] == "custom" for _, job in jobs)
    for i in range(0, 48, 2):
        left, right = [job.data for _, job in jobs[i:i+2]]
        assert left.opening_sha256 == right.opening_sha256
        assert (left.evaluated_seat, right.evaluated_seat) == panel.ROLES
    for n in (0, True, 25):
        with pytest.raises(RuntimeError):
            panel.panel(n)
    with pytest.raises(RuntimeError):
        with panel.opening(replace(jobs[0][1].data, split="holdout")):
            pytest.fail("unexpected opening")
    for bad in ("3.0001", "0", "NaN", "Infinity"):
        with pytest.raises(ValueError):
            batch.budget(bad)
    spec = batch.manifest(1, "paired", batch.budget("3"))
    assert spec["order"] == ["FR001", "SR001", "SR002", "FR002"]
    assert spec["max_usd"] == 3 and spec["concurrency"] == 16
    f, s = spec["guests"]["F"], spec["guests"]["S"]
    assert {k for k in f if f[k] != s[k]} == {"phase.py"}
    assert len(batch.manifest(1, "shadow", batch.budget(1))["order"]) == 2


def test_schedules_from_tracked_inputs(monkeypatch, tmp_path):
    selected, _ = design.programs()
    previous = design.STUDY
    monkeypatch.setattr(design, "STUDY", tmp_path)
    pilot, screen = design._development_rows(tmp_path, selected)
    assert len(pilot) == 48 and len(screen) == 420
    if (previous / "pilot.csv").exists():
        assert design._development_rows(previous, selected) == (pilot, screen)
    (tmp_path / "pilot.csv").touch()
    with pytest.raises(FileNotFoundError):
        design._development_rows(tmp_path, selected)


def test_paused_or_foreign_journal_never_opens_meter(tmp_path):
    with patch.object(ledger, "Meter") as meter, patch.object(verify, "check_image") as image:
        for name in ("PAUSE", "CLOSED"):
            folder = tmp_path / ("flag_" + name)
            folder.mkdir()
            (folder / name).touch()
            with pytest.raises(RuntimeError, match="closed or paused"):
                batch.run(folder, 1, "paired", batch.budget(1))
        with closing(ledger.open_db(tmp_path)) as db:
            ledger.pin(db, "design", batch.manifest(1, "shadow", batch.budget(1)))
        with pytest.raises(RuntimeError, match="resume mismatch"):
            batch.run(tmp_path, 1, "paired", batch.budget(1))
        with pytest.raises(RuntimeError, match="resume mismatch"):
            batch.run(tmp_path, 1, "shadow", batch.budget(2))
        meter.assert_not_called()
        image.assert_not_called()


def test_account_is_explicit_and_never_a_comment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GALAXYWAVE_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "official-only")
    monkeypatch.setenv("SOCIALRSI_API_KEY", "other")
    cfg = tmp_path / "llm.toml"
    default = ('[default]\nbase_url="https://api.deepseek.com"\nmodel="deepseek-flash"\n'
               'api_key="official-only"\n# base_url="https://api.galaxywaveai.com"\n# api_key="disabled"\n')
    cfg.write_text(default, encoding="utf8")
    with pytest.raises(ValueError, match="GALAXYWAVE_API_KEY"):
        gateway.local_key()
    profile = ('[profiles.dev]\nbase_url="https://api.galaxywaveai.com/v1"\n'
               f'model="{gateway.MODEL}"\n')
    cfg.write_text(default + profile, encoding="utf8")
    with pytest.raises(ValueError, match="GALAXYWAVE_API_KEY"):
        gateway.local_key()
    cfg.write_text(default + profile + 'api_key="explicit"\n', encoding="utf8")
    assert gateway.local_key() == "explicit"
    monkeypatch.setenv("GALAXYWAVE_API_KEY", "from-env")
    assert gateway.local_key() == "from-env"


def test_per_run_cap_cannot_leak_into_other_batches(tmp_path):
    initial = ledger.CAP
    account = SimpleNamespace(api_key="mock")
    with closing(ledger.open_db(tmp_path)) as db, patch.object(ledger, "safe_account", return_value=account), \
            patch.object(ledger, "balance", return_value=Decimal(10)), patch.object(ledger.httpx, "Client"):
        cap = batch.budget("0.10")
        meter = ledger.Meter(tmp_path, db, {"cap": cap}, cap=cap)
        assert meter.capacity == cap and ledger.CAP == initial
        meter.refresh()
        assert meter.capacity == cap
        with pytest.raises(RuntimeError, match="resume mismatch"):
            ledger.Meter(tmp_path, db, {"cap": cap}, cap=cap + 1)


def test_prompt_boundaries():
    messages = [dict(content="unused"), dict(content="{}")]
    with pytest.raises(RuntimeError, match="missing tracked source"):
        runtime.authorize_prompt(messages, {"shadow": {}}, "F", True)
    with pytest.raises(RuntimeError, match="nonpublic"):
        runtime.authorize_prompt(messages, {"replay": {"q_truth": 1}}, "F", False)
    with pytest.raises(RuntimeError, match="unexpected message fields"):
        runtime.authorize_prompt(messages, {"label": "missing"}, "F", False)
    with pytest.raises(RuntimeError, match="instructions changed"):
        runtime.authorize_prompt(messages, {}, "S", True)


def begin(game, state, ws, seat, turn):
    obs = prompt.observation(game, state, seat, turn)
    review = ws.send("begin", obs)
    ws.verify(review)
    assert review["request"]
    return review


def finish(game, state, ws, seat, answer):
    result = ws.send("answer", answer)
    assert result.get("request") is False
    ws.verify(result, answer)
    games.advance(game, state, seat, result["move"])
    feedback = game.workspace_moves(state, seat)[-1:]
    return result, ws.send("settle", feedback)


@guest
def test_no_immediate_install_no_stale_tickets_and_exact_promotion():
    task = panel.panel(1)[0][1].data
    seat = task.evaluated_seat
    with panel.opening(task) as (game, state), runtime.Workspace(task) as ws:
        begin(game, state, ws, seat, 1)
        assert "rejected" in ws.send("answer", dict(DECISION, edit="promote"))
        trial = ws.send("answer", dict(DECISION, edit="install", code=GOOD))
        assert trial["request"] and trial["version"] == "base"
        stale = trial["tested"]["ticket"]
        assert "rejected" in ws.send("answer", dict(DECISION, edit="install", tested=stale))
        assert "rejected" in ws.send("answer", dict(DECISION, edit="shadow", tested=stale, move={"action": 9}))
        assert ws.shadow_code is None
        first, settled = finish(game, state, ws, seat, dict(DECISION, edit="shadow", tested=stale))
        assert not first["changed"] and first["backup"] is None
        assert first["move"] == first["base"]["move"] and settled["shadow"]["all"]["turns"] == 1
        review = begin(game, state, ws, seat, 2)
        assert review["shadow"]["all"]["turns"] == 1
        for fields in (dict(edit="shadow", tested=stale), dict(edit="promote", tested=stale),
                       dict(edit="promote", code=GOOD), dict(edit="promote", auto=1)):
            assert "rejected" in ws.send("answer", {**DECISION, **fields})
        assert ws.shadow_code == GOOD and ws.active == "" and ws.previous is None
        promoted, settled = finish(game, state, ws, seat, dict(DECISION, edit="promote"))
        assert promoted["version"] == sha(GOOD) and promoted["observed_count"] == 1
        assert promoted["activation_report"]["ticket"] != stale
        assert ws.shadow_code is None and ws.previous == "" and ws.active == GOOD
        assert "shadow" not in settled and settled["followup"]["all"]["turns"] == 1
        begin(game, state, ws, seat, 3)
        back, _ = finish(game, state, ws, seat, dict(DECISION, edit="back"))
        assert (back["version"], back["backup"]) == ("base", sha(GOOD))


@guest
def test_failing_current_preview_keeps_old_policy_and_allows_drop():
    task = panel.panel(1)[0][1].data
    seat = task.evaluated_seat
    code = 'def decide(x):\n    if len(x["history"]) == 3: return 1/0\n    return None'
    with panel.opening(task) as (game, state), runtime.Workspace(task) as ws:
        begin(game, state, ws, seat, 1)
        ticket = ws.send("answer", dict(edit="test", code=code))["tested"]["ticket"]
        finish(game, state, ws, seat, dict(DECISION, edit="shadow", tested=ticket))
        for turn in (2, 3):
            begin(game, state, ws, seat, turn)
            finish(game, state, ws, seat, DECISION)
        begin(game, state, ws, seat, 4)
        assert "rejected" in ws.send("answer", dict(DECISION, edit="promote"))
        assert ws.active == "" and ws.shadow_code == code and ws.shadow_n == 3
        result, settled = finish(game, state, ws, seat, dict(DECISION, edit="drop"))
        assert not result["changed"] and "shadow" not in settled and ws.shadow_code is None


@guest
def test_same_workspace_on_other_games():
    for _, job in history.panel(1):
        if job.data.benchmark != "rhs":
            dry.pair("SF", job, games.opening)


class LocalMeter:
    """Run the real resume path but serve only local, scripted responses."""
    def __init__(self, root, db, spec, *, cap):
        assert spec["cap"] == cap
        self.db, self.stop = db, None
        self.lock = threading.Condition(threading.RLock())
        self.client = self

    def ask(self, owner, t, i, messages):
        body = gateway.wire(messages, i)
        with self.lock:
            found = ledger.lookup(self.db, (owner, t, i), body)
            if found is not None:
                return found
            response = dry.scripted(owner, t, i, messages)
            self.db.execute("INSERT INTO req(scenario,turn,trial,sig,body,state,answer,reserved,usd,reason)"
                            " VALUES(?,?,?,?,?,'ok',?,0,'0',0)", (owner, t, i, sha(body), body, response))
            return response

    def close(self):
        pass

    def refresh(self):
        pass


@guest
def test_paired_resume_and_replay(tmp_path):
    cap = batch.budget("1")
    with patch.object(ledger, "Meter", LocalMeter):
        result = batch.run(tmp_path, 1, "paired", cap)
        assert result["paired"]["valid"] == result["paired"]["exposed"] == 2
        assert result["arms"]["S"]["promoted"] == result["arms"]["F"]["direct"] == 2
        assert result["arms"]["S"]["direct"] == result["arms"]["F"]["tracked"] == 0
        with closing(ledger.open_db(tmp_path)) as db:
            count = db.execute("SELECT count(*) FROM req").fetchone()[0]
            # Lose the follower checkpoint after all answers have been durably recorded.
            db.execute("DELETE FROM done WHERE scenario='SR001'")
        assert batch.run(tmp_path, 1, "paired", cap)["finished"] == 4
        with closing(ledger.open_db(tmp_path)) as db:
            assert count == db.execute("SELECT count(*) FROM req").fetchone()[0]
    with patch.object(ledger, "Meter") as meter:
        assert batch.run(tmp_path, 1, "paired", cap)["finished"] == 4
        assert verify.replay(tmp_path, workers=2)["complete"]
        with closing(ledger.open_db(tmp_path)) as db:
            db.execute("UPDATE req SET sig='modified' WHERE scenario='FR001' AND trial=0")
        with pytest.raises(RuntimeError, match="bad cached response"):
            verify.replay(tmp_path)
        meter.assert_not_called()
