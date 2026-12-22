"""P55. Freeze two native four-arm controls. Paid sampling requires --live and a matching preflight."""
import argparse
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict, replace
from functools import partial
import json
import os
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p34 import run as rhs
from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p48 import run as b28
from reports.SocialExec_20261220.p52 import run as b32
from reports.SocialExec_20261220.p53 import run as prior
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.workspace import ct_offers
from socialrsi.workspace.shell import ShellWorkspace

ROOT, p, check, read, sha = rhs.ROOT, rhs.p, rhs.check, rhs.read, rhs.sha256_file
HERE = Path(__file__).resolve().parent
A, D, S, SD = ARMS = ("A", "DomainTools", "SocialExec", "SocialExec+Domain")
GAMES = ("ct", "rhs")
STEPS = {"ct": 1, "rhs": 4}
LABELS = {"ct": [b32.LABEL, b28.LABEL], "rhs": [k for k in rhs.LABELS if ":rhs_s05:" in k]}
LIMITS = {game: dict(max_tokens=n, max_balance_drop=usd, max_provider_usd=usd, max_requests=q,
                     per_decision=dict(max_tokens=80000, max_provider_usd="0.04", max_requests=6))
          for game, n, usd, q in (("ct", 390000, "0.26", 88), ("rhs", 270000, "0.18", 128))}


def folder(game):
    check(game in GAMES, "unknown batch")
    return ROOT / "runs/prefix" / ("socialexec_controls_r12_p55_" + game)


def prefixes_for(game, upstream):
    restore = {}
    for label in LABELS[game]:
        if label == b32.LABEL:
            prefix, m = b32.restore()
            check(m["upstream"] == upstream[game], "native CT drift")
        else:
            prefix = p.load_prefix(label, ROOT/"runs", upstream, prior_views=True)
        check(len(prefix.prior_views) == (1 if game == "ct" else 12), "prior cursor")
        if label == b28.LABEL:
            check(prefix.history == b28.history()[0], "b28 history")
        if game == "rhs":
            check(prefix.metadata() == read(rhs.RUN/"frozen_manifest.json")["extra"]["cases"][label],
                  "RHS history")
        restore[label] = prefix
    return restore


def task_list(game, prefixes):
    specs = [dict(pr.source, repeat=i, payload=pr.payload())
             for i in range(2 if game=="ct" else 1) for pr in prefixes.values()]
    episodes = p.build_counterbalanced_episodes(
        benchmark=game, protocol_version=p.ADAPTERS[game].protocol_version, split="screen",
        unit_specs=specs, arms=ARMS, model=rhs.MODEL, effort=rhs.EFFORT, run_mode="p55_controls_r12")
    if game == "rhs":
        episodes[4:] = sorted(episodes[4:], key=lambda e: -ARMS.index(e.arm_alias))
    budget = dict(b28.STEPS, max_tokens_per_call=32768 if game=="ct" else 6144)
    tasks = [replace(p.PrefixTask(**vars(t)), budget_policy=replace(t.budget_policy, **budget)) for t in episodes]
    check(len(tasks) == len(set(t.record_key for t in tasks)) == len(specs)*4, "duplicate task")
    for i in range(0,len(tasks),4):
        check({t.arm_alias for t in tasks[i:i+4]} == set(ARMS)
              and len({t.pair_key for t in tasks[i:i+4]}) == 1, "incomplete quartet")
    return tasks


