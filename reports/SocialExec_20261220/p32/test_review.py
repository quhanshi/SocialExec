"""Check the fixed-history transport on regular and tool-exhaustion paths."""
import pytest
from socialrsi.agents.tool_loop import _text_closing_history
from reports.SocialExec_20261220.p32.run import attach_assessment


def test_attach_before_closing_log():
    original = [{"role":"user","content":"History\n\nPrivate scheduled data: {}"}]
    expected=dict(system="game",user=original[0]["content"])
    events=[dict(name="bash",args={"command":"cat auto.py"},output="file")]
    closing=_text_closing_history(original,events,"Submit.")
    injected=attach_assessment("game",original,[{"name":"bash"}],expected,"plan")
    assert attach_assessment("game",closing,None,expected,"plan")==_text_closing_history(injected,events,"Submit.")
    assert original[0]["content"]==expected["user"]
    with pytest.raises(ValueError):
        attach_assessment("game",closing,[{"name":"bash"}],expected,"plan")
    with pytest.raises(ValueError):
        attach_assessment("game",[dict(role="user",content="altered")],None,expected,"plan")
