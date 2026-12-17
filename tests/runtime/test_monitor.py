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
    assert ("token cap off" if ascii_only else "cap off") in output
    assert "Cost" not in output


def test_clipped_rows_and_ascii_fallback(monkeypatch):
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","1")
    mon=RuntimeMonitor("p17",[])
    output=render(mon,width=90,height=20,count=24)
    assert "active (" in output
    assert "suspect)" in output
    assert "scenario_0" in output


def test_speed_survives_single_call_tasks_leaving_active_keys(monkeypatch):
    stream = io.StringIO()
    mon = RuntimeMonitor("replay", [], stream=stream)
    now = mon.started + 5
    monkeypatch.setattr("socialrsi.runtime.monitor.time.monotonic", lambda: now)
    for name, tokens, seconds in [("a", 120, 1), ("b", 200, 3), ("failed", None, 8)]:
        mon.event(name, "request_record", row={"ok": tokens is not None, "latency_s": seconds,
                  "usage": {"output_tokens": tokens}})
    def refresh():
        mon._update(dict(completed=2, active=0, active_keys=[], pending=0, errors=1,
                         rate_limits=0, retries=0, pools={}),
                    dict(input_tokens=100, output_tokens=320), 0, None, {}, None)
    refresh()
    assert "avg/req 80.0 tok/s" in stream.getvalue()
    now += 31
    refresh()
    assert "avg/req 0.0 tok/s" in stream.getvalue().splitlines()[-1]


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
    thread_rates=[42.0,38.0,55.0,70.0,35.0,88.0,64.0,51.0,82.0,60.0,72.0,49.0]
    chart=mon._chart([1200,850,1600,2500,1000,4200,2800,1750,3900,2500,3100,1400],
                     {4},92,10,thread_rates=thread_rates)
    assert mon.chart_error is None, mon.chart_error
    assert mon.chart_backend.startswith("plotext 6.")
    assert any("\u2801" <= c <= "\u28ff" for c in chart.plain)
    # Verify 4 evenly spaced ticks (2 rows per tick) on the left Y-axis at height=10
    lines=chart.plain.splitlines()
    # Plotext uses either a Unicode tick junction or a hyphen plus an axis.
    tick_rows = [idx for idx, ln in enumerate(lines) if "┤" in ln or "-│" in ln]
    assert len(tick_rows) == 4, (tick_rows, lines)
    assert [tick_rows[i+1] - tick_rows[i] for i in range(3)] == [2, 2, 2], (tick_rows, lines)
    # Redraw with different data and no limit marker to exercise clear().
    chart=mon._chart([0]*12,set(),80,6)
    assert mon.chart_error is None, mon.chart_error
    assert mon.chart_backend.startswith("plotext 6.")


def test_plotext_fallback_reports_error(monkeypatch):
    from socialrsi.runtime import monitor
    monkeypatch.setattr(monitor,"_plt",SimpleNamespace(figure=None))
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","0")
    mon=RuntimeMonitor("test",[])
    output=render(mon,width=140,height=30)
    assert "Chart fallback:" in output
    assert "AttributeError" in output
    assert mon.chart_backend=="builtin"


def test_refresh_rate_config(monkeypatch):
    monkeypatch.setenv("SOCIALEXEC_UI_HZ","12")
    assert RuntimeMonitor("test",[]).refresh_hz == 12
    monkeypatch.setenv("SOCIALEXEC_UI_HZ","nan")
    assert RuntimeMonitor("test",[]).refresh_hz == 8
    monkeypatch.setenv("SOCIALEXEC_UI_HZ","1000")
    assert RuntimeMonitor("test",[]).refresh_hz == 20


def test_bounded_session_history_preserves_tokens_and_limits():
    mon=RuntimeMonitor("test",[])
    for i in range(5000):
        mon._record_history(mon.started+i*5, 7, i%300==0)
    bins,limited,span=mon._history_bins(mon.started+5000*5)
    assert len(mon.history)<=512
    assert len(bins)<=24
    assert sum(bins)==35000
    assert limited and max(limited)<len(bins)
    assert span>=25000


@pytest.mark.parametrize("width,height",[(80,24),(90,20),(120,30),(160,30),(240,30),(240,50)])
def test_responsive_dashboard_fits_terminal(monkeypatch,width,height):
    from socialrsi.runtime import monitor
    monkeypatch.setattr(monitor,"_plt",None)
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII","0")
    mon=RuntimeMonitor("test",[])
    output=render(mon,width=width,height=height,count=24)
    assert len(output.splitlines())<=height
    assert "avg/req 30s" in output
    if width>=160:
        assert "Thread Status" in output


def test_live_render_thread_uses_latest_snapshot(monkeypatch):
    import threading
    from socialrsi.runtime import monitor
    mon=RuntimeMonitor("test",[])
    called=threading.Event()
    frames=[]
    class FakeLive:
        def start(self):
            pass
        def stop(self):
            pass
    monkeypatch.setattr(mon,"_safe_update",lambda *args:(frames.append(args),called.set()))
    mon.live=FakeLive()
    mon._render_thread=threading.Thread(target=mon._render_loop)
    mon._render_thread.start()
    try:
        mon.update({"active":1},{"input_tokens":0,"output_tokens":0},0,None,
                   balance={},token_limit=None)
        assert called.wait(2)
        assert frames[-1][0]["active"]==1
    finally:
        mon._render_stop.set()
        mon._render_thread.join(2)
    assert not mon._render_thread.is_alive()


