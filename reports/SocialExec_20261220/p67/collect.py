"""Publish scores and native actions, with a bounded and credential-free cost ledger."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal
import json

from reports.SocialExec_20261220.p66.core import save_table
from socialrsi.runtime.storage import read_jsonl
from .design import HERE, MODEL, WAVES, canonical, design, frozen, read, sha256_file
from .local import POLICIES, path_for
from .meter import CAP, MAX_CALL, charge
from .text import TEXT, PREVIEW, policy_hashes
from .world import history


def checked(task, episode, arm):
    assert episode["opening"] == task["opening_sha256"]
    assert episode["pair"] == task["pair_key"] and episode["arm"] == arm
    assert episode["moves_sha256"] == canonical(episode["moves"])
    assert len(episode["moves"]) == len(episode["info"])
    assert isinstance(episode["score"], (int, float)) and episode["end"]
    if task["benchmark"] == "rhs":
        assert len(episode["moves"]) == 50
        assert sum(x["payoff"] for x in episode["info"]) == episode["score"]
    return episode


def subset(rows):
    return dict(requests=len(rows), successful=sum(r["ok"] for r in rows),
                usd=str(sum((Decimal(r["billed_usd"]) for r in rows), Decimal(0))),
                recorded_usd=str(sum((Decimal(r["accounted_usd"]) for r in rows), Decimal(0))),
                **{k: sum(r[k] or 0 for r in rows) for k in ("input_tokens", "output_tokens", "reasoning_tokens",
                                                             "cached_input_tokens")})


def account(cases):
    registered = {r["task"]["record_key"]: r for r in cases if r["wave"]}
    cost = []
    receipts = list(read_jsonl(TEXT / "requests.jsonl"))
    admissions = list(read_jsonl(TEXT / "admissions.jsonl"))
    starts = Counter((x["attempt_id"], x["key"], x["turn"]) for x in admissions)
    assert all(Decimal(a["reserved"]) == MAX_CALL and a["key"] in registered for a in admissions)
    for i, raw in enumerate(receipts, 1):
        key = raw["record_key"]
        entry = registered[key]
        request = (raw["attempt_id"], key, raw["turn_idx"])
        assert starts[request] > 0
        starts[request] -= 1
        assert raw["model"] == MODEL and raw["role"] == "evaluated"
        assert charge(raw) <= MAX_CALL
        assert not raw["ok"] or raw["cost_origin"] == "provider_reported"
        t = entry["task"]
        cost.append(dict(sequence=i, wave=entry["wave"], game=t["benchmark"], pair=t["pair_key"],
                         turn=raw["turn_idx"], model=raw["model"], status=raw["status_code"], ok=raw["ok"],
                         latency_s=raw["latency_s"], origin=raw["cost_origin"], **raw["usage"],
                         billed_usd=str(raw["cost_usd"] if raw["cost_origin"] == "provider_reported" else 0),
                         accounted_usd=str(charge(raw))))
    pending = sum(starts.values())
    total = subset(cost)
    total.update(cap_usd=str(CAP), unclosed_attempts=pending, admitted=len(admissions),
                 budget_used_usd=str(Decimal(total["recorded_usd"]) + pending * MAX_CALL))
    assert Decimal(total["budget_used_usd"]) <= CAP
    result = dict(total=total, by_game={}, by_wave={})
    for k in ("wave", "game"):
        for group in sorted({x[k] for x in cost}):
            result["by_" + k][group] = subset([x for x in cost if x[k] == group])
    return cost, result


def load_text(cases, final):
    preview = read(PREVIEW)
    if final:
        assert preview["hashes"] == policy_hashes()
    table, meter = account(cases)
    count = Counter(x["pair"] for x in table if x["ok"])
    episodes, flags = [], []
    decisions = {}
    for w, (n, minimum) in WAVES.items():
        path = TEXT / "batches" / (w + ".json")
        decisions[w] = read(path) if path.is_file() else dict(status="not_finished")
        if decisions[w]["status"] == "skipped_cost":
            assert Decimal(decisions[w]["available_usd"]) < Decimal(minimum)
    if final:
        assert all(x["status"] in ("complete", "skipped_cost") for x in decisions.values()) or (
            CAP - Decimal(meter["total"]["budget_used_usd"]) < MAX_CALL
        )
    for case in cases:
        wave = case["wave"]
        if not wave:
            continue
        task = case["task"]
        key = task["pair_key"]
        filename = canonical(key)[:20]
        path = TEXT / "finished" / (filename + ".json")
        row = dict(pair=key, wave=wave, game=task["benchmark"], successful_requests=count[key])
        if not path.exists():
            if final:
                assert decisions[wave]["status"] != "complete"
            row.update(status=decisions[wave]["status"])
        else:
            text = read(path)
            assert text["pair"] == key and text["wave"] == wave
            if final:
                assert count[key] == text["calls"] == len(text["prompts"])
                for i, stamp in enumerate(text["prompts"], 1):
                    memo = read(TEXT / "memo" / filename / f"{i:04d}.json")
                    assert memo["stamp"] == stamp
            assert next(iter(text["prompts"]), None) == preview["openings"][key]
            row.update(status="valid" if text["valid"] else "invalid", model_calls=text["calls"],
                       repairs=text["repairs"], prompts_sha256=canonical(text["prompts"]))
            if text["valid"]:
                episodes.append(checked(task, text["episode"], "text"))
        flags.append(row)
    meter["waves"] = decisions
    if final:
        for w, (n, minimum) in WAVES.items():
            if decisions[w]["status"] == "complete":
                subset_flags = [r for r in flags if r["wave"] == w]
                assert len(subset_flags) == n == decisions[w]["scheduled"]
                assert sum(r["status"] == "valid" for r in subset_flags) == decisions[w]["valid"]
        save_table(HERE / "ledger.csv", table)
        save_table(HERE / "coverage.csv", flags)
        frozen(HERE / "usage.json", meter)
    return episodes, flags, meter


def collect(final=False):
    cases = design()["local_rows"] + history()
    raw = read(HERE / "archive.json")
    ledger = {r["pair"]: r for r in raw["episodes"]}
    assert len(ledger) == 45
    paid, flags, meter = load_text(cases, final)
    ledger.update({r["pair"]: r for r in paid})
    lock = canonical(read(HERE / "local_lock.json"))
    combined, state = [], Counter()
    for c in cases:
        t = c["task"]
        game, key = t["benchmark"], t["pair_key"]
        for a in (POLICIES if c["panel"] == "new" else ("p66",)):
            path = path_for(t, a)
            if not path.exists() and not final:
                continue
            row = checked(t, read(path), a)
            assert row["signature"] == lock
            combined.append(row)
            state[game, a] += 1
        if key in ledger:
            arm = "text" if c["panel"] == "new" else "archive"
            combined.append(checked(t, ledger[key], arm))
            state[game, arm] += 1
    assert len(combined) == len({(r["pair"], r["arm"]) for r in combined})
    if final:
        assert len(combined) == 360 * 3 + 2 * 45 + len(paid)
        path = HERE / "episodes.jsonl"
        binary = "".join(json.dumps(x, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n"
                         for x in combined).encode()
        if path.exists():
            assert path.read_bytes() == binary
        else:
            path.write_bytes(binary)
        frozen(HERE / "export.json", dict(size=len(combined), decisions=sum(len(r["moves"]) for r in combined),
                                          files={n: sha256_file(HERE / n) for n in
                                          ("episodes.jsonl", "coverage.csv", "ledger.csv", "usage.json",
                                           "archive.json", "design.json", "preflight.json", "local_lock.json",
                                           "exposure.json", "holdout.json")}))
    print("Records", dict(state), "coverage", dict(Counter(r["status"] for r in flags)),
          "expense", meter["total"]["budget_used_usd"])
    return combined, cases


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--final", action="store_true")
    collect(cli.parse_args().final)
