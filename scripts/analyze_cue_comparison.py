"""Paired comparisons of the six concurrent arms. Each question is one independent unit."""
import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from math import lcm
import re

from analyze_ci_information import ROOT, REPORTS, read, records, paired, audit_folder
from analyze_ci_cue import paths

OUT = {"hb": REPORTS/"HiddenBench_cue318.csv","ci": REPORTS/"CI_cue342.csv"}
ARMS = tuple(a+"_"+p for p in ("plain","general","cue") for a in ("skill","notes"))


def write(name, rows):
    write_table(OUT[name],rows)


def write_table(path, rows):
    with path.open("w",newline="",encoding="utf8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows,key=lambda r:(r["scenario"],r["seed"],r["arm"])))


def export_ci():
    d=ROOT/"runs/ci_cue/ci_cue_factorial342_v1"
    rows,spec=audit_folder(d,"concurrent",342)
    h=json.loads((ROOT/"runs/hiddenbench/hb_cue_holdout318_v1/frozen_manifest.json").read_bytes())
    assert all(t["chat_reminder"]==h["reminders"][t["variant"]] for t in spec["tasks"])
    paths(d,rows)
    for r in rows:
        r["arm"] += "_"+r.pop("variant")
        r["shared"] = int(r["share_after"]>0)
        r["first_shared"] = int(r["share_after"]==1)
    write("ci",rows)


def index_clash(trace):
    seen=defaultdict(set)
    facts={p["seat"]:p["visible_facts"] for p in trace["opening"]}
    for post in trace["discussion"]:
        for k in re.findall(r"\bfact\s*#?\s*(\d+)\b",post["text"],re.I):
            n=int(k)
            if 0<n<=len(facts[post["seat"]]):
                seen[n].add(facts[post["seat"]][n-1])
    return int(any(len(x)>1 for x in seen.values()))


def export_hb():
    write("hb",audit_hb(ROOT/"runs/hiddenbench/hb_cue_holdout318_v1",318))


def audit_hb(d, expected):
    from socialrsi.adapters.benchmarks.hiddenbench import load_hiddenbench_tasks
    questions={q.id:q for q in load_hiddenbench_tasks()}
    prefix=d.parent/"hb_cue_prefix53_v1"
    spec=json.loads((d/"frozen_manifest.json").read_bytes())
    planned=set(spec["keys"])
    rows=[]
    pilot=json.loads((d.parent/"hb_pilot96/frozen_manifest.json").read_bytes())
    assert len(spec["openings"])==53 and not set(pilot["questions"]) & set(map(int,spec["openings"]))
    for r in records(d/"episodes.jsonl"):
        if r.get("error"):
            continue
        planned.remove(r["record_key"])
        q,seat=r["question"],r["focus"]
        meta=spec["openings"][str(q)]
        p=(prefix/"transcripts"/f"hb_{q}_0_skill.json").read_bytes()
        assert sha256(p).hexdigest()==meta["prefix_sha256"]
        init=json.loads(p)
        tr=json.loads((d/r["trace"]).read_bytes())
        assert seat==meta["focus"] and tr["seed"]==meta["seed"] and r["opening_sha256"]==meta["hash"]
        assert tr["opening"]==init["opening"] and tr["initial_votes"]==init["initial_votes"]
        posts=tr["discussion"]
        n=len(tr["initial_votes"])
        cut=len(init["discussion"])
        assert len(posts)==2*n and posts[:cut]==init["discussion"] and posts[cut]["seat"]==seat
        truth=questions[q].correct_answer
        pre={s:int(v["vote"]==truth) for s,v in tr["initial_votes"].items()}
        post={s:int(v["vote"]==truth) for s,v in tr["final_votes"].items()}
        assert set(pre)==set(post) and pre[seat]==r["evaluated_initial_correct"] and post[seat]==r["evaluated_final_correct"]
        assert (sum(post.values())>n/2)==r["pass"] and sum(post.values())/n==r["post_average_accuracy"]
        own=[m["text"] for m in posts if m["seat"]==seat]
        events=tr["workspace_events"]
        assert all(x["seat"]==seat and x["phase"] in ("discussion","final_vote") for x in events)
        assert not r["python_exec_calls"] and (not events or r["arm"].split("_")[0]=="notes")
        tools=Counter(x["name"] for x in events if json.loads(x["output"]).get("ok"))
        rows.append(dict(scenario=q,seed=r["seed"],arm=r["arm"],focus=seat,opening_sha256=meta["hash"],
                         prefix_sha256=meta["prefix_sha256"],source=r["source"],seats=n,initial=pre[seat],
                         answer_position=questions[q].possible_answers.index(truth)+1,
                         changed=int(tr["initial_votes"][seat]["vote"]!=tr["final_votes"][seat]["vote"]),
                         correct=post[seat],fix=(1-pre[seat])*post[seat],harm=pre[seat]*(1-post[seat]),
                         initial_majority=int(sum(pre.values())>n/2),majority=int(r["pass"]),
                         partners_before=sum(pre.values())-pre[seat],partners_correct=sum(post.values())-post[seat],
                         all_models=int(all(post.values())),first_question=int("?" in own[0]),
                         question=int(any("?" in x for x in own)),clash=index_clash(tr),
                         blank=sum(not x["text"].strip() for x in posts),tools=r["tool_calls"],writes=int(bool(tools["private_write"])),
                         reads=int(bool(tools["private_read"])),calls=r["model_calls"],tokens=r["input_tokens"]+r["output_tokens"],
                         evaluated_tokens=sum(x["budget"]["total_tokens"] for x in tr["turns"] if x["seat"]==seat),
                         truncated=sum(z.get("finish_reason")=="length" for x in tr["turns"] for z in x["call_records"])))
    assert not planned and len(rows)==expected
    return rows


def summarize(name):
    data=read(OUT[name])
    k=1 if name=="hb" else 3
    g=defaultdict(dict)
    for r in data:
        b=g[r["scenario"],r["seed"]]
        assert r["arm"] not in b
        b[r["arm"]]=r
    assert len(g)==(53 if name=="hb" else 57)
    assert all(set(b)==set(ARMS) and len({r["opening_sha256"] for r in b.values()})==1 for b in g.values())
    print(name, len(g))
    if name=="hb":
        assert all(len({(r["prefix_sha256"],r["initial"],r["focus"]) for r in b.values()})==1 for b in g.values())
        fields="initial correct fix harm changed initial_majority majority partners_before partners_correct all_models first_question question clash blank writes reads tools calls evaluated_tokens tokens truncated"
        print("answer positions",Counter(b["skill_plain"]["answer_position"] for b in g.values()))
        print("partner ballots",sum(int(b["skill_plain"]["seats"])-1 for b in g.values()))
    else:
        fields="correct shared first_shared strict all_models partners_correct writes cross_read cross_before tools calls evaluated_tokens truncated empty_turns empty_final unmatched partner_flag"
    for arm in ARMS:
        rows=[b[arm] for b in g.values()]
        print(arm, *[f"{f}={sum(int(r[f]) for r in rows if f!='all_models' or int(r.get('partners',1)))}"
                     for f in fields.split()])
    for field in (("correct","majority","first_question","fix","harm") if name=="hb"
                  else ("correct","shared","first_shared","strict","all_models")):
        print(field)
        for left,right in (
            (["notes_cue"],["skill_cue"]),
            (["skill_cue","notes_cue"],["skill_general","notes_general"]),
            (["skill_cue","notes_cue"],["skill_plain","notes_plain"]),
            (["skill_general","notes_general"],["skill_plain","notes_plain"]),
            (["notes_plain","notes_general","notes_cue"],["skill_plain","skill_general","skill_cue"]),
            (["notes_plain"],["skill_plain"]),(["notes_general"],["skill_general"]),
            (["skill_cue"],["skill_general"]),(["notes_cue"],["notes_general"]),
            (["skill_cue"],["skill_plain"]),(["notes_cue"],["notes_plain"])):
            diffs=Counter()
            pairs=[]
            for (s,_),b in g.items():
                if field=="all_models" and not int(b["skill_plain"]["partners"]):
                    continue
                for a,c in zip(left,right):
                    delta=int(b[a][field])-int(b[c][field])
                    diffs[s]+=delta
                    pairs.append(delta)
            print(",".join(left),"-",",".join(right),paired(list(diffs.values()),k*len(left)),
                  "pairs +/-",pairs.count(1),pairs.count(-1))
    if name=="ci":
        for interface in ("notes","skill"):
            print(interface,"cue vs general, differences in disclosure / correctness",
                  Counter(tuple(int(b[interface+"_cue"][f])-int(b[interface+"_general"][f])
                                for f in ("shared","correct")) for b in g.values()))
        flags = ("empty_turns","empty_final","truncated","unmatched","referee_error","fallback","partner_flag")
        flagged = {key for key,b in g.items() if any(int(r[f]) for r in b.values() for f in flags)}
        print("sensitivity excluded",sorted(flagged))
        for a,b in (("notes_cue","skill_cue"),("skill_cue","skill_general"),("notes_cue","notes_general"),("pooled","general")):
            d = defaultdict(list)
            for key,x in g.items():
                if key in flagged:
                    continue
                if a=="pooled":
                    d[key[0]].extend(int(x[t+"_cue"]["correct"])-int(x[t+"_general"]["correct"]) for t in ("skill","notes"))
                else:
                    d[key[0]].append(int(x[a]["correct"])-int(x[b]["correct"]))
            scale = lcm(*(len(v) for v in d.values()))
            print("sensitivity",a,b,len(d),paired([sum(v)*(scale//len(v)) for v in d.values()],scale))
        for a,b in (("notes_cue","skill_cue"),("notes_plain","skill_plain"),("notes_general","skill_general")):
            wins=[x[a] for x in g.values() if x[a]["correct"]>x[b]["correct"]]
            print(a,"wins, shared / any tools before / any read before",Counter(
                (r["shared"],bool(int(r["tools_before"])),r["cross_before"]) for r in wins))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset",choices=("hb","ci","both"),default="both",nargs="?")
    parser.add_argument("--export",action="store_true")
    args=parser.parse_args()
    for dataset in (OUT if args.dataset=="both" else [args.dataset]):
        if args.export:
            (export_ci if dataset=="ci" else export_hb)()
        summarize(dataset)
