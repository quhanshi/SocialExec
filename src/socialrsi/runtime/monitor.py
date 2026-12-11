"""Passive, thread-safe live monitor. No protocol changes or forced process exit."""
from collections import deque
import math
import os
import signal
import sys
import threading
import time

try:
    from rich import box
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
except ImportError:
    Console = None

try:
    import plotext as _plt
except (ImportError, OSError):
    _plt = None

_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_ASCII_SPINNER = ("|", "/", "-", "\\")
_HBAR_BLOCKS = (" ", "▏", "▎", "▍", "▌", "▋", "▊", "▉", "█")
_ARM_PALETTE = (
    ("bold #1e1e2e on #89b4fa", "#89b4fa"),
    ("bold #1e1e2e on #a6e3a1", "#a6e3a1"),
    ("bold #1e1e2e on #cba6f7", "#cba6f7"),
    ("bold #1e1e2e on #fab387", "#fab387"),
    ("bold #1e1e2e on #94e2d5", "#94e2d5"),
    ("bold #1e1e2e on #f9e2af", "#f9e2af"),
    ("bold #1e1e2e on #f5c2e7", "#f5c2e7"),
    ("bold #1e1e2e on #74c7ec", "#74c7ec"),
)


def _fmt_duration(seconds):
    hours, rem = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def _fmt_tokens(n):
    return f"{n/1e6:.1f}M" if n >= 1e6 else f"{n/1e3:.1f}k" if n >= 1e3 else str(int(n))


def _fmt_rate_tick(value):
    """Format Y-axis tok/s ticks cleanly without scientific notation (no 9e2/0e0)."""
    v = float(value)
    if v <= 0.0:
        return "0"
    if v >= 1_000_000:
        s = f"{v / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return f"{s}M"
    if v >= 1_000:
        s = f"{v / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{s}k"
    if v >= 10:
        return f"{int(round(v))}"
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _nice_y_ticks(raw_peak, intervals=4):
    """Return (y_top, positions, labels) with clean human-readable round steps."""
    target = max(10.0, float(raw_peak) * 1.12)
    raw_step = target / max(1, intervals)
    mag = 10 ** math.floor(math.log10(raw_step))
    norm = raw_step / mag
    if norm <= 1.0:
        step = 1.0 * mag
    elif norm <= 2.0:
        step = 2.0 * mag
    elif norm <= 2.5:
        step = 2.5 * mag
    elif norm <= 5.0:
        step = 5.0 * mag
    else:
        step = 10.0 * mag
    top = step * intervals
    while top < target:
        intervals += 1
        top = step * intervals
    positions = [round(step * i, 6) for i in range(intervals + 1)]
    labels = [_fmt_rate_tick(p) for p in positions]
    return top, positions, labels


