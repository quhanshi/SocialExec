"""Four independent development programs using the same R4 interface and a separate cost journal."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from reports.SocialExec_20261220.p65.design import files_prompt, rules
from reports.SocialExec_20261220.p66.core import work
from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72.author import SYSTEM, extract, profile
from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock

HERE = Path(__file__).resolve().parent
RUN = d.ROOT / "runs/socialexec_p74"
AUTH = RUN / "author"
BASE = "rhs-r4"
VARIANTS = {
    "level": "Model a strategic opponent responding to my pattern as if predicting my next choice. "
             "Forecast that opponent's action from their incentive and their estimates of my frequency, "
             "streaks or transitions. Fit a small distribution over recency and response strengths. "
             "Make a best response when this explanation beats chance on prior transitions.",
    "mixture": "Use a prequential probability mixture over opponent forecasts. Account for context counts "
               "and short histories by Bayesian smoothing, weight experts by their cumulative predictive "
               "log score before the current round. Include a neutral expert and a way to discount regime "
               "changes. Avoid matching a spurious recent streak.",
    "cycle": "Anticipate a learning opponent who attempts to exploit my predictability and may overcorrect "
             "when I switch. Model a small range of depths of counter-adaptation or response lags, estimate "
             "their reliability from past rounds and exploit stable recurring dynamics.",
    "response": "Estimate how the opponent responds after my own action, conditional on their earlier action "
                "and wins or losses. Pool evidence across symmetric cases and compare with a neutral or "
                "first-order predictor using out-of-sample prefix accuracy. Exploit a response only when it "
                "has sustained support.",
}
GUIDANCE = """Return exactly one compare function. You can always use {'action': 1-base['action']} as the alternative.
Every choice affects future replies. Assess predictions only on rounds strictly later than the data used to fit them,
using no more than the 49 previous observations. A perfect deterministic response already exploited by the base
should be preserved. When your predictor is useful, implement the actual preference switch, not just statistics.
Compute the opponent forecast as it would have been before seeing the answer. Be careful with role inversion.
No role names except seeker/hider. No imported libraries beyond those explicitly allowed. Keep it compact."""


def path(n):
    if n not in VARIANTS:
        raise ValueError(n)
    return HERE/"functions"/(n+".txt")


def program(n):
    base = work(BASE)
    return base if n == BASE else attach_comparison(base, path(n).read_bytes().decode())


def messages(n):
    src = {k:v for k,v in work(BASE).export()["files"].items() if k in ("strategy.py","signals.py","GUIDE.md")}
    msg = "\n".join((rules("rhs"),files_prompt(src),GUIDANCE,VARIANTS[n]))
    if any(t in msg.lower() for t in ("::", "env_seed", "rhs_s0", "tom2", "r18", "other_roles", "pair_key")):
        raise ValueError("Unexpected context")
    return [dict(role="user", content=msg)]


def generate(live=False):
    prompts = {n:messages(n) for n in VARIANTS}
    stamps = {n:d.canonical([d.MODEL,"low",d.MAX_TOKENS,SYSTEM,msg]) for n,msg in prompts.items()}
    if not live:
        print(stamps)
        return
    assert d.CAP == 3 and d.MAX_TOKENS == 32768
    settings = profile()
    with run_lock(AUTH):
        meter = Meter(AUTH)
        assert not meter.bad and not meter.pending
        d.frozen(HERE/"author.json",dict(stamps=stamps,plan=d.sha256_file(HERE/"PLAN.md"),
                  author=d.sha256_file(Path(__file__)),parent=program(BASE).sha256,model=d.MODEL,
                  compose=d.sha256_file(d.ROOT/"src/socialrsi/agents/socialexec_compare/compose.py")))

        def worker(n):
            memo = AUTH / "response" / (n+".json")
            if not memo.exists():
                if (AUTH/".pause.request").exists():
                    raise RuntimeError("Operator pause")
                with meter.scope(record_key=n,attempt=1,evaluated_model=d.MODEL),d.suite.ToolChat(settings) as client:
                    try:
                        with decision_scope(1,1):
                            answer = client(d.MODEL,SYSTEM,prompts[n],tools=None,reasoning_effort="low",
                                            max_tokens=d.MAX_TOKENS,_role="evaluated",tag=n)
                        d.frozen(memo,dict(text=answer.get("text") or "",stamp=stamps[n],
                                           finish=answer.get("finish_reason")))
                    finally:
                        meter.abandon(ACTIVE_REQUEST.get())
            response = d.read(memo)
            assert response["stamp"] == stamps[n]
            data = extract(response["text"]).encode()
            out = path(n)
            out.parent.mkdir(parents=True, exist_ok=True)
            if not out.exists():
                out.write_bytes(data)
            assert out.read_bytes() == data
            try:
                if response["finish"] == "length":
                    raise ValueError("Truncated")
                version = program(n).sha256
            except (ValueError,SyntaxError):
                version = None
            print(n,len(data),version,flush=True)
            return dict(file=d.sha256_file(out),workspace=version)

        with ThreadPoolExecutor(max_workers=len(prompts)) as pool:
            versions = dict(zip(prompts,pool.map(worker,prompts),strict=True))
        charges,receipts = ledger(AUTH)
        assert all(any(r["ok"] for r in receipts[n]) for n in prompts)
        assert not (charges["unsettled"] or charges["unpriced"] or meter.bad or meter.write_failed)
        d.frozen(HERE/"versions.json",dict(versions=versions,usage=charges))
        print(charges)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("live","plan"),default="plan",nargs="?")
    generate(parser.parse_args().action=="live")
