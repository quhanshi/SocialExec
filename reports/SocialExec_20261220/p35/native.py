"""Verify a completed P35 batch from native actions. No generated programs or model calls."""
from __future__ import annotations

import argparse

from reports.SocialExec_20261220.p34.native import verify_trace as replay_actions
from reports.SocialExec_20261220.p35.run import (
    ALIAS, ARM, MAX_REQUESTS, STEPS, check, controls, labels, p, read, run_dir, sha256_file,
)


def verify_window(root, task, row, manifest):
    key = task["record_key"]
    check(all(row[k] == v for k, v in task.items()), "task drift")
    check(row["trace"] == "transcripts/" + p._digest(key)[:20] + ".json", "transcript path")
    path = (root / row["trace"]).resolve()
    trace = read(path)
    check(all(trace[k] == v for k, v in row.items()), "episode mismatch")
    turns = trace["turns"]
    check(1 <= len(turns) == row["decisions"] <= STEPS, "length")
    check(p._digest(turns[0]["first"]) == manifest["extra"]["opening_hashes"][key], "opening drift")
    check(row["parse_failed"] == (turns[-1]["outcome"] is None)
          and (not row["parse_failed"] or row["window_payoff"] is None), "invalid outcome")
    for k in ("model_calls", "tool_calls", "input_tokens", "output_tokens", "reasoning_tokens"):
        check(sum(t["budget"][k] for t in turns) == row[k], f"{k} mismatch")
    for i, turn in enumerate(turns):
        check(turn["turn_idx"] == 13+i and not turn["audit"].get("program_submitted"), "turn")
        check(turn["budget"]["model_calls"] <= manifest["budget"]["max_model_calls_per_turn"] and
              turn["budget"]["tool_calls"] <= manifest["budget"]["max_tool_calls_per_turn"], "budget")
    # Give the shared P34 verifier the absolute P35 transcript path for its checksum.
    return replay_actions({**row, "trace": str(path)}, turns, manifest)


def verify(batch):
    root = run_dir(batch)
    manifest = read(root / "frozen_manifest.json")
    check(manifest == read(root / "preview_manifest.json") and
          read(root / "progress.json")["state"] == "completed", "batch incomplete or drifted")
    extra = manifest["extra"]
    cases = labels(extra["seed"])
    old, refs = controls(cases)
    check(extra["batch"] == batch and extra["archived_controls"] == refs and
          extra["cases"] == {k: old["extra"]["cases"][k] for k in cases}, "unpaired cases")
    tasks = {t["record_key"]: t for t in manifest["tasks"]}
    rows = list(p.read_jsonl(root / "episodes.jsonl"))
    check(len(tasks) == len(rows) == 2 and set(tasks) == {r["record_key"] for r in rows} and
          set(cases) == {r["case"] for r in rows} and
          all(r["arm"] == ARM and r["arm_alias"] == ALIAS for r in rows), "coverage")
    requests = list(p.read_jsonl(root / "requests.jsonl"))
    check(sum(r["model_calls"] for r in rows) <= len(requests) <= MAX_REQUESTS and
          all(q["record_key"] in tasks for q in requests), "request journal")
    result = [verify_window(root, tasks[row["record_key"]], row, manifest) for row in rows]
    p.save_snapshot(root / "verified.json",
                    dict(manifest_sha256=sha256_file(root / "frozen_manifest.json"), runs=result))
    print(batch, len(result), "windows,", sum(x["n"] for x in result), "native turns verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    verify(parser.parse_args().batch)


if __name__ == "__main__":
    main()
