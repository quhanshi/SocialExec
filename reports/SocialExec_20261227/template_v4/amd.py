"""AMD Token Factory. No key files, no fallback to a different model."""
from contextlib import contextmanager
from getpass import getpass
import os
import sys

import httpx

from socialrsi.experiments.socialexec_loop.plan import require
from socialrsi.experiments.socialexec_study.qwen4 import URL

MODEL = "DeepSeek-V4.1-Flash"
CARD = "DeepSeek-V4.1-Flash-1214"
ENDPOINT = URL.removesuffix("chat/completions")


def inspect(client):
    raw = client.get("models", timeout=25)
    require(raw.status_code == 200, f"AMD models HTTP {raw.status_code}")
    items = [item for item in raw.json()["data"] if item["id"] in (MODEL, CARD)]
    require(len(items) == 1, "1214 deployment not available")
    model = items[0]
    require(CARD in (model.get("name"), model.get("id"), *(model.get("aliases") or ())), "verify 1214 alias")
    raw = client.get("usage", timeout=25)
    require(raw.status_code == 200, f"AMD usage HTTP {raw.status_code}")
    data = raw.json()
    summary = dict(model=model["id"], card=CARD, rpm=data.get("rpm_limit"),
                   daily_points=data.get("daily_cost_limit_usd"), remaining=data.get("daily_cost_remaining_usd"),
                   today_requests=(data.get("today") or {}).get("requests"), prices=model.get("pricing"))
    print(summary, flush=True)
    return summary


@contextmanager
def client():
    key = (os.environ.get("AMD_API_KEY") or os.environ.get("RADEON_API_KEY") or "").strip()
    if not key:
        require(sys.stdin.isatty(), "set AMD_API_KEY")
        key = getpass("AMD Token Factory key (hidden): ").strip()
    require(key.startswith("rc-") and key.isascii(), "expected a Token Factory key")
    with httpx.Client(base_url=ENDPOINT, headers={"Authorization":"Bearer " + key},
                      timeout=httpx.Timeout(620, read=1800, connect=30), follow_redirects=False) as conn:
        yield conn


if __name__ == "__main__":
    with client() as account:
        inspect(account)
