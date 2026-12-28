"""Offline contracts at the driver and isolated-program boundaries."""
from unittest.mock import Mock, patch

import pytest

from socialrsi.experiments.socialexec_main import native, policy
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from socialrsi.workspace.harness import Harness, Version


def test_invoke_uses_legacy_digests_and_shared_turn_budget():
    ledger = []
    messages = [{"role": "user", "content": "复查\n一"}]
    answer = ' {"choice":"二"}\n'
    ask = Mock(return_value=answer)
    host = Harness(ask)

    def accept(raw):
        assert ledger[-1] == dict(kind=session.kind, prompt=native.sha(native.dump(messages)),
                                  reply=native.sha(raw))
        return len(ledger) >= 4

    session = Mock(turn=7, limit=4, attempts=ledger, kind="decision", result=123, accept=accept)
    session.render.return_value = messages
    assert host.invoke(session) == 123
    session.kind, session.result = "guard", 456
    assert host.invoke(session) == 456
    with pytest.raises(ValueError, match="budget"):
        host.invoke(session)
    assert [call.args for call in ask.call_args_list] == [(7, i, messages) for i in range(5)]
    assert [r["kind"] for r in ledger] == ["decision"] * 4 + ["guard"]


def test_host_does_not_retry_missing_receipts_or_extend_a_session():
    driver = Mock(side_effect=[LookupError("missing reply"), "invalid"])
    host = Harness(driver)
    session = Mock(turn=1, limit=1, attempts=[], kind="decision")
    session.render.return_value = []
    session.accept.return_value = False
    with pytest.raises(LookupError, match="missing reply"):
        host.invoke(session)
    assert not session.attempts
    with pytest.raises(ValueError, match="budget"):
        host.invoke(session)
    assert len(session.attempts) == 1 and driver.call_count == 2


def test_run_scopes_versions_and_freezes_the_trusted_entry_table():
    a, b = Harness(), Harness()
    entries = {"read": "a['contents']"}
    left, right = Mock(), Mock()
    left.run_code.return_value = dict(ok=True, stdout="87")
    right.run_code.return_value = dict(ok=True, stdout="42")
    handle = a.bind("same-source", entries, lambda: left)
    other = a.bind("same-source", entries, lambda: right)
    entries.update(read="changed", extra="changed")
    assert a.run(handle, "read", {"contents": 87}) == 87
    for seat, version, name in [(a, handle, "extra"), (b, handle, "read"),
                                (a, Version(handle.digest), "read")]:
        with pytest.raises(ValueError):
            seat.run(version, name, ())
    a.unbind(handle)
    with pytest.raises(ValueError):
        a.run(handle, "read", ())
    left.run_code.assert_called_once_with(
        "import json\na = json.loads('{\"contents\":87}')\nprint(json.dumps(a['contents'], allow_nan=False))",
        timeout_s=9,
    )
    left.close.assert_called_once()
    assert a.run(other, "read", {"contents": 42}) == 42
    a.unbind(other)
    right.close.assert_called_once()


def test_retry_only_before_docker_launch():
    host, guest = Harness(), Mock()
    delay = DockerSandboxUnavailableError("Docker sandbox is not ready: docker info timed out")
    guest.run_code.side_effect = [delay, dict(ok=True, stdout="true"), delay]
    version = host.bind("version", {"ready": "True"}, lambda: guest)
    with patch("socialrsi.workspace.harness.time.sleep") as sleep:
        assert host.run(version, "ready", ())
        with pytest.raises(DockerSandboxUnavailableError, match="timed out"):
            host.run(version, "ready", ())
        sleep.assert_called_once_with(2)
    host.unbind(version)
    missing = Mock()
    missing.run_code.side_effect = DockerSandboxUnavailableError("missing image")
    version = host.bind("version", {"ready": "True"}, lambda: missing)
    with pytest.raises(DockerSandboxUnavailableError, match="missing image"):
        host.run(version, "ready", ())
    assert missing.run_code.call_count == 1
    host.unbind(version)


FILES = {
    "rules.py": """class Rules(Program):
    def suggest(self, c, rows): return rows[0]["action"]
    def forecast(self, c, move): return 0.5
    def fallback(self, c, rows): return rows[-1]["action"]
    def check_candidate(self, view, move): return None
""",
    "tests.py": "def selftest(policy):\n    assert policy.forecast(None, None) == 0.5\n",
}


def test_policy_uses_the_seat_host_without_sharing_guests_or_source_permissions():
    host, active, guard = Harness(), Mock(), Mock()
    move = {"action": 0}
    obs = {"state": {"round": 1}, "history": []}
    active.run_code.side_effect = [
        dict(ok=True, stdout=native.dump(dict(move=move, p=0.5, review=False, candidates=None))),
        dict(ok=True, stdout="0.5"),
    ]
    guard.run_code.return_value = dict(ok=True, stdout="null")
    with patch.object(policy, "python_session", side_effect=[active, guard]), \
         patch.object(host, "run", wraps=host.run) as run, \
         policy.Policy("rhs", FILES, harness=host, after_move=False) as p, \
         policy.Policy("rhs", FILES, harness=host) as g:
        assert p.version == g.version == native.sha(FILES["rules.py"])[:16]
        assert p.propose({}, obs)["move"] == move
        assert p.forecast({}, obs, move) == 0.5
        assert g.check(obs["state"], move) is None
        assert [c.args[1] for c in run.call_args_list] == ["propose", "forecast", "check"]
        assert run.call_args_list[1].args[2][-1] is False
        assert run.call_args_list[1].args[0] is not run.call_args_list[2].args[0]
        with pytest.raises(ValueError, match="entry"):
            host.run(run.call_args_list[0].args[0], "evaluate_action", ())
    with pytest.raises(ValueError, match="version"):
        p.selftest()
    active.close.assert_called_once()
    guard.close.assert_called_once()


def test_timeout_resets_only_the_guest_and_infrastructure_failure_is_not_an_answer():
    first, second = Mock(), Mock()
    first.run_code.return_value = {"timed_out": True}
    second.run_code.side_effect = [dict(ok=True, stdout="true"), dict(sandbox_error=True)]
    with patch.object(policy, "python_session", side_effect=[first, second]), policy.Policy("rhs", FILES) as p:
        with pytest.raises(policy.PolicyFailure, match="timed out"):
            p.selftest()
        first.close.assert_called_once()
        second.run_code.assert_not_called()
        p.selftest()
        with pytest.raises(RuntimeError, match="unavailable"):
            p.selftest()
    assert second.run_code.call_count == 2
