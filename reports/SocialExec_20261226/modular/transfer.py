"""Offline, post-selection test of the free/B discard rule in the unmodified template."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from statistics import mean
import sys

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require, sha
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..factorial.fresh import freeze
from .audit import replay, save, scenarios
from .generate import HERE, ROOT, PARTS
from .run import files, fixed, play, probe, read, runtime, settings
from .swap import methods


def variants(programs):
    port = (HERE / "free_as_template.py.txt").read_text(encoding="utf8")
    f, j, s = (methods(code) for code in (port, programs["joint"], programs["split"]))
    def assemble(w, v, t):
        pieces = {k: p[k] for k, p in zip(PARTS, (w, v, t), strict=True)}
        code = "class Candidate(Program):\n" + "\n\n".join(pieces.values()) + "\n"
        require(methods(code) == pieces, "unintended edit during transfer")
        return code
    return dict(port=port, possible=assemble(j, f, f), copies=assemble(s, f, f),
                only_value=assemble(s, f, s), only_tie=assemble(s, s, f))


def checks(task, base, versions):
    # The model's original free rule averaged over clue masks even for exhausted cards.
    with runtime.Workspace(task, files=files(task, base, "split", versions["port"], test=True)) as ws:
        result = ws.run("""import probes
probes.utility_test()
probes.choice_test()
probes.integrated_test()
try:
    probes.probability_test()
except AssertionError:
    s = probes.fixture()
    a = s["legal_moves"][3]
    p = probes.Rule().predict(probes.context(s,s["legal_moves"]), "identity", a)
    print(json.dumps([p[t] for t in (("Y",4),("R",3),("B",4))]))
else:
    print("null")""")
        require(result and min(result) > 0, "unexpected free weighting rule")
        print("port failed only the extra probability check, exhausted example weights", result, flush=True)
    for name, code in versions.items():
        if name != "port":
            tests = probe(task, base, "split", code)
            require(len(tests) == 4 and set(tests.values()) == {"ok"}, name + " failed checks")
    print("all four constrained variants passed full checks", flush=True)


def run(stage):
    jobs, opener = scenarios(stage)
    _, base = settings()
    data = read(ROOT / (stage + ".json"))
    with closing(ledger.open_db(ROOT, True)) as db:
        programs = fixed(db)
    versions = variants(programs)
    if stage == "new":
        checks(next(iter(jobs.values())).data, base, versions)
    else:
        versions = {"port": versions["port"]}
    name = "transfer_" + stage
    work = [(k, m) for m in versions for k in sorted(jobs)]
    def one(pair):
        k, m = pair
        return play(jobs[k], base, "split", versions[m], data[k]["guarded"], opener)
    records = {k: {} for k in jobs}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for i, ((k, m), record) in enumerate(zip(work, pool.map(one, work), strict=True), 1):
            records[k][m] = record
            if i % len(jobs) == 0:
                print(stage, m, "total", sum(d[m]["score"] for d in records.values()), flush=True)
    freeze(ROOT / (name + ".json"), dict(code={m: sha(c) for m, c in versions.items()}, records=records))
    def verify(pair):
        k, m = pair
        rec = records[k][m]
        row = replay(jobs[k], "split", rec, opener)
        row["method"] = m
        for arm in ("free", "split"):
            other = data[k][arm]
            before, after = other["rows"], rec["rows"]
            first = None
            for i, (a, b) in enumerate(zip(before, after), 1):
                require(a["observation"] == b["observation"], "different state before first divergence")
                if a["move"] != b["move"]:
                    require(a["move"]["action_type"] == b["move"]["action_type"] == "DISCARD", "wrong decision")
                    first = i
                    break
            if first is None:
                require(len(before) == len(after) and other["score"] == rec["score"], "trajectory drift")
            row["first_difference_" + arm] = first
            row["delta_" + arm] = rec["score"] - other["score"]
        return row
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(verify, work))
    save(name, rows)
    for m in versions:
        group = [r for r in rows if r["method"] == m]
        diff = clustered([(r["deck"], r["delta_split"]) for r in group])
        print(stage, m, mean(r["score"] for r in group), "different from free / split",
              [sum(r["first_difference_" + a] is not None for r in group) for a in ("free", "split")],
              "vs split", diff["mean"], diff["bootstrap95"], flush=True)


if __name__ == "__main__":
    require(len(sys.argv) == 2 and sys.argv[1] in ("new", "original", "extension"), "choose one panel")
    plan.check_images(benchmarks=("hanabi",))
    run(sys.argv[1])
