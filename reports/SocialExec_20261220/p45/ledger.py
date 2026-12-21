"""Reconcile physical requests against all four audited P43–45 runs. Do not pool performance."""
from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p43 import run as pilot
from .run import HERE, RUN, check, original, p, read, window


def main():
    rows, seen = [], set()
    runs = [("P43", h, pilot.folder(h), pilot.HERE / h) for h in ("b32", "d06")]
    runs += [("P44", "d06", original.RUN, original.HERE), ("P45", "d06", RUN, HERE)]
    for study, case, root, dest in runs:
        frozen = read(root / "verified.json")
        for key, file in (("manifest", "frozen_manifest.json"), ("requests", "requests.jsonl"),
                          ("episodes", "episodes.jsonl")):
            check(frozen[key + "_sha256"] == window.sha(root / file), "verified inputs changed")
        m = read(root / "frozen_manifest.json")
        progress = read(root / "progress.json")
        usage = progress["usage"]
        summary = read(dest / "summary.json")
        if study == "P43":
            stats = summary["total"]
            check(summary["manifest"] == frozen["manifest_sha256"], "P43 manifest mismatch")
            calls, valid, decisions = stats["model_calls"], stats["valid"], stats["decisions"]
        else:
            stats = summary["totals"]
            check(summary["verified"] == frozen, "display manifest mismatch")
            calls, valid, decisions = stats["n"], stats["valid"], stats["n"]
        physical = list(p.read_jsonl(root / "requests.jsonl"))
        ids = {x["request_id"] for x in physical}
        check(len(physical) == len(ids) == calls == usage["requests"] == usage["cache_reported_requests"]
              and not ids.intersection(seen) and all(q["ok"] and q["model"] == m["model"] for q in physical)
              and progress["state"] == "completed" and not progress["retries"], "coverage")
        seen.update(ids)
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens"):
            field = "cached" if key == "cached_input_tokens" else key
            check(sum(x["usage"][key] for x in physical) == usage[key] == stats[field], key)
        check(stats["cached"] + stats["uncached"] == stats["input_tokens"]
              and stats["tokens"] == stats["input_tokens"] + stats["output_tokens"], "token identities")
        rows.append(dict(study=study, case=case, mode="workspace" if study == "P43" else "fixed",
                         decisions=decisions, valid=valid, model_calls=calls, unpriced=usage["unpriced_requests"],
                         **{k: stats[k] for k in ("tokens", "input_tokens", "cached", "uncached",
                                                  "output_tokens", "reasoning_tokens")},
                         manifest_sha256=frozen["manifest_sha256"]))
    csv_report(HERE / "series.csv", rows)
    print(len(seen), "unique calls,", sum(r["tokens"] for r in rows), "tokens")


if __name__ == "__main__":
    main()
