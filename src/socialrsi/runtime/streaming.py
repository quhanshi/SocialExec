"""Shared OpenAI-compatible streaming aggregation."""
from __future__ import annotations
from copy import deepcopy
from socialrsi.runtime.accounting import pulse
from socialrsi.runtime.reasoning import reasoning_content, reasoning_fragment


class StreamInterruptedError(RuntimeError):
    nonretryable = True

    def __init__(self, message, usage=None, request_id=None, reasoning_content=None):
        super().__init__(message)
        self.usage, self.request_id = usage, request_id
        self.reasoning_content = reasoning_content


def dumped(obj):
    return obj if isinstance(obj, dict) else obj.model_dump(exclude_none=True)


class Collector:
    def __init__(self, model):
        self.meta = {"model":model,"object":"chat.completion","created":0}
        self.choices = {}
        self.usage = None

    def feed(self, chunk):
        d = dumped(chunk)
        if d.get("error"):
            raise StreamInterruptedError("Gateway sent an error in the stream")
        for k in ("id","created","model","system_fingerprint","service_tier","provider"):
            if d.get(k) is not None:
                self.meta[k] = d[k]
        if d.get("usage") is not None:
            self.usage = d["usage"]
        for choice in d.get("choices") or []:
            idx = choice.get("index",0)
            c = self.choices.setdefault(idx, {"index":idx,"message":{"role":"assistant","content":""},
                                              "finish_reason":None,"calls":{}})
            delta = choice.get("delta") or {}
            msg = c["message"]
            for key in ("content","reasoning_content","reasoning","thinking","refusal"):
                value = delta.get(key)
                if isinstance(value,str):
                    msg[key] = (msg.get(key) or "")+value
                elif key in ("reasoning_content", "reasoning", "thinking") and isinstance(value, (list, dict)):
                    msg[key] = (msg.get(key) or "") + reasoning_fragment(value)
            for key in ("reasoning_details","audio"):
                if key in delta and delta[key] is not None:
                    value = delta[key]
                    if isinstance(value,list):
                        msg.setdefault(key,[]).extend(deepcopy(value))
                    else:
                        msg[key] = deepcopy(value)
            for tc in delta.get("tool_calls") or []:
                t = c["calls"].setdefault(tc["index"],{"type":"function","function":{"name":"","arguments":""}})
                if tc.get("id"):
                    t["id"] = tc["id"]
                if tc.get("type"):
                    t["type"] = tc["type"]
                for key in ("name","arguments"):
                    t["function"][key] += (tc.get("function") or {}).get(key) or ""
                if tc.get("extra_content") is not None:
                    t["extra_content"] = deepcopy(tc["extra_content"])
            if choice.get("finish_reason"):
                c["finish_reason"] = choice["finish_reason"]
        pulse("chunk")

    def finish(self):
        if not self.meta.get("id") or not self.choices or any(not c["finish_reason"] for c in self.choices.values()):
            raise StreamInterruptedError("Incomplete stream: missing response ID or finish_reason",self.usage,self.meta.get("id"))
        choices=[]
        for _, c in sorted(self.choices.items()):
            msg=c["message"]
            calls=[v for _,v in sorted(c["calls"].items())]
            if calls:
                if any(not t.get("id") or not t["function"]["name"] for t in calls):
                    raise StreamInterruptedError("Incomplete streamed tool call",self.usage,self.meta.get("id"))
                msg["tool_calls"]=calls
            choices.append({"index":c["index"],"message":msg,"finish_reason":c["finish_reason"]})
        return {**self.meta,"choices":choices,"usage":self.usage}

    def interrupted(self, exc):
        message = str(exc) if isinstance(exc, StreamInterruptedError) else (
            f"Accepted stream interrupted ({type(exc).__name__})")
        partial = self.choices.get(0, {}).get("message")
        return StreamInterruptedError(message, self.usage, self.meta.get("id"), reasoning_content(partial))


def collect_sync(stream, model):
    collector=Collector(model)
    try:
        for chunk in stream:
            collector.feed(chunk)
        return collector.finish()
    except Exception as exc:
        raise collector.interrupted(exc) from exc
    finally:
        try:
            stream.close()
        except Exception:
            pass


async def collect_async(stream, model):
    collector=Collector(model)
    try:
        async for chunk in stream:
            collector.feed(chunk)
        return collector.finish()
    except Exception as exc:
        raise collector.interrupted(exc) from exc
    finally:
        try:
            await stream.close()
        except Exception:
            pass
