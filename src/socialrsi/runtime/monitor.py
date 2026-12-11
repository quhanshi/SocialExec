"""Passive, thread-safe live monitor. No protocol changes or forced process exit."""
from collections import deque
import os
import signal
import sys
import threading
import time

try:
    from rich.console import Console, Group
    from rich.live import Live
    from rich.table import Table
    from rich.text import Text
    from rich.panel import Panel
except ImportError:
    Console = None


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

    def _update(self,snapshot,usage,resumed,pause_reason,balance,token_limit):
        now=time.monotonic()
        if now-self.last_render<0.5 and snapshot.get("active"):
            return
        self.last_render=now
        with self.lock:
            active=snapshot.get("active_keys",[])
            rows=[]
            for key in active:
                s=self._state(key,now)
                idle=now-s["last"]
                phase=s["phase"]
                if phase in ("STREAM","WAIT_CHUNK","WAIT_REPLY"):
                    if idle>=self.stall:
                        phase="SUSPECT:"+phase
                    elif idle>=self.warn:
                        phase="QUIET:"+phase
                arm,label=self.labels.get(key,parse_record_key(key))
                rows.append((arm,label,phase,s["role"],idle,s["requests"],s["tokens"],s["cost"]))
            while self.recent and now-self.recent[0][0]>60:
                self.recent.popleft()
            rate=sum(t for _,t in self.recent)/min(60,max(1,now-self.started))
            # Actual completed output in each five-second bucket, not an
            # invented generation rate for unfinished requests.
            bins=[0]*12
            for ts,tokens in self.recent:
                bins[min(11,int((now-ts)//5))]+=tokens
            max_bin=max(1,max(bins))
            chart="".join(" .:-=+*#@"[min(8,int(v/max_bin*8))] for v in reversed(bins))
            logs=list(self.logs)
        target=sum(p["target"] for p in snapshot.get("pools",{}).values() if not p["paused"])
        done=resumed+snapshot["completed"]
        header=(f"{self.name}  {done}/{self.total} | active {snapshot['active']}/{target} | queue {snapshot['pending']} "
                f"| errors {snapshot['errors']} | retries {snapshot['retries']} | 429 {snapshot['rate_limits']}\n"
                f"Account {balance.get('remaining') or '--'} {balance.get('unit') or ''} | "
                f"Drawdown {balance.get('drawdown') or '--'}/{balance['limit']} | "
                f"Input {usage['input_tokens']:,} | Output {usage['output_tokens']:,} | "
                f"Token budget {token_limit if token_limit is not None else 'off'} | {rate:.0f} tok/s [60s {chart}]")
        if balance.get("error"):
            header+="\nBalance query: "+balance["error"]
        if pause_reason or self.interrupt_requested:
            header+="\nDraining: "+str(pause_reason or "keyboard_interrupt")
        if self.live is None:
            if not getattr(self,"last_plain",0) or now-self.last_plain>=5 or not snapshot.get("active"):
                self.last_plain=now
                self.stream.write(header.replace("\n"," | ")+"\n")
                self.stream.flush()
            return
        table=Table(expand=True)
        for col in ("Arm","Scenario","State","Role","Idle","Req","Out tokens"):
            table.add_column(col,overflow="fold" if col=="Scenario" else "ellipsis")
        rows.sort(key=lambda r:r[4],reverse=True)
        for arm,label,phase,role,idle,req,tokens,cost in rows:
            style="red" if phase.startswith("SUSPECT") else "yellow" if phase.startswith("QUIET") else "cyan" if phase=="STREAM" else ""
            table.add_row(Text(str(arm)),Text(str(label)),Text(phase,style=style),Text(str(role)),
                          f"{idle:.1f}s",str(req),str(tokens))
        self.live.update(Panel(Group(Text(header),table,Text("\n".join(logs))),title="SocialExec runtime"),refresh=True)
