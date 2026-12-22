"""P57. Twenty fresh, interleaved single decisions. No paid request without --live."""
import argparse
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from functools import partial
import json
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic

from reports.SocialExec_20261220.p55 import run as base
from reports.SocialExec_20261220.p55.run import (
    ACTIVE_REQUEST, ROOT, S, ShellWorkspace, check, decision_scope, p, read, rhs, sha,
    sources, workspace_options,
)
from reports.SocialExec_20261220.p56 import run as previous
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.workspace import reference

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_example_p57_ct"
PAIRS, CONCURRENCY = 10, 16
REVISIONS = (13, 14)
LIMITS = dict(base.LIMITS["ct"], max_requests=120, max_tokens=1200000,
              max_provider_usd="0.50", max_balance_drop="0.50")
NATIVE = Lock()


@dataclass(frozen=True)
class Task(p.PrefixTask):
    revision: int = 13

    @property
    def pair(self):
        return self.repeat + 1

    @property
    def pair_key(self):
        return f"p57::ct::{self.item_id}::{self.arm}::{self.pair}"

    @property
    def record_key(self):
        return f"{self.pair_key}::r{self.revision}"

    def manifest_entry(self):
        return dict(super().manifest_entry(), pair=self.pair, revision=self.revision)


def tasks_for(pr):
    template = next(t for t in base.task_list("ct",{pr.label:pr}) if t.arm_alias==S)
    tasks = [Task(**vars(replace(template, repeat=i, run_mode="p57_ct_example")),revision=v)
             for i in range(PAIRS) for v in (REVISIONS if i%2==0 else REVISIONS[::-1])]
    check(len(tasks)==len({t.record_key for t in tasks})==2*PAIRS and
          all(t.item_id=="ct_b32" and t.evaluated_seat=="P1" and t.arm_alias==S for t in tasks),
          "unmatched b32 samples")
    return tasks


def example_command():
    guide = reference.render("ct",domain=False,revision=14)
    cmd, = re.findall(r"^python -m w compare .*?^PY$",guide,re.MULTILINE|re.DOTALL)
    return cmd


def plan():
    pr, upstream = base.b32.restore()
    native = p.BENCHMARKS["ct"].build_manifest([])
    tasks = tasks_for(pr)
    ref = read(previous.folder("ct")/"frozen_manifest.json")
    row, = [r for r in ref["tasks"] if r["item_id"]=="ct_b32" and r["revision"]==13]
    opening = ref["extra"]["opening_hashes"][row["record_key"]]
    check(native["upstream"]==upstream["upstream"]==ref["upstream"]["ct"] and
          pr.metadata()==ref["extra"]["cases"][str(row["pair"])], "CT prefix drift")
    files = [ROOT/path for path in native["hashes"]]
    files.extend([Path(__file__), HERE/"PLAN.md", Path(p.__file__), Path(base.__file__), Path(previous.__file__),
                  Path(rhs.__file__), Path(base.b32.__file__), Path(base.b32.old.__file__),
                  Path(base.b32.old.prior.__file__), Path(base.b28.__file__), Path(sources.__code__.co_filename),
                  reference.SOURCE, reference.EXAMPLES, *sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))])
    extra = dict(steps=1, pairs=PAIRS, concurrency=CONCURRENCY, docker_concurrency=CONCURRENCY,
                 limits=LIMITS, client_timeout_s=previous.TIMEOUT, prefix=pr.metadata(),
                 p56_r13_opening=opening, p56_manifest=sha(previous.folder("ct")/"frozen_manifest.json"))
    m = p.build_frozen_manifest(experiment_id="workspace/p57_ct",benchmark="ct",
        protocol_version="screen_paired_ct_example",upstream_meta=ref["upstream"],episodes=tasks,
        source_files=files,h_prediction_schema={"ct":native["h_prediction_schema"]},extra_meta=extra)
    arm = tasks[0].arm
    variants = {str(v):ShellWorkspace(episode="manifest",seat="P1",**workspace_options(
        arm,benchmark="ct",control_revision=v)).manifest() for v in REVISIONS}
    m["workspace_variants"] = {arm:variants}
    m["shell_workspaces"][arm] = m["shell_workspace"] = variants["13"]
    m["method_notes"][arm] = dict(control_revision=list(REVISIONS),source="workspace_variants by task revision")
    m = json.loads(json.dumps(p.frozen_with_transport(m),default=str))
    check(all(m[k]==ref[k] for k in ("model","effort","docker_image_id","transport_streaming","budget")) and
          m["docker_image_id"] and not m["transport_streaming"] and "domain_tools" not in m, "P56 drift")
    check(variants["13"]==ref["workspace_variants"][arm]["13"], "R13 capability drift")
    compare = deepcopy(variants)
    for k,a in compare.items():
        check(a.pop("revision")==int(k) and a.pop("api_reference_sha256")==a["library_sha256"].pop("README.md"),
              "reference version")
    check(compare["13"]==compare["14"], "unmatched workspaces")
    return pr,tasks,m


