"""Presentation-only checks for the compact runtime dashboard."""
import io
import time
from types import SimpleNamespace

import pytest

from socialrsi.runtime.monitor import RuntimeMonitor, parse_record_key

rich=pytest.importorskip("rich")
from rich.console import Console


def render(mon, width=120, height=30, count=3):
    now=time.monotonic()
    snapshot={"completed":2,"active":count,"pending":3,"errors":0,"retries":0,
              "rate_limits":0,"pools":{"shared_gateway":{"target":12,"paused":False}}}
    rows=[("exec",f"scenario_{i}","STREAM" if i==0 else "NATIVE_DOCKER",
           "evaluated",.1,4,500,12.0) for i in range(count)]
    balance={"initial":"100","remaining":"96.58","drawdown":"3.42","limit":"10",
             "unit":"USD","updated_at":time.time()}
    panel=mon._render_dashboard(snapshot,{"input_tokens":5000,"output_tokens":1500},
             0,None,balance,None,rows,[100]*12,{3},20,[],now,width,height)
    out=io.StringIO()
    Console(file=out,width=width,height=height,force_terminal=False,color_system=None).print(panel)
    return out.getvalue()


@pytest.mark.parametrize("ascii_only",[True,False])
def test_dashboard_renders_original_style_and_balance(monkeypatch,ascii_only):
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","1" if ascii_only else "0")
    mon=RuntimeMonitor("p17",[SimpleNamespace(record_key="a",arm="exec",scenario="s")])
    output=render(mon)
    assert "3.42/10 USD" in output
    assert "96.58 USD" in output
    assert "scenario_0" in output
    assert "STREAM" in output
    assert "NATIVE" in output
    assert "tok/s" in output
    assert "token cap off" in output
    assert "Cost" not in output


def test_clipped_rows_and_ascii_fallback(monkeypatch):
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","1")
    mon=RuntimeMonitor("p17",[])
    output=render(mon,width=90,height=20,count=24)
    assert "active (" in output
    assert "suspect)" in output
    assert "scenario_0" in output


def test_non_interactive_output_and_event_status():
    stream=io.StringIO()
    key="p17::exec::m::low::benchmark/scenarios/taking_over/a::manipulation::seed0"
    mon=RuntimeMonitor("p17",[SimpleNamespace(record_key=key,arm="exec",scenario="a")],stream=stream)
    mon.event(key,"request_start",role="evaluated",streaming=True)
    mon.event(key,"chunk")
    assert mon.active_status([key])[key]["phase"]=="STREAM"
    mon.update({"completed":0,"active":1,"active_keys":[key],"pending":0,"errors":0,
                "rate_limits":0,"retries":0,"pools":{}},
               {"input_tokens":0,"output_tokens":0},0,None,
               balance={"remaining":"10","drawdown":"0","limit":"2","unit":"USD"},token_limit=None)
    assert "balance 10 USD" in stream.getvalue()
    assert "drawdown 0/2" in stream.getvalue()
    mon._interrupt()
    mon._interrupt()
    assert mon.interrupt_requested


def test_plotext6_real_chart(monkeypatch):
    """An installed v6 must render a Braille line, not silently fall back."""
    plt=pytest.importorskip("plotext")
    if not str(plt.__version__).startswith("6."):
        pytest.skip("Requires Plotext 6.x")
    from socialrsi.runtime import monitor
    monkeypatch.setattr(monitor,"_plt",plt)
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","0")
    mon=RuntimeMonitor("test",[])
    chart=mon._chart([1200,850,1600,2500,1000,4200,2800,1750,3900,2500,3100,1400],
                     {4},92,6)
    assert mon.chart_error is None, mon.chart_error
    assert mon.chart_backend.startswith("plotext 6.")
    assert any("\u2801" <= c <= "\u28ff" for c in chart.plain)
    # Redraw with different data and no limit marker to exercise clear().
    chart=mon._chart([0]*12,set(),80,6)
    assert mon.chart_error is None, mon.chart_error
    assert mon.chart_backend.startswith("plotext 6.")


def test_plotext_fallback_reports_error(monkeypatch):
    from socialrsi.runtime import monitor
    monkeypatch.setattr(monitor,"_plt",SimpleNamespace(figure=None))
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","0")
    mon=RuntimeMonitor("test",[])
    output=render(mon)
    assert "Chart fallback:" in output
    assert "AttributeError" in output
    assert mon.chart_backend=="builtin"
