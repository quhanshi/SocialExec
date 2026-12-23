"""Compact inputs for native rescoring. No calls, model text, private code, prompts or hidden states."""
from __future__ import annotations

import json

from reports.SocialExec_20261220.p66.core import table
from .design import ARMS, HERE, canonical, finished, frozen, key, panel, read


def compact(row):
    info = {k: row[k] for k in ("key", "game", "pair", "arm", "opening", "workspace", "score", "end",
                                "parse_failed")}
    turns = []
    for t in row["turns"]:
        event, = [e for e in t["bash"] if e.get("scheduled_check")]
        report = json.loads(event["stdout"])
        assert report["move"] == t["advice"]
        review = {k: v for k, v in t["revision"].items() if k in (
            "status", "reviewed", "shown", "alternative", "examples", "tested", "candidate_sha256",
            "active_sha256", "historical_changes")}
        item = {k: t[k] for k in ("turn", "round", "view", "advice", "action", "effects")}
        item.update(revision=review, report_hash=canonical(report),
                    context_hash=event["input_sha256"]["context.json"], evidence=report["evidence"])
        turns.append(item)
    return dict(**info, turns=turns)


def records():
    archive = read(HERE / "trajectories.json")
    assert archive["seal"] == canonical(read(HERE / "preflight.json"))
    checked = {r["key"]: r for r in table(HERE / "checks.csv")}
    assert set(archive["rows"]) == set(checked)
    for name, record in archive["rows"].items():
        assert record["key"] == name
        assert canonical([t["action"] for t in record["turns"]]) == checked[name]["moves_sha256"]
        assert record["score"] == float(checked[name]["score"]) and record["end"] == checked[name]["end"]
        for t in record["turns"]:
            assert t["report_hash"] == canonical({"move": t["advice"], "evidence": t["evidence"]})
    return archive["rows"]


def main():
    rows = {key(c, a): compact(read(finished(c, a))) for c in panel() for a in ARMS if finished(c, a).exists()}
    assert len(rows) == read(HERE / "usage.json")["episodes"]
    frozen(HERE / "trajectories.json", {"seal": canonical(read(HERE / "preflight.json")), "rows": rows})
    assert records() == rows
    print("Archived", len(rows), "games and", sum(len(r["turns"]) for r in rows.values()), "decisions")


if __name__ == "__main__":
    main()
