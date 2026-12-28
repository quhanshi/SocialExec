"""Offline receipts and observation replay. No paid route and no real games."""
import ast
import csv
from contextlib import closing
from decimal import Decimal
import json
import zlib

from . import audit, file_results, offline, revise, semantic
from .semantic import ROOT, OUT, BASE, dump, gateway, ledger, require, sha


def step_records(db, job, usage):
    for row in usage:
        obj = {}
        if row["finish"] == "stop":
            raw = db.execute("SELECT answer FROM req WHERE scenario=? AND turn=? AND state='ok'",
                             (job, row["step"])).fetchone()[0]
            require(sha(raw) == row["response_sha"], "response drift")
            try:
                obj = json.loads(raw)
            except ValueError:
                pass
        check = obj.get("check", "") if type(obj) is dict else ""
        row["check"] = check if type(check) is str else dump(check)


def compare(job, source, before, index):
    arm, base = job.split("/", 1)
    label = "pure/C" if base == "control/C" else base
    data = (revise.ROOT / "inputs" / (label.replace("/", "_") + ".z")).read_bytes()
    inputs = [v for episode in json.loads(zlib.decompress(data)) for v, _ in episode]
    previous = [r for r in index if r["name"] == label]
    if base == "control/C":
        diag = json.loads((BASE / "pure_C_counts_check.json").read_bytes())
        require(diag["modified_sha"] == sha(before), "control changed")
        corrected = {x["hash"]:x["one_line"] for x in diag["differences"]}
    else:
        corrected = {}
    measured = offline.guest(data, source)
    require(measured["selftest"] == "ok", "old test failed")
    (ROOT / "measured" / (job.replace("/", "_") + ".json")).write_text(dump(measured), encoding="utf8")
    rows = []
    for view, x, y in zip(inputs, previous, measured["records"], strict=True):
        old = corrected.get(x["hash"], json.loads(x["candidate"]))
        require(old in view["legal_moves"], "stale input")
        row = dict(arm=arm, name=base, case=x["case"], turn=x["turn"], hash=x["hash"], before=dump(old))
        rows.append(row)
        if "move" not in y:
            row.update(error=y["error"])
            continue
        new = y["move"]
        require(new in view["legal_moves"], "illegal output")
        row.update(after=dump(new), changed=int(old!=new), different_type=int(old["action_type"]!=new["action_type"]),
                   fallback=int(bool(y["fallback"])))
        for k, a in (("old",old),("new",new)):
            row[k+"_known_last"] = int(audit.last_copy(view,a) is not None)
            row[k+"_kind"] = audit.characterize(view,a)
    if base == "control/C":
        require(sum(r["hash"] in corrected for r in rows)==55, "control mapping")
    return rows


def field_hits(job, source):
    """Post-hoc trace only. The model never sees which field we audit."""
    lines = [n.lineno for fn in ast.parse(source).body[0].body
             if isinstance(fn, ast.FunctionDef) and fn.name != "selftest" for n in ast.walk(fn)
             if isinstance(n, ast.Constant) and n.value == "rank_copies"]
    module = offline.modules(source)["generated"]
    offset = module[:module.index(source)].count("\n")
    measured = ROOT / "measured" / (job.replace("/", "_") + ".json")
    frames = json.loads(measured.read_bytes())["records"]
    arm, name = job.split("/", 1)
    return dict(arm=arm, name=name, field="rank_copies", lines=" ".join(map(str, lines)),
                executed=sum(any(i + offset in r["lines"] for i in lines) for r in frames),
                observations=len(frames))


def export():
    (ROOT / "measured").mkdir(exist_ok=True)
    (OUT / "drafts").mkdir(exist_ok=True)
    jobs = list(semantic.jobs())
    design = semantic.design(jobs)
    with (BASE / "decisions.csv").open(encoding="utf-8-sig") as f:
        decisions = list(csv.DictReader(f))
    require(len(decisions) == 2614, "missing original observations")
    summaries, requests, cases, coverage, fields = [], [], [], [], []
    with closing(ledger.open_db(ROOT, True)) as db:
        prior, account = semantic.prior()
        require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(design), "design")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account")
        status = ledger.status(db)
        require(set(status["states"]) <= {"ok","limit","denied"}, "unsettled requests")
        for name, program in jobs:
            stats, usage, source = file_results.replay(db, name, program, root=ROOT, out=OUT)
            step_records(db, name, usage)
            requests.extend(usage)
            if stats["status"] != "incomplete":
                source = source or program.before
                rows = compare(name, source, program.before, decisions)
                valid = [r for r in rows if "after" in r]
                stats.update(selftest="ok", observations=len(rows), valid=len(valid))
                for k in ("changed", "different_type", "old_known_last", "new_known_last", "fallback"):
                    stats[k] = sum(r[k] for r in valid)
                for side in ("old","new"):
                    stats[side+"_impossible"] = sum(r[side+"_kind"] == "impossible_play" for r in valid)
                coverage.extend(file_results.changed_methods(name, program.before, source, root=ROOT))
                fields.append(field_hits(name, source))
                cases.extend(rows)
            summaries.append(stats)
            print(name, stats["status"], stats.get("valid"), stats.get("changed"), flush=True)
        require(status["states"]["ok"] == len(requests), "stray requests")
        require(sum(Decimal(r["usd"]) for r in requests) == Decimal(status["usd"]), "receipt mismatch")
        require(gateway.nano(status["peak_guard"]) <= semantic.CAP, "cap")
        seal = {k:status[k] for k in ("states","usd","drop","estimated","peak_guard")}
        seal.update(prior=str(prior), design=sha(dump(design)),
                    hashes=[r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")])
    for key, rows in (("summary",summaries), ("usage",requests), ("decisions",cases), ("methods",coverage),
                      ("fields",fields)):
        file_results.save(key, rows, out=OUT)
    (OUT / "prompt.md").write_text(editor_instructions(jobs[0][1]), encoding="utf8", newline="\n")
    marker = ROOT / "CLOSED"
    if not marker.exists():
        marker.write_text(dump(seal), encoding="utf8")
    require(marker.read_text(encoding="utf8") == dump(seal), "seal drift")
    print(len(requests), status["usd"], len(cases), "observations")


def editor_instructions(program):
    return "# 两组共同的系统指令\n\n" + program.messages(semantic.editor.STEPS)[0]["content"] + "\n"


if __name__ == "__main__":
    export()
