"""One narrow extension per domain. Only 'live' contacts a model."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from reports.SocialExec_20261220.p65.design import files_prompt, rules
from reports.SocialExec_20261220.p66.core import work
from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72.author import BASE, SYSTEM, extract, profile
from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock

HERE = Path(__file__).resolve().parent
RUN = d.ROOT / "runs/socialexec_p77"
PROMPT = {
    "ct": """Improve the ORIGINAL counterproposal, not a different policy. If base is not 'propose' or no
opponent proposal exists yet, return (None, False, {}). The current strategy may give away an extra chip by
preferring a generous concession even when both allocations would make an acceptable deal. Consider ONLY
retaining ONE extra chip: add exactly 1 to exactly one component of base['offer'] where available. Do not
change any other component. Use the existing signals and _required_gain to compute utilities under the
opponent's inferred goal. Verify improvement of our utility, and preserve credible acceptance given plausible
goals and prior revealed preferences. Avoid a gratuitous risk of rejection for a small gain. A likely goal is
a hypothesis. Give evidence including the two own gains, two opponent gains, required gain, and any uncertainty.
Use an affordable check with sensible generalization. If no such improvement, abstain.""",
    "hanabi": """Only modify DISCARD into a different legal DISCARD. Otherwise return (None, False, {}).
The existing strategy values slots locally and may discard a live last copy. Find a provably safer discard
when there is one. Account for other copies still present, fireworks, discard pile, partner visibility,
deductions from the other slots and clues. The candidate must have NO possible live last copy in any
hand consistent with public information. A visible partner copy still exists. A live last copy is the only
remaining copy of a still-needed rank that has not already been built. Prefer cards already obsolete.
Do not replace a safe discard with a more dangerous or more useful card. Abstain if uncertain.
Return concise checkable evidence for both slots. Account for the difference between public remaining
copies and copies in my unknown hand plus deck. Do not consult hidden cards.""",
}


def source(game):
    if game not in PROMPT:
        raise ValueError(game)
    return HERE/"functions"/(game+".txt")


def template(game):
    return attach_comparison(work(BASE[game]),source(game).read_bytes().decode())


def message(game):
    files = work(BASE[game]).export()["files"]
    program = files_prompt({k:v for k,v in files.items() if k in ("strategy.py","signals.py","GUIDE.md")})
    msg = "\n".join((rules(game),program,PROMPT[game]))
    if any(x in msg.lower() for x in ("::s","b_truth","q_truth","ct_b0","hanabi_d","deck_seed","env_seed",
                                      "r18","other_roles","pair_key")):
        raise ValueError("Author must receive game-independent development inputs only")
    return [dict(role="user",content=msg)]


def author(live):
    messages = {g:message(g) for g in PROMPT}
    stamps = {g:d.canonical([d.MODEL,d.MAX_TOKENS,"low",SYSTEM,m]) for g,m in messages.items()}
    if not live:
        print(stamps)
        return
    assert d.CAP==3 and d.MAX_TOKENS==32768
    auth = RUN/"author"
    client_profile = profile()
    with run_lock(auth):
        meter = Meter(auth)
        assert not meter.bad and not meter.pending
        d.frozen(HERE/"author.json",dict(prompts=stamps,source=d.sha256_file(Path(__file__)),
                                        plan=d.sha256_file(HERE/"PLAN.md"),model=d.MODEL))

        def worker(g):
            memo = auth/"response"/(g+".json")
            if not memo.exists():
                if (auth/".pause.request").exists():
                    raise RuntimeError("Paused")
                with meter.scope(record_key=g,attempt=1,evaluated_model=d.MODEL), (
                        d.suite.ToolChat(client_profile)) as client:
                    try:
                        with decision_scope(1,1):
                            msg = client(d.MODEL,SYSTEM,messages[g],tools=None,reasoning_effort="low",
                                         max_tokens=d.MAX_TOKENS,_role="evaluated",tag=g)
                        d.frozen(memo,dict(stamp=stamps[g],text=msg.get("text") or "",finish=msg.get("finish_reason")))
                    finally:
                        meter.abandon(ACTIVE_REQUEST.get())
            saved = d.read(memo)
            assert saved["stamp"]==stamps[g]
            f = source(g)
            data = extract(saved["text"]).encode()
            f.parent.mkdir(parents=True,exist_ok=True)
            if not f.exists():
                f.write_bytes(data)
            assert f.read_bytes()==data
            try:
                version = template(g).sha256 if saved["finish"] != "length" else None
            except (ValueError,SyntaxError):
                version = None
            print(g,len(data),version,flush=True)
            return dict(source=d.sha256_file(f),workspace=version)

        with ThreadPoolExecutor(2) as pool:
            versions = dict(zip(messages,pool.map(worker,messages),strict=True))
        usage,receipts = ledger(auth)
        assert all(any(t["ok"] for t in receipts[g]) for g in messages)
        assert not (meter.bad or meter.write_failed or usage["unsettled"] or usage["unpriced"])
        d.frozen(HERE/"versions.json",dict(versions=versions,usage=usage))
        print(usage)


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("plan","live"),nargs="?",default="plan")
    author(parser.parse_args().action=="live")
