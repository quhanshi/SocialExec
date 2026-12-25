"""Scores use complete pairs. Keep non-exposed starts, first exposures and installs distinct."""
from contextlib import closing
import csv
import json
from statistics import mean

from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_loop.plan import dump
from . import batch


def delta(r):
    net = r and r.get("net")
    return net["new"] - net["old"] if net else None


def tests(row):
    turns = row.get("payload", {}).get("turns", [])
    for t in turns:
        for i, a in enumerate(t["attempts"]):
            if "pytest" not in a:
                continue
            test = a["pytest"]
            after = t["attempts"][i+1:]
            used = bool(test.get("ticket") and after and
                        after[-1].get("reply", {}).get("tested") == test["ticket"])
            installed = used and t["edit"] == "install" and t["changed"]
            tracked = used and t["edit"] == "shadow"
            follow = None
            if installed or tracked:
                for future in turns[t["turn"]-1:t["turn"]+7]:
                    if (future["version"], future["backup"]) != (t["version"], t["backup"]):
                        break
                    if tracked and future.get("shadow_prediction", {}).get("version") != test["source_sha256"]:
                        break
                    follow = future["settled"]["shadow" if tracked else "followup"]["all"]
            report = a.get("replay", {})
            full, last = report.get("all", {}), report.get("last8", {})
            yield dict(game=row["game"], case=row["scenario"], arm=row["arm"], turn=t["turn"], trial=i,
                       status=test["status"], draft=test["source_sha256"][:16], first=row["fork"] == [t["turn"], i+1],
                       shown=bool(after and after[0]["saw_replay"]), installed=installed, tracked=tracked,
                       retested=any("pytest" in z for z in after), final_edit=t["edit"],
                       history=full.get("turns"), action_pairs=full.get("action_pairs"),
                       differences=full.get("different"), delta=delta(full), recent_delta=delta(last),
                       forecasts=full.get("forecast_pairs"), old_brier=(full.get("brier") or {}).get("old"),
                       new_brier=(full.get("brier") or {}).get("new"), next_turns=(follow or {}).get("turns"),
                       next_differences=(follow or {}).get("different"), next_delta=delta(follow))


def group(pairs):
    out = dict(pairs=len(pairs), exposed=sum(p["exposed"] for p in pairs))
    for label, subset in (("all", pairs), ("shown", [p for p in pairs if p["exposed"]])):
        valid = [p for p in subset if p["delta"] is not None]
        out[label] = dict(valid=len(valid), failed_pairs=len(subset) - len(valid),
                          wins=sum(p["delta"] > 0 for p in valid), ties=sum(p["delta"] == 0 for p in valid),
                          losses=sum(p["delta"] < 0 for p in valid),
                          **{k: round(mean(p[k] for p in valid), 5) if valid else None for k in ("V", "H", "delta")})
    return out


def summarize(rows):
    pairs, drafts = [], []
    for s in sorted({k[1:] for k in rows}):
        v, h = rows["V"+s], rows["H"+s]
        batch.check_pair(v, h)
        scores = {r["arm"]:r.get("payload", {}).get("score") for r in (v,h)}
        pairs.append(dict(game=v["game"], case=s, exposed=bool(h["fork"]),
                          first_turn=h["fork"][0] if h["fork"] else None, **scores,
                          delta=None if None in scores.values() else scores["H"] - scores["V"]))
        for row in (v, h):
            drafts.extend(tests(row))
    games = {g:group([p for p in pairs if p["game"] == g]) for g in sorted({p["game"] for p in pairs})}
    usage = {}
    for arm in ("V", "H"):
        rows_a = [r for r in drafts if r["arm"] == arm]
        usage[arm] = dict(tests=len(rows_a), authorized_changes=sum(r["installed"] for r in rows_a),
                          tracked=sum(r["tracked"] for r in rows_a),
                          nonempty=sum(bool(r["history"]) for r in rows_a), shown=sum(r["shown"] for r in rows_a),
                          first_adopted=sum(r["first"] and r["installed"] for r in rows_a),
                          changed_moves=sum(bool(r["differences"]) for r in rows_a))
    return dict(games=games, drafts_on_completed_paths=usage), pairs, drafts


def run(root):
    with closing(ledger.open_db(root, True)) as db:
        batch.proof_for(root, db)
        rows = {k:json.loads(v) for k,v in db.execute("SELECT scenario,payload FROM done")}
        report, pairs, drafts = summarize(rows)
        report["tokens"] = dict(db.execute("SELECT 'input',sum(ni) FROM req WHERE state='ok' "
                                           "UNION ALL SELECT 'output',sum(no) FROM req WHERE state='ok'"))
    folder = root / "summary"
    folder.mkdir(exist_ok=True)
    for name, data in (("pairs",pairs), ("drafts",drafts)):
        with (folder/(name+".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            if data:
                w = csv.DictWriter(f, fieldnames=list(data[0]))
                w.writeheader()
                w.writerows(data)
    (folder/"result.json").write_text(dump(report), encoding="utf8")
    return report
