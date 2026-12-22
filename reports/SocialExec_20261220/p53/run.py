"""Five new paired b32 decisions on V4.6 revision 11. Only --live uses the model gateway."""
import argparse
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from reports.SocialExec_20261220.p47.select import ROOT, check, read, sha256_file
from reports.SocialExec_20261220.p52 import run as fixed
from socialrsi.runtime.scheduler import AdaptivePoolScheduler

p, base, prior = fixed.p, fixed.base, fixed.prior
HERE = Path(__file__).resolve().parent
STUDY = ROOT / "runs/prefix/ct_expand_p53"
FIRST = 4  # Leave the P52 repeat keys untouched.
ORDER = ("near", "expanded", "expanded", "near") * 2 + ("near", "expanded")
LIMITS = dict(fixed.LIMITS, max_requests=60, max_tokens=500_000, max_provider_usd="0.30", max_balance_drop="0.30")


def tasks_for(prefix):
    template = fixed.tasks_for(prefix)[0]
    tasks = [replace(template, repeat=FIRST+i) for i in range(len(ORDER))]
    check(len({t.record_key for t in tasks}) == len(tasks) == 10, "duplicate record")
    return tasks


def design(prefix, tasks, original):
    ref = fixed.old.native.ct.build_manifest([])
    check(ref["upstream"] == original["upstream"], "changed CT protocol")
    files = [ROOT/f for f in ref["hashes"]]
    files.extend([Path(__file__), HERE/"PLAN.md", Path(fixed.__file__), Path(p.__file__),
                  Path(fixed.old.__file__), Path(prior.__file__), Path(base.__file__),
                  fixed.HERE/"technical/inputs.json", *sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))])
    meta = dict(scope=p.SCOPE, cases={fixed.LABEL: prefix.metadata()}, order=list(ORDER), limits=LIMITS,
                first_repeat=FIRST, reference_sha256=sha256_file(fixed.RECHECK/"frozen_manifest.json"))
    m = p.build_frozen_manifest(experiment_id="workspace/ct_expand_p53", benchmark="prefix",
        protocol_version="screen_prefix_prior_views_v1", upstream_meta={"ct": ref["upstream"]}, episodes=tasks,
        source_files=files, h_prediction_schema={"ct": ref["h_prediction_schema"]}, extra_meta=meta)
    m = json.loads(json.dumps(p.frozen_with_transport(m), default=str))
    old = read(fixed.RECHECK/"frozen_manifest.json")
    ws = m["shell_workspaces"][tasks[0].arm]
    check(ws == dict(old["shell_workspaces"][tasks[0].arm], revision=11, ct_call_guide=True)
          and ws["ct_offers"] and ws["ct_reply_guide"], "expected latest CT comparison workspace")
    check(all(m[k] == old[k] for k in ("budget", "model", "effort", "transport_streaming", "upstream",
                                       "docker_image_id", "run_mode", "protocol_version", "split"))
          and m["docker_image_id"] and not m["transport_streaming"], "model, image, or budget drift")
    return m


def matched_inputs(prefix):
    inputs = read(fixed.HERE/"technical/inputs.json")
    prior.check_input(inputs["near"], fixed.old.NEW, prefix)
    views = fixed.previews(prefix)
    suffix = views["expanded"]["text"][len(views["near"]["text"]):]
    check(inputs == read(fixed.RECHECK/"inputs.json") == read(fixed.STUDY/"inputs.json") and
          inputs["expanded"] == dict(inputs["near"], user=inputs["near"]["user"]+suffix), "incorrect expansion")
    return inputs


