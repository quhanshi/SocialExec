"""Account-level balance budget; declarative JSON extractors, no executable config.

A run has a durable initial balance and a monotonic observed drawdown. A
recharge or resume does not clear already observed spending. The provider's
unit is authoritative; concurrent clients and delayed settlement affect it.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import hashlib
import logging
import math
from pathlib import Path
import threading
import time
import tomllib
from urllib.parse import urlsplit

import httpx

from socialrsi.env import DEEPSEEK_BASE, is_deepseek
from socialrsi.runtime.storage import _is_transient_permission_error, save_snapshot, append_jsonl_atomic


class BudgetStop(RuntimeError):
    nonretryable = True
    budget_stop = True


class _TemporaryBalanceFailure(RuntimeError):
    """A retryable failure of the read-only account query, with no credentials."""


def number(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("Missing or invalid numeric balance")
    try:
        v = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid numeric balance") from None
    if not v.is_finite():
        raise ValueError("Non-finite balance")
    return v


def lookup(body, path):
    if not isinstance(path,str) or not path:
        raise ValueError("Extractor field must be a dotted JSON path")
    for name in path.split("."):
        if not isinstance(body,dict) or name not in body:
            return None
        body=body[name]
    return body


@dataclass(frozen=True)
class BalanceReading:
    remaining: Decimal
    unit: str
    quota: Decimal | None = None
    mode: str | None = None
    available: bool | None = None


class BillingProvider:
    def __init__(self, *, url, api_key, timeout=10, poll_seconds=5, extractor=None, headers=None, unit_fallback=None):
        parsed=urlsplit(url)
        if parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Billing request requires an HTTP(S) URL without embedded credentials")
        if not api_key:
            raise ValueError("Missing billing API key")
        self.url=url
        self.api_key=api_key
        self.unit_fallback=unit_fallback
        self.timeout=float(timeout)
        self.poll_seconds=float(poll_seconds)
        if not math.isfinite(self.timeout) or not 0<self.timeout<=60:
            raise ValueError("Billing timeout must be in (0,60] seconds")
        if not math.isfinite(self.poll_seconds) or not 1<=self.poll_seconds<=300:
            raise ValueError("Billing poll interval must be 1–300 seconds")
        self.extractor={"remaining":"remaining","unit":"unit","quota":"quota","mode":"mode","error":"error",**(extractor or {})}
        if any(not isinstance(v,str) or not v for v in self.extractor.values()):
            raise ValueError("Billing extractor entries must be nonempty dotted paths")
        self.headers={"Accept":"application/json","User-Agent":"socialexec/1.0",**(headers or {}),
                      "Authorization":"Bearer "+api_key}

    def _get_json(self):
        # No redirects: never forward a credential to a different host.
        try:
            with httpx.Client(timeout=self.timeout,follow_redirects=False) as client:
                response=client.get(self.url,headers=self.headers)
                response.raise_for_status()
                body=response.json()
        except Exception as exc:
            status=getattr(getattr(exc,"response",None),"status_code",None)
            temporary = (isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError))
                         or status in (502, 503, 504))
            error = _TemporaryBalanceFailure if temporary else RuntimeError
            raise error(f"Balance query failed ({type(exc).__name__}, HTTP {status})") from None
        if not isinstance(body,dict) or lookup(body,self.extractor["error"]):
            raise ValueError("Balance endpoint returned an error or a non-object")
        return body

    def read(self):
        body = self._get_json()
        remaining_path=self.extractor["remaining"]
        remaining=lookup(body,remaining_path)
        try:
            value=number(remaining)
        except ValueError as exc:
            # Do not expose the raw response or credentials in diagnostics.
            detail="missing/null" if remaining is None else type(remaining).__name__
            if isinstance(remaining,str):
                detail += " (empty)" if not remaining.strip() else " (not a finite decimal)"
            raise ValueError(f"Invalid remaining balance at JSON field {remaining_path!r}: {detail}; {exc}") from None
        unit=lookup(body,self.extractor["unit"]) or self.unit_fallback
        if not isinstance(unit,str) or not unit.strip():
            raise ValueError(f"Missing/invalid unit at JSON field {self.extractor['unit']!r}; configure billing.unit_fallback only if the unit is known")
        # quota is display metadata, not the budget authority. Match the
        # original extractor's optional finite-number semantics.
        quota=lookup(body,self.extractor["quota"])
        try:
            quota_value=number(quota) if quota is not None else None
        except ValueError:
            quota_value=None
        mode=lookup(body,self.extractor["mode"])
        return BalanceReading(value,unit.strip(),quota_value,
                              str(mode) if mode is not None else None)


class DeepSeekBillingProvider(BillingProvider):
    """Expose the official wallet list. Never combine balances across currencies."""

    def __init__(self, *, api_key, currency=None, timeout=60, poll_seconds=5):
        if currency not in (None, "CNY", "USD"):
            raise ValueError("DeepSeek billing.currency must be CNY or USD")
        self.currency = currency
        super().__init__(url=DEEPSEEK_BASE + "/user/balance", api_key=api_key,
                         timeout=timeout, poll_seconds=poll_seconds)

    def account(self):
        data = self._get_json()
        wallets = data.get("balance_infos")
        if type(data.get("is_available")) is not bool or not isinstance(wallets, list):
            raise ValueError("Invalid DeepSeek balance response")
        clean = []
        seen = set()
        for wallet in wallets:
            currency = wallet.get("currency") if isinstance(wallet, dict) else None
            if currency not in ("CNY", "USD") or currency in seen:
                raise ValueError("Invalid or duplicate DeepSeek balance currency")
            seen.add(currency)
            item = {"currency": currency}
            for k in ("total_balance", "granted_balance", "topped_up_balance"):
                item[k] = str(number(wallet.get(k)))
            clean.append(item)
        if data["is_available"] and not clean:
            raise ValueError("Missing DeepSeek balance wallet")
        return {"is_available": data["is_available"], "balance_infos": clean}

    def read(self):
        data = self.account()
        wallets = [w for w in data["balance_infos"] if not self.currency or w["currency"] == self.currency]
        if len(wallets) != 1:
            raise ValueError("Select one DeepSeek wallet with [billing].currency in llm.toml")
        wallet = wallets[0]
        return BalanceReading(number(wallet["total_balance"]), wallet["currency"],
                              mode="deepseek", available=data["is_available"])


def load_billing(root, credentials, *, evaluated_credentials=()):
    path=Path(root)/"llm.toml"
    config=tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    billing=config.get("billing",{})
    request=billing.get("request",{})
    if request.get("method","GET").upper()!="GET":
        raise ValueError("Billing provider only supports read-only GET requests")
    if not billing.get("account_covers_profiles",False):
        for creds in evaluated_credentials:
            if (creds.base_url,creds.api_key)!=(credentials.base_url,credentials.api_key):
                raise ValueError("Separate model credentials require billing.account_covers_profiles=true only if they share the monitored account")
    base=credentials.base_url.rstrip("/")
    root_url=base.removesuffix("/v1")
    if is_deepseek(base):
        expected = DEEPSEEK_BASE + "/user/balance"
        configured = request.get("url", expected).replace("{{baseUrl}}", root_url).replace("{{apiBaseUrl}}", base)
        if configured != expected or billing.get("api_key"):
            raise ValueError("Use the official DeepSeek /user/balance URL and the same model key")
        return DeepSeekBillingProvider(api_key=credentials.api_key, currency=billing.get("currency"),
                                       timeout=billing.get("timeout_seconds", 60),
                                       poll_seconds=billing.get("poll_seconds", 5))
    url=request.get("url","{{baseUrl}}/v1/usage").replace("{{baseUrl}}",root_url).replace("{{apiBaseUrl}}",base)
    if urlsplit(url).hostname == "api.deepseek.com":
        raise ValueError("DeepSeek billing requires official DeepSeek credentials")
    if "{{" in url or "}}" in url:
        raise ValueError("Unsupported billing URL placeholder")
    # API key never appears in URLs or persisted extractor metadata.
    key=billing.get("api_key") or credentials.api_key
    headers=request.get("headers",{})
    if any(not isinstance(k,str) or not isinstance(v,str) for k,v in headers.items()):
        raise ValueError("Billing headers must be strings")
    if any(k.lower()=="authorization" and v!="Bearer {{apiKey}}" for k,v in headers.items()):
        raise ValueError("Billing Authorization must use Bearer {{apiKey}}")
    headers={k:v for k,v in headers.items() if k.lower()!="authorization"}
    return BillingProvider(url=url,api_key=key,timeout=billing.get("timeout_seconds",10),
        poll_seconds=billing.get("poll_seconds",5),extractor=billing.get("extractor"),headers=headers,
        unit_fallback=billing.get("unit_fallback"))


class BalanceBudget:
    def __init__(self,run_dir,provider,limit):
        self.path=Path(run_dir)/"balance.json"
        self.provider=provider
        self.source_id=hashlib.sha256(provider.url.encode()).hexdigest()
        key = getattr(provider, "api_key", None)
        self.account_id = hashlib.sha256((self.source_id + "\0" + key).encode()).hexdigest() if key else None
        self.closed=False
        self.limit=number(limit)
        if self.limit<=0:
            raise ValueError("Balance drop limit must be positive")
        self.lock=threading.RLock()
        self.stop_event=threading.Event()
        self.thread=None
        self.reason=None
        self.error=None
        self.updated_at=None
        self.initial=self.remaining=self.low=None
        self.unit=None
        self.mode=None
        self.quota=None
        self._baseline_persisted=False
        self.query_retries=0
        if self.path.exists():
            old=json.loads(self.path.read_text(encoding="utf-8"))
            if old["source_id"] != self.source_id:
                raise ValueError("Billing endpoint changed; use a new run ID")
            if "account_id" in old and old["account_id"] != self.account_id:
                raise ValueError("Billing credential changed. Resume with the original account key or a new run ID.")
            self.initial=number(old["initial"])
            self.low=number(old["lowest"])
            self.unit=old["unit"]
            self._baseline_persisted=True
            self.query_retries=int(old.get("query_retries", 0))

    def snapshot(self):
        with self.lock:
            used=max(Decimal(0),self.initial-self.low) if self.initial is not None else None
            return {"source_id":self.source_id,"initial":str(self.initial) if self.initial is not None else None,
                    "remaining":str(self.remaining) if self.remaining is not None else None,
                    "lowest":str(self.low) if self.low is not None else None,
                    "drawdown":str(used) if used is not None else None,"limit":str(self.limit),
                    "unit":self.unit,"quota":str(self.quota) if self.quota is not None else None,
                    "mode":self.mode,"updated_at":self.updated_at,"stop_reason":self.reason,
                    "error":self.error,"query_retries":self.query_retries}

    def refresh(self):
        try:
            reading=self.provider.read()
        except _TemporaryBalanceFailure as exc:
            # All paid admissions call stop_reason(). Block them during recovery,
            # through validation of the new balance or publication of a stop reason.
            with self.lock:
                last = exc
                for delay in (1, 3):
                    if self.reason or self.closed or self.stop_event.wait(delay):
                        break
                    self.query_retries += 1
                    try:
                        reading = self.provider.read()
                    except _TemporaryBalanceFailure as retry:
                        last = retry
                    except Exception as error:
                        return self._query_failed(error)
                    else:
                        return self._apply_reading(reading)
                return self._query_failed(last)
        except Exception as exc:
            return self._query_failed(exc)
        self._apply_reading(reading)

    def _query_failed(self, exc):
        with self.lock:
            self.error=str(exc)[:300]
            self.reason=self.reason or "balance_query_failed"
        logging.getLogger(__name__).warning("Balance query failed (paused): %s", exc)

    def _apply_reading(self, reading):
        try:
            with self.lock:
                if self.unit is not None and reading.unit!=self.unit:
                    raise ValueError("Account balance unit changed")
                if self.initial is None:
                    self.initial=self.low=reading.remaining
                self.remaining=reading.remaining
                self.low=min(self.low,self.remaining)
                self.unit=reading.unit
                self.mode=reading.mode
                self.quota=reading.quota
                self.updated_at=time.time()
                self.error=None
                if self.initial-self.low>=self.limit:
                    self.reason=self.reason or "balance_budget_reached"
                if self.remaining<=0 or getattr(reading,"available",None) is False:
                    self.reason=self.reason or "account_balance_exhausted"
                snap=self.snapshot()
        except Exception as exc:
            return self._query_failed(exc)
        try:
            save_snapshot(self.path,{**snap, "account_id":self.account_id})
            self._baseline_persisted=True
            append_jsonl_atomic(self.path.with_name("balance_history.jsonl"),snap)
        except OSError as exc:
            # Do not permit paid requests without a durable initial balance.
            # Subsequent transient locks affect telemetry, not provider verification.
            if not self._baseline_persisted or not _is_transient_permission_error(exc):
                with self.lock:
                    self.error=str(exc)[:300]
                    self.reason=self.reason or "balance_storage_failed"
            logging.getLogger(__name__).warning("Could not persist balance telemetry: %s", type(exc).__name__)

    def stop_reason(self):
        with self.lock:
            return self.reason

    def require(self):
        reason=self.stop_reason()
        if reason:
            raise BudgetStop(reason)

    def _loop(self):
        while not self.stop_event.wait(self.provider.poll_seconds):
            self.refresh()

    def __enter__(self):
        self.refresh()
        if not self.stop_reason():
            self.thread=threading.Thread(target=self._loop,name="account-balance",daemon=True)
            self.thread.start()
        return self

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join()
        # Capture settlement visible when all worker threads have drained.
        if self.updated_at is not None:
            self.refresh()

    def __exit__(self,*args):
        self.close()


def budget_cause(exc):
    seen=set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc,BudgetStop):
            return exc
        seen.add(id(exc))
        exc=exc.__cause__ or exc.__context__
    return None