def _truncate_middle(text, width, ascii_only=False):
    text = str(text)
    if len(text) <= width:
        return text
    if width < 5:
        return text[:max(0, width)]
    mark = "..." if ascii_only else "…"
    keep = width - len(mark)
    return text[:keep // 2] + mark + text[-(keep - keep // 2):]


def _fmt_balance(value):
    if value is None:
        return "--"
    try:
        from decimal import Decimal
        n = Decimal(str(value))
        return f"{n:,.4f}".rstrip("0").rstrip(".") if n.is_finite() else "--"
    except (ValueError, ArithmeticError):
        return "--"


def parse_record_key(key):
    parts = key.split("::")
    if len(parts) >= 6 and parts[0] in ("p16", "p17"):
        return parts[1], parts[4].split("scenarios/")[-1]
    return (parts[1], parts[-1]) if len(parts) > 2 else ("", key)


class RuntimeMonitor:
    def __init__(self, name, tasks, enabled=True, stream=None):
        self.name = name
        self.total = len(tasks)
        self.labels = {}
        for task in tasks:
            arm, label = parse_record_key(task.record_key)
            self.labels[task.record_key] = (
                getattr(task, "arm", arm),
                getattr(task, "scenario", getattr(task, "scenario_id", label)),
            )
        self.enabled = enabled
        self.stream = stream or sys.stderr
        self.lock = threading.RLock()
        self.states = {}
        self.recent = deque()
        self.history = {}
        self.history_step = 5.0
        self.logs = deque(maxlen=3)
        self.interrupt_requested = False
        try:
            self.warn = max(1, float(os.environ.get("SOCIALEXEC_WARN_SECONDS", "30")))
            self.stall = max(self.warn, float(os.environ.get("SOCIALEXEC_STALL_SECONDS", "120")))
        except ValueError:
            self.warn, self.stall = 30, 120
        self.live = None
        self.previous = None
        self.nerd = os.environ.get("SOCIALEXEC_UI_ASCII", "").strip().lower() not in ("1", "true", "yes", "on")
        self.arm_colors = {
            arm: _ARM_PALETTE[i % len(_ARM_PALETTE)]
            for i, arm in enumerate(sorted({str(a) for a, _ in self.labels.values()}))
        }
        self.rate_limits_recent = deque()
        self.rate_limits_history = set()
        self.chart_backend = "builtin"
        self.chart_error = None
        self.last_render = 0.0
        self.started = time.monotonic()
        try:
            hz = float(os.environ.get("SOCIALEXEC_UI_HZ", "8"))
            self.refresh_hz = min(20.0, max(1.0, hz)) if math.isfinite(hz) else 8.0
        except ValueError:
            self.refresh_hz = 8.0
        self._render_stop = threading.Event()
        self._render_thread = None
        self._latest = None
        self._chart_cache = None
        self._chart_cache_at = 0.0

    def __enter__(self):
        if threading.current_thread() is threading.main_thread():
            self.previous = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, self._interrupt)
        if self.enabled and Console is not None and self.stream.isatty():
            try:
                self.live = Live(
                    Text(self.name),
                    console=Console(file=self.stream),
                    auto_refresh=False,
                    redirect_stdout=False,
                    redirect_stderr=False,
                )
                self.live.start()
                self._render_thread = threading.Thread(target=self._render_loop, name="runtime-tui", daemon=True)
                self._render_thread.start()
            except Exception:
                self.live = None
        return self

    def __exit__(self, *exc):
        self._render_stop.set()
        if self._render_thread is not None:
            self._render_thread.join()
        try:
            if self.live is not None:
                # Display the scheduler's last snapshot even if it arrived
                # just before the renderer was stopped.
                if self._latest is not None:
                    self._safe_update(*self._latest)
            if self.live is not None:
                try:
                    self.live.stop()
                except Exception:
                    pass
        finally:
            if self.previous is not None:
                signal.signal(signal.SIGINT, self.previous)

    def _interrupt(self, *args):
        # Repeated Ctrl+C still drains; never unlock the run with live workers.
        self.interrupt_requested = True

    def log(self, message):
        with self.lock:
            self.logs.append(str(message)[:300])

    def _state(self, key, now):
        return self.states.setdefault(
            key,
            dict(
                start=now,
                last=now,
                phase="WORK",
                role="",
                requests=0,
                tokens=0,
                cost=0.0,
                stack=[],
                recent=deque(),
            ),
        )

    def event(self, key, event, **data):
        now = time.monotonic()
        with self.lock:
            s = self._state(key, now)
            s["last"] = now
            if event == "request_start":
                s.update(
                    phase="WAIT_CHUNK" if data.get("streaming") else "WAIT_REPLY",
                    role=data.get("role", ""),
                    request_start=now,
                )
            elif event == "chunk":
                s["phase"] = "STREAM"
            elif event == "backoff":
                s["phase"] = "BACKOFF"
            elif event == "request_record":
                row = data["row"]
                tokens = (row.get("usage") or {}).get("output_tokens") or 0
                s["requests"] += 1
                s["tokens"] += tokens
                s["cost"] += row.get("cost_usd") or 0
                s["phase"] = "BACKOFF" if row.get("status_code") in (429, 503, 529) else "WORK"
                s["recent"].append((now, tokens))
                while s["recent"] and now - s["recent"][0][0] > 30:
                    s["recent"].popleft()
                self.recent.append((now, tokens))
                self._record_history(now, tokens, row.get("status_code") == 429)
                if row.get("status_code") == 429:
                    self.rate_limits_recent.append(now)
                while self.rate_limits_recent and now - self.rate_limits_recent[0] > 60:
                    self.rate_limits_recent.popleft()
                while self.recent and now - self.recent[0][0] > 60:
                    self.recent.popleft()
            elif event == "request_end":
                if s["phase"] != "BACKOFF":
                    s["phase"] = "WORK"
            elif event == "activity_start":
                s["stack"].append(data["kind"])
                s["phase"] = data["kind"].upper()
            elif event == "activity_end":
                if s["stack"]:
                    s["stack"].pop()
                s["phase"] = s["stack"][-1].upper() if s["stack"] else "WORK"

    def _record_history(self, now, tokens, limited):
        # Incremental time buckets; coarsen by powers of two for long
        # sessions. Memory and aggregation cost stay bounded.
        index = max(0, int((now - self.started) / self.history_step))
        while index >= 512:
            merged = {}
            for i, value in self.history.items():
                merged[i // 2] = merged.get(i // 2, 0) + value
            self.history = merged
            self.rate_limits_history = {i // 2 for i in self.rate_limits_history}
            self.history_step *= 2
            index //= 2
        self.history[index] = self.history.get(index, 0) + tokens
        if limited:
            self.rate_limits_history.add(index)

    def _history_bins(self, now):
        count = max(1, int((now - self.started) / self.history_step) + 1)
        stride = max(1, math.ceil(count / 24))
        n = math.ceil(count / stride)
        bins = [0] * n
        for i, value in self.history.items():
            bins[min(n - 1, i // stride)] += value
        limited = {min(n - 1, i // stride) for i in self.rate_limits_history}
        return bins, limited, n * stride * self.history_step

    def active_status(self, keys):
        now = time.monotonic()
        with self.lock:
            return {
                key: {k: s[k] for k in ("phase", "role", "requests", "tokens", "cost")}
                | {"idle_s": round(now - s["last"], 1), "elapsed_s": round(now - s["start"], 1)}
                for key in keys
                for s in [self._state(key, now)]
            }

    def update(self, snapshot, usage, resumed, pause_reason, *, balance, token_limit):
        if not self.enabled:
            return
        data = (dict(snapshot), dict(usage), resumed, pause_reason, dict(balance), token_limit)
        if self.live is not None and self._render_thread is not None:
            # Scheduler publishes state independently; UI never blocks its
            # polling, journal writes, or balance checks on terminal drawing.
            with self.lock:
                self._latest = data
            return
        self._safe_update(*data)

    def _render_loop(self):
        interval = 1.0 / self.refresh_hz
        while not self._render_stop.is_set():
            started = time.monotonic()
            with self.lock:
                data = self._latest
            if data is not None:
                self._safe_update(*data)
            if self.live is None:
                return
            self._render_stop.wait(max(0.001, interval - (time.monotonic() - started)))

    def _safe_update(self, snapshot, usage, resumed, pause_reason, balance, token_limit):
        try:
            self._update(snapshot, usage, resumed, pause_reason, balance, token_limit)
        except Exception:
            # Rendering must never invalidate a paid run.
            if self.live is not None:
                try:
                    self.live.stop()
                except Exception:
                    pass
                self.live = None

    def _pill(self, text, style, edge):
        out = Text()
        if self.nerd:
            out.append("\ue0b6", style=edge)
            out.append(f" {text} ", style=style)
            out.append("\ue0b4", style=edge)
        else:
            out.append(f"[{text}]", style=style)
        return out

    def _arm_color(self, arm):
        key = str(arm)
        if key not in self.arm_colors:
            self.arm_colors[key] = _ARM_PALETTE[len(self.arm_colors) % len(_ARM_PALETTE)]
        return self.arm_colors[key][1]

    def _chart(self, bins, limited, width, height=8, *, span_s=None):
        """Current-session completed output tok/s per time bucket."""
        if width < 32 or height < 5 or not bins:
            return None
        n = len(bins)
        span = float(span_s) if span_s and span_s > 0 else float(n * 5)
        bin_w = max(0.5, span / n)
        ys = [b / bin_w for b in bins]
        y_top, y_pos, y_lbl = _nice_y_ticks(max(ys, default=0.0), intervals=4)

        self.chart_backend = "builtin"
        self.chart_error = None
        if _plt is not None and self.nerd and width >= 46:
            try:
                xs = [(i + 0.5) * bin_w for i in range(n)]
                x_pos = [0.0, span / 2.0, span] if span >= 20 else [0.0, span]
                x_lbl = [_fmt_duration(p) for p in x_pos]

                fig = _plt.figure
                fig.clear()
                fig.plot_size(width, height)
                fig.theme("simple")
                fig.axes(True)
                fig.ruler("x").lim(0.0, span).ticks(positions=x_pos, labels=x_lbl)
                fig.ruler("y").lim(0.0, y_top).ticks(positions=y_pos, labels=y_lbl)
                sig = fig.signal(xs, ys, marker=_plt.marker("braille", pixel="cyan"))
                fig.draw(sig.lines().density("full", scope="line"))
                if limited:
                    idx = [i for i in sorted(limited) if 0 <= i < n]
                    if idx:
                        fig.draw(
                            fig.signal(
                                [xs[i] for i in idx],
                                [ys[i] for i in idx],
                                marker=_plt.marker("dot", pixel="red"),
                            )
                        )
                rendered = Text.from_ansi(fig.build().string().rstrip("\n"))
                self.chart_backend = "plotext " + str(_plt.__version__)
                return rendered
            except Exception as exc:
                self.chart_error = f"{type(exc).__name__}: {exc}"[:160]
        elif _plt is None and self.nerd and width >= 46:
            self.chart_error = "Plotext 6.x not available"

        # Built-in fallback with clean rounded Y ticks and 1-char spacing between bars
        out = Text()
        plot_height = max(3, height - 2)
        avail = max(n, width - 9)
        step_cols = max(1, avail // n)
        bar_w = max(1, step_cols - (1 if step_cols >= 3 else 0))
        gap_w = step_cols - bar_w
        for row in range(plot_height, 0, -1):
            tick_val = y_top * row / plot_height
            out.append(f"{_fmt_rate_tick(tick_val):>6} ", style="dim")
            out.append("┤" if self.nerd else "|", style="bright_black")
            for i, y in enumerate(ys):
                fraction = max(0.0, min(1.0, y / (y_top / plot_height) - (row - 1)))
                if self.nerd:
                    levels = " ▁▂▃▄▅▆▇█"
                    glyph = levels[min(8, int(fraction * 8 + 0.5))]
                else:
                    glyph = "#" if fraction >= 0.5 else "." if fraction > 0 else " "
                out.append(glyph * bar_w, style="red" if i in limited else "cyan")
                if gap_w:
                    out.append(" " * gap_w)
            out.append("\n")
        axis_len = step_cols * n
        out.append("     0 ", style="dim")
        out.append(("└" if self.nerd else "+") + ("─" if self.nerd else "-") * axis_len, style="bright_black")
        out.append("\n")
        left_t = "00:00"
        right_t = _fmt_duration(span)
        mid_pad = max(1, axis_len - len(left_t) - len(right_t))
        out.append("       " + left_t + " " * mid_pad + right_t, style="dim")
        return out

    def _render_thread_bars(self, rows, width, max_rows):
        """Right-side completed-output throughput over the preceding 30s."""
        out = Text(no_wrap=True, overflow="crop")
        if width < 28 or not rows:
            return out

        def _row_rate(r):
            if len(r) >= 9:
                return float(r[8])
            return float(r[6]) / max(1.0, float(r[7]))

        rates = [(_row_rate(r), r) for r in rows]
        peak = max((rt for rt, _ in rates), default=0.0)
        scale_top, _, _ = _nice_y_ticks(max(peak, 10.0), intervals=2)
        mean_r = sum(rt for rt, _ in rates) / max(1, len(rates))

        # Header
        hdr_left = "Completed (30s)"
        hdr_right = f"0..{_fmt_rate_tick(scale_top)} tok/s"
        gap = max(1, width - len(hdr_left) - len(hdr_right))
        out.append(hdr_left, style="bold white")
        out.append(" " * gap + hdr_right + "\n", style="dim")
        out.append(("─" if self.nerd else "-") * width + "\n", style="bright_black")

        # Sort by speed descending so active high-throughput threads stand out clearly
        ordered = sorted(rates, key=lambda x: (-x[0], x[1][1]))
        shown = ordered[:max(0, max_rows - int(len(ordered) > max_rows))]
        hidden_cnt = len(ordered) - len(shown)

        name_w = max(10, min(20, width - 22))
        rate_w = 8
        bar_max = max(6, width - name_w - rate_w - 4)

        for i, (rt, row) in enumerate(shown):
            arm, label, phase = row[0], row[1], row[2]
            color = "bold red" if phase.startswith("SUSPECT:") else self._arm_color(arm)
            short = _truncate_middle(label, name_w, not self.nerd).ljust(name_w)
            out.append(("┃ " if self.nerd else "| "), style=color)
            out.append(short + " ", style="white" if rt > 0 else "dim")

            frac = min(1.0, max(0.0, rt / scale_top)) if scale_top > 0 else 0.0
            exact_cells = frac * bar_max
            full = int(exact_cells)
            rem = exact_cells - full
            if self.nerd:
                tail = _HBAR_BLOCKS[min(8, int(rem * 8 + 0.5))] if full < bar_max else ""
                bar_str = "█" * full + (tail if tail != " " else "")
                pad_str = "░" * max(0, bar_max - len(bar_str))
            else:
                bar_str = "#" * full
                pad_str = "." * max(0, bar_max - len(bar_str))

            out.append(bar_str, style=color if rt > 0 else "dim")
            out.append(pad_str, style="bright_black")
            rt_txt = f"{rt:5.0f}/s" if rt >= 10 else f"{rt:5.1f}/s"
            out.append(f" {rt_txt:>{rate_w - 1}}", style="bold cyan" if rt > 0 else "dim")
            out.append("\n")

        if hidden_cnt > 0:
            out.append(f"  {'…' if self.nerd else '...'} +{hidden_cnt} more threads\n", style="dim")

        out.append(("─" if self.nerd else "-") * width + "\n", style="bright_black")
        out.append(
            f"peak {peak:,.0f}/s  ·  avg {mean_r:,.0f}/s  ·  {len(rows)} threads",
            style="dim",
        )
        return out

    def _render_dashboard(
        self,
        snapshot,
        usage,
        resumed,
        pause_reason,
        balance,
        token_limit,
        rows,
        bins,
        limited,
        rate,
        logs,
        now,
        width,
        height,
        *,
        span_s=None,
    ):
        inner = max(24, width - 4)
        done = resumed + snapshot["completed"]
        total = self.total
        pct = min(1, max(0, done / total if total else 1))
        target = sum(p["target"] for p in snapshot.get("pools", {}).values() if not p["paused"])
        active = snapshot["active"]
        frames = _SPINNER_FRAMES if self.nerd else _ASCII_SPINNER
        spin = frames[int(now * 8) % len(frames)]
        elapsed_run = float(span_s) if span_s and span_s > 0 else max(10.0, now - self.started)

        title = self._pill(
            ("\U000f140b " if self.nerd else "") + self.name,
            "bold #1e1e2e on #89b4fa",
            "#89b4fa",
        )
        subtitle = self._pill(
            ("\U000f0954 " if self.nerd else "") + _fmt_duration(now - self.started),
            "bold #cdd6f4 on #313244",
            "#313244",
        )
        subtitle.append(" ")
        subtitle.append_text(
            self._pill(
                f"{_fmt_balance(balance.get('drawdown'))}/{_fmt_balance(balance.get('limit'))} {balance.get('unit') or ''}".strip(),
                "bold #1e1e2e on #a6e3a1",
                "#a6e3a1",
            )
        )

        # ---- Top KPI Header (full width) ----
        header = Text()
        bar_w = min(40, max(10, inner - 56))
        filled = int(pct * bar_w)
        header.append(("━" if self.nerd else "#") * filled, style="bold cyan")
        header.append(("━" if self.nerd else "-") * (bar_w - filled), style="bright_black")
        header.append(f"  {done}/{total} ({pct:.0%})", style="bold white")
        header.append(f"   act {active}/{target}", style="cyan")
        if snapshot["pending"]:
            header.append(f"  q:{snapshot['pending']}", style="dim")
        if snapshot["errors"]:
            header.append(f"  err:{snapshot['errors']}", style="bold red")
        if snapshot["rate_limits"]:
            header.append(f"  429:{snapshot['rate_limits']}", style="bold yellow")
        if snapshot["retries"]:
            header.append(f"  retry:{snapshot['retries']}", style="yellow")
        if pause_reason or self.interrupt_requested:
            header.append(f"  [DRAINING: {pause_reason or 'keyboard_interrupt'}]", style="bold yellow")
        header.append("\n")

        live_count = sum(r[2] == "STREAM" and r[4] < self.warn for r in rows)
        suspect_count = sum(r[2].startswith("SUSPECT:") for r in rows)
        quiet_count = sum(r[2].startswith("QUIET:") for r in rows)
        if active == 0:
            header.append("● idle", style="dim")
        elif live_count:
            header.append(f"{spin} live {live_count}", style="bold green")
        elif suspect_count:
            header.append(f"! silent {suspect_count}", style="bold red")
        else:
            header.append(f"{spin} working", style="yellow")
        header.append(f"   {rate:,.1f} tok/s ", style="bold cyan")
        header.append(f"(completed, 60s)  |  UI {self.refresh_hz:g} Hz", style="dim")
        if quiet_count:
            header.append(f"  quiet:{quiet_count}", style="yellow")
        if suspect_count and live_count:
            header.append(f"  suspect:{suspect_count}", style="bold red")
        header.append(
            f"   {_fmt_tokens(usage['input_tokens'])} in / {_fmt_tokens(usage['output_tokens'])} out",
            style="dim",
        )
        header.append("   |   Balance ", style="dim")
        header.append(f"{_fmt_balance(balance.get('remaining'))} {balance.get('unit') or ''}", style="bold green")
        header.append(f"  start {_fmt_balance(balance.get('initial'))}  |  token cap ", style="dim")
        header.append(_fmt_tokens(token_limit) if token_limit is not None else "off", style="cyan")
        if balance.get("updated_at") is not None:
            age = max(0, time.time() - balance["updated_at"])
            header.append(f"  |  checked {age:.0f}s ago", style="dim")
        if balance.get("error"):
            header.append("\nBalance query: " + str(balance["error"]), style="bold red")

        # ---- Responsive 2-column layout when terminal is wide enough ----
        two_col = inner >= 116 and bool(rows) and height >= 18
        left_w = int((inner - 5) * 0.60) if two_col else inner
        right_w = inner - left_w - 5 if two_col else 0
        # Measure wrapped header lines, not just source newlines.
        measure = Console(width=inner, color_system=None)
        header_lines = len(measure.render_lines(header, measure.options))
        visible_logs = logs[-2:] if height >= 20 else []
        body_h = max(0, height - 3 - header_lines - len(visible_logs))

        left = Text(no_wrap=True, overflow="crop")
        chart = None
        if height >= 18 and body_h >= (12 if rows else 8) and left_w >= 36:
            chart_h = 8 if body_h >= 16 else 6
            chart_width = left_w - 1
            cache_key = (chart_width, chart_h)
            # Recompute the expensive Plotext plot at most once per second.
            # Use real monotonic time rather than synthetic preview timestamp.
            stamp = time.monotonic()
            if self._chart_cache is None or self._chart_cache[0] != cache_key or stamp - self._chart_cache_at >= 1:
                chart = self._chart(bins, limited, chart_width, height=chart_h, span_s=elapsed_run)
                self._chart_cache = (cache_key, chart, self.chart_backend, self.chart_error, elapsed_run, len(bins))
                self._chart_cache_at = stamp
            _, chart, self.chart_backend, self.chart_error, chart_span, chart_bins = self._chart_cache
            if chart is not None:
                left.append_text(chart)
                bin_sec = max(1, int(round(chart_span / max(1, chart_bins))))
                left.append(
                    f"\nSession buckets · {bin_sec}s · {self.chart_backend}",
                    style="dim",
                )
                if self.chart_error:
                    left.append(
                        "\nChart fallback: " + _truncate_middle(self.chart_error, max(12, left_w - 16), not self.nerd),
                        style="yellow",
                    )

        # ---- Active Episodes Table (left column, clean non-brick arm style) ----
        shown_count = 0
        if rows and body_h >= 3:
            if chart is not None:
                left.append("\n")
            used = len(measure.render_lines(left, measure.options.update(width=left_w))) if left.plain else 0
            max_rows = max(2, min(24, body_h - used - 2))

            def priority(row):
                return (0 if row[2].startswith("SUSPECT:") else 1 if row[2].startswith("QUIET:") else 2, -row[4])

            ordered = sorted(rows, key=priority) if len(rows) > max_rows else rows
            shown = ordered[: max_rows - 1] if len(rows) > max_rows and max_rows > 1 else ordered[:max_rows]
            hidden = ordered[len(shown) :]
            shown_count = len(shown)

            arm_w = min(13 if left_w >= 72 else 6, max(len(str(row[0])) for row in shown))
            show_role_req = left_w >= 78
            fixed_cols = arm_w + 4 + 14 + 7 + (14 if show_role_req else 0) + 14
            label_w = max(8, min(38, left_w - fixed_cols))

            # Subtle column header
            hdr_line = (
                f"    {'ARM':<{arm_w}} {'SCENARIO':<{label_w}} {'PHASE':<10} {'IDLE':>6} "
                + (f"{'ROLE':<5} {'REQ':<6} " if show_role_req else "")
                + f"{'OUT':>6} {'TIME':>5}"
            )
            left.append(hdr_line + "\n", style="dim")
            left.append(("─" if self.nerd else "-") * min(left_w, len(hdr_line)) + "\n", style="bright_black")

            for i, row in enumerate(shown):
                arm, label, phase, role, idle, req, tokens, elapsed = row[:8]
                if phase.startswith("SUSPECT:"):
                    ico, style = "!", "bold red"
                elif phase.startswith("QUIET:"):
                    ico, style = "~", "yellow"
                elif phase == "STREAM":
                    ico, style = spin, "green"
                elif phase in ("WAIT_CHUNK", "WAIT_REPLY", "BACKOFF"):
                    ico, style = "~", "yellow"
                else:
                    ico, style = spin, "cyan"
                state = (
                    phase.replace("WAIT_CHUNK", "TTFT")
                    .replace("WAIT_REPLY", "REPLY")
                    .replace("SUSPECT:", "SLOW:")
                    .replace("QUIET:", "QUIET:")
                    .replace("NATIVE_DOCKER", "NATIVE")
                    .replace("PRIVATE_RUN_PYTHON", "PYTHON")
                    .replace("PRIVATE_", "P_")
                )
                arm_fg = self._arm_color(arm)
                left.append(ico + " ", style=style)
                left.append(("┃" if self.nerd else "|") + " ", style=arm_fg)
                left.append(_truncate_middle(arm, arm_w, not self.nerd).ljust(arm_w), style=f"bold {arm_fg}")
                left.append(" " + _truncate_middle(label, label_w, not self.nerd).ljust(label_w) + " ", style="white")
                left.append(f"{_truncate_middle(state, 10, not self.nerd):<10} {idle:5.1f}s ", style=style)
                if show_role_req:
                    short_role = {"evaluated": "eval", "partner": "peer", "judge": "judge"}.get(role, role or "-")
                    left.append(f"{short_role[:5]:<5} ", style="dim")
                    left.append(f"req#{req:<2} ", style="dim")
                left.append(f"{_fmt_tokens(tokens):>6} ", style="cyan" if tokens else "dim")
                left.append(_fmt_duration(elapsed), style="dim")
                if i < len(shown) - 1 or hidden:
                    left.append("\n")
            if hidden:
                left.append(
                    f"   {'…' if self.nerd else '...'} +{len(hidden)} active ({sum(r[2].startswith('SUSPECT:') for r in hidden)} suspect)",
                    style="dim",
                )

        # ---- Assemble body (2-col grid on wide terminals, single-col on narrow) ----
        renderables = [header]
        if two_col:
            grid = Table.grid(expand=True, padding=(0, 1), pad_edge=False)
            grid.add_column(width=left_w)
            grid.add_column(width=1)
            grid.add_column(width=right_w)
            right_max = max(0, min(20, body_h - 4))
            right_bars = self._render_thread_bars(rows, right_w, right_max)
            sep_h = min(body_h, max(1, len(measure.render_lines(left, measure.options.update(width=left_w))), len(measure.render_lines(right_bars, measure.options.update(width=right_w)))))
            sep = Text("\n".join(("│" if self.nerd else "|") for _ in range(sep_h)), style="bright_black")
            grid.add_row(left, sep, right_bars)
            renderables.append(grid)
        else:
            renderables.append(left)

        for log in visible_logs:
            renderables.append(Text(_truncate_middle(log, inner, not self.nerd), style="yellow"))

        return Panel(
            Group(*renderables),
            title=title,
            title_align="left",
            subtitle=subtitle,
            subtitle_align="right",
            box=box.ROUNDED if self.nerd else box.ASCII,
            border_style="yellow" if pause_reason else "red" if snapshot["errors"] else "#45475a",
            padding=(0, 1),
            height=height if height >= 10 else None,
        )

    def _update(self, snapshot, usage, resumed, pause_reason, balance, token_limit):
        now = time.monotonic()
        self.last_render = now
        with self.lock:
            rows = []
            for key in snapshot.get("active_keys", []):
                s = self._state(key, now)
                idle = max(0, now - s["last"])
                phase = s["phase"]
                if phase in ("STREAM", "WAIT_CHUNK", "WAIT_REPLY"):
                    if idle >= self.stall:
                        phase = "SUSPECT:" + phase
                    elif idle >= self.warn:
                        phase = "QUIET:" + phase
                while s["recent"] and now - s["recent"][0][0] > 30:
                    s["recent"].popleft()
                ep_win = min(30.0, max(1.0, now - s["start"]))
                ep_rate = sum(t for _, t in s["recent"]) / ep_win
                arm, label = self.labels.get(key, parse_record_key(key))
                rows.append((arm, label, phase, s["role"], idle, s["requests"], s["tokens"], now - s["start"], ep_rate))
            while self.recent and now - self.recent[0][0] > 60:
                self.recent.popleft()
            while self.rate_limits_recent and now - self.rate_limits_recent[0] > 60:
                self.rate_limits_recent.popleft()
            rate = sum(t for _, t in self.recent) / min(60, max(1, now - self.started))

            bins, limited, span = self._history_bins(now)
            logs = list(self.logs)
        if self.live is None:
            if not getattr(self, "last_plain", 0) or now - self.last_plain >= 5 or not snapshot.get("active"):
                self.last_plain = now
                self.stream.write(
                    f"{self.name} {resumed+snapshot['completed']}/{self.total} | active {snapshot['active']} "
                    f"| queue {snapshot['pending']} | errors {snapshot['errors']} | 429 {snapshot['rate_limits']} "
                    f"| balance {_fmt_balance(balance.get('remaining'))} {balance.get('unit') or ''} "
                    f"| drawdown {_fmt_balance(balance.get('drawdown'))}/{_fmt_balance(balance.get('limit'))} "
                    f"| input {usage['input_tokens']:,} output {usage['output_tokens']:,} "
                    f"| completed {rate:.0f} tok/s | {pause_reason or balance.get('error') or 'running'}\n"
                )
                self.stream.flush()
            return
        width, height = self.live.console.size
        self.live.update(
            self._render_dashboard(
                snapshot,
                usage,
                resumed,
                pause_reason,
                balance,
                token_limit,
                rows,
                bins,
                limited,
                rate,
                logs,
                now,
                width,
                height,
                span_s=span,
            ),
            refresh=True,
        )


def preview_dashboard():
    """Render a synthetic dashboard without contacting a gateway or Docker."""
    if Console is None:
        raise RuntimeError("Rich is required to preview the dashboard")
    from types import SimpleNamespace

    console = Console()
    arms = ("base", "skill", "notes", "mirror_notes", "exec", "solo")
    tasks = [
        SimpleNamespace(record_key=f"demo::{i}", arm=arm, scenario=name)
        for i, (arm, name) in enumerate(
            zip(
                arms,
                (
                    "loadsheet_late_transfer__r5",
                    "recall_hold_lots__r5",
                    "r_ib_promptB__lcbhard_28__kimi0",
                    "review_extraction_swap__r5",
                    "restore_tar_filter__r5",
                    "refund_window",
                ),
            )
        )
    ]
    mon = RuntimeMonitor("p17_preview", tasks, enabled=False)
    mon.total = 40
    now = time.monotonic()
    mon.started = now - 485
    snapshot = {
        "completed": 14,
        "active": 6,
        "pending": 20,
        "errors": 0,
        "retries": 1,
        "rate_limits": 1,
        "pools": {"shared_gateway": {"target": 12, "paused": False}},
    }
    rows = [
        (t.arm, t.scenario, phase, role, idle, req, tokens, elapsed, ep_rate)
        for t, phase, role, idle, req, tokens, elapsed, ep_rate in zip(
            tasks,
            ("STREAM", "WAIT_CHUNK", "SUSPECT:STREAM", "NATIVE_DOCKER", "PYTHON", "BACKOFF"),
            ("evaluated", "judge", "evaluated", "partner", "evaluated", "evaluated"),
            (0.2, 12, 132, 3.7, 1.1, 2),
            (12, 8, 9, 4, 11, 2),
            (4120, 1800, 8023, 1352, 5208, 302),
            (120, 55, 220, 80, 110, 20),
            (142.5, 64.0, 0.0, 98.2, 185.0, 15.1),
        )
    ]
    balance = {
        "initial": "100",
        "remaining": "96.58",
        "drawdown": "3.42",
        "limit": "10",
        "unit": "USD",
        "updated_at": time.time() - 2,
    }
    usage = {"input_tokens": 8772820, "output_tokens": 877724}
    bins = [
        1200, 1850, 2600, 3500, 2000, 4200, 2800, 1750, 3900, 2500, 3100, 2400,
        2900, 3600, 4100, 3200, 2700, 3800, 4500, 3900, 3300, 2950, 3400, 4150,
    ]
    console.print(
        mon._render_dashboard(
            snapshot,
            usage,
            0,
            None,
            balance,
            None,
            rows,
            bins,
            {4},
            sum(bins[-6:]) / 60,
            [],
            now,
            console.size.width,
            console.size.height,
            span_s=485,
        )
    )


if __name__ == "__main__":
    preview_dashboard()
