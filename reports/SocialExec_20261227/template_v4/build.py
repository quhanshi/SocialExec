"""Generate, review and screen the policy. No hand-written utility or card heuristic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sys
import textwrap

from socialrsi.experiments.socialexec_skill.history import runtime
from reports.SocialExec_20261226.modular import generate as old, run
from reports.SocialExec_20261226.modular.swap import methods
from .study import HERE, GW, SCREEN, NAMES, gateway, ledger, plan, dump, sha, require
from .study import sources, cases, galaxy, protocol, getpin
from .workflow import Contract, assemble

CONTRACT = Contract(old.INTRO, old.BRIEFS["value"], old.BRIEFS["suggest"])


def parse(reply, original, *, review=False):
    items = json.loads(reply)["variants"]
    require(type(items)==list and len(items)==1, "no compatible single submission")
    signature = ("value",) if review else ("value","suggest")
    code = old.method_list(items[0], signature)
    orig = methods(original)
    if review:
        new = assemble(orig["weight"], code, orig["suggest"])
    else:
        new = "class Candidate(Program):\n" + orig["weight"] + "\n" + textwrap.indent(code, "    ")
    after = methods(new)
    require(after["weight"] == orig["weight"] and
            (not review or after["suggest"] == orig["suggest"]), "changed locked method")
    return new


def get_candidate(ask, programs, name, *, previous=None, samples=None):
    revising = previous is not None
    kind = "review" if revising else "port"
    if revising:
        messages = CONTRACT.review(programs["free"], previous, samples)
    else:
        weight = textwrap.dedent(methods(programs["split"])["weight"])
        messages = CONTRACT.translate(programs["free"], weight)
    reply = ask("build/" + kind + "/" + name, 1, 0, messages)
    return parse(reply, previous if revising else programs["split"], review=revising)


def inspect(task, base, code):
    bundle = run.files(task, base, "split", code, test=True)
    bundle["audit_examples.py"] = (HERE/"examples.py").read_bytes()
    with runtime.Workspace(task, files=bundle) as ws:
        checks, observations = ws.run("import probes, audit_examples; print(json.dumps([probes.run(), audit_examples.comparisons()],allow_nan=False))")
        require(len(checks)==4 and set(checks.values())=={"ok"} and len(observations)==17, "test failure")
        return observations


def generate():
    plan.check_images(benchmarks=("hanabi",))
    jobs, base = run.settings()
    old_programs = sources()
    codes, samples, failures = {}, {}, {}
    with galaxy() as meter:
        for name in NAMES:
            parent = None
            for kind in ("port", "review"):
                tag = kind + "/" + name
                try:
                    code = get_candidate(meter.ask, old_programs, name, previous=parent,
                                         samples=samples.get("port/" + name))
                    observations = inspect(jobs[SCREEN[0]].data, base, code)
                except ledger.Halt:
                    raise
                except (ValueError, SyntaxError, KeyError, TypeError, IndexError, RuntimeError) as exc:
                    failures[tag] = type(exc).__name__
                    print("rejected", tag, failures[tag], flush=True)
                    break
                parent = codes[tag] = code
                samples[tag] = observations
                print("accepted", tag, sha(code)[:12], flush=True)
        require(codes, "no valid model programs")
        ledger.pin(meter.db, "build", dict(digests={k:sha(v) for k,v in codes.items()},
                                          rejected=failures, cases=samples))


def accepted(db):
    require(dump(getpin(db, "design"))==dump(protocol()), "protocol drift")
    archive = getpin(db, "build")
    programs, codes = sources(), {}
    for tag, expected in archive["digests"].items():
        kind, name = tag.split("/")
        parent = codes["port/" + name] if kind=="review" else None
        source = get_candidate(ledger.offline(db), programs, name, previous=parent,
                               samples=archive["cases"].get("port/" + name))
        require(sha(source)==expected, "code drift " + tag)
        codes[tag] = source
    return codes


def screen():
    plan.check_images(benchmarks=("hanabi",))
    jobs, base = run.settings()
    with ledger.exclusive(GW), closing(ledger.open_db(GW)) as db:
        codes = accepted(db)
        work = [(k, tag) for k in SCREEN for tag in codes]
        def one(pair):
            k, tag = pair
            try:
                row = run.play(jobs[k], base, "split", codes[tag])
                return dict(score=row["score"], trace=sha(dump(row)))
            except RuntimeError as exc:
                print("unscored", k, tag, type(exc).__name__, flush=True)
                return dict(score=None)
        rows = {t:{} for t in codes}
        with ThreadPoolExecutor(max_workers=5) as pool:
            for (k, tag), result in zip(work, pool.map(one, work), strict=True):
                rows[tag][k] = result
        totals = {t:sum(v["score"] for v in games.values()) for t,games in rows.items()
                  if len(games)==len(SCREEN) and all(v["score"] is not None for v in games.values())}
        require(totals, "no complete programs")
        winner = max(sorted(totals), key=totals.get)
        ledger.pin(db, "screen", dict(rows=rows, totals=totals, winner=winner,
                                      digest=sha(codes[winner])))
        print(totals, "fixed", winner, flush=True)
        (HERE/"selected.py.txt").write_text(codes[winner], encoding="utf8", newline="\n")


def selected(db):
    tag = getpin(db,"screen")
    code = accepted(db)[tag["winner"]]
    require(sha(code) == tag["digest"], "selection drift")
    return code


def preview():
    jobs = cases()
    programs = sources()
    messages = CONTRACT.translate(programs["free"], methods(programs["split"])["weight"])
    size = len(gateway.wire(messages,0).encode())
    require(not any(x in dump(messages) for x in ["H22","H013","iggi","deck_seed","M003"]), "debug leak")
    print(len(jobs), "new conditions", size, "bytes", sha(dump(protocol())), "zero calls")


if __name__=="__main__":
    require(len(sys.argv)==2 and sys.argv[1] in ("preview","generate","screen"), "choose one step")
    {"preview":preview, "generate":generate, "screen":screen}[sys.argv[1]]()
