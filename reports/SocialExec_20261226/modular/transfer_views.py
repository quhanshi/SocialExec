"""Compare discard choices at the *same* pre-action observations from free/B."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from ..factorial.hints import diagnostic
from .audit import save, scenarios
from .run import ROOT, files, fixed, read, runtime, settings
from .transfer import variants

GUEST = """
import strategy as g
import probes

def compare_all(view, example=False):
    actions = tuple(a for a in view["legal_moves"] if a["action_type"] == "DISCARD")
    frame = g._Input(g.Request("discard", view, actions), view, view["round"], (), {"identity": ()}, None, actions)
    choices = {"free": free_program.Candidate().choose(g.context(view, actions), actions)["card_index"]}
    for name, rule in rules.items():
        report = g._evaluate(rule, frame, (g.QUESTION,), len(actions))
        ranked_rows = g.ranked(report["rows"], "identity")
        pick = report["suggestion"]
        assert any(row["rank"] == 1 and row["action"] == pick for row in ranked_rows)
        choices[name] = pick["card_index"]
        if example:
            choices[name + "_values"] = [row["values"]["identity"] for row in ranked_rows]
    return choices

def pair():
    view = probes.fixture()
    view["legal_moves"] = view["legal_moves"][:2]
    # White 2 and yellow 2, neither can be played. Partner has another white 2.
    view["own_card_knowledge"][:2] = [
        dict(color=c, rank=1, plausible_colors=[c], plausible_ranks=[1]) for c in "WY"]
    return compare_all(view, True)
"""


def main():
    plan.check_images(benchmarks=("hanabi",))
    jobs, opener = scenarios("new")
    _, base = settings()
    with closing(ledger.open_db(ROOT, True)) as db:
        programs = fixed(db)
    data = read(ROOT / "new.json")
    candidates = dict(**variants(programs), split=programs["split"])

    def replay(k):
        job = jobs[k]
        package = files(job.data, base, "split", candidates["port"], test=True)
        init = [GUEST, "rules = {}"]
        for name, source in dict(free=programs["free"], **candidates).items():
            module = name + "_program"
            package[module + ".py"] = files(job.data, base, name, source)["candidate.py"]
            init.append("import " + module)
            if name != "free":
                init.append(f"rules[{name!r}] = g.bind({module}.Candidate, g.QUESTION)")
        rows = []
        with runtime.Workspace(job.data, files=package) as ws:
            example = ws.run("\n".join(init + ["print(json.dumps(pair()))"]))
            if k == min(jobs):
                print("example", example, flush=True)
            def record(view, move, revealed):
                # The revealed card is deliberately not sent to the guest.
                obs = dump(view)
                picks = ws.run(f"print(json.dumps(compare_all(json.loads({obs!r}))))")
                require(picks["free"] == move["card_index"], "original decision changed")
                rows.append(dict(id=k, turn=view["round"], observation=sha(obs), **picks))
            ref = diagnostic(job, "free", data[k]["free"], discard=record, opening=opener)
            require(len(rows) == ref["discards"], "missing comparisons")
        return rows

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = [row for batch in pool.map(replay, sorted(jobs)) for row in batch]
    save("transfer_views", rows)
    for name in candidates:
        print(name, len(rows), "changed vs free / split",
              [sum(r[arm] != r[name] for r in rows) for arm in ("free", "split")])


if __name__ == "__main__":
    main()
