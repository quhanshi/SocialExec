"""Probe the first parsing attempt after the two recorded inspections. Never run a generated command."""
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from random import Random
import argparse
import json
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import diagnose_reuse as diag
from diagnose_reuse import base


def request(task, manifest, rows):
    system, history, tools = diag.request(task, manifest, rows)
    original = rows["15-D-1"]["turns"][2]
    for e in original["events"][:2]:
        tc = dict(id=e["tool_call_id"], name=e["name"], input=e["args"])
        history.append(dict(role="assistant", content="", tool_calls=[tc], reasoning_content=""))
        history.append(dict(role="tool_results", results=[dict(id=tc["id"], content=e["output"])]))
    if task.variant == "sample":
        first = manifest["cases"]["15"][2]["view"]["events"][0]["text"]
        history[-1]["results"][0]["content"] += f"\nev[0]['text'].split() = {first.split()!r}"
    return system, history, tools


def main(action):
    manifest = json.loads((diag.SOURCE / "frozen_manifest.json").read_bytes())
    rows = {r["record_key"]: r for r in base.read_jsonl(diag.SOURCE / "episodes.jsonl")}
    assert manifest["model"] == base.DEFAULT_MODEL
    tasks = [diag.Probe("15", variant, n + 1) for variant in ("original", "previous", "sample") for n in range(6)]
    Random(121819).shuffle(tasks)
    for task in tasks:
        request(task, manifest, rows)
    print(len(tasks), "single requests; no execution", flush=True)
    if action == "preview":
        return
    default, credentials = base.resolve_role_credentials(base.DEFAULT_MODEL, base.ROOT)
    provider = base.load_billing(base.ROOT, default, evaluated_credentials=[credentials])
    remaining = float(provider.read().remaining)
    if remaining <= 0:
        raise RuntimeError("No active balance")
    frozen = dict(experiment_id="workspace/bash_split", model=base.DEFAULT_MODEL,
                  tasks=[dict(**asdict(t), record_key=t.record_key) for t in tasks],
                  source={file.name: sha256(file.read_bytes()).hexdigest()
                          for file in (Path(__file__), Path(diag.__file__), diag.SOURCE / "episodes.jsonl",
                                       diag.SOURCE / "frozen_manifest.json")})

    def worker(task, scheduler):
        system, history, tools = request(task, manifest, rows)
        with base.ToolChat(credentials) as chat:
            out = chat(task.model, system, history, tools=tools, max_tokens=8192, reasoning_effort=manifest["effort"])
        return dict(record_key=task.record_key, variant=task.variant, finish=out["finish_reason"],
                    commands=[c["input"].get("command", "") for c in out["tool_calls"]], public=out["text"])

    result = base.execute_batch(tasks=tasks, run_dir=base.RUNS / "flash1214_split_v1", frozen=frozen,
                                prepare=lambda _: None, worker=worker, prices=base.load_prices(base.ROOT),
                                billing_provider=provider, max_balance_drop=remaining, initial_concurrency=6,
                                max_concurrency=8, show_progress=False, secrets=(default.api_key, credentials.api_key))
    print({k: result[k] for k in ("state", "completed_now", "error_count", "pending", "stop_reason")})
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["preview", "run"])
    main(parser.parse_args().action)
