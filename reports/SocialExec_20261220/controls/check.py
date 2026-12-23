"""Local integration check on six P21 positions. No credentials or model transport."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from socialrsi.analysis.social_tom_prefix import summarize
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT
from socialrsi.runtime.storage import append_jsonl_atomic

CASES = Path(__file__).resolve().parents[1] / "p21" / "cases.txt"
ARMS = {"A": [], "DomainTools": ["domain"], "SocialExec": ["bash"], "SocialExec+Domain": ["bash", "domain"]}


def scripted(arm, action):
    initial = True

    def ask(model, system, messages, tools=None, **kwargs):
        nonlocal initial
        requests = []
        if initial:
            initial = False
            assert [t["name"] for t in tools or ()] == ARMS[arm]
            for name in ARMS[arm]:
                args = {} if name == "domain" else {"command": "python -c 'from w import moves; print(len(moves))'"}
                requests.append(dict(name=name, id=name, input=args))
        return dict(tool_calls=requests, text="" if requests else json.dumps(action),
                    finish_reason="tool_calls" if requests else "stop", usage=dict(input_tokens=1, output_tokens=1))
    return ask


def check(root):
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(root), "--cases-file", str(CASES),
                         "--arms", *ARMS, "--docker-concurrency", "1"])
    prefixes, tasks, manifest = p.plan(args)
    assert manifest["docker_image_id"] and set(manifest["domain_tools"]["tools"]) == {"ct", "hanabi", "rhs"}
    p.save_snapshot(root / "frozen_manifest.json", manifest)
    receipts = {}
    for task in tasks:
        label = task.item_payload["case"]
        prefix = prefixes[label]
        # Script the same legal move for all arms. Reference moves never enter tool arguments.
        event = prefix.original["action"]
        action = ({"action": event["outcome"], "offer": event["offer_for_actor"]} if task.benchmark == "ct"
                  else event["move"] if task.benchmark == "hanabi" else event)
        r = p.sample(task, prefix, scripted(task.arm_alias, action), root,
                     BoundedSemaphore(1), docker_image=manifest["docker_image_id"])
        assert r["outcome"] == prefix.original and not r["repair_attempted"]
        assert r["tool_calls"] == len(ARMS[task.arm_alias])
        audit = json.loads((root / r["trace"]).read_bytes())["turns"][0]["audit"]
        if "domain" in ARMS[task.arm_alias]:
            entry, = audit["domain_audit"]
            assert entry["ok"] and entry["result_delivered"]
            assert receipts.setdefault(label, entry["evidence"]) == entry["evidence"]
        if "bash" in ARMS[task.arm_alias]:
            bash, = audit["bash_audit"]
            assert bash["exit_code"] == 0 and int(bash["stdout"]) == len(prefix.history)
        append_jsonl_atomic(root / "episodes.jsonl", r)
    s = summarize(root, root / "summary", CASES)
    assert s["valid"] == 24 and s["all_arms_valid"] == 6 and len(receipts) == 6
    assert s["completed_usage"]["domain_evidence_delivered"] == s["completed_usage"]["bash_calls"] == 12
    print("6 paired positions, 24 scripted decisions, 12 matching domain receipts, 12 guest probes, 0 API calls.")


if __name__ == "__main__":
    with TemporaryDirectory(dir=ROOT / "runs", prefix="offline_controls_") as tmp:
        check(Path(tmp))