class Admission:
    """Install one batch guard. Use context-local counters for this decision, never deltas across workers."""
    def __init__(self):
        self.lock = Lock()
        self.journal = None
        self.started = set()

    def attach(self, key):
        scope = ACTIVE_REQUEST.get()
        check(scope.record_key==key and scope.attempt==1,"wrong request scope")
        with self.lock:
            check(key not in self.started, "whole-task retry")
            self.started.add(key)
            if self.journal is None:
                self.journal = scope.journal
                self.original = self.journal.admission
                self.journal.admission = self.check
            check(self.journal is scope.journal,"unexpected second journal")

    def check(self):
        reason = self.original()
        if reason:
            return reason
        scope = ACTIVE_REQUEST.get()
        check(scope.journal is self.journal and scope.record_key in self.started, "outside worker scope")
        with self.journal.lock:
            total = self.journal.snapshot()
            unit = dict(scope.attempt_usage)
        return base.b32.stop(total,total,limits=LIMITS) or base.b32.stop(unit,{},limits=LIMITS)


def play(t, pr, m, model, semaphore, *, live):
    start = monotonic()
    first = {}
    native, seat, v = p.SEATS["ct"](), t.evaluated_seat, deepcopy(pr.visible)
    n,g = v.decision,v.view.round_no
    system_base,user,tools = base.expected_first(t,v,m)
    guide = reference.render("ct",domain=False,revision=t.revision)
    system_full = system_base+"\n\n"+guide

    def send(name, system, messages, **kw):
        check(name==t.model and kw["reasoning_effort"]==t.effort and
              0<kw["max_tokens"]<=m["budget"]["max_tokens_per_call"],"model drift")
        check(system in (system_full,system_base) and (not kw.get("tools") or kw["tools"]==tools),
              "prompt or tool drift")
        if not first:
            check(len(messages)==1 and messages[0]["content"]==user and system==system_full
                  and kw.get("tools")==tools and len(tools)==1 and tools[0]["name"]=="bash","opening drift")
            first.update(system=system,user=user,tools=deepcopy(tools))
            check(not any(k in json.dumps(first) for k in
                      ("q_truth","opponent_goal","opponent_type",pr.label,t.other_roles)), "private input")
            if t.revision==13:
                check(p._digest(first)==m["extra"]["p56_r13_opening"], "changed R13 opening")
            if live:
                check(p._digest(first)==m["extra"]["opening_hashes"][t.record_key], "unverified opening")
        return model(name,system,messages,**kw)

    agent = p.build_social_tom_agent(method_id=t.arm,benchmark="ct",episode_key=t.record_key,seat_name=seat,
        call_model=send,model=t.model,reasoning_effort=t.effort,budget_policy=t.budget_policy,
        docker_image=m["docker_image_id"],semaphore=semaphore,control_revision=t.revision)
    ws = agent.workspace
    check(ws.manifest()==m["workspace_variants"][t.arm][str(t.revision)],"workspace mismatch")
    for past in pr.prior_views:
        ws.begin_turn(**deepcopy(past))
    check(not ws.audit and not ws.files and t.item_payload==pr.payload(),"private carry-over")
    with decision_scope(n,g):
        r = agent.decide_turn(adapter=native,state=v,seat_name=seat,turn_idx=n,tag_prefix="p57")
    check(first and not r.audit.get("program_submitted") and not r.audit.get("domain_audit"),"unexpected capability")
    # Serialize only local native adjudication. The seat-only model calls and sandboxes run concurrently.
    with NATIVE, p.replay(pr.source,pr.history) as (a,state):
        check(a.seat_view(state,seat)==pr.visible.view and
              p._trial_projection(a,state,seat,n)==p._trial_projection(native,pr.visible,seat,n), "native seat drift")
        outcome = p.branch(a,state,r.action) if r.action else None
    turn = dict(turn_idx=n,round_no=g,visible_sha256=p._digest(asdict(pr.visible.view)),first=first,
                submitted=r.raw_text,call_records=r.call_records,budget=r.budget,audit=r.audit,
                used_fallback=r.used_fallback,repair_attempted=r.repair_attempted,error_category=r.error_category,
                files=rhs.snapshot(ws),outcome=outcome)
    valid = bool(outcome and not r.used_fallback)
    score = outcome["terminal_score"] if valid else None
    row = dict(**t.manifest_entry(),decisions=1,valid=valid,score=score,elapsed_s=round(monotonic()-start,4),
               trace="transcripts/"+p._digest(t.record_key)[:20]+".json")
    row.update({k:r.budget[k] for k in ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")})
    return row,turn


def probe():
    commands = [example_command()]

    def fake(*args,**kw):
        calls = [dict(id="example",name="bash",input=dict(command=commands.pop()))] if commands else []
        return dict(text="" if calls else '{"action":"withdraw"}',tool_calls=calls,
                    finish_reason="tool_calls" if calls else "stop",usage=dict(input_tokens=1,output_tokens=1))
    return fake


def preflight(pr,tasks,m,live):
    check(not any((RUN/f).exists() for f in ("frozen_manifest.json","requests.jsonl","episodes.jsonl")),
          "a paid batch was already started")
    if live:
        first = read(RUN/"openings.json")
    else:
        scheduler = AdaptivePoolScheduler(initial_concurrency=CONCURRENCY,max_concurrency=CONCURRENCY,
                        docker_max_concurrency=CONCURRENCY,max_task_retries=0,max_budget_usd=None)

        def worker(item):
            t = item["task"]
            row,turn = play(t,pr,m,probe(),scheduler.docker_semaphore,live=False)
            guest, = turn["audit"]["bash_audit"]
            table = guest.get("comparison")
            check(row["valid"] and row["model_calls"]==2 and not turn["repair_attempted"] and
                  guest["result_delivered"] and not guest["exit_code"] and table and len(table["rows"])==2
                  and all(v["expected"]==0 for v in table["rows"]), "neutral comparison failed")
            return dict(key=t.record_key,first=turn["first"],score=row["score"],table=p._digest(table["rows"]))

        result = scheduler.run_all([dict(key=t.record_key,pool="local",task=t) for t in tasks],worker)
        if result["errors"]:
            raise ValueError(str(result["errors"][:2]))
        check(result["peak_concurrency"]==CONCURRENCY and result["completed_count"]==len(tasks)
              and len({(r["score"],r["table"]) for r in result["results"]})==1,"preflight mismatch")
        first = {r["key"]:r["first"] for r in result["results"]}
        p.save_snapshot(RUN/"openings.json",first)
        p.save_snapshot(RUN/"probe.json",dict(peak_concurrency=result["peak_concurrency"],
                         completed=result["completed_count"],table_sha256=result["results"][0]["table"]))
    check(set(first)==set(m["keys"]) and len({x["user"] for x in first.values()})==1 and
          len({p._digest(x["tools"]) for x in first.values()})==1 and
          len({x["system"] for x in first.values()})==2,"unmatched openings")
    for rev in REVISIONS:
        guide = reference.render("ct",domain=False,revision=rev)
        group = [first[t.record_key] for t in tasks if t.revision==rev]
        check(len(group)==PAIRS and all(x==group[0] and x["system"].endswith(guide) and
              x["system"].count(guide)==1 for x in group), "prompt copies")
    m["extra"]["opening_hashes"] = {k:p._digest(v) for k,v in first.items()}
    m["extra"]["probe"] = read(RUN/"probe.json")
    if live:
        check(m==read(RUN/"preview_manifest.json"), "changed after preflight")
    else:
        p.save_snapshot(RUN/"preview_manifest.json",m)
    print("P57",len(tasks),"matched tasks, peak",m["extra"]["probe"]["peak_concurrency"],
          "verified source files",sources(RUN,m,snapshot=live),flush=True)


def submit(pr,tasks,m):
    creds,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    provider = p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    admission = Admission()

    def worker(t,scheduler):
        admission.attach(t.record_key)
        with p.ToolChat(profile) as chat:
            chat._client = chat._client.with_options(timeout=float(previous.TIMEOUT))
            row,turn = play(t,pr,m,chat,scheduler.docker_semaphore,live=True)
        p.save_snapshot(RUN/row["trace"],dict(**row,turns=[turn]))
        print(f"pair={t.pair} r{t.revision} score={row['score']} calls={row['model_calls']}", flush=True)
        return row

    status = p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=provider,initial_concurrency=CONCURRENCY,
        max_concurrency=CONCURRENCY,docker_concurrency=CONCURRENCY,show_progress=False,secrets=(profile.api_key,),
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0),
        max_tokens=LIMITS["max_tokens"],max_balance_drop=LIMITS["max_balance_drop"])
    print(status["state"],status["stop_reason"],status["usage"]["requests"],flush=True)
    return int(status["state"]!="completed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    job = plan()
    preflight(*job,args.live)
    return submit(*job) if args.live else 0


if __name__ == "__main__":
    raise SystemExit(main())