def test_speed_gauge_uses_thread_average_and_tracks_historical_peak(monkeypatch):
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII", "0")
    mon = RuntimeMonitor("p17", [])
    now = time.monotonic()
    snapshot = {
        "completed": 2, "active": 2, "pending": 0, "errors": 0,
        "retries": 0, "rate_limits": 0, "pools": {"g": {"target": 2, "paused": False}},
    }
    balance = {"initial": "100", "remaining": "96.58", "drawdown": "3.42", "limit": "10", "unit": "USD"}
    usage = {"input_tokens": 9_400_000, "output_tokens": 994_700}

    high_rows = [
        ("exec", "s0", "STREAM", "evaluated", 0.1, 4, 500, 10.0, 120.0),
        ("exec", "s1", "STREAM", "evaluated", 0.1, 4, 500, 10.0, 40.0),
    ]
    panel = mon._render_dashboard(snapshot, usage, 0, None, balance, None, high_rows, [100]*6, set(), 999.0, [], now, 160, 28)
    out = io.StringIO()
    Console(file=out, width=160, height=28, force_terminal=False, color_system=None).print(panel)
    txt = out.getvalue()
    assert "80.0 tok/s" in txt
    assert "999.0" not in txt
    assert "peak 80/s" in txt
    assert "9.4M" in txt and "994.7k" in txt
    assert "▼" in txt and "┃" in txt

    # Drop speed: gauge scale should retain historical peak (80 -> rounded top 100)
    low_rows = [
        ("exec", "s0", "STREAM", "evaluated", 0.1, 4, 500, 10.0, 20.0),
        ("exec", "s1", "STREAM", "evaluated", 0.1, 4, 500, 10.0, 20.0),
    ]
    panel2 = mon._render_dashboard(snapshot, usage, 0, None, balance, None, low_rows, [100]*6, set(), 40.0, [], now, 160, 28)
    out2 = io.StringIO()
    Console(file=out2, width=160, height=28, force_terminal=False, color_system=None).print(panel2)
    txt2 = out2.getvalue()
    assert "20.0 tok/s" in txt2
    assert "peak 80/s" in txt2
    assert "100" in txt2


def test_phase_trail_records_transitions_and_blinks_active(monkeypatch):
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII", "0")
    key = "p17::exec::m::low::benchmark/scenarios/s/a::cat::seed0"
    mon = RuntimeMonitor("p17", [SimpleNamespace(record_key=key, arm="exec", scenario="scenario_a")])
    mon.event(key, "request_start", role="evaluated", streaming=True)
    mon.event(key, "chunk")
    mon.event(key, "chunk")  # duplicate STREAM should not repeat in history
    mon.event(key, "request_end")  # transient WORK should not pollute past steps
    mon.event(key, "activity_start", kind="python")
    assert list(mon.states[key]["phase_history"]) == ["WAIT_CHUNK", "STREAM", "PYTHON"]

    snapshot = {
        "completed": 0, "active": 1, "pending": 0, "errors": 0,
        "retries": 0, "rate_limits": 0, "pools": {"g": {"target": 1, "paused": False}},
    }
    balance = {"initial": "100", "remaining": "99", "drawdown": "1", "limit": "10", "unit": "USD"}
    usage = {"input_tokens": 1000, "output_tokens": 200}
    rows = [("exec", "scenario_a", "PYTHON", "evaluated", 0.1, 1, 200, 10.0, 20.0, tuple(mon.states[key]["phase_history"]))]

    # Render at two timestamps with opposite blink phases (int(now * 2.5) % 2)
    p_on = mon._render_dashboard(snapshot, usage, 0, None, balance, None, rows, [100]*4, set(), 20.0, [], 10.0, 160, 28)
    p_off = mon._render_dashboard(snapshot, usage, 0, None, balance, None, rows, [100]*4, set(), 20.0, [], 10.4, 160, 28)

    out_plain = io.StringIO()
    Console(file=out_plain, width=160, height=28, force_terminal=False, color_system=None).print(p_on)
    txt = out_plain.getvalue()
    assert "Thread Status" in txt
    assert "\uf0e7" in txt and "PYTHON" in txt
    assert "TTFT" not in txt and "STREAM" not in txt

    out_on, out_off = io.StringIO(), io.StringIO()
    Console(file=out_on, width=160, height=28, force_terminal=True, color_system="truecolor").print(p_on)
    Console(file=out_off, width=160, height=28, force_terminal=True, color_system="truecolor").print(p_off)
    assert out_on.getvalue() != out_off.getvalue()


def test_turn_progress_renders_round_and_max_remaining_steps(monkeypatch):
    monkeypatch.setenv("SOCIALEXEC_UI_ASCII", "0")
    key = "p17::exec::m::low::benchmark/scenarios/s/a::cat::seed0"
    mon = RuntimeMonitor("p17", [SimpleNamespace(record_key=key, arm="exec", scenario="scenario_a")])
    mon.event(key, "turn_progress", round_no=2, max_rounds=5, step=3, max_steps=12)
    assert mon.states[key]["turn"] == (2, 5, 3, 12)

    snapshot = {
        "completed": 0, "active": 1, "pending": 0, "errors": 0,
        "retries": 0, "rate_limits": 0, "pools": {"g": {"target": 1, "paused": False}},
    }
    balance = {"initial": "100", "remaining": "99", "drawdown": "1", "limit": "10", "unit": "USD"}
    usage = {"input_tokens": 1000, "output_tokens": 200}
    rows = [("exec", "scenario_a", "STREAM", "evaluated", 0.1, 4, 200, 10.0, 20.0, ("STREAM",), mon.states[key]["turn"])]
    panel = mon._render_dashboard(snapshot, usage, 0, None, balance, None, rows, [100]*4, set(), 20.0, [], 10.0, 160, 26)
    out = io.StringIO()
    Console(file=out, width=160, height=26, force_terminal=False, color_system=None).print(panel)
    txt = out.getvalue()
    assert "R2/5 ≤45" in txt
