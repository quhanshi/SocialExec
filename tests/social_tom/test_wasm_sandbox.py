"""WASM is opt-in; no Docker, native model execution or live model calls."""
from contextlib import closing
import json
import os
from pathlib import Path

import pytest

from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.experiments.socialexec_loop import plan
from socialrsi.workspace import linux_sandbox


def test_wasm_is_explicit_and_no_unsafe_fallback(monkeypatch):
    monkeypatch.setenv(linux_sandbox.SETTING, "wasm")
    assert linux_sandbox.backend() == "wasm"
    with pytest.raises(RuntimeError, match="does not support Bash"):
        linux_sandbox.check_shell()
    with pytest.raises(RuntimeError, match="only the checked"):
        python_session(plan.IMAGE, None)
    with pytest.raises(RuntimeError, match="only the checked"):
        linux_sandbox.check_python(checked=False)


wasm = pytest.mark.skipif(os.getenv("LOOP_WASM_TESTS") != "1", reason="opt-in WASM runtime")


@wasm
def test_wasm_seat_separation_public_pytest_and_timeout(monkeypatch, tmp_path):
    from socialrsi.experiments.socialexec_skill.shadow import panel, runtime
    from socialrsi.experiments.socialexec_skill.checked.dry import GOOD
    from socialrsi.workspace.wasm_sandbox import WasmCheckedSession
    monkeypatch.setenv(linux_sandbox.SETTING, "wasm")
    monkeypatch.setenv("SOCIALEXEC_TEST_SECRET", "not-for-guest")
    marker = tmp_path / "host-only.txt"
    marker.write_text("host-only")
    task = panel.panel(1)[0][1].data
    files = runtime.checkout(task)
    with closing(WasmCheckedSession(files=files)) as a, closing(WasmCheckedSession(files=files)) as b:
        code = f'''import os, pathlib, json
assert 'SOCIALEXEC_TEST_SECRET' not in os.environ
assert not pathlib.Path({str(marker)!r}).is_file()
assert pathlib.Path('/src/loop_seat.py').is_file()
try:
    pathlib.Path('/src/loop_seat.py').write_text('no')
except OSError:
    pass
else:
    raise AssertionError('source must be read-only')
pathlib.Path('seat-only.txt').write_text('private')
private_value = 123
print('ready')'''
        result = a.run_code(code)
        assert result['ok'], result
        assert a.run_code("print(private_value)")['stdout'].strip() == '123'
        result = b.run_code("import pathlib; print(pathlib.Path('seat-only.txt').exists())")
        assert result['ok'] and result['stdout'].strip() == 'False'
        report = a.run_code(f"print(json.dumps(_wasm_pytest_report('rhs', {GOOD!r})))")
        assert report['ok'], report
        assert json.loads(report['stdout'])['status'] == 'pass'
        invalid = a.run_code("print(json.dumps(_wasm_pytest_report('rhs', 'import os')))" )
        assert invalid['ok'] and json.loads(invalid['stdout'])['status'] == 'invalid'
        timed = a.run_code('while True: pass', timeout_s=0.2)
        assert not timed['ok'] and timed['sandbox_error']
        with pytest.raises(RuntimeError, match="closed"):
            a.run_code('print(1)')
    assert marker.read_text() == 'host-only'
