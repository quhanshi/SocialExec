"""Passive, thread-safe live monitor. No protocol changes or forced process exit."""
from collections import deque
import math
import os
import signal
import sys
import textwrap
import threading
import time

try:
    from rich import box
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.spinner import Spinner
    from rich.table import Table
    from rich.text import Text
except ImportError:
    Console = None
    Spinner = None

try:
    import plotext as _plt
except (ImportError, OSError):
    _plt = None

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
    if top < target - 1e-9:
        # Keep exact interval count so vertical tick spacing stays uniform
        step *= 2.0
        top = step * intervals
    positions = [round(step * i, 6) for i in range(intervals + 1)]
    labels = [_fmt_rate_tick(p) for p in positions]
    return top, positions, labels


def _speed_grad_color(t, scale=1.0):
    """Return an RGB green -> yellow -> red color for gauge position t in [0, 1]."""
    t = max(0.0, min(1.0, float(t)))
    if t < 0.5:
        u = t * 2.0
        r = int(40 + (255 - 40) * u)
        g = 220
        b = int(80 + (40 - 80) * u)
    else:
        u = (t - 0.5) * 2.0
        r = 255
        g = int(220 + (60 - 220) * u)
        b = int(40 + (50 - 40) * u)
    return f"rgb({int(r * scale)},{int(g * scale)},{int(b * scale)})"


def _row_rate(row):
    if len(row) >= 9:
        return float(row[8])
    return float(row[6]) / max(1.0, float(row[7]))


def _format_phase_label(phase):
    return (
        str(phase)
        .replace("WAIT_CHUNK", "TTFT")
        .replace("WAIT_REPLY", "REPLY")
        .replace("SUSPECT:", "SLOW:")
        .replace("QUIET:", "QUIET:")
        .replace("NATIVE_DOCKER", "NATIVE")
        .replace("NATIVE_TESTS", "TESTS")
        .replace("DOCKER_WAIT", "DOCK_W")
        .replace("PRIVATE_RUN_PYTHON", "PYTHON")
        .replace("PRIVATE_", "P_")
    )


def _phase_visual(phase, nerd=True):
    """Return (short_label, icon, hex_or_named_color) for a task phase."""
    raw = str(phase)
    label = _format_phase_label(raw)
    if raw.startswith("SUSPECT:"):
        return label, ("\uf06a " if nerd else "!"), "#f38ba8"
    if raw.startswith("QUIET:"):
        return label, ("\uf252 " if nerd else "~"), "#f9e2af"
    if raw == "STREAM":
        return label, ("\uf0e7 " if nerd else ""), "#a6e3a1"
    if raw in ("WAIT_CHUNK", "WAIT_REPLY"):
        return label, ("\uf252 " if nerd else ""), "#f9e2af"
    if raw == "BACKOFF":
        return label, ("\uf071 " if nerd else ""), "#fab387"
    if raw in ("PYTHON", "PRIVATE_RUN_PYTHON"):
        return label, ("\ue73c " if nerd else ""), "#89b4fa"
    if raw in ("NATIVE_DOCKER", "DOCKER_WAIT"):
        return label, ("\uf308 " if nerd else ""), "#74c7ec"
    if raw == "NATIVE_TESTS":
        return label, ("\uf0c3 " if nerd else ""), "#cba6f7"
    if raw.startswith("PRIVATE_"):
        return label, ("\uf0ad " if nerd else ""), "#94e2d5"
    return label, ("\uf013 " if nerd else ""), "#89dceb"


def _collapse_phase_steps(hist, current_phase):
    """Return (past_groups, active_phase) with TTFT->STREAM noise folded and repeats grouped."""
    raw = list(hist) if hist else []
    if not raw:
        steps = [current_phase]
    else:
        steps = list(raw)
        if current_phase.startswith(("SUSPECT:", "QUIET:")):
            steps[-1] = current_phase
        elif current_phase != "WORK" and steps[-1] != current_phase:
            steps.append(current_phase)
        elif current_phase == "WORK" and steps[-1] != "WORK":
            steps.append("WORK")

    active = steps[-1]
    past = steps[:-1]

    # Fold completed WAIT_CHUNK/WAIT_REPLY directly followed by STREAM (single LLM turn)
    cleaned = []
    for idx, st in enumerate(past):
        nxt = past[idx + 1] if idx + 1 < len(past) else active
        if st in ("WAIT_CHUNK", "WAIT_REPLY") and (nxt == "STREAM" or nxt.endswith(":STREAM")):
            continue
        cleaned.append(st)

    # Run-length encode consecutive identical past steps (e.g. STREAM x 4)
    grouped = []
    for st in cleaned:
        if grouped and grouped[-1][0] == st:
            grouped[-1] = (st, grouped[-1][1] + 1)
        else:
            grouped.append((st, 1))
    return grouped, active


