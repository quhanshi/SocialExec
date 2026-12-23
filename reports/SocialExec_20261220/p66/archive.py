"""Collect a shareable receipt per generation and only the final model text and visible reports."""
from __future__ import annotations

from decimal import Decimal
import json

from .core import HERE, RUN, GAMES, canonical, digest, frozen, read, save_table, table, work
from .generate import CAP, spent

TOKEN_FIELDS = ("input_tokens", "output_tokens", "reasoning_tokens", "cached_input_tokens")


def save_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"Existing artifact differs: {path.name}")
    else:
        path.write_bytes(data)


def usage(rows):
    def aggregate(records):
        cost = sum(Decimal(str(r["cost_usd"])) for r in records)
        return dict(calls=len(records), cost_usd=str(cost),
                    **{k: sum(int(r[k]) for r in records) for k in TOKEN_FIELDS})

    partitions = {}
    for field in ("game", "wave"):
        partitions[field] = {
            key: aggregate([r for r in rows if r[field] == key])
            for key in sorted({r[field] for r in rows})
        }
    return dict(total=aggregate(rows), cap_usd=str(CAP), **partitions)


def billing():
    requests = {}
    for path in sorted((RUN / "model").glob("*/requests.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            key = r["record_key"]
            assert key not in requests and r["ok"] and r["status_code"] == 200
            assert r["cost_origin"] == "provider_reported" and Decimal(str(r["cost_usd"])) >= 0
            requests[key] = (path.parent, r)
    rows = []
    for path in sorted((HERE / "prompts").glob("*.json")):
        manifest = read(path)
        for spec in manifest["tasks"]:
            key = spec["record_key"]
            folder, r = requests.pop(key)
            row = read(HERE / "receipts" / (key + ".json"))
            answer = read(folder / "responses" / (key + ".json"))
            assert row["wave"] == path.stem == folder.name
            assert row["model"] == r["model"] == spec["model"]
            assert r["usage"] == row["usage"] == answer["usage"]
            assert row["prompt_sha256"] == digest(manifest["system"] + "\n" + spec["user"])
            assert row["raw_sha256"] == digest(answer["text"])
            assert row["finish_reason"] == answer["finish_reason"]
            save_text(HERE / "raw" / (key + ".txt"), answer["text"])
            rows.append(dict(wave=row["wave"], game=row["game"], record_key=key,
                             model=r["model"], max_tokens=row["max_tokens"], finish_reason=row["finish_reason"],
                             status_code=r["status_code"], latency_s=r["latency_s"],
                             **{k: r["usage"][k] for k in TOKEN_FIELDS},
                             cost_origin=r["cost_origin"], cost_usd=r["cost_usd"]))
    assert not requests and len(rows) == len(list((HERE / "receipts").glob("*.json")))
    result = usage(rows)
    assert Decimal(result["total"]["cost_usd"]) == spent() <= CAP
    save_table(HERE / "ledger.csv", rows)
    frozen(HERE / "usage.json", result)
    print(result["total"])


def starting_records():
    extra = {}
    for record in table(HERE / "starting.csv"):
        if record["source"] != "p66":
            continue
        key = record["pair"]
        raw = read(RUN / "initial" / (canonical(key)[:16] + ".json"))
        reports = [x["report"] for x in raw["details"]]
        outcomes = [x["outcome"] for x in raw["details"]]
        assert key == raw["pair"] and record["trajectory"] == canonical(reports)
        assert sum(x["payoff"] for x in outcomes) == float(record["score"])
        extra[key] = dict(reports=reports, outcomes=outcomes)
    assert len(extra) == 6
    frozen(HERE / "starting_extra.json", extra)


def listings():
    for game in GAMES:
        name = read(HERE / "selected" / (game + ".json"))["lock"]["name"]
        for file, source in work(name).export()["files"].items():
            save_text(HERE / "listings" / name / (file + ".txt"), source)


if __name__ == "__main__":
    billing()
    starting_records()
    listings()
