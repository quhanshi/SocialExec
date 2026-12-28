"""One pinned research route. Read a local credential only when explicitly running or reconciling."""
import json
import math
import os
import re
import tomllib
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path

from socialrsi.runtime.billing import BillingProvider
from socialrsi.runtime.reasoning import response_reasoning
from socialrsi.runtime.transport import retry_after_seconds
from .plan import MODEL, dump, require

URL = "https://api.galaxywaveai.com"
ALIASES = (MODEL, "deepseek-v4-1-flash-261214")
UNIT = 10**9  # nanodollars throughout the ledger
CAP = 5 * UNIT
RESERVE = UNIT // 10
MAX_CHARGE = 80_000_000
MAX_INPUT_BYTES = 28000
# Keep historical trial IDs stable for exact offline journal verification.
OUTPUT_LIMITS = (8192, 12288, 16384, 32768)


def wire(messages, trial, *, byte_limit=MAX_INPUT_BYTES):
    require(0 <= trial < len(OUTPUT_LIMITS) and [m["role"] for m in messages] == ["system","user"], "prompt format")
    body = dump(dict(model=MODEL, reasoning_effort="low", max_tokens=OUTPUT_LIMITS[trial],
                     response_format={"type":"json_object"}, messages=messages))
    require(len(body.encode()) <= byte_limit, "prompt size exceeds preset bound")
    return body


def safe_account():
    return BillingProvider(url=URL + "/v1/usage", api_key=local_key(), timeout=20)


def balance(account):
    row = account.read()
    require(row.unit.upper() in ("USD","US$","$"), "not a USD balance")
    amount = Decimal(str(row.remaining))
    require(amount.is_finite() and amount >= 0, "invalid balance")
    return amount


def guarded(price):
    return (5 * price + 3) // 4


def estimated_drop(usd, model):
    # Empirical reconciliation aid only; confirm against balance, never use in place of a receipt.
    price = Decimal(str(usd)) * (Decimal("1.06") if model == MODEL else 1)
    return price.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


def local_key():
    """Use only explicitly configured GalaxyWave credentials. Never inherit another route's key."""
    key = os.environ.get("GALAXYWAVE_API_KEY", "").strip()
    if key:
        return key
    path = Path("llm.toml")
    config = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    profiles = config.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ValueError("Invalid llm.toml profiles")
    keys = set()
    for profile in (config.get("default"), *profiles.values()):
        if not isinstance(profile, dict) or profile.get("model") not in ALIASES:
            continue
        endpoint = profile.get("base_url")
        if not isinstance(endpoint, str) or endpoint.strip().rstrip("/") not in (URL, URL + "/v1"):
            continue
        key = profile.get("api_key")
        if isinstance(key, str) and key.strip() and not key.strip().startswith(("<", "sk-your-")):
            keys.add(key.strip())
    if len(keys) != 1:
        raise ValueError("Set GALAXYWAVE_API_KEY or configure one matching GalaxyWave profile in llm.toml")
    return keys.pop()


def nano(v):
    a=Decimal(str(v))
    if not a.is_finite() or a<0:raise ValueError('not a charge')
    return int((a*UNIT).to_integral_value(rounding=ROUND_CEILING))
def tinycode(x):
    return x if isinstance(x,str) and re.fullmatch(r'[a-zA-Z_0-9.-]{1,66}',x) else None
def limit_hints(r):
    """Keep only known categories and numeric Retry-After. Never persist error text or headers."""
    try:msg=str(r.json().get('error',{}).get('message','')).lower()
    except Exception:msg=''
    patterns={'daily':r'\bdaily\b|\bper day\b|\brpd\b|每天|每日|日限',
        'hourly':r'\bhourly\b|\bper hour\b|每小时|小时限',
        'tpm':r'\btpm\b|tokens? per min|每分钟.*token',
        'rpm':r'\brpm\b|requests? per min|每分钟.*请求',
        'concurrency':r'concurr|并发','quota':r'quota|额度|配额',
        'pool':r'channel|upstream|no available|overload|渠道|上游|负载|资源池',
        'account':r'account|用户|账号','model':r'\bmodel\b|模型',
        'busy':r'\bbusy\b|繁忙'}
    hints=[k for k,v in patterns.items() if re.search(v,msg)]
    retry=retry_after_seconds(r.headers)
    return dict(tags=hints,retry_after_s=round(float(retry),3) if retry and math.isfinite(float(retry)) else None)
def tokens(usage):
    pi=usage.get('prompt_tokens'); po=usage.get('completion_tokens')
    if type(pi)!=int or pi<=0 or type(po)!=int or po<0 or usage.get('total_tokens',pi+po)!=pi+po:
        raise ValueError('incomplete metering')
    hit=usage.get('prompt_cache_hit_tokens',(usage.get('prompt_tokens_details') or {}).get('cached_tokens',0))
    if type(hit)!=int or not(0<=hit<=pi) or usage.get('prompt_cache_miss_tokens',pi-hit)!=pi-hit:hit=0
    reasoning=(usage.get('completion_tokens_details') or {}).get('reasoning_tokens',usage.get('reasoning_tokens',0))
    return pi,po,hit,reasoning if type(reasoning)==int else 0


def decode(r,k):
    rc=0 if r is None else r.status_code
    d=dict(http=rc,state='unknown',price=MAX_CHARGE,ni=0,no=0,hit=0,reason=0,model=None,finish=None,answer=None,detail=None,wait=0,usd=None,reasoning_content=None)
    if rc in (400,401,402,403,404,405,422,429):
        d.update(state='limit' if rc==429 else 'denied',price=0)
        try:
            error=r.json().get('error',{})
            d['detail']=tinycode(error.get('code') or error.get('type'))
        except Exception:pass
        if rc==429:
            d['hints']=limit_hints(r)
            d['wait']=max(5,float(retry_after_seconds(r.headers) or 5))
    if rc==200:
        try:
            data=json.loads(r.content,parse_float=Decimal)
            d['reasoning_content'] = response_reasoning(data, api_key=k)
            u=data['usage']; a=data['choices'][0]; model=tinycode(data.get('model'))
            text=a['message'].get('content') or ''
            if not isinstance(text,str) or (k and k in text) or model not in ALIASES:
                raise ValueError('unsafe or unknown return')
            ni,no,hit,reason=tokens(u)
            charged=nano(u['cost'])
            d.update(price=charged,usd=str(u['cost']),state='ok' if 0 < charged<=MAX_CHARGE else 'anomaly',model=model,
                     answer=text,finish=tinycode(a.get('finish_reason')),ni=ni,no=no,hit=hit,reason=reason)
        except Exception:d.update(state='unverified')
    return d
