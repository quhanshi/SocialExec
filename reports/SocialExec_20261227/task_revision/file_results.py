"""Read-only replay of file-tool replies and public observations, with no model or game calls."""
import ast
from collections import Counter
from contextlib import closing
import csv
from decimal import Decimal
import json
import zlib

from . import audit, evidence, offline, revise
from .revise import FILE_ROOT, HERE, ROOT, TRIAL, dump, gateway, ledger, require, sha

OUT = HERE / "file_trial"


def save(name, rows, *, out=OUT):
    with (out / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def replay(db, name, editor, *, root=FILE_ROOT, out=OUT):
    # Validate every live prompt via the ledger. Ignore private reasoning and never execute code locally.
    responses, usage = [], []
    read = ledger.offline(db)

    def ask(step, messages):
        answer = read(name, step, TRIAL, messages)
        r = db.execute("SELECT finish,model,ni,no,reason,usd,sig FROM req WHERE scenario=? AND turn=? "
                       "AND trial=? AND state='ok'", (name, step, TRIAL)).fetchone()
        require(r["model"] == "deepseek-v4-1-flash-261214" and r["reason"] <= r["no"], "response drift")
        try:
            obj = json.loads(answer) if r["finish"] == "stop" else {}
        except ValueError:
            obj = {}
        obj = obj if type(obj) is dict else {}
        tool = obj.get("tool", "Edit" if "edits" in obj else "Write" if "code" in obj else "")
        usage.append(dict(name=name, step=step, finish=r["finish"], tool=tool,
                          edits=len(obj["edits"]) if type(obj.get("edits")) is list else "",
                          reply_bytes=len(answer.encode()),
                          input_tokens=r["ni"], output_tokens=r["no"], reasoning_tokens=r["reason"],
                          nonreasoning_output=r["no"]-r["reason"], usd=r["usd"],
                          model=r["model"], request_sha=r["sig"], response_sha=sha(answer)))
        responses.append(obj)
        return answer, r["finish"]

    result = editor.revise(ask)
    tag = name.replace("/", "_")
    live = json.loads((root / (tag + ".json")).read_bytes())
    require(dict(result, name=name, original=sha(editor.before)) == live, "replay mismatch")
    for row, log in zip(usage, result["log"], strict=True):
        row.update(error=log.get("error", ""), checked=log.get("selftest", ""),
                   changed=log.get("changed", ""), version=log["version"])
    accepted = result["status"] == "candidate"
    source = result["source"]
    if accepted:
        require(ast.dump(evidence.test(source)) == ast.dump(evidence.test(editor.before)), "changed test")
        (out / "drafts" / (tag + ".py.txt")).write_text(source, encoding="utf8", newline="\n")
        public = [cmd for cmd, log in zip(responses, result["log"], strict=True) if log.get("changed")]
        (out / "drafts" / (tag + ".json")).write_text(
            json.dumps(public, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")
    stats = dict(name=name, status=result["status"], replies=len(usage), first=usage[0]["finish"],
                 first_error=usage[0]["error"], tools=" ".join(x["tool"] or "-" for x in usage),
                 original_sha=sha(editor.before), final_sha=sha(source))
    if accepted:
        # Same final policy, two possible serializations. Byte sizes are not billed tokens.
        stats["changes_bytes"] = sum(len(dump(cmd).encode()) for cmd in public)
        stats["equivalent_full_bytes"] = len(dump({"code": editor.file.source}).encode())
        stats["operations"] = sum(len(cmd.get("edits", [])) for cmd in public)
    for key in ("input_tokens", "output_tokens", "reasoning_tokens", "nonreasoning_output"):
        stats[key] = sum(x[key] for x in usage)
    stats["usd"] = str(sum(Decimal(x["usd"]) for x in usage))
    return stats, usage, source if accepted else None


def changed_methods(name, before, after, *, root=FILE_ROOT):
    """Count visible inputs that ran a changed method. Do not attribute changed moves to it."""
    def methods(source):
        return {n.name: n for n in ast.parse(source).body[0].body if isinstance(n, ast.FunctionDef)}

    a, b = methods(before), methods(after)
    tag = name.replace("/", "_")
    records = json.loads((root / "measured" / (tag + ".json")).read_bytes())["records"]
    module = offline.modules(after)["generated"]
    offset = module[:module.index(after)].count("\n")
    for key in sorted(a.keys() | b.keys()):
        if key in a and key in b and ast.dump(a[key]) == ast.dump(b[key]):
            continue
        kind = "added" if key not in a else "removed" if key not in b else "modified"
        steps = None
        if key in b:
            fn = b[key]
            first = min(fn.lineno + 1, fn.end_lineno) + offset
            last = fn.end_lineno + offset
            steps = sum(any(first <= i <= last for i in item["lines"]) for item in records)
        yield dict(name=name, method=key, change=kind, executed=steps, total=len(records))


def compare(stats, prior, source, rewrite):
    name = stats["name"]
    tag = name.replace("/", "_")
    # Recheck the old input and move hashes. The old frozen directory is read only.
    require((ROOT / "measured" / (tag + "_old.json")).is_file(), "missing original")
    _, original = offline.check(dict(name=name, prior_sha=stats["original_sha"],
                                     assertions=prior["assertions"], status="original"))
    stats.update(observations=len(original), assertions=prior["assertions"])
    if not source:
        return []
    data = (ROOT / "inputs" / (tag + ".z")).read_bytes()
    views = [v for group in json.loads(zlib.decompress(data)) for v, _ in group]
    after = offline.guest(data, source)
    require(after["selftest"] == "ok", "failed original assertions")
    stats["selftest"] = after["selftest"]
    measured = FILE_ROOT / "measured"
    measured.mkdir(exist_ok=True)
    (measured / (tag + ".json")).write_text(dump(after), encoding="utf8")
    details, counts = [], Counter()
    for pre, v, evaluated in zip(original, views, after["records"], strict=True):
        key = name, pre["case"], str(pre["turn"])
        full = rewrite[key]
        require(full["hash"] == pre["hash"] and full["old"] == pre["old"], "observation drift")
        row = dict(name=name, case=pre["case"], turn=pre["turn"], hash=pre["hash"],
                   original=pre["old"], rewrite=full["new"])
        details.append(row)
        if "move" not in evaluated:
            row.update(error=evaluated["error"])
            continue
        old, new = json.loads(pre["old"]), evaluated["move"]
        require(new in v["legal_moves"], "illegal action")
        row.update(candidate=dump(new), changed=int(old != new),
                   different_type=int(old["action_type"] != new["action_type"]),
                   old_fallback=pre["old_fb"], new_fallback=int(bool(evaluated["fallback"])))
        counts["valid"] += 1
        for k in ("changed", "different_type", "old_fallback", "new_fallback"):
            counts[k] += row[k]
        if row["rewrite"]:
            counts["paired_with_rewrite"] += 1
            counts["different_from_rewrite"] += int(json.loads(row["rewrite"]) != new)
        for k, a in (("old", old), ("new", new)):
            row[k+"_kind"] = audit.characterize(v, a)
            row[k+"_known_last"] = int(audit.last_copy(v, a) is not None)
            counts[k+"_known_last"] += row[k+"_known_last"]
            counts[k+"_impossible"] += int(row[k+"_kind"] == "impossible_play")
    stats.update(counts)
    return details


def main():
    OUT.mkdir(exist_ok=True)
    (OUT / "drafts").mkdir(exist_ok=True)
    jobs = list(revise.file_jobs())
    old = {r["name"]: r for r in audit.rows("usage.csv")}
    previous = {(r["name"], r["case"], r["turn"]): r for r in audit.rows("decisions.csv")}
    rows, requests, decisions, coverage = [], [], [], []
    design = revise.file_design(jobs)
    with closing(ledger.open_db(FILE_ROOT, True)) as db:
        require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(design), "design drift")
        before, account = revise.file_prior()
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account drift")
        status = ledger.status(db)
        require(set(status["states"]) <= {"ok", "limit", "denied"}, "unsettled requests")
        for name, program in jobs:
            stats, usage, source = replay(db, name, program)
            prior = old[name]
            require(prior["prior_sha"] == stats["original_sha"], "wrong starting source")
            decisions.extend(compare(stats, prior, source, previous))
            if source:
                coverage.extend(changed_methods(name, program.before, source))
            rows.append(stats)
            requests.extend(usage)
            print(name, stats["status"], stats["replies"], stats.get("valid"), stats.get("changed"), flush=True)
        require(sum(row["observations"] for row in rows) == len(previous) == 2614, "missing observations")
        require(status["states"]["ok"] == len(requests), "extra calls")
        require(sum(Decimal(row["usd"]) for row in requests) == Decimal(status["usd"]), "receipt mismatch")
        require(gateway.nano(status["peak_guard"]) <= revise.CAP, "budget")
        seal = {k:status[k] for k in ("usd", "estimated", "drop", "states", "peak_guard")}
        seal.update(hashes=[r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")],
                    design=sha(dump(design)), prior=str(before))
    save("usage", requests)
    save("summary", rows)
    save("decisions", decisions)
    save("methods", coverage)
    marker = FILE_ROOT / "CLOSED"
    if not marker.exists():
        marker.write_text(dump(seal), encoding="utf8")
    require(marker.read_text(encoding="utf8") == dump(seal), "sealed data changed")
    print("verified", len(requests), "calls", status["usd"], "USD", len(decisions), "observations")


if __name__ == "__main__":
    main()
