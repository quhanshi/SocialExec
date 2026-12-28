"""Recheck rounding at ties on free/B's observed decisions without revealing the action."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import textwrap

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from ..factorial.hints import diagnostic
from .audit import save, scenarios
from .run import files, fixed, read, runtime, settings, ROOT
from .swap import methods
from .transfer import variants

# In the template, only the tie-breaking function is replaced. No original choose().
SUGGEST = '''def suggest(self, c, rows):
    best = [r for r in rows if r["rank"] == 1]
    if len(best) == 1:
        return best[0]["action"]

    def mean_before_rounding_weights(row):
        action = row["action"]
        k = c.view["own_card_knowledge"][action["card_index"]]
        colors = [k["color"]] if k.get("color") is not None else (k.get("plausible_colors") or sorted(c.view["fireworks"]))
        ranks = [k["rank"]] if k.get("rank") is not None else (k.get("plausible_ranks") or range(5))
        total, n = 0.0, 0
        for col in colors:
            for rank in ranks:
                total += self.value(c, "identity", action, (col, rank))
                n += 1
        return total / n

    return max(best, key=mean_before_rounding_weights)["action"]'''

GUEST = """import strategy as g
def compare(view):
    opts = tuple(a for a in view["legal_moves"] if a["action_type"] == "DISCARD")
    frame = g._Input(g.Request("discard", view, opts), view, view["round"], (), {"identity": ()}, None, opts)
    result = g._evaluate(g.Rule, frame, (g.QUESTION,), len(opts))
    rows = g.ranked(result["rows"], "identity")
    chosen = result["suggestion"]
    top = [r for r in rows if r["rank"] == 1]
    assert any(row["action"] == chosen for row in top)
    return [top[0]["action"]["card_index"], chosen["card_index"], len(top), top[0]["values"]["identity"]]
print("true")"""


def aligned(port):
    original = methods(port)
    source = port.replace(original["suggest"], textwrap.indent(SUGGEST, "    "))
    require(methods(source) == dict(original, suggest=textwrap.indent(SUGGEST, "    ")), "other edits")
    return source


def main():
    plan.check_images(benchmarks=("hanabi",))
    _, base = settings()
    with closing(ledger.open_db(ROOT, True)) as db:
        port = variants(fixed(db))["port"]
    source = aligned(port)
    all_rows = []
    for stage in ("new", "original", "extension"):
        jobs, opener = scenarios(stage)
        original = read(ROOT / (stage + ".json"))

        def one(k):
            job = jobs[k]
            rows = []
            with runtime.Workspace(job.data, files=files(job.data, base, "split", source)) as ws:
                require(ws.run(GUEST), "init")
                def record(view, move, revealed):
                    before = dump(view)
                    first, pick, tied, value = ws.run(f"print(json.dumps(compare(json.loads({before!r}))))")
                    rows.append(dict(stage=stage, id=k, turn=view["round"], observation=sha(before),
                                     free=move["card_index"], port=first, aligned=pick, top_count=tied, utility=value))
                ref = diagnostic(job, "free", original[k]["free"], discard=record, opening=opener)
                require(len(rows) == ref["discards"], "missing decision")
            return rows

        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = [row for batch in pool.map(one, sorted(jobs)) for row in batch]
        all_rows.extend(rows)
        print(stage, len(rows), "ties", sum(r["top_count"] > 1 for r in rows),
              "different before / after", [sum(r[k] != r["free"] for r in rows) for k in ("port","aligned")],
              flush=True)
    save("transfer_ties", all_rows)


if __name__ == "__main__":
    main()
