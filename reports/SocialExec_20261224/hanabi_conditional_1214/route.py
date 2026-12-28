"""Metered access to the selected GalaxyWaveAI model. No configuration is printed or sent."""
import sys
from pathlib import Path
import json, hashlib, time
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from socialrsi.runtime.billing import BillingProvider
sys.path.insert(0,str(Path('runs/socialexec_fixed/20261224/fixed_1224').resolve()))
import gateway_fixed as gw
MODEL='deepseek-v4.1-flash-1214'
BASE='https://api.galaxywaveai.com'
HERE=Path(__file__).resolve().parent
CACHE=HERE.parent/'gap_v2/cache'
UNIT=10**9
BUDGET=3*UNIT
RESERVE=100_000_000
def safe_account():
    if gw.URL!=BASE or gw.ROUTES[0]!=MODEL or gw.RESERVE!=80_000_000: raise ValueError('provider mismatch')
    key=gw.local_key()
    return BillingProvider(url=BASE+'/v1/usage',api_key=key,timeout=20)
def balance(client):
    r=client.read()
    if r.unit.upper() not in ('USD','US$','$'): raise ValueError('currency')
    return Decimal(str(r.remaining))
def nano(x):
    return int((Decimal(str(x))*UNIT).to_integral_value(rounding=ROUND_CEILING))
def guarded(price):
    return (5*price+3)//4
def estimated_drop(usd):
    return (Decimal(str(usd))*Decimal("1.06")).quantize(Decimal('0.00000001'), rounding=ROUND_HALF_UP)
if __name__=='__main__':
    try:
        w=balance(safe_account())
        print('account currency USD; budget coverage',w>=3)
    except Exception as exc:
        print('balance check failed',type(exc).__name__);sys.exit(2)
