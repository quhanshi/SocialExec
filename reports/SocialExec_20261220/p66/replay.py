"""Independent native rescoring of the three recorded action streams. No LLM or workspace code."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json

from reports.SocialExec_20261220.p65.diagnose import load_case, replay
from .core import BASE, HERE, P65, RUN, canonical, cases, frozen, read, save_table, table


def collect():
    """One-time extraction of submitted moves only, after all programs have been selected."""
    pairs = {r["pair"]: r for r in table(BASE)}
    assert read(HERE / "summary.json")["criteria_met"]
    text = {}
    for path in sorted((RUN.parent / "socialexec_p63/verified/text").glob("*.json")):
        for record in read(path)["records"]:
            summary, steps = record["game"], record["decisions"]
            key = summary["pair"]
            assert key not in text and summary["arm"] == "A"
            assert summary["batch"] == path.stem == pairs[key]["batch"]
            assert summary["opening"] == pairs[key]["opening"]
            assert summary["termination"] == pairs[key]["text_end"]
            assert summary["score"] == float(pairs[key]["text"])
            assert all(x["arm"] == "A" and x["valid"] and x["decision"] == i
                       for i, x in enumerate(steps, 1))
            text[key] = [json.loads(x["submitted"]) for x in steps]
    assert set(text) == set(pairs)
    frozen(HERE / "text_moves.json", text)
    # These four P65 development rollouts are not included in its 132-row comparison.
    prior = read(P65 / "sealed.json")
    extra = {}
    for case in cases():
        if case["game"] == "hanabi" and case["batch"] == "added":
            doc = load_case(case["task"], "feedback", prior)
            extra[case["pair"]] = [x["report"] for x in doc["details"]]
    assert len(extra) == 4
    frozen(HERE / "hanabi_starting_extra.json", extra)


def starting():
    original = {}
    for line in (P65 / "actions.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["arm"] != "r18":
            original[row["pair"], row["arm"]] = [
                dict(move=m, evidence=e) for m, e in zip(row["moves"], row["evidence"], strict=True)
            ]
    extra = {k: v["reports"] for k, v in read(HERE / "starting_extra.json").items()}
    extra.update(read(HERE / "hanabi_starting_extra.json"))
    out = {}
    for r in table(HERE / "starting.csv"):
        key = r["pair"]
        arm = "initial" if r["game"] == "ct" else "feedback"
        reports = extra[key] if key in extra else original[key, arm]
        assert canonical(reports) == r["trajectory"]
        out[key] = [v["move"] for v in reports]
    assert len(out) == 40
    return out


def actions():
    text = read(HERE / "text_moves.json")
    old = starting()
    pairs = {r["pair"]: r for r in table(BASE)}
    prior = {r["pair"]: r for r in table(HERE / "starting.csv")}
    winners = {r["pair"]: r for r in table(HERE / "pairs.csv")}
    for c in cases():
        key = c["pair"]
        baseline, start, row = pairs[key], prior[key], winners[key]
        assert row["opening"] == c["task"]["opening_sha256"] == baseline["opening"]
        proof = read(HERE / row["proof"])
        assert proof["pair"] == key and proof["sha256"] == row["sha256"]
        yield c, "text", text[key], float(baseline["text"]), baseline["text_end"]
        yield c, start["name"], old[key], float(start["score"]), start["end"]
        yield c, row["name"], [s["report"]["move"] for s in proof["turns"]], float(row["score"]), row["end"]


def rescore(entry):
    case, arm, moves, score, status = entry
    metrics = replay(case["task"], dict(details=moves, score=score, status=status))
    return dict(game=case["game"], batch=case["batch"], pair=case["pair"], arm=arm,
                actions=len(moves), moves_sha256=canonical(moves), score=score, end=status, **metrics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true", help="Extract submitted moves from pre-existing local logs")
    if parser.parse_args().collect:
        collect()
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(rescore, actions()))
    assert len(rows) == len({(r["pair"], r["arm"]) for r in rows}) == 120
    save_table(HERE / "replay.csv", rows)
    print("Native replay:", len(rows), "games,", sum(r["actions"] for r in rows), "decisions verified")


if __name__ == "__main__":
    main()
