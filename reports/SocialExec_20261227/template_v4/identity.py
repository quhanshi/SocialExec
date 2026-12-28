"""Confirm the serving identifier on a non-game request. Never expose headers or model output."""
import time
import re

from socialrsi.runtime.accounting import guard_paid_request, normalize_usage
from socialrsi.runtime.transport import retry_after_seconds
from . import amd
from .study import AMD, dump, fresh, require


def probe():
    with amd.client() as client:
        summary = amd.inspect(client)
        records = []
        for i in range(8):
            guard_paid_request()
            r=client.post("chat/completions",json=dict(model=amd.MODEL, max_tokens=160,
                          messages=[dict(role="user",content='Respond with JSON {"ok":1}.')],
                          reasoning_effort="low",response_format={"type":"json_object"}))
            item = {"http":r.status_code}
            records.append(item)
            if r.status_code==429:
                wait=max(20*(i+1), retry_after_seconds(r.headers) or 0)
                print("HTTP 429, wait",wait,flush=True)
                if i<7:
                    time.sleep(wait)
                continue
            require(r.status_code==200, "unexpected probe response")
            data=r.json()
            model=data.get("model")
            require(isinstance(model,str) and re.fullmatch(r"[A-Za-z0-9_ ./:@-]{1,200}",model)
                    and "rc-" not in model and "sk-" not in model,"unknown model syntax")
            item.update(model=model,usage=normalize_usage(data["usage"]))
            fresh.freeze(AMD/"identity.json",dict(requested=amd.MODEL,card=summary["card"],results=records))
            print(dump(item),flush=True)
            return
        raise RuntimeError("waiting for a free key slot")


if __name__=="__main__":
    probe()