def sample(task, prefix, m, folder, inputs, model, semaphore):
    index = task.repeat - FIRST
    mode = m["extra"]["order"][task.repeat-m["extra"]["first_repeat"]]
    reference = inputs[mode]
    near_user = inputs["near"]["user"]
    suffix = reference["user"][len(near_user):]
    checks = []

    def send(name, system, messages, tools=None, **kw):
        check(name == base.MODEL and kw["reasoning_effort"] == base.EFFORT and
              0 < kw["max_tokens"] <= prior.fixed.STEPS["max_tokens_per_call"], "request settings")
        wire = fixed.inject(messages, near_user, suffix)
        if not checks:
            check(len(wire) == 1 and dict(system=system, user=wire[0]["content"], tools=tools) == reference,
                  "unmatched initial request")
        head = wire[0]["content"]
        check(head == reference["user"] + messages[0]["content"][len(near_user):], "tool history drift")
        checks.append(dict(opening=p._digest(head[:len(reference["user"])]),
                           text_closing="Private tool history" in head, tools=bool(tools)))
        return model(name, system, wire, tools=tools, **kw)

    with base.decision_scope(2, 4):
        row = p.sample(task, prefix, send, folder, semaphore, docker_image=m["docker_image_id"])
    check(checks and (row["parse_failed"] or row["outcome"]["terminal"]), "missing terminal result")
    row["p53"] = dict(pair=index//2+1, mode=mode, slot=index+1, checks=checks)
    return row


def preflight(tasks, prefix, m, inputs, live, *, folder=STUDY):
    check(not any((folder/f).exists() for f in ("frozen_manifest.json", "episodes.jsonl", "requests.jsonl")),
          "this batch has already started")
    m["extra"]["inputs"] = {k: p._digest(v) for k,v in inputs.items()}
    if live:
        check(m == read(folder/"preview_manifest.json") and inputs == read(folder/"inputs.json"),
              "changed conditions since preview")
        return
    # Force four tool calls and closing in both conditions. Check every other opening on a free direct submission.
    for i,task in enumerate(tasks):
        probe = fixed.closing_probe() if i < 2 else prior.probe(prior.A)
        with TemporaryDirectory() as tmp:
            result = sample(task, prefix, m, Path(tmp), inputs, probe, BoundedSemaphore(1))
            check(result["outcome"]["terminal_score"] == -4 and result["tool_calls"] == (4 if i<2 else 0)
                  and result["model_calls"] == (5 if i<2 else 1), "unexpected offline result")
            if i < 2:
                entries = read(Path(tmp)/result["trace"])["turns"][0]["audit"]["bash_audit"]
                check(result["p53"]["checks"][-1]["text_closing"] and
                      all(e["exit_code"]==0 and e["result_delivered"] for e in entries), "lost closing evidence")
    p.save_snapshot(folder/"preview_manifest.json", m)
    p.save_snapshot(folder/"inputs.json", inputs)


@contextmanager
def caps(journal, limits=LIMITS):
    start, original = journal.snapshot(), journal.admission
    journal.admission = lambda: original() or fixed.stop(journal.snapshot(), start, limits=limits)
    try:
        yield
    finally:
        journal.admission = original


def submit(tasks, prefix, m, inputs, *, folder=STUDY, check_balance=None):
    creds, profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    provider = p.load_billing(ROOT, creds, evaluated_credentials=tuple(profiles))
    limits = m["extra"]["limits"]
    if check_balance:
        check_balance(provider)
    started = set()

    def worker(t, scheduler):
        check(t.record_key not in started, "whole-task retries disabled")
        started.add(t.record_key)
        with caps(base.ACTIVE_REQUEST.get().journal, limits), p.ToolChat(profile) as chat:
            row = sample(t, prefix, m, folder, inputs, chat, scheduler.docker_semaphore)
        print(row["p53"]["slot"], row["p53"]["mode"], (row["outcome"] or {}).get("terminal_score"),
              row["model_calls"], row["input_tokens"]+row["output_tokens"], flush=True)
        return row

    status = p.execute_batch(tasks=tasks, run_dir=folder, frozen=m, prepare=lambda _:None, worker=worker,
        prices=p.load_prices(ROOT), billing_provider=provider, initial_concurrency=1, max_concurrency=1,
        docker_concurrency=1, show_progress=False, secrets=(profile.api_key,),
        scheduler_factory=partial(AdaptivePoolScheduler, max_task_retries=0),
        max_tokens=limits["max_tokens"], max_balance_drop=limits["max_balance_drop"])
    print(status["state"], status["stop_reason"], status["usage"]["requests"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    live = parser.parse_args().live
    os.environ["SOCIALEXEC_STREAM"] = "0"
    prefix, original = fixed.restore()
    tasks = tasks_for(prefix)
    inputs = matched_inputs(prefix)
    m = design(prefix, tasks, original)
    preflight(tasks, prefix, m, inputs, live)
    if live:
        submit(tasks, prefix, m, inputs)
    else:
        print("Revision 11, 10 new openings verified, one four-tool closing per mode. No model requests.")


if __name__ == "__main__":
    main()
