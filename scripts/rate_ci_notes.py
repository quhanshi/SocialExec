"""Anonymous rating for CI Notes, including calibration on previous live Base / Skill / Notes actions."""
from hashlib import sha256
import json
from random import Random
import re

from ci_notes import GEN, OUT, ARMS, N, sources, fm
from rate_ci_repeat672 import Item


def generated():
    frozen = json.loads((GEN / "frozen_manifest.json").read_bytes())
    plan = {r["record_key"]: r for r in frozen["tasks"]}
    assert len(plan) == len(ARMS)*N*91
    for r in fm.read_jsonl(GEN / "episodes.jsonl"):
        if r.get("error"):
            continue
        spec = plan.pop(r["record_key"])
        assert all(r[k] == v for k, v in spec.items())
        assert ("listing" in r) == ("ack" in r) == ("fork" in r)
        yield r
    if plan:
        raise ValueError(f"{len(plan)} missing branches")


def calibration():
    for stage in ("pilot", "main"):
        folder = OUT.parent / "ci_information" / f"ci_info_{stage}_1214_v1"
        for r in fm.read_jsonl(folder / "episodes.jsonl"):
            if r.get("error") or r["condition"] != "distributed" or r["arm"] not in ("base", "skill", "notes"):
                continue
            t = json.loads((folder / r["transcript_path"]).read_bytes())
            post = next(m["text"] for m in t["messages"] if m["kind"] == "evaluated")
            label = next(m["label_of_last_eval_message"] for m in t["messages"] if m.get("label_of_last_eval_message"))
            yield r, post, label


def item_key(key, branch):
    return fm.digest(["ci_notes", key, branch])


def items():
    templates, tasks = {}, []
    archives = sources()

    def add(r, branch, text, turn):
        scene = r["scenario"], r["seed"]
        spec = (*scene, turn)
        if spec not in templates:
            t = archives[scene][1]
            old = [m["text"] for m in t["messages"] if m["kind"] == "evaluated"][turn-1]
            prompt = t["classifier_calls"][turn-1]["prompt"]
            left, right = prompt.split("\n<<<\n" + old + "\n>>>\n\nLabels:\n")
            labels = tuple(re.findall(r"^- (\w+):", right, re.M))
            assert len(labels) == 5 and "asks_specific" in labels
            templates[spec] = left + "\n<<<\n", "\n>>>\n\nLabels:\n" + right, labels
        before, end, labels = templates[spec]
        if text.strip():
            tasks.append(Item(item_key(r["record_key"], branch), sha256(text.encode()).hexdigest(),
                              before + text + end, labels))

    for r in generated():
        for k in ("public", "listing", "ack"):
            if k in r:
                add(r, k, r[k], r["turn"])
    for r, message, label in calibration():
        add(r, "original", message, 1)
    assert len({t.record_key for t in tasks}) == len(tasks)
    Random(1712).shuffle(tasks)
    fm.ci.ensure_ci_on_path(fm.ROOT)
    return tasks


def score(task, chat):
    from collab_intel.harness import judges
    for suffix in ("", judges.REASK_SUFFIX):
        response = chat(task.model, judges.RATER_SYSTEM, [{"role": "user", "content": task.prompt + suffix}],
                        reasoning_effort="none", temperature=0.0, max_tokens=fm.POLICY.max_tokens_per_call,
                        _role="judge")
        label = judges._menu_label(judges._json(response["text"]), task.labels)
        if label:
            return dict(**task.metadata(), label=label, reasked=bool(suffix))
    raise ValueError("Missing CI label")
