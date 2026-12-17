"""Opt-in paid compatibility probe; two small calls, no automatic retries."""
from __future__ import annotations
import argparse
import asyncio
import json
from pathlib import Path
import time
import uuid

import httpx
import openai

from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.env import load_gateway_credentials
from socialrsi.runtime.accounting import UsageJournal, usage_report
from socialrsi.runtime.ci_gateway import StreamingClient, _CAPTURE, _on_request, _on_response
from socialrsi.runtime.transport import raw_chat


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",default=DEFAULT_MODEL)
    p.add_argument("--root",type=Path,default=Path.cwd())
    args=p.parse_args()
    root=args.root.resolve()
    default,profiles=load_gateway_credentials(root)
    creds=profiles.get(args.model,default)
    out=root/"metrics"/"stream_probe"/uuid.uuid4().hex[:12]
    out.mkdir(parents=True,exist_ok=False)
    journal=UsageJournal(out,{},streaming=True)
    counts={}
    def observe(key,event,**fields):
        if event=="chunk":
            counts[key]=counts.get(key,0)+1
    journal.observer=observe
    wire={"model":args.model,"messages":[{"role":"user","content":"Call the echo tool with value ok."}],
          "tools":[{"type":"function","function":{"name":"echo","description":"Echo a value",
            "parameters":{"type":"object","properties":{"value":{"type":"string"}},"required":["value"]}}}],
          "max_tokens":2048,"extra_body":{"reasoning_effort":"low"}}
    reports={}
    with openai.OpenAI(base_url=creds.base_url,api_key=creds.api_key,max_retries=0,timeout=120,
            http_client=openai.DefaultHttpxClient(event_hooks={"request":[_on_request],"response":[_on_response]})) as client:
        with journal.scope(record_key="sync",attempt=1,evaluated_model=args.model):
            cap={"model":args.model,"alias":args.model,"role":"evaluated","rows":[],"started":time.perf_counter()}
            token=_CAPTURE.set(cap)
            try:
                response=StreamingClient(client).create(**wire)
                reports["sync"]={"ok":True,"tool_calls":len(response.choices[0].message.tool_calls or []),
                                 "finish_reason":response.choices[0].finish_reason}
            except Exception as exc:
                reports["sync"]={"ok":False,"error_type":type(exc).__name__}
            finally:
                _CAPTURE.reset(token)

    async def async_run():
        async with openai.AsyncOpenAI(base_url=creds.base_url,api_key=creds.api_key,max_retries=0,timeout=120) as client:
            with journal.scope(record_key="async",attempt=1,evaluated_model=args.model):
                return await raw_chat(client,wire,max_retries=0)
    response=asyncio.run(async_run())
    choices=(response.get("dumped") or {}).get("choices") or []
    reports["async"]={"ok":response["ok"],"kind":response.get("kind"),
        "tool_calls":len((choices[0].get("message") or {}).get("tool_calls") or []) if choices else 0,
        "finish_reason":choices[0].get("finish_reason") if choices else None}
    print(json.dumps({"model":args.model,"responses":reports,"chunks":counts,
                      "usage":usage_report(out),"journal":str(out)},indent=2,ensure_ascii=False))
    return 0 if all(r["ok"] for r in reports.values()) else 1


if __name__=="__main__":
    raise SystemExit(main())
