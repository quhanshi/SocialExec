"""One admitted request means exactly one transport attempt. No implicit SDK retries."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
from socialrsi.env import DEEPSEEK_BASE
from socialrsi.runtime.billing import load_billing

from socialrsi.runtime.accounting import normalize_usage
from socialrsi.runtime.reasoning import response_reasoning

from .common import EFFORT, MAX_TOKENS, MODEL, ROOT, encode, require

# Direct DeepSeek Flash price ceilings per million tokens (2026-12-23).
# Account balances are tracked separately; these are two published price lists,
# not a wallet conversion. Round neither individual tokens nor charges.
PEAK_PRICES = {"CNY": ("0.04", "2", "8"), "USD": ("0.006", "0.30", "1.20")}


def flash_estimate(raw):
    """Bound a completed call using cache-hit, cache-miss and output counts."""
    incoming = raw.get("prompt_tokens")
    outgoing = raw.get("completion_tokens")
    if any(type(x) is not int or x < 0 for x in (incoming, outgoing)) or incoming == 0:
        return None
    total = raw.get("total_tokens")
    if total is not None and (type(total) is not int or total != incoming + outgoing):
        return None
    details = raw.get("prompt_tokens_details") or {}
    hit = raw.get("prompt_cache_hit_tokens")
    if hit is None and isinstance(details, dict):
        hit = details.get("cached_tokens")
    miss = raw.get("prompt_cache_miss_tokens")
    if (
        type(hit) is not int
        or not 0 <= hit <= incoming
        or (miss is not None and (type(miss) is not int or miss != incoming - hit))
    ):
        hit = 0  # uncertain discounts must not increase admission capacity
    result = {}
    for unit, rates in PEAK_PRICES.items():
        saved, normal, generated = map(Decimal, rates)
        price = (hit * saved + (incoming - hit) * normal + outgoing * generated) / 1_000_000
        result[unit] = format(price, "f")
    return result


@dataclass
class Reply:
    text: str = ""
    status: int | None = 200
    kind: str = "ok"
    price: object = None
    usage: dict = field(default_factory=dict)
    request_id: str | None = None
    retry_after: float = 0
    finish: str | None = None
    estimate: dict | None = None
    reasoning_content: str | None = field(default=None, repr=False)


def scripted(prompt):
    from . import hanabi, rhs

    if prompt.kind == "game_adapter":
        return Reply(prompt.scripted(), price=0)
    if prompt.kind.startswith("game"):
        from .decision import scripted as choose

        value = choose(prompt)
    elif prompt.kind == "rhs":
        value = rhs.scripted(prompt.facts)
    else:
        value = hanabi.scripted(prompt)
    return Reply(encode(value), price=0)


class Gateway:
    """A single worker owns this client. No credential loading in scripted runs."""

    @staticmethod
    def credentials():
        from socialrsi.adapters.models.config import resolve_role_credentials

        _, c = resolve_role_credentials(MODEL, ROOT)
        require(
            c.model == MODEL and c.base_url == DEEPSEEK_BASE,
            "Study requires https://api.deepseek.com and model deepseek-flash",
        )
        return c

    @classmethod
    def account(cls):
        return load_billing(ROOT, cls.credentials()).account()

    def __init__(self):
        from openai import AsyncOpenAI, DefaultAsyncHttpxClient

        c = self.credentials()
        self.client = AsyncOpenAI(
            api_key=c.api_key,
            base_url=c.base_url,
            max_retries=0,
            timeout=180,
            http_client=DefaultAsyncHttpxClient(follow_redirects=False),
        )
        self.loop = asyncio.Runner()

    def __call__(self, prompt):
        from socialrsi.runtime.transport import raw_chat

        wire = dict(model=MODEL, reasoning_effort=EFFORT, max_tokens=MAX_TOKENS, messages=prompt.messages())
        if prompt.kind != "game_adapter":
            wire["response_format"] = {"type": "json_object"}
        # Accounting lives in the study DB. Do not also charge a legacy usage journal.
        raw = self.loop.run(raw_chat(self.client, wire, max_retries=0, track=False))
        body = raw.get("dumped") or {}
        usage = body.get("usage") or {}
        choice = (body.get("choices") or [{}])[0]
        return Reply(
            text=(choice.get("message") or {}).get("content") or "",
            kind=raw["kind"],
            status=raw["status_code"],
            # The official Chat API reports token counts without a USD invoice.
            # Never treat a number in an unspecified currency as a USD receipt.
            estimate=flash_estimate(usage) if raw["kind"] == "ok" else None,
            usage=normalize_usage(usage),
            request_id=body.get("id") or (raw.get("headers") or {}).get("x-request-id"),
            retry_after=raw.get("retry_after_s") or 0,
            finish=choice.get("finish_reason"),
            reasoning_content=response_reasoning(body, api_key=getattr(self.client, "api_key", None)),
        )

    def close(self):
        with self.loop:
            self.loop.run(self.client.close())
