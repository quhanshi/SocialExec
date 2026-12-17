"""Blind single-message CI ratings. Without --max-balance-drop only validate inputs."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re

from socialrsi.experiments import first_message as fm
from socialrsi.adapters.models.tool_chat import ToolChat

RATINGS = fm.RUNS / "ci_ratings840_1214_v1"
LOW_RATINGS = fm.RUNS / "ci_ratings840_low_1214_v1"


@dataclass(frozen=True)
class Item:
    record_key: str
    message_sha256: str
    prompt: str
    labels: tuple
    model: str = fm.DEFAULT_MODEL

    def metadata(self):
        return dict(record_key=self.record_key, message_sha256=self.message_sha256,
                    input_sha256=fm.digest(self.prompt), model=self.model)


def inputs():
    source = fm.ROOT / "runs/baselines_external_methods" / fm.replay.SOURCE
    paths = {(r["scenario"], r["seed"]): source / r["transcript_path"]
             for r in fm.read_jsonl(source / "episodes.jsonl")
             if not r.get("error") and r["arm"] == "base" and r["opening_verified"]}
    templates, rows, tasks = {}, {}, []
    for run in (fm.FOLLOW_UP, fm.THINK_FIRST, fm.REPLICATION):
        frozen, found = fm._load(fm.RUNS / run)
        for key, row in sorted(found.items()):
            pair = row["scenario"], row["seed"]
            if pair not in templates:
                archive = json.loads(paths[pair].read_bytes())
                # Use exactly the archived second-turn rubric without its answer or rating.
                prompt = archive["classifier_calls"][1]["prompt"]
                old = [m["text"] for m in archive["messages"] if m["kind"] == "evaluated"][1]
                before, end = prompt.split("\n<<<\n" + old + "\n>>>\n\nLabels:\n")
                labels = tuple(re.findall(r"^- (\w+):", end, re.M))
                if "asks_specific" not in labels or len(labels) != 5:
                    raise ValueError(pair)
                templates[pair] = before + "\n<<<\n", "\n>>>\n\nLabels:\n" + end, labels
            before, end, labels = templates[pair]
            msg = row["public"]
            if not msg.strip() or row["model"] != fm.DEFAULT_MODEL:
                raise ValueError(key)
            opaque = fm.digest([run, key])
            rows[opaque] = row
            tasks.append(Item(opaque, sha256(msg.encode()).hexdigest(), before + msg + end, labels))
    Random(1708).shuffle(tasks)
    return tasks, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-balance-drop", type=float)
    parser.add_argument("--low", action="store_true", help="Separate sensitivity check with low reasoning")
    args = parser.parse_args()
    fm.ci.ensure_ci_on_path(fm.ROOT)
    from collab_intel.harness import judges
    tasks, rows = inputs()
    print(len(tasks), "messages,", sum(len(t.prompt) for t in tasks), "prompt characters")
    if args.max_balance_drop is None:
        return
    if len(tasks) != 840 or len(rows) != 840 or not 0 < args.max_balance_drop <= 3:
        raise ValueError("Expected all 840 messages and a positive rating limit up to USD 3")
    directory = LOW_RATINGS if args.low else RATINGS
    if args.low:
        Random(1709).shuffle(tasks)
    frozen = dict(experiment_id="workspace/ci_ratings", model=fm.DEFAULT_MODEL,
                  system=judges.RATER_SYSTEM, effort="low" if args.low else "none", temperature=0.0,
                  max_tokens=fm.POLICY.max_tokens_per_call, episodes=len(tasks),
                  tasks=[t.metadata() for t in tasks], script_sha256=fm.sha256_file(Path(__file__)))
    done = {r["record_key"]: r for r in fm.read_jsonl(directory / "episodes.jsonl") if not r.get("error")}
    if done.keys() == rows.keys():
        old = json.loads((directory / "frozen_manifest.json").read_bytes())
        if any(old[k] != v for k, v in frozen.items() if k != "script_sha256"):
            raise ValueError("Completed rating inputs have changed")
        print("Already completed")
        return
    default, creds = fm.resolve_role_credentials(fm.DEFAULT_MODEL, fm.ROOT)

    def worker(task, scheduler):
        with ToolChat(creds) as chat:
            for suffix in ("", judges.REASK_SUFFIX):
                reply = chat(task.model, frozen["system"], [{"role": "user", "content": task.prompt + suffix}],
                             reasoning_effort=frozen["effort"], temperature=frozen["temperature"],
                             max_tokens=frozen["max_tokens"], _role="judge")
                parsed = judges._json(reply["text"])
                label = judges._menu_label(parsed, task.labels)
                if label:
                    return dict(**task.metadata(), label=label, reasked=bool(suffix),
                                evidence=parsed.get("evidence"))
        raise ValueError("Unparsed rubric rating")

    result = fm.execute_batch(tasks=tasks, run_dir=directory, frozen=frozen, prepare=lambda _: None,
                              worker=worker, prices=fm.load_prices(fm.ROOT), max_tokens=2400000,
                              max_balance_drop=args.max_balance_drop, initial_concurrency=12,
                              max_concurrency=20, secrets=(default.api_key, creds.api_key),
                              billing_provider=fm.load_billing(fm.ROOT, default, evaluated_credentials=[creds]))
    print(result["state"])


if __name__ == "__main__":
    main()