def _fmt_turn_budget(turn, nerd=True):
    """Return (label, style) for (round_no, max_rounds, step, max_steps), or ('', '')."""
    if not turn or len(turn) < 4:
        return "", ""
    round_no, max_rounds, step, max_steps = (int(x or 0) for x in turn[:4])
    if max_rounds <= 0 or max_steps <= 0:
        return "", ""
    max_left = max(0, (max_rounds - round_no) * max_steps + (max_steps - step))
    le = "≤" if nerd else "<="
    text = f"R{round_no}/{max_rounds} {le}{max_left}"
    if round_no >= max_rounds and max_left <= 3:
        style = "bold #f38ba8" if nerd else "bold red"
    elif round_no >= max_rounds:
        style = "#f9e2af" if nerd else "yellow"
    else:
        style = "#94e2d5" if nerd else "dim"
    return text, style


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
        self.completed_rates = deque()
        self.history = {}
        self.thread_rate_history = {}
        self.history_step = 5.0
        self.logs = deque(maxlen=12)
        self.interrupt_requested = False
        try:
            self.warn = max(1, float(os.environ.get("SOCIALEXEC_WARN_SECONDS", "30")))
            self.stall = max(self.warn, float(os.environ.get("SOCIALEXEC_STALL_SECONDS", "120")))
        except ValueError:
            self.warn, self.stall = 30, 120
        self.live = None
        self.previous = None
        self.nerd = os.environ.get("SOCIALEXEC_UI_ASCII", "").strip().lower() not in ("1", "true", "yes", "on")
        self._spinner = Spinner("dots" if self.nerd else "line") if Spinner is not None else None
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
        self._avg_rate_peak = 0.0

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
                input_tokens=0,
                reasoning_tokens=0,
                missing_prices=0,
                decision=None,
                cost=0.0,
                stack=[],
                recent=deque(),
                phase_history=deque(maxlen=24),
                turn=None,
            ),
        )

    @staticmethod
    def _set_phase(state, phase):
        state["phase"] = phase
        if phase and phase != "WORK":
            hist = state["phase_history"]
            if not hist or hist[-1] != phase:
                hist.append(phase)

    def event(self, key, event, **data):
        now = time.monotonic()
        with self.lock:
            s = self._state(key, now)
            s["last"] = now
            if event == "decision_start":
                s["decision"] = dict(turn_idx=data["turn_idx"], round_no=data["round_no"],
                                     requests=0, input_tokens=0, output_tokens=0)
            elif event == "decision_end":
                s["decision"] = None
            elif event == "request_start":
                s["role"] = data.get("role", "")
                s["request_start"] = now
                self._set_phase(s, "WAIT_CHUNK" if data.get("streaming") else "WAIT_REPLY")
            elif event == "chunk":
                self._set_phase(s, "STREAM")
            elif event == "backoff":
                self._set_phase(s, "BACKOFF")
            elif event == "request_record":
                row = data["row"]
                output = (row.get("usage") or {}).get("output_tokens")
                tokens = output or 0
                latency = row.get("latency_s")
                if row.get("ok") and output is not None and latency and latency > 0:
                    self.completed_rates.append((now, tokens, latency))
                s["requests"] += 1
                s["tokens"] += tokens
                usage = row.get("usage") or {}
                inputs = usage.get("input_tokens") or 0
                s["input_tokens"] += inputs
                s["reasoning_tokens"] += usage.get("reasoning_tokens") or 0
                s["missing_prices"] += int(row.get("cost_usd") is None)
                if s["decision"] is not None:
                    s["decision"]["requests"] += 1
                    s["decision"]["input_tokens"] += inputs
                    s["decision"]["output_tokens"] += tokens
                s["cost"] += row.get("cost_usd") or 0
                self._set_phase(s, "BACKOFF" if row.get("status_code") in (429, 503, 529) else "WORK")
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
                    self._set_phase(s, "WORK")
            elif event == "activity_start":
                s["stack"].append(data["kind"])
                self._set_phase(s, data["kind"].upper())
            elif event == "activity_end":
                if s["stack"]:
                    s["stack"].pop()
                self._set_phase(s, s["stack"][-1].upper() if s["stack"] else "WORK")
            elif event == "turn_progress":
                s["turn"] = (
                    int(data.get("round_no") or 0),
                    int(data.get("max_rounds") or 0),
                    int(data.get("step") or 0),
                    int(data.get("max_steps") or 0),
                )

    def _ensure_history_index(self, now):
        # Incremental time buckets; coarsen by powers of two for long
        # sessions so total tokens, per-request speed, and 429 markers stay aligned.
        index = max(0, int((now - self.started) / self.history_step))
        while index >= 512:
            merged = {}
            for i, value in self.history.items():
                merged[i // 2] = merged.get(i // 2, 0) + value
            self.history = merged
            merged_tr = {}
            for i, (rsum, cnt) in self.thread_rate_history.items():
                prev_s, prev_c = merged_tr.get(i // 2, (0.0, 0))
                merged_tr[i // 2] = (prev_s + rsum, prev_c + cnt)
            self.thread_rate_history = merged_tr
            self.rate_limits_history = {i // 2 for i in self.rate_limits_history}
            self.history_step *= 2
            index //= 2
        return index

    def _record_history(self, now, tokens, limited):
        index = self._ensure_history_index(now)
        self.history[index] = self.history.get(index, 0) + tokens
        if limited:
            self.rate_limits_history.add(index)

    def _record_thread_rate(self, now, avg_rate):
        index = self._ensure_history_index(now)
        rsum, cnt = self.thread_rate_history.get(index, (0.0, 0))
        self.thread_rate_history[index] = (rsum + max(0.0, float(avg_rate)), cnt + 1)

    def _history_bins(self, now):
        count = max(1, int((now - self.started) / self.history_step) + 1)
        stride = max(1, math.ceil(count / 24))
        n = math.ceil(count / stride)
        bins = [0] * n
        for i, value in self.history.items():
            bins[min(n - 1, i // stride)] += value
        limited = {min(n - 1, i // stride) for i in self.rate_limits_history}
        return bins, limited, n * stride * self.history_step

    def _thread_rate_bins(self, now):
        count = max(1, int((now - self.started) / self.history_step) + 1)
        stride = max(1, math.ceil(count / 24))
        n = math.ceil(count / stride)
        sums = [0.0] * n
        counts = [0] * n
        for i, (rsum, cnt) in self.thread_rate_history.items():
            b = min(n - 1, i // stride)
            sums[b] += rsum
            counts[b] += cnt
        return [sums[b] / counts[b] if counts[b] > 0 else 0.0 for b in range(n)]

    def active_status(self, keys):
        now = time.monotonic()
        with self.lock:
            return {
                key: {k: s[k] for k in ("phase", "role", "requests", "tokens", "input_tokens", "reasoning_tokens")}
                | {"output_tokens": s["tokens"], "cost": None if s["missing_prices"] else s["cost"],
                   "accounted_usd": s["cost"], "unpriced_requests": s["missing_prices"]}
                | ({"decision": dict(s["decision"])} if s["decision"] is not None else {})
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

    def _render_token_usage(self, usage):
        in_str = _fmt_tokens(usage.get("input_tokens", 0))
        out_str = _fmt_tokens(usage.get("output_tokens", 0))
        out = Text()
        if self.nerd:
            out.append("\ue0b6", style="#313244")
            out.append("  ↓ ", style="bold #89b4fa on #313244")
            out.append(in_str, style="bold #cdd6f4 on #313244")
            out.append(" in  ", style="#9399b2 on #313244")
            out.append("│", style="#585b70 on #313244")
            out.append("  ↑ ", style="bold #a6e3a1 on #313244")
            out.append(out_str, style="bold #cdd6f4 on #313244")
            out.append(" out  ", style="#9399b2 on #313244")
            out.append("\ue0b4", style="#313244")
        else:
            out.append("[", style="dim")
            out.append(f"in {in_str}", style="bold cyan")
            out.append(" | ", style="dim")
            out.append(f"out {out_str}", style="bold green")
            out.append("]", style="dim")
        return out

    def _render_speed_gauge(self, avg_rate, scale_top, labels, bar_width, total_width=None, readout_w=13):
        """3-line linear gradient speedometer with pointer and right-aligned readout."""
        readout_w = max(13, int(readout_w))
        gap_w = 3
        if total_width is not None:
            bar_w = max(13, int(total_width) - readout_w - gap_w)
        else:
            bar_w = max(13, int(bar_width))
        ratio = max(0.0, min(1.0, avg_rate / scale_top)) if scale_top > 0 else 0.0
        pos = round(ratio * (bar_w - 1))

        out = Text(no_wrap=True, overflow="crop")
        peak_txt = f"peak {_fmt_rate_tick(self._avg_rate_peak)}/s"
        rate_txt = f"{avg_rate:,.1f} tok/s"
        unit_txt = "avg/req 30s"
        pad_gap = " " * gap_w

        # Line 1: sliding pointer + historical peak (right-aligned to total_width)
        out.append(" " * pos)
        out.append("▼" if self.nerd else "v", style="bold white")
        out.append(" " * (bar_w - 1 - pos))
        out.append(f"{pad_gap}{peak_txt:>{readout_w}}\n", style="dim")

        # Line 2: gradient bar with white needle + current average tok/s
        for i in range(bar_w):
            t = i / max(1, bar_w - 1)
            if i == pos:
                out.append("┃" if self.nerd else "|", style="bold white")
            elif i < pos:
                if self.nerd:
                    out.append("█", style=_speed_grad_color(t, 1.0))
                else:
                    out.append("#", style="green" if t < 0.5 else "yellow" if t < 0.8 else "red")
            else:
                if self.nerd:
                    out.append("█", style=_speed_grad_color(t, 0.28))
                else:
                    out.append("-", style="bright_black")

        rate_style = f"bold {_speed_grad_color(ratio)}" if self.nerd else "bold cyan"
        out.append(f"{pad_gap}{rate_txt:>{readout_w}}\n", style=rate_style)

        # Line 3: rounded scale ticks aligned to bar_w + unit label
        ticks = [" "] * bar_w
        n_lbl = len(labels)
        for k, lbl in enumerate(labels):
            idx = round(k * (bar_w - 1) / max(1, n_lbl - 1))
            if k == 0:
                start = 0
            elif k == n_lbl - 1:
                start = max(0, bar_w - len(lbl))
            else:
                start = max(0, min(bar_w - len(lbl), idx - len(lbl) // 2))
            for j, ch in enumerate(lbl):
                if 0 <= start + j < bar_w:
                    ticks[start + j] = ch
        out.append("".join(ticks), style="grey58" if self.nerd else "dim")
        out.append(f"{pad_gap}{unit_txt:>{readout_w}}", style="dim")
        return out

    def _budget_readout_lines(self, balance):
        unit = balance.get("unit") or ""
        rem_txt = _fmt_balance(balance.get("remaining"))
        draw_txt = _fmt_balance(balance.get("drawdown"))
        lim_txt = _fmt_balance(balance.get("limit"))
        init_txt = _fmt_balance(balance.get("initial"))
        l1 = f"Bal {rem_txt} {unit}".strip()
        l2 = f"{draw_txt}/{lim_txt} {unit}".strip()
        l3 = f"start {init_txt}" if balance.get("initial") is not None else "budget"
        return l1, l2, l3

    def _render_budget_gauge(self, balance, bar_width, total_width=None, readout_w=16):
        """3-line linear gradient cost/budget gauge matching the speed gauge style."""
        def _to_f(val):
            try:
                v = float(val)
                return v if math.isfinite(v) else 0.0
            except (TypeError, ValueError):
                return 0.0

        drawdown = max(0.0, _to_f(balance.get("drawdown")))
        limit = max(0.0, _to_f(balance.get("limit")))
        if limit > 0:
            scale_top = limit
            labels = [f"{(limit * k / 4):.1f}".rstrip("0").rstrip(".") for k in range(5)]
        else:
            scale_top, _, labels = _nice_y_ticks(max(drawdown, 1.0), intervals=4)

        l1, l2, l3 = self._budget_readout_lines(balance)
        readout_w = max(int(readout_w), len(l1), len(l2), len(l3))
        gap_w = 3
        if total_width is not None:
            bar_w = max(13, int(total_width) - readout_w - gap_w)
        else:
            bar_w = max(13, int(bar_width))

        ratio = max(0.0, min(1.0, drawdown / scale_top)) if scale_top > 0 else 0.0
        pos = round(ratio * (bar_w - 1))
        pad_gap = " " * gap_w

        out = Text(no_wrap=True, overflow="crop")
        # Line 1: sliding pointer + live remaining balance
        out.append(" " * pos)
        out.append("▼" if self.nerd else "v", style="bold white")
        out.append(" " * (bar_w - 1 - pos))
        out.append(f"{pad_gap}{l1:>{readout_w}}\n", style="bold green")

        # Line 2: green -> yellow -> red gradient bar + drawdown/limit readout
        for i in range(bar_w):
            t = i / max(1, bar_w - 1)
            if i == pos:
                out.append("┃" if self.nerd else "|", style="bold white")
            elif i < pos:
                if self.nerd:
                    out.append("█", style=_speed_grad_color(t, 1.0))
                else:
                    out.append("#", style="green" if t < 0.5 else "yellow" if t < 0.8 else "red")
            else:
                if self.nerd:
                    out.append("█", style=_speed_grad_color(t, 0.28))
                else:
                    out.append("-", style="bright_black")

        cost_style = f"bold {_speed_grad_color(ratio)}" if self.nerd else "bold cyan"
        out.append(f"{pad_gap}{l2:>{readout_w}}\n", style=cost_style)

        # Line 3: budget scale ticks + starting balance
        ticks = [" "] * bar_w
        n_lbl = len(labels)
        for k, lbl in enumerate(labels):
            idx = round(k * (bar_w - 1) / max(1, n_lbl - 1))
            if k == 0:
                start = 0
            elif k == n_lbl - 1:
                start = max(0, bar_w - len(lbl))
            else:
                start = max(0, min(bar_w - len(lbl), idx - len(lbl) // 2))
            for j, ch in enumerate(lbl):
                if 0 <= start + j < bar_w:
                    ticks[start + j] = ch
        out.append("".join(ticks), style="grey58" if self.nerd else "dim")
        out.append(f"{pad_gap}{l3:>{readout_w}}", style="dim")
        return out

    def _chart(self, bins, limited, width, height=10, *, span_s=None, thread_rates=None):
        """Current-session total output tok/s (left Y) and per-request tok/s (right Y)."""
        if width < 32 or height < 5 or not bins:
            return None
        n = len(bins)
        span = float(span_s) if span_s and span_s > 0 else float(n * 5)
        bin_w = max(0.5, span / n)
        ys = [b / bin_w for b in bins]

        y2s = None
        if thread_rates is not None and len(thread_rates) > 0:
            if len(thread_rates) == n:
                y2s = [max(0.0, float(v)) for v in thread_rates]
            elif len(thread_rates) > n:
                y2s = [max(0.0, float(v)) for v in thread_rates[-n:]]
            else:
                y2s = [0.0] * (n - len(thread_rates)) + [max(0.0, float(v)) for v in thread_rates]

        self.chart_backend = "builtin"
        self.chart_error = None
        if _plt is not None and self.nerd and width >= 46:
            try:
                # Plotext with axes(True) uses 3 chrome rows (top border, bottom border, x labels).
                # Inner canvas has (height - 3) rows => (height - 4) vertical row gaps between bottom & top tick.
                # At height=10: plot_gaps=6 => 3 intervals (4 ticks), exactly 2 rows per tick.
                plot_gaps = max(1, height - 4)
                if plot_gaps % 2 == 0 and 2 <= plot_gaps // 2 <= 4:
                    plt_intervals = plot_gaps // 2
                else:
                    plt_intervals = next((k for k in (3, 4, 2) if plot_gaps % k == 0), 1)
                y_top, y_pos, y_lbl = _nice_y_ticks(max(ys, default=0.0), intervals=plt_intervals)

                xs = [(i + 0.5) * bin_w for i in range(n)]
                x_pos = [0.0, span / 2.0, span] if span >= 20 else [0.0, span]
                x_lbl = [_fmt_duration(p) for p in x_pos]

                fig = _plt.figure
                fig.clear()
                fig.plot_size(width, height)
                fig.theme("simple")
                fig.axes(True)
                fig.ruler("x").lim(0.0, span).ticks(positions=x_pos, labels=x_lbl)
                y_lbl_fmt = [_plt.colorize(lbl, "cyan") for lbl in y_lbl] if hasattr(_plt, "colorize") else y_lbl
                fig.ruler("y", "left").lim(0.0, y_top).ticks(positions=y_pos, labels=y_lbl_fmt)

                sig = fig.signal(xs, ys, yside="left", marker=_plt.marker("braille", pixel="cyan"))
                fig.draw(sig.lines().density("full", scope="line"))

                if y2s is not None:
                    y2_top, y2_pos, y2_lbl = _nice_y_ticks(max(y2s, default=0.0), intervals=plt_intervals)
                    y2_lbl_fmt = [_plt.colorize(lbl, "magenta") for lbl in y2_lbl] if hasattr(_plt, "colorize") else y2_lbl
                    fig.ruler("y", "right").lim(0.0, y2_top).ticks(positions=y2_pos, labels=y2_lbl_fmt)
                    sig2 = fig.signal(xs, y2s, yside="right", marker=_plt.marker("braille", pixel="magenta"))
                    fig.draw(sig2.lines().density("full", scope="line"))

                if limited:
                    idx = [i for i in sorted(limited) if 0 <= i < n]
                    if idx:
                        fig.draw(
                            fig.signal(
                                [xs[i] for i in idx],
                                [ys[i] for i in idx],
                                yside="left",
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

        # Built-in fallback with 2 rows/tick (4 ticks at height=10) and optional right Y-axis overlay
        out = Text()
        plot_height = 6 if height == 10 else max(3, height - 2)
        if plot_height % 2 == 0 and 2 <= plot_height // 2 <= 4:
            fb_intervals = plot_height // 2
        else:
            fb_intervals = next((k for k in (3, 4, 2) if plot_height % k == 0), 2)
        y_top, _, _ = _nice_y_ticks(max(ys, default=0.0), intervals=fb_intervals)
        y2_top = _nice_y_ticks(max(y2s, default=0.0), intervals=fb_intervals)[0] if y2s is not None else None

        right_axis_w = 8 if y2_top is not None else 0
        avail = max(n, width - 9 - right_axis_w)
        step_cols = max(1, avail // n)
        bar_w = max(1, step_cols - (1 if step_cols >= 3 else 0))
        gap_w = step_cols - bar_w
        row_stride = plot_height // fb_intervals if plot_height % fb_intervals == 0 else 1

        y2_rows = None
        if y2s is not None and y2_top:
            y2_rows = [
                max(1, min(plot_height, int(round(v / y2_top * plot_height)))) if v > 0 else 0
                for v in y2s
            ]

        for row in range(plot_height, 0, -1):
            if row % row_stride == 0:
                tick_val = y_top * row / plot_height
                out.append(f"{_fmt_rate_tick(tick_val):>6} ", style="cyan" if y2_top is not None else "dim")
                out.append("┤" if self.nerd else "|", style="bright_black")
            else:
                out.append("       ", style="dim")
                out.append("│" if self.nerd else "|", style="bright_black")
            for i, y in enumerate(ys):
                if y2_rows is not None and y2_rows[i] == row:
                    dot = "•" if self.nerd else "*"
                    out.append(dot.center(bar_w) if bar_w > 1 else dot, style="bold magenta")
                else:
                    fraction = max(0.0, min(1.0, y / (y_top / plot_height) - (row - 1)))
                    if self.nerd:
                        levels = " ▁▂▃▄▅▆▇█"
                        glyph = levels[min(8, int(fraction * 8 + 0.5))]
                    else:
                        glyph = "#" if fraction >= 0.5 else "." if fraction > 0 else " "
                    out.append(glyph * bar_w, style="red" if i in limited else "cyan")
                if gap_w:
                    out.append(" " * gap_w)
            if y2_top is not None:
                if row % row_stride == 0:
                    tick2_val = y2_top * row / plot_height
                    out.append("├" if self.nerd else "|", style="bright_black")
                    out.append(f" {_fmt_rate_tick(tick2_val):<6}", style="magenta")
                else:
                    out.append("│" if self.nerd else "|", style="bright_black")
                    out.append("       ", style="dim")
            out.append("\n")
        axis_len = step_cols * n
        out.append("     0 ", style="cyan" if y2_top is not None else "dim")
        out.append(("└" if self.nerd else "+") + ("─" if self.nerd else "-") * axis_len, style="bright_black")
        if y2_top is not None:
            out.append("┘" if self.nerd else "+", style="bright_black")
            out.append(f" {'0':<6}", style="magenta")
        out.append("\n")
        left_t = "00:00"
        right_t = _fmt_duration(span)
        mid_pad = max(1, axis_len - len(left_t) - len(right_t))
        out.append("       " + left_t + " " * mid_pad + right_t, style="dim")
        return out

    def _render_inline_trail(self, hist, phase, trail_w, blink_on):
        """Render compact folded phase trail padded to exact trail_w for table alignment."""
        past_groups, active = _collapse_phase_steps(hist, phase)
        sep_str = " › " if self.nerd else " > "
        ellip_str = "… › " if self.nerd else "... > "

        rendered = []
        for st, cnt in past_groups:
            lbl, icon, color = _phase_visual(st, self.nerd)
            base = icon.strip() if (self.nerd and icon.strip()) else lbl
            text = f"{base}×{cnt}" if cnt > 1 else base
            rendered.append((text, color, False))

        cur_lbl, cur_icon, cur_color = _phase_visual(active, self.nerd)
        cur_max = max(6, trail_w - (2 if self.nerd else 2))
        cur_lbl = _truncate_middle(cur_lbl, cur_max - (len(cur_icon) if self.nerd else 0), not self.nerd)
        cur_text = f" {cur_icon}{cur_lbl} " if self.nerd else f"[{cur_lbl}]"
        rendered.append((cur_text, cur_color, True))

        kept = []
        used = 0
        clipped = False
        for idx in range(len(rendered) - 1, -1, -1):
            item = rendered[idx]
            add_w = len(item[0]) + (len(sep_str) if kept else 0)
            reserve = len(ellip_str) if idx > 0 else 0
            if kept and used + add_w + reserve > trail_w:
                clipped = True
                break
            kept.append(item)
            used += add_w
        kept.reverse()

        out = Text(no_wrap=True, overflow="crop")
        vis_w = 0
        if clipped:
            out.append(ellip_str, style="bright_black")
            vis_w += len(ellip_str)
        for idx, (text, color, is_cur) in enumerate(kept):
            if idx > 0:
                out.append(sep_str, style="bright_black")
                vis_w += len(sep_str)
            if is_cur:
                if blink_on:
                    style = f"bold #1e1e2e on {color}" if self.nerd else "bold reverse"
                else:
                    style = f"bold {color}" if self.nerd else "bold dim"
                out.append(text, style=style)
            else:
                out.append(text, style=f"dim {color}" if self.nerd else "dim")
            vis_w += len(text)
        if vis_w < trail_w:
            out.append(" " * (trail_w - vis_w))
        return out

    def _render_thread_status(self, rows, active, target, avg_rate, width, max_lines):
        """Right-bottom summary of active thread phases, ARM distribution, and slot usage."""
        out = Text(no_wrap=True, overflow="crop")
        if width < 28 or max_lines < 4:
            return out

        hdr_left = ("\U000f04e6 Thread Status" if self.nerd else "Thread Status")
        hdr_right = f"slots {active}/{target}"
        gap = max(1, width - len(hdr_left) - len(hdr_right))
        out.append(hdr_left, style="bold white")
        out.append(" " * gap + hdr_right + "\n", style="dim")
        out.append(("─" if self.nerd else "-") * width + "\n", style="bright_black")

        total_r = max(1, len(rows))
        phase_counts = {}
        arm_counts = {}
        for r in rows:
            phase_counts[r[2]] = phase_counts.get(r[2], 0) + 1
            arm_counts[str(r[0])] = arm_counts.get(str(r[0]), 0) + 1

        # Fixed 6-row bar area (2 header + 6 bars + 2 footer = 10 lines) so Logs below never jump
        bar_rows_budget = min(6, max(1, max_lines - 4))
        sorted_phases = sorted(phase_counts.items(), key=lambda x: (-x[1], x[0]))[:bar_rows_budget]
        lbl_w = 12
        cnt_w = 10  # e.g. "  5 (100%)"
        bar_w = max(8, width - lbl_w - cnt_w - 2)

        for raw_phase, cnt in sorted_phases:
            lbl, icon, color = _phase_visual(raw_phase, self.nerd)
            tag = f"{icon}{_truncate_middle(lbl, lbl_w - len(icon), not self.nerd)}"
            out.append(tag.ljust(lbl_w) + " ", style=f"bold {color}" if self.nerd else "bold")
            frac = cnt / total_r
            exact = frac * bar_w
            full = int(exact)
            rem = exact - full
            if self.nerd:
                tail = _HBAR_BLOCKS[min(8, int(rem * 8 + 0.5))] if full < bar_w else ""
                bar_str = "█" * full + (tail if tail != " " else "")
                pad_str = "░" * max(0, bar_w - len(bar_str))
            else:
                bar_str = "#" * full
                pad_str = "." * max(0, bar_w - len(bar_str))
            out.append(bar_str, style=color if self.nerd else "cyan")
            out.append(pad_str, style="bright_black")
            out.append(f" {cnt:>2} ({frac:>3.0%})\n", style="dim")
        for _ in range(bar_rows_budget - len(sorted_phases)):
            out.append(" " * width + "\n")

        out.append(("─" if self.nerd else "-") * width + "\n", style="bright_black")
        arm_parts = [f"{a}:{c}" for a, c in sorted(arm_counts.items(), key=lambda x: (-x[1], x[0]))]
        sep = " · " if self.nerd else " | "
        footer = sep.join(arm_parts) if arm_parts else f"avg {avg_rate:,.0f}/s"
        out.append(_truncate_middle(footer, width, not self.nerd), style="dim")
        return out

    def _render_right_logs(self, logs, width, max_lines):
        """Render recent events/errors in the right column as clean single-line aligned rows."""
        out = Text(no_wrap=True, overflow="crop")
        if not logs or width < 24 or max_lines < 3:
            return out

        hdr_l = "\uf15c Logs" if self.nerd else "Logs"
        hdr_r = f"{len(logs)}"
        gap = max(1, width - len(hdr_l) - len(hdr_r))
        out.append(hdr_l, style="bold white")
        out.append(" " * gap + hdr_r + "\n", style="dim")
        out.append(("─" if self.nerd else "-") * width + "\n", style="bright_black")

        budget = max(1, max_lines - 2)
        recent_logs = list(logs)[-budget:]

        def _parse_log(raw):
            text = str(raw).strip()
            low = text.lower()
            if any(tok in low for tok in ("failed", "error", "exception", "traceback")):
                level = "err"
            elif any(tok in low for tok in ("retry", "warn", "429", "backoff", "timeout", "stale")):
                level = "warn"
            else:
                level = "info"

            parts = text.split(" ", 1)
            head = parts[0] if parts else ""
            rest = parts[1].strip() if len(parts) > 1 else ""
            if "::" in head:
                key_parts = head.split("::")
                if head in self.labels:
                    arm, scen = self.labels[head]
                else:
                    arm, scen = parse_record_key(head)
                    for seg in key_parts:
                        if "scenarios/" in seg:
                            scen = seg.split("scenarios/", 1)[-1]
                            break
                scen = str(scen).rsplit("/", 1)[-1]
                seed = ""
                if key_parts and key_parts[-1].startswith("seed") and key_parts[-1][4:].isdigit():
                    seed = f"s{key_parts[-1][4:]}"
                reason = rest
                if reason.lower().startswith("failed:"):
                    reason = reason[7:].strip()
                return level, str(arm or ""), scen, seed, reason
            return level, "", text, "", ""

        parsed = [_parse_log(m) for m in recent_logs]
        arms_present = [arm for _, arm, _, _, _ in parsed if arm]
        arm_w = min(11, max(4, max(len(a) for a in arms_present))) if arms_present else 0

        for idx, (level, arm, scen, seed, reason) in enumerate(parsed):
            if level == "err":
                ico, accent = ("✕ " if self.nerd else "! "), ("#f38ba8" if self.nerd else "red")
            elif level == "warn":
                ico, accent = ("▲ " if self.nerd else "~ "), ("#f9e2af" if self.nerd else "yellow")
            else:
                ico, accent = ("• " if self.nerd else "- "), "dim"

            out.append(ico, style=accent)
            used = len(ico)

            if arm_w:
                arm_txt = _truncate_middle(arm, arm_w, not self.nerd).ljust(arm_w)
                out.append(arm_txt + " ", style=f"bold {self._arm_color(arm)}" if arm else "dim")
                used += arm_w + 1

            rem = max(6, width - used)
            if reason:
                reason_max = max(8, min(24, rem // 3))
                reason_txt = _truncate_middle(reason, reason_max, not self.nerd)
                seed_txt = f" {seed}" if seed else ""
                scen_budget = max(6, rem - len(reason_txt) - len(seed_txt) - 2)
                scen_txt = _truncate_middle(scen, scen_budget, not self.nerd)
                out.append(scen_txt, style="#cdd6f4" if self.nerd else "white")
                if seed_txt:
                    out.append(seed_txt, style="dim")
                pad = max(2, rem - len(scen_txt) - len(seed_txt) - len(reason_txt))
                out.append(" " * pad)
                out.append(reason_txt, style=accent)
            else:
                msg_txt = _truncate_middle(scen, rem, not self.nerd)
                out.append(msg_txt, style="#bac2de" if self.nerd else "white")

            if idx < len(parsed) - 1:
                out.append("\n")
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
        thread_rates=None,
        avg_rate=None,
    ):
        inner = max(24, width - 4)
        done = resumed + snapshot["completed"]
        total = self.total
        pct = min(1, max(0, done / total if total else 1))
        target = sum(p["target"] for p in snapshot.get("pools", {}).values() if not p["paused"])
        active = snapshot["active"]
        spin = self._spinner.render(now).plain if self._spinner is not None else "*"
        elapsed_run = float(span_s) if span_s and span_s > 0 else max(10.0, now - self.started)

        title = self._pill(
            ("\U000f140b " if self.nerd else "") + self.name,
            "bold #1e1e2e on #89b4fa",
            "#89b4fa",
        )

        # ---- Responsive 2-column geometry (shared by header and body for clean alignment) ----
        two_col = inner >= 116 and bool(rows) and height >= 18
        left_w = int((inner - 5) * 0.60) if two_col else inner
        right_w = inner - left_w - 5 if two_col else 0

        # ---- Top KPI Header (aligned with chart/table on left, Phase Trail on right) ----
        if avg_rate is None:  # Standalone demo with synthetic rows.
            avg_rate = sum(_row_rate(r) for r in rows) / len(rows) if rows else 0.0
        if avg_rate > self._avg_rate_peak:
            self._avg_rate_peak = avg_rate
        gauge_top, _, gauge_labels = _nice_y_ticks(self._avg_rate_peak, intervals=4)

        wide_header = two_col or inner >= 104
        if two_col:
            left_hdr_w = max(40, left_w - 1)
            gauge_col_w = right_w
            gauge_bar_w = min(61, max(21, ((right_w - 15) // 4) * 4 + 1))
        elif wide_header:
            gauge_bar_w = 29
            gauge_col_w = gauge_bar_w + 15
            left_hdr_w = max(36, inner - gauge_col_w - 2)
        else:
            gauge_bar_w = min(33, max(17, ((inner - 16) // 4) * 4 + 1))
            gauge_col_w = gauge_bar_w + 15
            left_hdr_w = inner

        def _justify_pair(left_txt, right_txt, target_w, min_gap=2):
            row_txt = Text()
            row_txt.append_text(left_txt)
            if right_txt.plain:
                pad = target_w - len(left_txt.plain) - len(right_txt.plain)
                row_txt.append(" " * max(min_gap, pad))
                row_txt.append_text(right_txt)
            return row_txt

        # Row 1: stretched progress bar + completion count (flush with chart edge)
        stats = Text()
        stats.append(f"{done}/{total} ({pct:.0%})", style="bold white")
        if pause_reason or self.interrupt_requested:
            stats.append(f"  [DRAINING: {pause_reason or 'keyboard_interrupt'}]", style="bold yellow")

        bar_w = max(12, left_hdr_w - len(stats.plain) - 2)
        filled = int(pct * bar_w)
        row1 = Text()
        row1.append(("━" if self.nerd else "#") * filled, style="bold cyan")
        row1.append(("━" if self.nerd else "-") * (bar_w - filled), style="bright_black")
        row1.append("  ")
        row1.append_text(stats)

        # Row 2: grouped status capsules (live / act / q | 429 / retry / quiet | suspect) + Balance
        live_count = sum(r[2] == "STREAM" and r[4] < self.warn for r in rows)
        suspect_count = sum(r[2].startswith("SUSPECT:") for r in rows)
        quiet_count = sum(r[2].startswith("QUIET:") for r in rows)
        sep_dot = "  ·  " if self.nerd else "  |  "

        def _pill_group(segments, bg="#313244"):
            c = Text()
            if self.nerd:
                c.append("\ue0b6", style=bg)
                c.append(" ", style=f"on {bg}")
                for idx, (txt, fg) in enumerate(segments):
                    if idx > 0:
                        c.append(" │ ", style=f"#585b70 on {bg}")
                    c.append(txt, style=f"bold {fg} on {bg}")
                c.append(" ", style=f"on {bg}")
                c.append("\ue0b4", style=bg)
            else:
                for idx, (txt, fg) in enumerate(segments):
                    if idx > 0:
                        c.append(" | ", style="dim")
                    c.append(txt, style=f"bold {fg}")
            return c

        main_segs = []
        if active == 0:
            main_segs.append(("● idle", "#9399b2"))
        elif live_count:
            main_segs.append((f"{spin} live {live_count}", "#a6e3a1"))
        elif suspect_count:
            main_segs.append((f" silent {suspect_count}" if self.nerd else f"! silent {suspect_count}", "#f38ba8"))
        else:
            main_segs.append((f"{spin} working", "#f9e2af"))
        main_segs.append((f"󰓦 {active}/{target}" if self.nerd else f"act {active}/{target}", "#89b4fa"))
        if snapshot["pending"]:
            main_segs.append((f"󰔟 q:{snapshot['pending']}" if self.nerd else f"q:{snapshot['pending']}", "#cdd6f4"))

        warn_segs = []
        if snapshot["rate_limits"]:
            warn_segs.append((f" 429:{snapshot['rate_limits']}" if self.nerd else f"429:{snapshot['rate_limits']}", "#fab387"))
        if snapshot["retries"]:
            warn_segs.append((f"󰑐 retry:{snapshot['retries']}" if self.nerd else f"retry:{snapshot['retries']}", "#f9e2af"))
        if quiet_count:
            warn_segs.append((f" quiet:{quiet_count}" if self.nerd else f"quiet:{quiet_count}", "#f9e2af"))

        alert_segs = []
        if snapshot["errors"]:
            alert_segs.append((f" err:{snapshot['errors']}" if self.nerd else f"err:{snapshot['errors']}", "#1e1e2e"))
        if suspect_count and live_count:
            alert_segs.append((f" suspect:{suspect_count}" if self.nerd else f"suspect:{suspect_count}", "#1e1e2e"))

        row2_l = Text()
        row2_l.append_text(_pill_group(main_segs))
        if warn_segs:
            row2_l.append(" ")
            row2_l.append_text(_pill_group(warn_segs))
        if alert_segs:
            row2_l.append(" ")
            row2_l.append_text(_pill_group(alert_segs, bg="#f38ba8"))

        elapsed_str = _fmt_duration(now - self.started)

        def _build_cap_meta(compact=False):
            m = Text()
            m.append("cap " if compact else "token cap ", style="dim")
            m.append(_fmt_tokens(token_limit) if token_limit is not None else "off", style="cyan")
            m.append(" ")
            time_segs = [(("\U000f0954 " if self.nerd else "") + elapsed_str, "#cdd6f4")]
            if balance.get("updated_at") is not None:
                age = max(0, time.time() - balance["updated_at"])
                time_segs.append((f"{age:.0f}s" if compact else f"checked {age:.0f}s ago", "#a6adc8"))
            m.append_text(_pill_group(time_segs))
            return m

        token_pill = self._render_token_usage(usage)
        meta_full = _build_cap_meta(compact=False)
        meta_compact = _build_cap_meta(compact=True)

        header_left = Text()
        if two_col:
            # Row 2: progress bar (aligned with speed gauge bar); Row 4: status & timer capsules (1 blank line gap)
            if len(row2_l.plain) + 1 + len(meta_full.plain) <= left_hdr_w:
                header_left.append("\n")
                header_left.append_text(row1)
                header_left.append("\n\n")
                header_left.append_text(_justify_pair(row2_l, meta_full, left_hdr_w, min_gap=1))
            elif len(row2_l.plain) + 1 + len(meta_compact.plain) <= left_hdr_w:
                header_left.append("\n")
                header_left.append_text(row1)
                header_left.append("\n\n")
                header_left.append_text(_justify_pair(row2_l, meta_compact, left_hdr_w, min_gap=1))
            else:
                header_left.append_text(row1)
                header_left.append("\n")
                header_left.append_text(row2_l)
                header_left.append("\n")
                header_left.append_text(meta_compact)
        else:
            header_left.append_text(row1)
            header_left.append("\n\n" if height >= 24 else "\n")
            header_left.append_text(row2_l)
            header_left.append("\n")
            meta_narrow = meta_compact if left_hdr_w < 76 else meta_full
            header_left.append_text(_justify_pair(meta_narrow, token_pill, left_hdr_w))
        if balance.get("error"):
            header_left.append("\nBalance query: " + str(balance["error"]), style="bold red")

        b_l1, b_l2, b_l3 = self._budget_readout_lines(balance)
        shared_readout_w = max(14, len(b_l1), len(b_l2), len(b_l3))
        gauge = self._render_speed_gauge(
            avg_rate,
            gauge_top,
            gauge_labels,
            gauge_bar_w,
            total_width=right_w if two_col else None,
            readout_w=shared_readout_w,
        )
        budget_gauge = self._render_budget_gauge(
            balance,
            gauge_bar_w,
            total_width=right_w if two_col else None,
            readout_w=shared_readout_w,
        )
        measure = Console(width=inner, color_system=None)
        if two_col:
            hdr_h = max(
                len(measure.render_lines(header_left, measure.options.update(width=left_w))),
                len(measure.render_lines(gauge, measure.options.update(width=right_w))),
            )
            hdr_sep = Text("\n".join(("│" if self.nerd else "|") for _ in range(hdr_h)), style="bright_black")
            header = Table.grid(expand=True, padding=(0, 1), pad_edge=False)
            header.add_column(width=left_w)
            header.add_column(width=1)
            header.add_column(width=right_w)
            header.add_row(header_left, hdr_sep, gauge)
        elif wide_header:
            header = Table.grid(expand=True, padding=(0, 1), pad_edge=False)
            header.add_column(ratio=1)
            header.add_column(width=max(gauge_col_w, gauge_bar_w + shared_readout_w + 3), justify="left")
            header_left.append(f"\n{b_l1}  ·  {b_l2}", style="dim")
            header.add_row(header_left, gauge)
        else:
            header_left.append(f"\n{b_l1}  ·  {b_l2}", style="dim")
            header_left.append("\n")
            header_left.append_text(gauge)
            header = header_left

        # Measure wrapped header lines, not just source newlines.
        header_lines = len(measure.render_lines(header, measure.options))
        header_gap = 0 if two_col else (1 if height >= 24 else 0)
        visible_logs = [] if two_col else (logs[-2:] if height >= 20 else [])
        body_h = max(0, height - 3 - header_lines - header_gap - len(visible_logs))

        def _get_chart(c_width, c_height):
            cache_key = (c_width, c_height, thread_rates is not None)
            stamp = time.monotonic()
            if self._chart_cache is None or self._chart_cache[0] != cache_key or stamp - self._chart_cache_at >= 1:
                ch = self._chart(
                    bins,
                    limited,
                    c_width,
                    height=c_height,
                    span_s=elapsed_run,
                    thread_rates=thread_rates,
                )
                self._chart_cache = (cache_key, ch, self.chart_backend, self.chart_error, elapsed_run, len(bins))
                self._chart_cache_at = stamp
            _, ch, self.chart_backend, self.chart_error, c_span, c_bins = self._chart_cache
            return ch, c_span, c_bins

        blink_on = int(now * 2.5) % 2 == 0
        left = Text(no_wrap=True, overflow="crop")
        right = Text(no_wrap=True, overflow="crop")

        # On narrow (single-col) terminals, show chart above table when height permits
        narrow_chart = None
        if not two_col and height >= 18 and body_h >= (12 if rows else 8) and left_w >= 36:
            ch, c_span, c_bins = _get_chart(left_w - 1, 10 if body_h >= 18 else 6)
            if ch is not None:
                narrow_chart = ch
                left.append_text(ch)
                bin_sec = max(1, int(round(c_span / max(1, c_bins))))
                left.append(f"\nSession buckets · {bin_sec}s · {self.chart_backend}", style="dim")
                if self.chart_error:
                    left.append(
                        "\nChart fallback: " + _truncate_middle(self.chart_error, max(12, left_w - 16), not self.nerd),
                        style="yellow",
                    )

        # ---- Left Column: Active Scenarios Table (2 rows per task: meta on row 1, TRAIL on row 2) ----
        if rows and body_h >= 4:
            if narrow_chart is not None:
                left.append("\n")
            used_left = len(measure.render_lines(left, measure.options.update(width=left_w))) if left.plain else 0
            tbl_w = max(36, left_w - 1) if two_col else left_w

            # Section title with 1-line breathing room below header capsules
            if two_col and body_h >= 6:
                if height >= 24:
                    left.append("\n")
                    used_left += 1
                sec_l = "\uf0ca Active Scenarios" if self.nerd else "Active Scenarios"
                sec_r = f"{len(rows)} active"
                sec_gap = max(1, tbl_w - len(sec_l) - len(sec_r))
                left.append(sec_l, style="bold white")
                left.append(" " * sec_gap + sec_r + "\n", style="dim")
                used_left += 1

            avail_lines = max(2, body_h - used_left - 2)  # subtract column header + divider

            def priority(row):
                return 0 if row[2].startswith("SUSPECT:") else 1 if row[2].startswith("QUIET:") else 2

            if len(rows) * 2 <= avail_lines:
                shown = list(rows)
                hidden = []
            else:
                ordered = sorted(rows, key=priority)
                max_shown = max(1, (avail_lines - 1) // 2)
                shown = ordered[:max_shown]
                hidden = ordered[max_shown:]

            arm_w = min(16 if tbl_w >= 80 else 12 if tbl_w >= 64 else 8, max(4, max(len(str(row[0])) for row in shown)))
            show_role_req = tbl_w >= 86
            # Row 1 fixed cols: "X ┃ " (4) + arm_w + " " (1) + " " (1) + IDLE (6) + " " (1)
            #                   + optional ROLE+REQ (15) + OUT (6) + " " (1) + TIME (5)
            fixed_cols = 4 + arm_w + 2 + 7 + (15 if show_role_req else 0) + 12
            label_w = max(10, tbl_w - fixed_cols)
            has_turn = any(len(r) >= 11 and r[10] for r in shown)
            budget_w = 11 if has_turn else 0
            trail_w = max(14, tbl_w - 4 - arm_w - 1 - (budget_w + 1 if budget_w else 0))

            hdr_line = (
                f"    {'ARM':<{arm_w}} {'SCENARIO':<{label_w}} {'IDLE':>6} "
                + (f"{'ROLE':<5} {'REQ':<7} " if show_role_req else "")
                + f"{'OUT':>6} {'TIME':>5}"
            )
            left.append(hdr_line + "\n", style="dim")
            left.append(("─" if self.nerd else "-") * min(tbl_w, len(hdr_line)) + "\n", style="bright_black")

            for i, row in enumerate(shown):
                arm, label, phase, role, idle, req, tokens, elapsed = row[:8]
                hist = row[9] if len(row) >= 10 else ()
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

                arm_fg = self._arm_color(arm)
                bar_ch = ("┃" if self.nerd else "|") + " "

                # Task Row 1: spinner + index + scenario + metrics
                left.append(ico + " ", style=style)
                left.append(bar_ch, style=arm_fg)
                left.append(f"{i + 1:<{arm_w}}", style="dim")
                left.append(" " + _truncate_middle(label, label_w, not self.nerd).ljust(label_w) + " ", style="white")
                left.append(f"{idle:5.1f}s ", style=style)
                if show_role_req:
                    short_role = {"evaluated": "eval", "partner": "peer", "judge": "judge"}.get(role, role or "-")
                    left.append(f"{short_role[:5]:<5} ", style="dim")
                    left.append(f"req#{req:<3} ", style="dim")
                left.append(f"{_fmt_tokens(tokens):>6} ", style="cyan" if tokens else "dim")
                left.append(_fmt_duration(elapsed) + "\n", style="dim")

                # Task Row 2: arm name + blinking Phase Trail + right-aligned round/remaining budget
                left.append("  ")
                left.append(bar_ch, style=arm_fg)
                left.append(_truncate_middle(arm, arm_w, not self.nerd).ljust(arm_w) + " ", style=f"bold {arm_fg}")
                left.append_text(self._render_inline_trail(hist, phase, trail_w, blink_on))
                if budget_w:
                    turn = row[10] if len(row) >= 11 else None
                    b_txt, b_style = _fmt_turn_budget(turn, self.nerd)
                    left.append(f" {b_txt:>{budget_w}}", style=b_style or "dim")
                if i < len(shown) - 1 or hidden:
                    left.append("\n")

            if hidden:
                left.append(
                    f"   {'…' if self.nerd else '...'} +{len(hidden)} active ({sum(r[2].startswith('SUSPECT:') for r in hidden)} suspect)",
                    style="dim",
                )

        # ---- Right Column (wide terminals): Budget Gauge + Throughput Chart + Thread Status + Logs ----
        if two_col:
            right.append_text(budget_gauge)
            right.append("\n\n")
            rem_after_budget = max(0, body_h - 4)
            chart_h = 10 if (rem_after_budget >= 18 or (rem_after_budget >= 14 and not logs)) else 6
            ch, c_span, c_bins = _get_chart(right_w, chart_h) if right_w >= 32 and rem_after_budget >= 8 else (None, elapsed_run, max(1, len(bins)))
            if ch is not None:
                th_l = Text("\U000f012a Throughput" if self.nerd else "Throughput", style="bold white")
                if thread_rates is not None:
                    for tot_lbl, avg_lbl, gap in (
                        ("━ total", "━ avg/req", "  ") if self.nerd else ("- total", "- avg/req", "  "),
                        ("━ tot", "━ /req", " ") if self.nerd else ("- tot", "- /req", " "),
                    ):
                        th_legend = Text()
                        th_legend.append(gap)
                        th_legend.append(tot_lbl, style="cyan")
                        th_legend.append(gap)
                        th_legend.append(avg_lbl, style="magenta")
                        if len(th_l.plain) + len(th_legend.plain) + 1 + len(token_pill.plain) <= right_w:
                            th_l.append_text(th_legend)
                            break
                if len(th_l.plain) + 1 + len(token_pill.plain) <= right_w:
                    right.append_text(_justify_pair(th_l, token_pill, right_w, min_gap=1))
                else:
                    compact_tok = Text()
                    compact_tok.append(f"↓ {_fmt_tokens(usage.get('input_tokens', 0))} in", style="bold #89b4fa")
                    compact_tok.append(" │ " if self.nerd else " | ", style="dim")
                    compact_tok.append(f"↑ {_fmt_tokens(usage.get('output_tokens', 0))} out", style="bold #a6e3a1")
                    if len(th_l.plain) + 1 + len(compact_tok.plain) <= right_w:
                        right.append_text(_justify_pair(th_l, compact_tok, right_w, min_gap=1))
                    else:
                        right.append_text(th_l)
                right.append("\n")
                right.append_text(ch)
                if self.chart_error:
                    right.append(
                        "\nChart fallback: " + _truncate_middle(self.chart_error, max(12, right_w - 16), not self.nerd),
                        style="yellow",
                    )
                right.append("\n")

            used_right = len(measure.render_lines(right, measure.options.update(width=right_w))) if right.plain else 0
            rem_right = body_h - used_right
            if rem_right >= 5:
                if right.plain:
                    right.append("\n")
                    rem_right -= 1
                # Lock Thread Status to fixed 6 bar rows (10 lines total) so Logs below stay anchored
                ts_max = 10 if (rem_right >= 14 or (rem_right >= 10 and not logs)) else max(5, rem_right - (4 if logs else 0))
                right.append_text(self._render_thread_status(rows, active, target, avg_rate, right_w, ts_max))

            if logs:
                used_right = len(measure.render_lines(right, measure.options.update(width=right_w))) if right.plain else 0
                rem_logs = body_h - used_right
                if rem_logs >= 3:
                    if right.plain:
                        if rem_logs >= 5:
                            right.append("\n\n")
                            rem_logs -= 1
                        else:
                            right.append("\n")
                    right.append_text(self._render_right_logs(logs, right_w, rem_logs))

        # ---- Assemble body (2-col grid on wide terminals, single-col on narrow) ----
        renderables = [header, Text("")] if header_gap else [header]
        if two_col:
            grid = Table.grid(expand=True, padding=(0, 1), pad_edge=False)
            grid.add_column(width=left_w)
            grid.add_column(width=1)
            grid.add_column(width=right_w)
            sep_h = min(
                body_h,
                max(
                    1,
                    len(measure.render_lines(left, measure.options.update(width=left_w))),
                    len(measure.render_lines(right, measure.options.update(width=right_w))),
                ),
            )
            sep = Text("\n".join(("│" if self.nerd else "|") for _ in range(sep_h)), style="bright_black")
            grid.add_row(left, sep, right)
            renderables.append(grid)
        else:
            renderables.append(left)

        for log in visible_logs:
            renderables.append(Text(_truncate_middle(log, inner, not self.nerd), style="yellow"))

        return Panel(
            Group(*renderables),
            title=title,
            title_align="left",
            box=box.ROUNDED if self.nerd else box.ASCII,
            border_style="yellow" if pause_reason else "#45475a",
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
                rows.append((arm, label, phase, s["role"], idle, s["requests"], s["tokens"], now - s["start"], ep_rate, tuple(s["phase_history"]), s["turn"]))
            while self.recent and now - self.recent[0][0] > 60:
                self.recent.popleft()
            while self.rate_limits_recent and now - self.rate_limits_recent[0] > 60:
                self.rate_limits_recent.popleft()
            rate = sum(t for _, t in self.recent) / min(60, max(1, now - self.started))

            # Usage arrives at completion. A one-call task may already have left active_keys.
            while self.completed_rates and now - self.completed_rates[0][0] > 30:
                self.completed_rates.popleft()
            seconds = sum(duration for _, _, duration in self.completed_rates)
            cur_avg_rate = sum(n for _, n, _ in self.completed_rates) / seconds if seconds else 0.0
            self._record_thread_rate(now, cur_avg_rate)
            bins, limited, span = self._history_bins(now)
            thread_rates = self._thread_rate_bins(now)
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
                    f"| completed {rate:.0f} tok/s | avg/req {cur_avg_rate:.1f} tok/s "
                    f"| {pause_reason or balance.get('error') or 'running'}\n"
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
                thread_rates=thread_rates,
                avg_rate=cur_avg_rate,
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
        (t.arm, t.scenario, phase, role, idle, req, tokens, elapsed, ep_rate, hist, turn)
        for t, phase, role, idle, req, tokens, elapsed, ep_rate, hist, turn in zip(
            tasks,
            ("STREAM", "WAIT_CHUNK", "SUSPECT:STREAM", "NATIVE_DOCKER", "PYTHON", "BACKOFF"),
            ("evaluated", "judge", "evaluated", "partner", "evaluated", "evaluated"),
            (0.2, 12, 132, 3.7, 1.1, 2),
            (12, 8, 9, 4, 11, 2),
            (4120, 1800, 8023, 1352, 5208, 302),
            (120, 55, 220, 80, 110, 20),
            (142.5, 64.0, 0.0, 98.2, 185.0, 15.1),
            (
                ("WAIT_CHUNK", "STREAM", "PYTHON", "WAIT_CHUNK", "STREAM"),
                ("WAIT_CHUNK", "STREAM", "WAIT_CHUNK"),
                ("WAIT_CHUNK", "STREAM"),
                ("WAIT_CHUNK", "STREAM", "NATIVE_DOCKER"),
                ("WAIT_CHUNK", "STREAM", "PYTHON"),
                ("WAIT_CHUNK", "BACKOFF"),
            ),
            (
                (2, 5, 3, 12),
                (4, 5, 6, 12),
                (5, 5, 10, 12),
                (3, 5, 1, 12),
                (2, 4, 4, 12),
                (1, 5, 0, 12),
            ),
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
    thread_rates = [
        42.0, 48.5, 56.0, 68.2, 41.0, 79.5, 62.0, 46.5, 74.0, 58.0, 66.5, 55.0,
        61.0, 72.5, 81.0, 69.0, 60.5, 77.0, 88.5, 82.0, 74.5, 68.0, 76.5, 84.1,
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
            thread_rates=thread_rates,
        )
    )


if __name__ == "__main__":
    preview_dashboard()
