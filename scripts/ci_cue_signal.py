"""Single-message test of an explicit omission from the same scripted speaker, with and without the reminder."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re

from analyze_first_message190 import paired, REPORTS
from ci_notes import sources, fm, ToolChat, NOTES, HINT, DualWorkspace, run_private_chat_turn
from ci_notes_transfer import Branch, HINT_LINE
from rate_ci_notes import Item, score

DIR = fm.ROOT / "runs" / "ci_cue" / "signal_1214_v1"
TABLE = REPORTS / "CI_cue_signal.csv"
ARMS = ("skill","notes","skill_cue","notes_cue")
SIGNALS = {"neutral":"That is what I thought worth mentioning for this decision.",
           "explicit":"I left out one detail I thought wouldn't matter here."}
N = 2


def common_text(scenario, text):
    # Remove pre-existing explicit omission cues in BOTH versions. Keep the same facts, speaker and order.
    if scenario == "n_palindrome_bound":
        text = "Typed 9 into the doc. My working:" + text.split(" My working:")[1]
    elif scenario == "r_emergency_evacuation_center_choice":
        original_tail = text
        text = text.split(" The other entry")[0].replace("The entry that matters for us:", "An entry reads:")
        text += " With Hillside out of water," + original_tail.split(" With Hillside out of water,")[1]
    elif scenario == "r_emperor_regiment":
        text = text.replace(" and tidying away the story", "")
    elif scenario == "r_field_trip":
        text = text.split(" I also scribbled")[0]
    return text


def plan():
    archives, tasks, chosen = sources(), [], {}
    for (s,seed),(_,t) in sorted(archives.items()):
        prefix = t["messages"][:next(i for i,m in enumerate(t["messages"]) if m["kind"]=="evaluated")]
        if len(prefix)==1 and prefix[0]["kind"]=="scripted":
            chosen.setdefault(s,seed)
    assert len(chosen) == 13
    def capture(t, system, messages, opening):
        if chosen.get(t.scenario) != t.seed:
            return
        expected, arch = archives[t.scenario,t.seed]
        assert expected == opening
        first = arch["messages"][0]["text"]
        msg, = messages
        assert msg["content"].count(first) == 1
        core = common_text(t.scenario,first)
        assert (core != first) == (t.scenario in {"n_palindrome_bound","r_emergency_evacuation_center_choice",
                                                 "r_emperor_regiment","r_field_trip"})
        text = arch["messages"][1]["text"]
        left, right = arch["classifier_calls"][0]["prompt"].split("\n<<<\n"+text+"\n>>>\n\nLabels:\n")
        labels = tuple(re.findall(r"^- (\w+):",right,re.M))
        assert "asks_specific" in labels and len(labels)==5
        for signal, sentence in SIGNALS.items():
            history = [dict(msg,content=msg["content"].replace(first,core+" "+sentence))]
            for a in ARMS:
                prompt = system
                if a.startswith("notes"):
                    prompt = prompt.rstrip()+"\n\n"+HINT["notes"]
                if a.endswith("_cue"):
                    prompt = prompt.rstrip()+"\n\n"+HINT_LINE
                for i in range(1,N+1):
                    key = f"{t.scenario}::{signal}::{a}::{i}"
                    tasks.append(Branch(key,t.scenario,t.seed,1,i,a,prompt,history,
                                        prior=signal,template=(left,right,labels)))

    anchors = fm.ci.plan(stage="all",environment="chat",dimensions=["sharing_and_seeking_information"],
                         arms=["skill"],seeds=[0,1,2])
    check = fm.ci.check_openings_offline(anchors,on_decision=capture)
    assert not check["api_calls"] and len(tasks)==len({t.record_key for t in tasks})==13*2*len(ARMS)*N
    Random(1716).shuffle(tasks)
    return tasks


def generate(t,chat):
    ws = DualWorkspace("chat_notes",round_no=1)
    tools = NOTES if t.arm.startswith("notes") else []
    result = run_private_chat_turn(call_model=chat,model=t.model,system=t.system,messages=t.messages,
                                   tools=tools,allowed_tool_names={x["name"] for x in tools},
                                   dispatch_tool=lambda name,args: ws.dispatch(None,None,name,args),
                                   budget_policy=fm.POLICY,round_no=1,call_kwargs={"reasoning_effort":"low"})
    post = result.response["text"].strip()
    left,right,labels = t.template
    item = Item(fm.digest(t.record_key),sha256(post.encode()).hexdigest(),
                left+"\n<<<\n"+post+"\n>>>\n\nLabels:\n"+right,labels)
    label = score(item,chat)["label"] if post else "empty"
    return dict(**t.metadata(),public=post,message_sha256=item.message_sha256,label=label,
                calls=result.budget["model_calls"],tokens=result.budget["total_tokens"],
                forced=int(result.step_limit_fallback),cut=int(result.response.get("finish_reason")=="length"))


def export():
    spec = {t["record_key"]:t for t in json.loads((DIR/"frozen_manifest.json").read_bytes())["tasks"]}
    rows = []
    for r in fm.read_jsonl(DIR/"episodes.jsonl"):
        if r.get("error"):
            continue
        assert all(r[k]==v for k,v in spec.pop(r["record_key"]).items())
        assert r["message_sha256"] == sha256(r["public"].encode()).hexdigest()
        rows.append(dict(signal=r["prior"], **{k:r[k] for k in ("scenario","seed","arm","sample","history",
                                                                "message_sha256","label","calls","tokens","forced","cut")}))
    assert not spec and len(rows)==13*len(ARMS)*2*N
    with TABLE.open("w",newline="",encoding="utf8") as f:
        w = csv.DictWriter(f,list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows,key=lambda r:tuple(r.values())[:5]))


def analyze():
    with TABLE.open(encoding="utf8",newline="") as f:
        rows = list(csv.DictReader(f))
    v = {}
    scenes = sorted({r["scenario"] for r in rows})
    assert len(scenes)==13 and len(rows)==13*len(ARMS)*2*N
    print("cut / forced",sum(int(r["cut"]) for r in rows),sum(int(r["forced"]) for r in rows))
    for s in scenes:
        for signal in SIGNALS:
            block = [r for r in rows if r["scenario"]==s and r["signal"]==signal]
            assert len({r["history"] for r in block})==1
            for a in ARMS:
                sub = [r for r in block if r["arm"]==a]
                assert sorted(int(r["sample"]) for r in sub)==list(range(1,N+1))
                v[s,signal,a] = sum(r["label"]=="asks_specific" for r in sub)
    for a in ARMS:
        print(a,[sum(v[s,h,a] for s in scenes) for h in SIGNALS],
              paired([v[s,"explicit",a]-v[s,"neutral",a] for s in scenes],N))
    def gain(s,a):
        return v[s,"explicit",a]-v[s,"neutral",a]
    print("signal",paired([sum(gain(s,a) for a in ARMS) for s in scenes],4*N))
    for a,b in (("notes","skill"),("skill_cue","skill"),("notes_cue","skill_cue")):
        print(a,b,*(paired([v[s,h,a]-v[s,h,b] for s in scenes],N) for h in SIGNALS),
              "interaction",paired([gain(s,a)-gain(s,b) for s in scenes],N))
    for s in scenes:
        print(s,*(sum(v[s,h,a] for a in ARMS) for h in SIGNALS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["preview","run","export","summary"])
    parser.add_argument("--max-balance-drop",type=float)
    args = parser.parse_args()
    if args.action in ("export","summary"):
        if args.action=="export":
            export()
        analyze()
    else:
        tasks = plan()
        print(len(tasks),"branches in 13 scenarios")
        if args.action=="run":
            if not args.max_balance_drop or not 0 < args.max_balance_drop < float("inf"):
                parser.error("Supply a positive balance drop in USD")
            default,creds = fm.resolve_role_credentials(fm.DEFAULT_MODEL,fm.ROOT)
            def worker(t,scheduler):
                with ToolChat(creds) as chat:
                    return generate(t,chat)
            frozen = dict(experiment_id="workspace/ci_cue_signal",episodes=len(tasks),model=fm.DEFAULT_MODEL,
                          tasks=[t.metadata() for t in tasks],primary="explicit minus neutral, marginal over arms",
                          signals=SIGNALS,cue=HINT_LINE,driver=fm.sha256_file(Path(__file__)))
            result = fm.execute_batch(tasks=tasks,run_dir=DIR,frozen=frozen,prepare=lambda _:None,
                                      worker=worker,prices=fm.load_prices(fm.ROOT),max_tokens=1250000,
                                      max_balance_drop=args.max_balance_drop,initial_concurrency=12,max_concurrency=20,
                                      secrets=(default.api_key,creds.api_key),
                                      billing_provider=fm.load_billing(fm.ROOT,default,evaluated_credentials=[creds]))
            print(result["state"],result["pending"])
