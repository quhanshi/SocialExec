"""Free Sybil traffic has its own token receipts and no connection to either USD journal."""
from contextlib import contextmanager
import getpass
import json
import os
import re
import threading
import time
import httpx

from .budget import ROOT
from .native import dump, sha, require, save
from socialrsi.experiments.socialexec_loop import gateway, ledger

MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
URL = "https://api.hub.sybil.com/v1/"
FREE = ROOT/"sybil"


def body(messages):
    return dict(model=MODEL, messages=messages, stream=False, reasoning_effort="low", max_tokens=32768,
                response_format={"type":"json_object"})


def limit_info(reply):
    """Report only error classes and numeric retry windows. Never log account identifiers."""
    hints = gateway.limit_hints(reply)
    try:
        info = str(reply.json().get("error","")).lower()
    except (AttributeError, ValueError):
        info = ""
    for label, phrase in (("rate","rate"), ("rolling","rolling"), ("capacity","capacity"),
                          ("exhausted","exhaust"), ("reset","reset"), ("tokens","token"),
                          ("credit","credit"), ("requests","requests"), ("temporarily","temporar")):
        if phrase in info:
            hints["tags"].append(label)
    hints["windows"] = re.findall(r"\b\d{1,4}\s*(?:min(?:utes?)?|sec(?:onds?)?|hours?|days?)\b",info)
    return hints


class Free:
    def __init__(self, secret):
        self.lock = threading.Lock()
        self.stop = None
        self.next = 0.
        self.pause = 0.
        self.client = httpx.Client(base_url=URL, headers={"Authorization":"Bearer "+secret},
            follow_redirects=False, timeout=httpx.Timeout(420, connect=20))
        self.secret = secret

    def throttle(self):
        while True:
            with self.lock:
                if (FREE/"PAUSE").exists() or self.stop:
                    raise ledger.Halt(self.stop or "paused")
                delay = max(self.next, self.pause) - time.monotonic()
                if delay <= 0:
                    self.next = time.monotonic() + 10.25
                    return
            time.sleep(min(2., delay))

    def ask(self, key, turn, messages):
        request = body(messages)
        sig = sha(dump(request))
        path = FREE/"cache"/key/f"{turn}.json"
        if path.exists():
            receipt = json.loads(path.read_bytes())
            require(receipt["sig"] == sig, "free prompt changed")
            return receipt["answer"]
        for retry in range(6):
            self.throttle()
            start = time.time()
            try:
                reply = self.client.post("chat/completions", json=request)
            except httpx.TransportError:
                if retry >= 4:
                    raise ledger.Halt("free transport unavailable") from None
                time.sleep(3 * (retry+1))
                continue
            if reply.status_code in (429, 500, 502, 503, 504, 520, 524):
                hints = limit_info(reply)
                wait = max(hints["retry_after_s"] or 0, min(60, 5*(retry+1)))
                with self.lock:
                    self.pause = max(self.pause, time.monotonic()+wait)
                    if wait > 300 or retry == 5:
                        self.stop = "free limit"
                ledger.log(phase="free_backoff", status=reply.status_code, hints=hints, delay=wait)
                continue
            if reply.status_code != 200:
                self.stop = f"free HTTP {reply.status_code}"
                raise ledger.Halt(self.stop)
            data = reply.json()
            require(data.get("model") == MODEL, "unexpected free model")
            choice = data["choices"][0]
            answer = choice["message"].get("content") or ""
            require(isinstance(answer, str) and self.secret not in answer, "unsafe response")
            use = data.get("usage") or {}
            ni, no, hit, reason = gateway.tokens(use)
            save(path, dict(sig=sig, key=key, turn=turn, model=MODEL, started=start, ended=time.time(),
                            ni=ni, no=no, hit=hit, reason=reason, finish=choice.get("finish_reason"), answer=answer))
            return answer
        raise ledger.Halt("free temporarily unavailable")


@contextmanager
def free_requests():
    with ledger.exclusive(FREE):
        token = os.environ.get("SYBIL_API_KEY") or getpass.getpass("Sybil key (hidden): ")
        require(token.startswith("hub_") and token.isascii(), "missing Sybil key")
        meter = Free(token)
        try:
            yield meter.ask, lambda *_: None, meter
        finally:
            meter.client.close()


def offline(key, turn, messages):
    data = json.loads((FREE/"cache"/key/f"{turn}.json").read_bytes())
    require(data["sig"] == sha(dump(body(messages))), "free cache mismatch")
    return data["answer"]
