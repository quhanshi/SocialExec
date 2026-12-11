"""Passive, thread-safe live monitor. No protocol changes or forced process exit."""
from collections import deque
import os
import signal
import sys
import threading
import time

try:
    from rich import box
    from rich.console import Console
    from rich.live import Live
    from rich.text import Text
    from rich.panel import Panel
except ImportError:
    Console = None



try:
    import plotext as _plt
except (ImportError, OSError):
    _plt = None

_SPINNER_FRAMES = ("⠋","⠙","⠹","⠸","⠼","⠴","⠦","⠧","⠇","⠏")
_ASCII_SPINNER = ("|","/","-","\\")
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
    hours, rem = divmod(max(0,int(seconds)),3600)
    minutes, seconds = divmod(rem,60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def _fmt_tokens(n):
    return f"{n/1e6:.1f}M" if n>=1e6 else f"{n/1e3:.1f}k" if n>=1e3 else str(n)


def _truncate_middle(text,width,ascii_only=False):
    text=str(text)
    if len(text)<=width:
        return text
    if width<5:
        return text[:max(0,width)]
    mark="..." if ascii_only else "…"
    keep=width-len(mark)
    return text[:keep//2]+mark+text[-(keep-keep//2):]


def _fmt_balance(value):
    if value is None:
        return "--"
    try:
        from decimal import Decimal
        n=Decimal(str(value))
        return f"{n:,.4f}".rstrip("0").rstrip(".") if n.is_finite() else "--"
    except (ValueError,ArithmeticError):
        return "--"


def parse_record_key(key):
    parts=key.split("::")
    if len(parts)>=6 and parts[0] in ("p16","p17"):
        return parts[1],parts[4].split("scenarios/")[-1]
    return (parts[1],parts[-1]) if len(parts)>2 else ("",key)


class RuntimeMonitor:
    def __init__(self,name,tasks,enabled=True,stream=None):
        self.name=name
        self.total=len(tasks)
        self.labels={}
        for task in tasks:
            arm,label=parse_record_key(task.record_key)
            self.labels[task.record_key]=(getattr(task,"arm",arm),
                getattr(task,"scenario",getattr(task,"scenario_id",label)))
        self.enabled=enabled
        self.stream=stream or sys.stderr
        self.lock=threading.RLock()
        self.states={}
        self.recent=deque()
        self.logs=deque(maxlen=3)
        self.interrupt_requested=False
        try:
            self.warn=max(1,float(os.environ.get("SOCIALEXEC_WARN_SECONDS","30")))
            self.stall=max(self.warn,float(os.environ.get("SOCIALEXEC_STALL_SECONDS","120")))
        except ValueError:
            self.warn,self.stall=30,120
        self.live=None
        self.previous=None
        self.nerd = os.environ.get("SOCIALEXEC_UI_ASCII","").strip().lower() not in ("1","true","yes","on")
        self.arm_colors={arm:_ARM_PALETTE[i%len(_ARM_PALETTE)] for i,arm in enumerate(sorted({str(a) for a,_ in self.labels.values()}))}
        self.rate_limits_recent=deque()
        self.chart_backend="builtin"
        self.chart_error=None
        self.last_render=0.0
        self.started=time.monotonic()

    def __enter__(self):
        if threading.current_thread() is threading.main_thread():
            self.previous=signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT,self._interrupt)
        if self.enabled and Console is not None and self.stream.isatty():
            try:
                self.live=Live(Text(self.name),console=Console(file=self.stream),
                               auto_refresh=False,redirect_stdout=False,redirect_stderr=False)
                self.live.start()
            except Exception:
                self.live=None
        return self

    def __exit__(self,*exc):
        try:
            if self.live is not None:
                try:
                    self.live.stop()
                except Exception:
                    pass
        finally:
            if self.previous is not None:
                signal.signal(signal.SIGINT,self.previous)

    def _interrupt(self,*args):
        # Repeated Ctrl+C still drains; never unlock the run with live workers.
        self.interrupt_requested=True

    def log(self,message):
        with self.lock:
            self.logs.append(str(message)[:300])

    def _state(self,key,now):
        return self.states.setdefault(key,dict(start=now,last=now,phase="WORK",
                    role="",requests=0,tokens=0,cost=0.0,stack=[]))

    def event(self,key,event,**data):
        now=time.monotonic()
        with self.lock:
            s=self._state(key,now)
            s["last"]=now
            if event=="request_start":
                s.update(phase="WAIT_CHUNK" if data.get("streaming") else "WAIT_REPLY",
                         role=data.get("role",""),request_start=now)
            elif event=="chunk":
                s["phase"]="STREAM"
            elif event=="backoff":
                s["phase"]="BACKOFF"
            elif event=="request_record":
                row=data["row"]
                tokens=(row.get("usage") or {}).get("output_tokens") or 0
                s["requests"]+=1
                s["tokens"]+=tokens
                s["cost"]+=row.get("cost_usd") or 0
                s["phase"]="BACKOFF" if row.get("status_code") in (429,503,529) else "WORK"
                self.recent.append((now,tokens))
                if row.get("status_code")==429:
                    self.rate_limits_recent.append(now)
                while self.rate_limits_recent and now-self.rate_limits_recent[0]>60:
                    self.rate_limits_recent.popleft()
                while self.recent and now-self.recent[0][0]>60:
                    self.recent.popleft()
            elif event=="request_end":
                if s["phase"]!="BACKOFF":
                    s["phase"]="WORK"
            elif event=="activity_start":
                s["stack"].append(data["kind"])
                s["phase"]=data["kind"].upper()
            elif event=="activity_end":
                if s["stack"]:
                    s["stack"].pop()
                s["phase"]=s["stack"][-1].upper() if s["stack"] else "WORK"

    def active_status(self,keys):
        now=time.monotonic()
        with self.lock:
            return {key:{k:s[k] for k in ("phase","role","requests","tokens","cost")} |
                    {"idle_s":round(now-s["last"],1),"elapsed_s":round(now-s["start"],1)}
                    for key in keys for s in [self._state(key,now)]}

    def update(self,snapshot,usage,resumed,pause_reason,*,balance,token_limit):
        if not self.enabled:
            return
        try:
            self._update(snapshot,usage,resumed,pause_reason,balance,token_limit)
        except Exception:
            # Rendering must never invalidate a paid run.
            if self.live is not None:
                try:
                    self.live.stop()
                except Exception:
                    pass
                self.live=None

    def _pill(self,text,style,edge):
        out=Text()
        if self.nerd:
            out.append("\ue0b6",style=edge)
            out.append(f" {text} ",style=style)
            out.append("\ue0b4",style=edge)
        else:
            out.append(f"[{text}]",style=style)
        return out

    def _chart(self,bins,limited,width,height=6):
        """Completed output tokens/s per fixed five-second bucket.

        Plotext preserves the original line chart when installed. The built-in
        colored bar chart needs only Rich and works without changing uv.lock.
        """
        if width<32 or height<4:
            return None
        ys=[n/5 for n in bins]
        peak=max(10.0,max(ys,default=0.0)*1.15)
        self.chart_backend="builtin"
        self.chart_error=None
        if _plt is not None and self.nerd and width>=56:
            try:
                xs=list(range(-55,1,5))
                fig=_plt.figure
                fig.clear()
                fig.plot_size(width,height)
                fig.theme("simple")
                fig.axes(False)
                fig.ruler("x").lim(-55,0).frequency(0)
                fig.ruler("y").lim(0,peak).frequency(3)
                signal=fig.signal(xs,ys,marker=_plt.marker("braille",pixel="cyan"))
                fig.draw(signal.lines().density("full",scope="line"))
                if limited:
                    idx=sorted(limited)
                    fig.draw(fig.signal([xs[i] for i in idx],[ys[i] for i in idx],
                                        marker=_plt.marker("dot",pixel="red")))
                # v6 build() returns a matrix; string() produces ANSI text
                # without printing to stdout or disturbing Rich Live.
                rendered=Text.from_ansi(fig.build().string().rstrip("\n"))
                self.chart_backend="plotext "+str(_plt.__version__)
                return rendered
            except Exception as exc:
                # Keep the dashboard alive, but make fallback visible.
                self.chart_error=f"{type(exc).__name__}: {exc}"[:160]
        elif _plt is None and self.nerd and width>=56:
            self.chart_error="Plotext 6.x not available"
        out=Text()
        # Bounded-width chart: each column is a real measured five-second bin.
        plot_height=height-1
        column=max(1,min(6,(width-10)//len(ys)))
        for row in range(plot_height,0,-1):
            threshold=peak*row/plot_height
            out.append(f"{threshold:7.0f} ",style="dim")
            out.append("│" if self.nerd else "|",style="bright_black")
            for i,y in enumerate(ys):
                fraction=max(0,min(1,y/(peak/plot_height)-(row-1)))
                if self.nerd:
                    levels=" ▁▂▃▄▅▆▇█"
                    glyph=levels[min(8,int(fraction*8+0.5))]
                else:
                    glyph="#" if fraction>=.5 else "." if fraction>0 else " "
                out.append(glyph*column,style="red" if i in limited else "cyan")
            out.append("\n")
        out.append("        "+("└" if self.nerd else "+")+("─" if self.nerd else "-")*(column*len(ys)),style="bright_black")
        return out

    def _render_dashboard(self,snapshot,usage,resumed,pause_reason,balance,token_limit,rows,bins,limited,rate,logs,now,width,height):
        inner=max(24,width-4)
        done=resumed+snapshot["completed"]
        total=self.total
        pct=min(1,max(0,done/total if total else 1))
        target=sum(p["target"] for p in snapshot.get("pools",{}).values() if not p["paused"])
        active=snapshot["active"]
        frames=_SPINNER_FRAMES if self.nerd else _ASCII_SPINNER
        spin=frames[int(now*8)%len(frames)]

        title=self._pill(("\U000f140b " if self.nerd else "")+self.name,
                         "bold #1e1e2e on #89b4fa","#89b4fa")
        subtitle=self._pill(("\U000f0954 " if self.nerd else "")+_fmt_duration(now-self.started),
                            "bold #cdd6f4 on #313244","#313244")
        subtitle.append(" ")
        subtitle.append_text(self._pill(
            f"{_fmt_balance(balance.get('drawdown'))}/{_fmt_balance(balance.get('limit'))} {balance.get('unit') or ''}".strip(),
            "bold #1e1e2e on #a6e3a1","#a6e3a1"))
        body=Text()
        bar_w=min(28,max(8,inner-52))
        filled=int(pct*bar_w)
        body.append(("━" if self.nerd else "#")*filled,style="bold cyan")
        body.append(("━" if self.nerd else "-")*(bar_w-filled),style="bright_black")
        body.append(f"  {done}/{total} ({pct:.0%})",style="bold white")
        body.append(f"   act {active}/{target}",style="cyan")
        if snapshot["pending"]:
            body.append(f"  q:{snapshot['pending']}",style="dim")
        if snapshot["errors"]:
            body.append(f"  err:{snapshot['errors']}",style="bold red")
        if snapshot["rate_limits"]:
            body.append(f"  429:{snapshot['rate_limits']}",style="bold yellow")
        if snapshot["retries"]:
            body.append(f"  retry:{snapshot['retries']}",style="yellow")
        if pause_reason or self.interrupt_requested:
            body.append(f"  [DRAINING: {pause_reason or 'keyboard_interrupt'}]",style="bold yellow")
        body.append("\n")

        live_count=sum(phase=="STREAM" and idle<self.warn for _,_,phase,_,idle,*_ in rows)
        suspect_count=sum(phase.startswith("SUSPECT:") for _,_,phase,*_ in rows)
        quiet_count=sum(phase.startswith("QUIET:") for _,_,phase,*_ in rows)
        if active==0:
            body.append("idle",style="dim")
        elif live_count:
            body.append(f"{spin} live {live_count}",style="bold green")
        elif suspect_count:
            body.append(f"! silent {suspect_count}",style="bold red")
        else:
            body.append(f"{spin} working",style="yellow")
        body.append(f"   {rate:,.1f} tok/s ",style="bold cyan")
        body.append("(completed, 60s)",style="dim")
        if quiet_count:
            body.append(f"  quiet:{quiet_count}",style="yellow")
        if suspect_count and live_count:
            body.append(f"  suspect:{suspect_count}",style="bold red")
        body.append(f"   {_fmt_tokens(usage['input_tokens'])} in / {_fmt_tokens(usage['output_tokens'])} out",style="dim")
        body.append("\n")
        body.append("Balance ",style="dim")
        body.append(f"{_fmt_balance(balance.get('remaining'))} {balance.get('unit') or ''}",style="bold green")
        body.append(f"  start {_fmt_balance(balance.get('initial'))}  |  token cap ",style="dim")
        body.append(_fmt_tokens(token_limit) if token_limit is not None else "off",style="cyan")
        if balance.get("updated_at") is not None:
            age=max(0,time.time()-balance["updated_at"])
            body.append(f"  |  checked {age:.0f}s ago",style="dim")
        if balance.get("error"):
            body.append("\nBalance query: "+str(balance["error"]),style="bold red")
        if height>=18:
            chart=self._chart(bins,limited,min(inner-2,92),height=6)
            if chart is not None:
                body.append("\n")
                body.append_text(chart)
                body.append("\n")
                body.append("  -60s"+ " "*max(1,min(inner-2,92)-20)+"now  (5s bins)",style="dim")
                body.append("  | "+self.chart_backend,style="dim")
                if self.chart_error:
                    body.append("\nChart fallback: "+_truncate_middle(self.chart_error,max(12,inner-16),not self.nerd),style="yellow")
            else:
                chart=None
        else:
            chart=None

        # One compact line per active episode, like the original patch. State
        # comes from actual runtime events, not a stale last-chunk timestamp.
        if rows:
            body.append("\n")
            overhead=(15+int(bool(self.chart_error))) if chart is not None else 8
            max_rows=max(1,min(24,height-overhead-min(2,len(logs))))
            def priority(row):
                return (0 if row[2].startswith("SUSPECT:") else 1 if row[2].startswith("QUIET:") else 2, -row[4])
            ordered=sorted(rows,key=priority) if len(rows)>max_rows else rows
            shown=ordered[:max_rows-1] if len(rows)>max_rows and max_rows>1 else ordered[:max_rows]
            hidden=ordered[len(shown):]
            arm_w=min(14,max(len(str(row[0])) for row in shown))
            label_w=max(8,min(42,inner-arm_w-43))
            for i,(arm,label,phase,role,idle,req,tokens,elapsed) in enumerate(shown):
                if phase.startswith("SUSPECT:"):
                    ico,style="!","bold red"
                elif phase.startswith("QUIET:"):
                    ico,style="~","yellow"
                elif phase=="STREAM":
                    ico,style=spin,"green"
                elif phase in ("WAIT_CHUNK","WAIT_REPLY","BACKOFF"):
                    ico,style="~","yellow"
                else:
                    ico,style=spin,"cyan"
                state=phase.replace("WAIT_CHUNK","TTFT").replace("WAIT_REPLY","REPLY").replace("SUSPECT:","SLOW:").replace("QUIET:","QUIET:")
                state=state.replace("NATIVE_DOCKER","NATIVE").replace("PRIVATE_RUN_PYTHON","PYTHON").replace("PRIVATE_","P_")
                body.append(ico+" ",style=style)
                fg_bg,edge=self.arm_colors.get(str(arm),_ARM_PALETTE[0])
                body.append_text(self._pill(_truncate_middle(arm,arm_w,not self.nerd).ljust(arm_w),fg_bg,edge))
                body.append(" "+_truncate_middle(label,label_w,not self.nerd).ljust(label_w)+" ",style="white")
                body.append(f"{_truncate_middle(state,13,not self.nerd):<13} {idle:5.1f}s ",style=style)
                if inner>=80:
                    short_role={"evaluated":"eval","partner":"peer","judge":"judge"}.get(role,role or "-")
                    body.append(f"{short_role[:5]:<5} ",style="dim")
                    body.append(f"req#{req:<3} ",style="dim")
                body.append(f"{_fmt_tokens(tokens):>6} ",style="cyan" if tokens else "dim")
                body.append(_fmt_duration(elapsed),style="dim")
                if i<len(shown)-1 or hidden:
                    body.append("\n")
            if hidden:
                body.append(f"   {'…' if self.nerd else '...'} +{len(hidden)} active ({sum(r[2].startswith('SUSPECT:') for r in hidden)} suspect)",style="dim")
        for log in logs[-2:]:
            if height>=20:
                body.append("\n"+_truncate_middle(log,inner,not self.nerd),style="yellow")
        return Panel(body,title=title,title_align="left",subtitle=subtitle,subtitle_align="right",
                     box=box.ROUNDED if self.nerd else box.ASCII,
                     border_style="yellow" if pause_reason else "red" if snapshot["errors"] else "#45475a",
                     padding=(0,1))

    def _update(self,snapshot,usage,resumed,pause_reason,balance,token_limit):
        now=time.monotonic()
        if now-self.last_render<0.5 and snapshot.get("active"):
            return
        self.last_render=now
        with self.lock:
            rows=[]
            for key in snapshot.get("active_keys",[]):
                s=self._state(key,now)
                idle=max(0,now-s["last"])
                phase=s["phase"]
                if phase in ("STREAM","WAIT_CHUNK","WAIT_REPLY"):
                    if idle>=self.stall:
                        phase="SUSPECT:"+phase
                    elif idle>=self.warn:
                        phase="QUIET:"+phase
                arm,label=self.labels.get(key,parse_record_key(key))
                rows.append((arm,label,phase,s["role"],idle,s["requests"],s["tokens"],now-s["start"]))
            while self.recent and now-self.recent[0][0]>60:
                self.recent.popleft()
            while self.rate_limits_recent and now-self.rate_limits_recent[0]>60:
                self.rate_limits_recent.popleft()
            rate=sum(t for _,t in self.recent)/min(60,max(1,now-self.started))
            bins=[0]*12
            for ts,tokens in self.recent:
                bins[max(0,11-int((now-ts)//5))]+=tokens
            limited={max(0,11-int((now-ts)//5)) for ts in self.rate_limits_recent}
            logs=list(self.logs)
        if self.live is None:
            if not getattr(self,"last_plain",0) or now-self.last_plain>=5 or not snapshot.get("active"):
                self.last_plain=now
                self.stream.write(
                    f"{self.name} {resumed+snapshot['completed']}/{self.total} | active {snapshot['active']} "
                    f"| queue {snapshot['pending']} | errors {snapshot['errors']} | 429 {snapshot['rate_limits']} "
                    f"| balance {_fmt_balance(balance.get('remaining'))} {balance.get('unit') or ''} "
                    f"| drawdown {_fmt_balance(balance.get('drawdown'))}/{_fmt_balance(balance.get('limit'))} "
                    f"| input {usage['input_tokens']:,} output {usage['output_tokens']:,} "
                    f"| completed {rate:.0f} tok/s | {pause_reason or balance.get('error') or 'running'}\n")
                self.stream.flush()
            return
        width,height=self.live.console.size
        self.live.update(self._render_dashboard(snapshot,usage,resumed,pause_reason,balance,token_limit,
                              rows,bins,limited,rate,logs,now,width,height),refresh=True)


def preview_dashboard():
    """Render a synthetic dashboard without contacting a gateway or Docker."""
    if Console is None:
        raise RuntimeError("Rich is required to preview the dashboard")
    from types import SimpleNamespace
    console=Console()
    arms=("base","skill","notes","mirror_notes","exec","solo")
    tasks=[SimpleNamespace(record_key=f"demo::{i}",arm=arm,scenario=name)
           for i,(arm,name) in enumerate(zip(arms,(
               "loadsheet_late_transfer__r5","recall_hold_lots__r5",
               "r_ib_promptB__lcbhard_28__kimi0","review_extraction_swap__r5",
               "restore_tar_filter__r5","refund_window")))]
    mon=RuntimeMonitor("p17_preview",tasks,enabled=False)
    mon.total=40
    now=time.monotonic()
    mon.started=now-242
    snapshot={"completed":14,"active":6,"pending":20,"errors":0,"retries":1,
              "rate_limits":1,"pools":{"shared_gateway":{"target":12,"paused":False}}}
    rows=[(t.arm,t.scenario,phase,role,idle,req,tokens,elapsed)
          for t,phase,role,idle,req,tokens,elapsed in zip(tasks,
          ("STREAM","WAIT_CHUNK","SUSPECT:STREAM","NATIVE_DOCKER","PYTHON","BACKOFF"),
          ("evaluated","judge","evaluated","partner","evaluated","evaluated"),
          (.2,12,132,3.7,1.1,2),(12,8,9,4,11,2),
          (4120,1800,8023,1352,5208,302),(120,55,220,80,110,20))]
    balance={"initial":"100","remaining":"96.58","drawdown":"3.42","limit":"10",
             "unit":"USD","updated_at":time.time()-2}
    usage={"input_tokens":8772820,"output_tokens":877724}
    bins=[1200,850,1600,2500,1000,4200,2800,1750,3900,2500,3100,1400]
    console.print(mon._render_dashboard(snapshot,usage,0,None,balance,None,rows,
                  bins,{4},sum(bins)/60,[],now,console.size.width,console.size.height))


if __name__=="__main__":
    preview_dashboard()