def plan(game):
    native = p.BENCHMARKS[game].build_manifest([])
    upstream = {game:native["upstream"]}
    prefixes = prefixes_for(game, upstream)
    tasks = task_list(game, prefixes)
    files = [ROOT/path for path in native["hashes"]]
    files.extend((Path(__file__), HERE/"PLAN.md", Path(p.__file__), Path(rhs.__file__),
                  Path(b28.__file__), Path(b32.__file__), Path(b32.old.__file__), Path(b32.old.prior.__file__),
                  Path(prior.__file__), Path(sources.__code__.co_filename),
                  *sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))))
    meta = dict(scope="Four controls on development histories. Fresh workspace per arm and repeat.",
                control_revision=12, steps=STEPS[game], limits=LIMITS[game], concurrency=1,
                cases={k:v.metadata() for k,v in prefixes.items()})
    m = p.build_frozen_manifest(experiment_id="workspace/p55_"+game, benchmark=game,
        protocol_version="screen_four_controls_r12", upstream_meta=upstream, episodes=tasks, source_files=files,
        h_prediction_schema={game:native["h_prediction_schema"]}, extra_meta=meta)
    # The published v1 controls keep their original defaults. Freeze the actual opt-in interfaces here.
    for key in m["shell_workspaces"]:
        options = workspace_options(key, control_revision=12, benchmark=game)
        ws = ShellWorkspace(episode="manifest",seat="P1",**options).manifest()
        m["shell_workspaces"][key] = ws
        m["method_notes"][key] = dict(m["method_notes"][key], **options, control_revision=12,
                                      source="SocialExec r12 private comparison workspace")
    m["shell_workspace"] = next(iter(m["shell_workspaces"].values()))
    m["domain_tools"]["protocol"] = "visible_domain_r12"
    if game=="ct":
        m["domain_tools"]["tools"][game] = ct_offers.DOMAIN_TOOL
        m["domain_tools"]["automatic_ct_preview"] = "nearest"
    m = json.loads(json.dumps(p.frozen_with_transport(m),default=str))
    ref = read(b32.STUDY/"frozen_manifest.json")
    check(all(m[k]==ref[k] for k in ("model","effort","docker_image_id","transport_streaming"))
          and m["docker_image_id"] and not m["transport_streaming"],"transport or environment changed")
    ws = list(m["shell_workspaces"].values())
    check(len(ws)==2 and all(w["revision"]==12 and w["adjustable_preview"] for w in ws)
          and ws[0]["tool"]==ws[1]["tool"] and (ws[0]==ws[1])==(game=="rhs"),"inconsistent Bash")
    return prefixes, tasks, m


def expected_first(task, v, m):
    seat,game,arm = task.evaluated_seat,task.benchmark,task.arm_alias
    native = p.SEATS[game]()
    system,messages = native.render_turn_prompt(v,seat)
    text = messages[0]["content"]
    tools = []
    if arm in (S,SD):
        tools.append(m["shell_workspaces"][task.arm]["tool"])
    if arm in (D,SD):
        tools.append(m["domain_tools"]["tools"][game])
        if game=="ct":
            proj = p._trial_projection(native,v,seat,v.decision)
            data = ct_offers.catalogue(proj["parameters"],proj["public_moves"],seat)
            text += "\n\n" + ct_offers.preview(data)["text"]
    return system,text,tools


