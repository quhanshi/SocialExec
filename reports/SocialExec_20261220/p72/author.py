"""Create comparison functions. Only 'live' and 'repair' access the gateway."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import urlparse

from reports.SocialExec_20261220.p65.design import files_prompt, rules
from reports.SocialExec_20261220.p66.core import canonical, frozen, read, sha256_file, work
from reports.SocialExec_20261220.p67.meter import Meter, CAP, MAX_CALL
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70.design import CONCURRENCY, MAX_TOKENS, MODEL, ROOT, suite
from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/socialexec_p72"
AUTH = RUN / "author"
BASE = dict(ct="ct-c5", rhs="rhs-r4", hanabi="hanabi-h22")
SYSTEM = """You are writing one reusable comparison function for an existing private game workspace.
Maximize the native score across unfamiliar games in either seat. Do not identify opponents, special-case
instances, infer seeds or use external information. Work only from the current visible view and earlier
public moves. Python 3.12. Plain source ONLY. Supply a single function, no testing block or top-level statements:
def compare(c, moves, base, evidence):
    # Return (one DISTINCT legal alternative dict or None, bool prefer_alternative, concise dict of facts).
'base' is the current decision from advise. 'evidence' is its evidence dict. The wrapper calls you once every
turn, after the original advise, and plays base unless prefer_alternative is True. Keep the base if uncertain.
A different legal alternative can still help the player evaluate the choice even if not preferred. You may
abstain with (None, False, facts). Never return True without a distinct legal alternative.
Include a compact quantitative comparison of both decisions and your uncertainty in facts, under 420
JSON characters. Use only finite numbers, native JSON types. Do not print. Do not change the inputs.
Existing functions and signals are available in the same namespace. Do not call advise or compare recursively.
Nested helpers and pure stdlib math, itertools, collections, functools imports inside compare are fine.
No I/O, network, processes, introspection, dynamic code, randomness, time or persistent state.
Be deterministic, handle empty history and boundary conditions. Stay well under 2 seconds on one CPU.
Read existing signatures carefully. Aim for 40 to 110 lines of Python."""
DIRECTIONS = {
    "ct-a": "Quantify acceptance and mutual incentive. Search plausible opponent goals with the existing path "
            "helpers. Contrast current advice with a risk-aware counter that earns more when agreed, or acceptance "
            "when the certain gain is valuable. Avoid risking a large reachable gain for a small chip improvement. "
            "Handle both initial offers and later proposals.",
    "ct-b": "Use the revealed preference of previous offers to find Pareto improvements for both sides. "
            "Compute a compact payoff frontier with a concession or downside criterion. Compare an immediate "
            "acceptable offer with the strongest credible alternative, accounting for delay and possible exit.",
    "rhs-a": "Use strictly past prefix prediction to find a short conditional response pattern to my earlier "
             "choices and outcomes. Keep track of incremental predictive performance compared with a neutral "
             "forecaster. Exploit only a credible improvement and preserve strong deterministic forecasts.",
    "rhs-b": "Consider a strategic opponent who adapts to my predictability. Evaluate a small ensemble of "
             "opponent-response or second-order patterns prequentially. Discount weak or unstable evidence. "
             "Show calibration or reliability and respect the role inversion and reliable fast path.",
    "hanabi-a": "Focus on preserving irreplaceable cards while enabling immediate safe plays and sequences. "
                "Estimate possible identities from remaining copies and all clues. Compare discards, useful "
                "hints and risky plays under token scarcity. Price the risk of a lost color or last copy.",
    "hanabi-b": "Model the partner's next decision after each hint including negative information. Choose hints "
                "that unlock safe plays or avert costly discards. Compare with my best immediate contribution. "
                "Account for hand turnover, redundant hints, and endgame tempo.",
}


def profile():
    _, profiles = suite.load_gateway_credentials_checked([SimpleNamespace(model=MODEL)])
    result, = profiles
    url = urlparse(result.base_url)
    assert (url.scheme, url.hostname, result.model) == ("https", "api.galaxywaveai.com", MODEL)
    os.environ["SOCIALEXEC_STREAM"] = "0"
    return result


def template(name):
    if name not in DIRECTIONS:
        raise ValueError(name)
    return work(BASE[name.split("-")[0]])


def inputs(name, repair=False):
    parent = template(name)
    user = (rules(parent.benchmark) + "\nCurrent model-authored program:\n" +
            files_prompt({k:v for k,v in parent.export()["files"].items() if k in (
                "strategy.py", "signals.py", "GUIDE.md")}) + "\nDirection:\n" + DIRECTIONS[name])
    if repair:
        report = read(AUTH / "issues" / (name+".json"))
        assert report["sha256"] == sha256_file(source_path(name))
        reason = report["technical_error"]
        if not re.fullmatch(r"[A-Za-z0-9 ._'():,\-\[\]]{1,240}", reason):
            raise ValueError("Only a short technical error can be included")
        user += ("\nPrevious comparison function:\n" + source_path(name).read_text(encoding="utf-8")
                 + "\nTechnical failure: " + reason + "\nRepair just this technical error. Return the full function.")
    if any(k in user.lower() for k in ("q_truth","b_truth","opponent_goal","deck_seed","env_seed","pair_key",
                                      "ct_b0","r18script","::s","offline_truth","other_roles")) or len(user) > 55000:
        raise ValueError("Request outside the development scope")
    return [dict(role="user", content=user)]


def source_path(label):
    return HERE / "functions" / (label+".txt")


def extract(text):
    raw = re.sub(r"^\x60{3}(?:python|py)?[ \t]*\r?\n", "", text.strip())
    return raw.removesuffix(chr(96)*3).strip() + "\n"


def package(label):
    return attach_comparison(template(label.removesuffix("-fix")),
                             source_path(label).read_bytes().decode("utf-8"))


def materialize(label, stamp):
    row = read(AUTH / "response" / (label+".json"))
    assert stamp == row["stamp"]
    src = extract(row["text"])
    path = source_path(label)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(src.encode())
    assert path.read_bytes() == src.encode()
    try:
        if row["finish"] == "length":
            raise ValueError("Incomplete function")
        ws = package(label)
    except (ValueError, SyntaxError) as exc:
        if not label.endswith("-fix"):
            frozen(AUTH / "issues" / (label+".json"), dict(sha256=sha256_file(path),
                   technical_error="Malformed def compare(c, moves, base, evidence) or syntax error"))
        print(label, type(exc).__name__, flush=True)
        return
    print(label, ws.sha256[:10], len(src.splitlines()), "lines", flush=True)


def author(mode):
    repair = mode == "repair"
    names = [n for n in DIRECTIONS if not repair or (AUTH / "issues" / (n+".json")).exists()]
    if not names:
        return
    prompts = {name + ("-fix" if repair else ""): inputs(name, repair) for name in names}
    stamps = {n:canonical([MODEL, "low", MAX_TOKENS, SYSTEM, msg]) for n,msg in prompts.items()}
    assert MAX_TOKENS == 32768 and CAP == 3 and MAX_CALL == Decimal("0.06")
    if mode == "plan":
        print([(k,len(v[0]["content"]),stamps[k][:10]) for k,v in prompts.items()])
        return
    settings = profile()
    with run_lock(AUTH):
        frozen(HERE / ("author_repair.json" if repair else "author_live.json"),
               dict(model=MODEL, effort="low", limit=str(CAP), prompts=stamps, tokens=MAX_TOKENS,
                    plan=sha256_file(HERE/"PLAN.md"), author=sha256_file(Path(__file__)),
                    wrapper=sha256_file(ROOT/"src/socialrsi/agents/socialexec_compare/compose.py")))
        budget = Meter(AUTH)
        assert not budget.bad and not budget.pending

        def worker(label):
            path = AUTH / "response" / (label+".json")
            stamp = stamps[label]
            if not path.exists():
                if (AUTH / ".pause.request").exists():
                    raise RuntimeError("Operator pause")
                with budget.scope(record_key=label, attempt=1, evaluated_model=MODEL), (
                        suite.ToolChat(settings)) as client:
                    try:
                        with decision_scope(1, 1):
                            out = client(MODEL, SYSTEM, prompts[label], tools=None, reasoning_effort="low",
                                         max_tokens=MAX_TOKENS, _role="evaluated", tag=label)
                        frozen(path, dict(stamp=stamp, text=out.get("text") or "", finish=out.get("finish_reason")))
                    finally:
                        budget.abandon(ACTIVE_REQUEST.get())
            materialize(label, stamp)

        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            list(pool.map(worker, prompts))
        usage, charges = ledger(AUTH)
        assert not budget.bad and not budget.pending and not budget.write_failed
        assert all(any(r["ok"] for r in charges[n]) for n in prompts)
        assert not usage["unsettled"] and not usage["unpriced"]
        frozen(HERE/("usage_repair.json" if repair else "usage_live.json"), usage)
        print(usage)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan","live","repair"), default="plan", nargs="?")
    author(parser.parse_args().mode)
