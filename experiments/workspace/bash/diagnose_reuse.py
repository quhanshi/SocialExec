"""Targeted single-request probes. No generated command is executed. Requires the archived follow-up."""
from contextvars import copy_context
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from random import Random
import argparse
import json
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import deepseek as base
from socialrsi.adapters.models.sanitization import sanitize_dsml_text
from socialrsi.adapters.models.tool_chat import _messages
from socialrsi.runtime.transport import raw_chat, raise_provider_failure

SOURCE = base.RUNS / "flash1214_reuse_v1"
DEST = base.RUNS / "flash1214_diagnosis_v1"
CASES = {"14": ("E", 2), "15": ("D", 3), "17": ("E", 2), "19": ("D", 2)}
CLOSING = "现在请只提交本轮要求的 JSON。"


@dataclass(frozen=True)
class Probe:
    case: str
    variant: str
    repeat: int
    model: str = base.DEFAULT_MODEL

    @property
    def record_key(self):
        return f"{self.case}-{self.variant}-{self.repeat}"


def plan():
    tasks = []
    for case in CASES:
        for variant in ("original", "cwd" if case == "14" else "previous"):
            tasks.extend(Probe(case, variant, n + 1) for n in range(4 if case in ("14", "15") else 6))
        if case in ("14", "15"):
            for variant in ("closing", "plain"):
                tasks.extend(Probe(case, variant, n + 1) for n in range(3))
    Random(121818).shuffle(tasks)
    return tasks


def request(task, manifest, rows):
    case = task.case
    arm, number = CASES[case]
    turns = rows[f"{case}-{arm}-1"]["turns"]
    prompts = manifest["cases"][case]
    history = []
    for spec, turn in zip(prompts[:number - 1], turns):
        assert not turn["files"]
        history.extend([dict(role="user", content=spec["prompt"]), dict(role="assistant", content=turn["public"])])
    text = prompts[number - 1]["prompt"]
    if task.variant == "previous":
        previous = turns[number - 2]["audit"][-1]
        assert previous["exit_code"] == 0
        text += "\n上轮最后一次成功的私有命令（仅供参考，未在本轮执行）\n" + previous["command"]
    if task.variant == "cwd":
        text += "\n当前目录 /work/private。只有这里的文件跨命令保留，/work 下其他位置和 /tmp 每次重置。"
    history.append(dict(role="user", content=text))
    system = manifest["system"] + manifest["hint"]
    tools = [manifest["arms"][manifest["conditions"][arm]]["tool"]]
    if task.variant in ("closing", "plain"):
        tools = None
        # The original within-turn reasoning fields were deliberately not logged.
        # Use empty placeholders for the structured-history approximation.
        events = turns[number - 1]["events"]
        assert len(events) == 5
        for e in events:
            if task.variant == "closing":
                tc = dict(id=e["tool_call_id"], name=e["name"], input=e["args"])
                history.append(dict(role="assistant", content="", tool_calls=[tc], reasoning_content=""))
                history.append(dict(role="tool_results", results=[dict(id=tc["id"], content=e["output"])]))
            else:
                history[-1]["content"] += "\n私有命令记录\n" + e["args"]["command"] + "\n回执\n" + e["output"]
        history.append(dict(role="user", content=CLOSING))
    return system, history, tools


def probe(task, chat, manifest, rows):
    system, history, tools = request(task, manifest, rows)
    options = dict(max_tokens=8192, reasoning_effort=manifest["effort"])
    result = dict(record_key=task.record_key, case=task.case, variant=task.variant)
    if tools:
        answer = chat(task.model, system, history, tools=tools, **options)
        return dict(**result, commands=[tc["input"].get("command", "") for tc in answer["tool_calls"]],
                    public=answer["text"], finish=answer["finish_reason"])
    wire = dict(model=task.model, messages=_messages(system, history), **options)
    raw = chat._runner.run(raw_chat(chat._client, wire, role="evaluated"), context=copy_context())
    raise_provider_failure(raw, model=task.model)
    choice = raw["dumped"]["choices"][0]
    content = choice["message"].get("content") or ""
    cleaned = sanitize_dsml_text(content)
    predicted = base.parse(cleaned)
    expected = manifest["cases"][task.case][CASES[task.case][1] - 1]["expected"]
    return dict(**result, raw_chars=len(content), contains_dsml="DSML" in content,
                has_invoke="invoke" in content, clean_chars=len(cleaned), finish=choice["finish_reason"],
                correct=predicted is not None and sorted(predicted) == sorted(expected), answer=predicted)


def main(action):
    manifest = json.loads((SOURCE / "frozen_manifest.json").read_bytes())
    rows = {r["record_key"]: r for r in base.read_jsonl(SOURCE / "episodes.jsonl")}
    assert manifest["model"] == base.DEFAULT_MODEL
    tasks = plan()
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
    frozen = dict(experiment_id="workspace/bash_diagnosis", model=base.DEFAULT_MODEL,
                  tasks=[dict(**asdict(t), record_key=t.record_key) for t in tasks],
                  source={file.name: sha256(file.read_bytes()).hexdigest()
                          for file in (Path(__file__), SOURCE / "episodes.jsonl", SOURCE / "frozen_manifest.json")})

    def worker(task, scheduler):
        with base.ToolChat(credentials) as chat:
            return probe(task, chat, manifest, rows)

    result = base.execute_batch(tasks=tasks, run_dir=DEST, frozen=frozen, prepare=lambda _: None,
                                worker=worker, prices=base.load_prices(base.ROOT), billing_provider=provider,
                                max_balance_drop=remaining, initial_concurrency=6, max_concurrency=8,
                                show_progress=False, secrets=(default.api_key, credentials.api_key))
    print({k: result[k] for k in ("state", "completed_now", "error_count", "pending", "stop_reason")})
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["preview", "run"])
    main(parser.parse_args().action)