def play(t, prefix, m, model, *, semaphore=None, live=False):
    start = monotonic()
    game, seat = t.benchmark,t.evaluated_seat
    native = p.SEATS[game]()
    turns = []
    check(t.item_payload==prefix.payload() and t.model==rhs.MODEL and t.effort==rhs.EFFORT, "prefix mismatch")

    def send(name, system, messages, tools=None, **kw):
        check(name==t.model and kw["reasoning_effort"]==t.effort
              and 0<kw["max_tokens"]<=m["budget"]["max_tokens_per_call"],"inference policy mismatch")
        if not first:
            base, text, allowed = expected_first(t, v, m)
            check(system.startswith(base) and (tools or [])==allowed, "tool or prompt drift")
            head = messages[0]["content"]
            check(head.startswith(text.split("\n\nPrivate CT calculation.")[0]), "native prompt")
            if not turns:
                check(len(messages)==1 and head==text and (t.arm_alias!=A or system==base),"contaminated opening")
            first.update(system=system, user=head, tools=deepcopy(tools))
            check(not any(s in json.dumps(first) for s in
                          ("q_truth","opponent_goal","opponent_type",prefix.label,t.other_roles)), "privileged input")
            if live and not turns:
                check(p._digest(first)==m["extra"]["opening_hashes"][t.record_key],"preflight mismatch")
        return model(name,system,messages,tools=tools,**kw)

    agent = p.build_social_tom_agent(method_id=t.arm, benchmark=game, episode_key="p55", seat_name=seat,
        call_model=send, model=t.model, reasoning_effort=t.effort, budget_policy=t.budget_policy,
        docker_image=m["docker_image_id"], semaphore=semaphore, control_revision=12)
    ws = getattr(agent, "workspace", None)
    if t.arm_alias in (S,SD):
        check(ws.manifest()==m["shell_workspaces"][t.arm], "workspace mismatch")
        for past in prefix.prior_views:
            ws.begin_turn(**deepcopy(past))
        check(not ws.files and not ws.audit, "inherited private work")
    with p.replay(prefix.source,prefix.history) as (adapter,state):
        check(adapter.seat_view(state,seat)==prefix.visible.view,"opening")
        for i in range(STEPS[game]):
            v = p._snapshot(adapter,state,seat)
            n,g = v.decision,v.view.round_no
            check(n==prefix.visible.decision+i and native.render_turn_prompt(v,seat)==adapter.render_turn_prompt(state,seat)
                  and p._trial_projection(native,v,seat,n)==p._trial_projection(adapter,state,seat,n),"seat projection")
            first = {}
            budget = prior.caps(ACTIVE_REQUEST.get().journal,LIMITS[game]) if live else nullcontext()
            with decision_scope(n,g),budget:
                r = agent.decide_turn(adapter=native, state=v, seat_name=seat, turn_idx=n, tag_prefix="p55")
            check(first and not r.audit.get("program_submitted"),"automatic action")
            outcome = p.branch(adapter,state,r.action) if r.action else None
            turns.append(dict(turn_idx=n,round_no=g,visible_sha256=p._digest(asdict(v.view)),first=first,
                submitted=r.raw_text,call_records=r.call_records,budget=r.budget,audit=r.audit,
                used_fallback=r.used_fallback,repair_attempted=r.repair_attempted,error_category=r.error_category,
                files=rhs.snapshot(ws),outcome=outcome))
            if not outcome or outcome["terminal"]:
                break
    valid = len(turns)==STEPS[game] and all(x["outcome"] and not x["used_fallback"] for x in turns)
    last = turns[-1]["outcome"]
    score = None
    if valid:
        score = last["terminal_score"] if game=="ct" else sum(x["outcome"]["payoff"] for x in turns)
    row = dict(**t.manifest_entry(), decisions=len(turns), valid=valid, score=score,
               elapsed_s=round(monotonic()-start,4), trace="transcripts/"+p._digest(t.record_key)[:20]+".json")
    row.update({k:sum(x["budget"][k] for x in turns) for k in
                ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")})
    return row,turns

def probe(task):
    """Exercise both tools with disposable commands. The live path never uses this function."""
    calls = []
    if task.arm_alias in (D,SD):
        query = {"offers_from":0} if task.benchmark=="ct" else {"field":"my_choice","lag":1}
        calls.append(("domain",query))
    if task.arm_alias in (S,SD):
        if task.benchmark=="ct":
            calls.extend(("bash",dict(command="cat trials.json",preview_chars=n)) for n in (256,4096))
        else:
            code = "python -m w <<'PY'\nimport w\nw.test({'check':lambda my,opp: 0}, use='check')\nPY"
            calls.append(("bash",dict(command=code)))
    action = '{"action":"withdraw"}' if task.benchmark=="ct" else '{"action":0}'

    def fake(*args,**kwargs):
        tool_calls = []
        if calls:
            name,values=calls.pop(0)
            tool_calls.append(dict(id="probe"+str(len(calls)),name=name,input=values))
        return dict(text="" if tool_calls else action,tool_calls=tool_calls,
                    finish_reason="tool_calls" if tool_calls else "stop",usage=dict(input_tokens=1,output_tokens=1))
    return fake


def preflight(game, prefixes, tasks, m, live):
    root = folder(game)
    check(not any((root/k).exists() for k in ("frozen_manifest.json","requests.jsonl","episodes.jsonl")),
          "refusing to overwrite a paid run")
    if live:
        first = read(root/"openings.json")
    else:
        first,seen,domain = {},{},{}
        for t in tasks:
            pr=prefixes[t.item_payload["case"]]
            row,turns=play(t,pr,m,probe(t))
            check(row["valid"] and row["score"] is not None and not any(r["repair_attempted"] for r in turns),
                  "offline decision failed")
            observed = [(r["visible_sha256"],r["outcome"]) for r in turns]
            check(seen.setdefault(pr.label,observed)==observed,"diverging scripted outcomes")
            audit=turns[0]["audit"]
            first[t.record_key]=turns[0]["first"]
            if t.arm_alias in (S,SD):
                guest=audit["bash_audit"]
                check(all(e["result_delivered"] and e["exit_code"]==0 for e in guest),"Bash preflight")
                if game=="ct":
                    check([e["preview_limit"] for e in guest]==[256,4096]
                          and guest[0]["preview_clipped"] and guest[0]["stdout"]==guest[1]["stdout"],
                          "larger retry lost")
                    if t.arm_alias==SD:
                        check(json.loads(guest[0]["stdout"])["ct_offers"]["proposals"]==
                              audit["domain_audit"][0]["evidence"]["proposals"],"evidence mismatch")
                else:
                    check(all(len(x["audit"]["bash_audit"])==1 and
                              bool(x["audit"]["bash_audit"][0].get("scheduled_check"))==bool(i)
                              and x["audit"]["bash_audit"][0]["result_delivered"] for i,x in enumerate(turns)),
                          "RHS auto-check failed")
            if t.arm_alias in (D,SD):
                result,=audit["domain_audit"]
                check(result["ok"] and result["result_delivered"] and
                      domain.setdefault(pr.label,result["evidence"])==result["evidence"],"domain disagreement")
        p.save_snapshot(root/"openings.json",first)
    check(set(first)==set(m["keys"]), "all openings")
    for i in range(0,len(tasks),4):
        group = {t.arm_alias:first[t.record_key] for t in tasks[i:i+4]}
        check(group[A]["user"]==group[S]["user"] and group[D]["user"]==group[SD]["user"] and
              group[D]["tools"][0]==group[SD]["tools"][1] and group[S]["tools"][0]==group[SD]["tools"][0],
              "unequal paired tools or input")
        if game=="rhs":
            check(group[A]["user"]==group[D]["user"],"domain history")
        elif tasks[i].item_id=="ct_b32":
            check(group[SD]["user"]==read(b32.HERE/"technical/inputs.json")["near"]["user"],"P53 control")
    m["extra"]["opening_hashes"]={k:p._digest(v) for k,v in first.items()}
    if live:
        check(m==read(root/"preview_manifest.json"),"changed inputs since preflight")
    else:
        p.save_snapshot(root/"preview_manifest.json",m)
        print(game,len(tasks),"trials",len(tasks)*STEPS[game],"scripted decisions, no model calls",flush=True)
    print("Verified",sources(root,m,snapshot=live),"source hashes",flush=True)


def submit(game, prefixes, tasks, m):
    root,limit = folder(game),LIMITS[game]
    creds,profiles=p.load_gateway_credentials_checked(tasks)
    profile,=profiles
    provider=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    started=set()

    def worker(t,scheduler):
        check(t.record_key not in started,"whole-task retry")
        started.add(t.record_key)
        with p.ToolChat(profile) as chat:
            row,turns=play(t,prefixes[t.item_payload["case"]],m,chat,
                           semaphore=scheduler.docker_semaphore,live=True)
        p.save_snapshot(root/row["trace"],dict(**row,turns=turns))
        print(len(started),t.item_id,t.arm_alias,row["score"],row["model_calls"],
              row["input_tokens"]+row["output_tokens"],flush=True)
        return row

    status = p.execute_batch(tasks=tasks,run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=provider,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0),
        max_tokens=limit["max_tokens"],max_balance_drop=limit["max_balance_drop"])
    print(game,status["state"],status["stop_reason"],status["usage"]["requests"],flush=True)
    return int(status["state"]!="completed")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game",choices=(*GAMES,"both"))
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    jobs={}
    for mode in GAMES if args.game=="both" else (args.game,):
        jobs[mode]=plan(mode)
        preflight(mode,*jobs[mode],args.live)
    if args.live:
        for mode,job in jobs.items():
            if submit(mode,*job):
                return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
