"""Repeat the exact manual K1-K4 advice condition. Only --live can send requests."""
import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from reports.SocialExec_20261220.p27.manual import build
from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_tom_suite import load_gateway_credentials_checked
from socialrsi.runtime.accounting import decision_scope, load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch, frozen_with_transport
from socialrsi.runtime.storage import save_snapshot, read_jsonl

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_manual_p28"
MODEL, EFFORT, CAP = "deepseek-v4.1-flash-1214", "low", 6144
LIMITS = dict(max_tokens=180000, max_balance_drop="0.25")
KEYS = ("K1", "K2", "K3", "K4")


def read(path):
    return json.loads(path.read_bytes())


def check(value, message):
    if not value:
        raise ValueError(message)


@dataclass(frozen=True)
class Task:
    record_key: str
    case: str
    repeat: int
    arm: str = "manual_advice"
    model: str = MODEL
    reasoning_effort: str = EFFORT


def plan():
    manual = build.HERE
    html = (manual / "index.html").read_text(encoding="utf8")
    cards = json.loads(html.split("const data=", 1)[1].split(";\nconst modes", 1)[0])
    docs = [re.findall(r"\x60{3}text\n(.*?)\n\x60{3}", (manual / name).read_text(encoding="utf8"), re.S)
            for name in ("QUESTIONS.md", "FOLLOWUP.md")]
    prompts = {}
    for i, key in enumerate(KEYS):
        c = build.build(key)
        pair = [c["prompts"][3], c["follow"]]
        check(cards[i] == c and pair == [d[i] for d in docs], f"manual drift {key}")
        check("Round 11 is now over" not in pair[0] and "Round 11: you=" not in pair[0]
              and f" action={c['recommendation']}" in pair[0], "condition mismatch")
        prompts[key] = pair
    tasks = [Task(f"{k}-r{r+1}", k, r+1) for r in range(5) for k in KEYS[r%4:]+KEYS[:r%4]]
    files = [HERE/"PLAN.md", HERE/"run.py", manual/"build.py", manual/"index.html", manual/"QUESTIONS.md",
             manual/"FOLLOWUP.md", ROOT/"src/socialrsi/adapters/models/tool_chat.py",
             ROOT/"src/socialrsi/runtime/transport.py"]
    m = frozen_with_transport(dict(experiment_id="socialexec_manual_p28", model=MODEL, effort=EFFORT,
        max_tokens_per_call=CAP, limits=LIMITS, tasks=[asdict(t) for t in tasks], prompts=prompts,
        hashes={f.relative_to(ROOT).as_posix():sha256_file(f) for f in files}))
    return tasks, m


def exchange(task, pair, chat, root):
    history, steps = [], []
    for n, prompt in enumerate(pair, 1):
        history.append(dict(role="user", content=prompt))
        path = root / "transcripts" / f"{task.record_key}-{n}.json"
        if path.exists():
            step = read(path)
            check(step["history"] == history and step["task"] == asdict(task), "resume mismatch")
        else:
            with decision_scope(n, 11):
                response = chat(task.model, "", list(history), reasoning_effort=task.reasoning_effort,
                                max_tokens=CAP)
            step = dict(task=asdict(task), history=list(history), text=response["text"],
                        finish=response["finish_reason"], usage=response["usage"],
                        diagnostics=response.get("text_diagnostics"))
            save_snapshot(path, step)
        history.append(dict(role="assistant", content=step["text"]))
        steps.append(path.relative_to(root).as_posix())
    return dict(**asdict(task), traces=steps)


def preview(tasks, m):
    with TemporaryDirectory() as temp:
        for t in tasks:
            pair = m["prompts"][t.case]
            sent = []
            def fake(model, system, messages, **opts):
                check(model == MODEL and not system and opts == dict(reasoning_effort=EFFORT,max_tokens=CAP),
                      "wrong request settings")
                sent.append(messages)
                return dict(text="stub", finish_reason="stop", usage={})
            exchange(t, pair, fake, Path(temp))
            exchange(t, pair, fake, Path(temp))
            first = [{"role":"user", "content":pair[0]}]
            check(sent == [first, first + [{"role":"assistant","content":"stub"},
                                           {"role":"user","content":pair[1]}]], "unexpected context")
    save_snapshot(RUN / "preview_manifest.json", m)
    print("20 conversations checked. HTML and Markdown agree. No model calls.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    tasks, m = plan()
    if not args.live:
        check(not (RUN/"frozen_manifest.json").exists(), "already frozen")
        preview(tasks, m)
        return
    check(read(RUN/"preview_manifest.json") == m, "plan drift")
    if (RUN/"episodes.jsonl").exists() and {r["record_key"] for r in read_jsonl(RUN/"episodes.jsonl")} == {t.record_key for t in tasks}:
        print("Already complete.")
        return
    creds, profiles = load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))

    def worker(t, scheduler):
        with ToolChat(profile) as chat:
            out = exchange(t, m["prompts"][t.case], chat, RUN)
        print("Finished",t.record_key,flush=True)
        return out

    status = execute_batch(tasks=tasks, run_dir=RUN, frozen=m, prepare=lambda _:None, worker=worker,
              prices=load_prices(ROOT), billing_provider=billing, initial_concurrency=3, max_concurrency=3,
              docker_concurrency=1, show_progress=False, secrets=(profile.api_key,), **LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
