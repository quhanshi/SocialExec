"""Inspect paired choices from a verified workspace history screen. Read-only, no API access."""
from contextlib import closing
from pathlib import Path
import argparse
import csv
import json

from socialrsi.experiments.socialexec_loop import ledger, prompt
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_skill.history import batch, report, runtime


def keyed_prompts(db):
    q = "SELECT scenario,turn,trial,body,sig FROM req WHERE state='ok'"
    out = {}
    for owner, t, i, body, sig in db.execute(q):
        require(sha(body) == sig, "checksum")
        key = owner, t, i
        require(key not in out, "duplicate paid success")
        out[key] = body
    return out


def get_prompt(row, body, t, i):
    fields = [w for w in row["wire"] if (w["turn"], w["trial"]) == (t, i)]
    require(len(fields) == 1, "missing fork request")
    w = fields[0]
    raw = body[w["owner"], t, i]
    require(sha(raw) == w["wire_sha256"], "request drift")
    system, user = json.loads(raw)["messages"]
    return system["content"], json.loads(user["content"])


def at(row, t):
    if "payload" in row:
        return row["payload"]["turns"][t-1]
    if row.get("failed_turn") == t:
        return {"attempts": row["failed_attempts"], "edit": "invalid", "changed": False}
    return None


def effect(row, t, i, ticket):
    turn = at(row, t)
    if turn is None:
        return "unknown"
    after = turn["attempts"][i:]
    if any("pytest" in entry for entry in after):
        return "retest"
    if after[-1].get("reply", {}).get("tested") == ticket:
        if turn["edit"] == "install":
            return "install" if turn["changed"] else "unchanged"
        if turn["edit"] == "shadow":
            return "shadow"
    return turn["edit"] if turn["edit"] in {"keep","drop","reset","back","invalid"} else "other"


def first_pair(left, right, body):
    t, i = left["fork"]
    vs, vu = get_prompt(left, body, t, i)
    hs, hu = get_prompt(right, body, t, i)
    replay = hu.pop("replay")
    require(vu == hu and "replay" not in vu, "additional difference in seat prompt")
    require(vu["pytest"]["source_sha256"] == sha(vu["draft_code"]), "different source")
    require(t > 1 and replay["all"]["turns"] == t - 1, "pending turn included")
    suffix = ("\nreplay re-runs the currently active rule (old) and this tested draft (new) on "
              "settled turns before this decision. It is in-sample, not a future test.")
    require(hs.endswith(suffix), "missing replay explanation")
    head = hs[:-len(suffix)]
    if not vu.get("followup") and not vu.get("shadow"):
        head = head.replace("\n\n"+runtime.GUIDE+"\n", "\n\n", 1)
    require(head == vs, "other system prompt differences")
    full, recent = replay["all"], replay["last8"]
    ticket = vu["pytest"]["ticket"]
    a, b = (effect(r, t, i, ticket) for r in (left, right))
    va, ha = at(left,t), at(right,t)
    valid = all("payload" in r for r in (left,right))
    choices_ok = not {"unknown","invalid"}.intersection({a,b})
    diff = diff_owner = None
    next8 = [None, None]
    if valid:
        v, h = left["payload"]["turns"], right["payload"]["turns"]
        require(v[:t-1] == h[:t-1], "different pre-test path")
        require(va["review"] == ha["review"] and va["observation_sha256"] == ha["observation_sha256"],
                "different opening at fork")
        if left["game"] == "rhs":
            next8 = [sum(s["public_feedback"][0]["my_payoff"] for s in turns[t-1:t+7])
                     for turns in (v,h)]
        diff = next((j+1 for j,(x,y) in enumerate(zip(v,h)) if x["move"] != y["move"]), None)
        if diff is not None:
            diff_owner = "/".join("program" if r[diff-1]["program"] else "manual" for r in (v,h))
        if diff is None:
            require(len(v) == len(h) and left["payload"]["score"] == right["payload"]["score"],
                    "score divergence without action difference")
    scores = [r.get("payload",{}).get("score") for r in (left,right)]
    # A same-prefix comparison is separate from the two actually played trajectories.
    same_prefix = {}
    for arm, path, choice in (("V",left,a), ("H",right,b)):
        last = {}
        if choice == "install" and path.get("payload"):
            steps = path["payload"]["turns"][t-1:]
            for step in steps:
                if step["version"] != steps[0]["version"] or step["backup"] != steps[0]["backup"]:
                    break
                last = step["settled"]["followup"]["all"]
        same_prefix[arm+"_running_turns"] = last.get("turns")
        same_prefix[arm+"_running_differences"] = last.get("different")
        same_prefix[arm+"_same_prefix_delta"] = report.delta(last)
    return dict(game=left["game"], case=left["scenario"], turn=t, history=full["turns"],
                different=full["different"], forecasts=full["forecast_pairs"],
                old_net=(full["net"] or {}).get("old"), new_net=(full["net"] or {}).get("new"),
                past_delta=report.delta(full), recent_delta=report.delta(recent),
                old_brier=(full["brier"] or {}).get("old"), new_brier=(full["brier"] or {}).get("new"),
                V_choice=a, H_choice=b, changed_choice=a != b if choices_ok else None,
                V_final_edit=va.get("edit") if va else None, H_final_edit=ha.get("edit") if ha else None,
                same_version=(va["version"]==ha["version"]) if valid else None,
                same_move=(va["move"]==ha["move"]) if valid else None,
                same_auto=(va["auto"]==ha["auto"]) if valid else None,
                same_executor=(va["program"]==ha["program"]) if valid else None,
                same_note=(va["note"]==ha["note"]) if valid else None,
                divergent_move_V_H=diff_owner,
                V_real_next8=next8[0], H_real_next8=next8[1],
                first_different_move=diff, V_score=scores[0], H_score=scores[1],
                delta=scores[1]-scores[0] if valid else None, **same_prefix)


def audit(root, partial=False):
    with closing(ledger.open_db(root, True)) as db:
        db.execute("BEGIN")
        if not partial:
            batch.proof_for(root, db)
        saved = {k:json.loads(v) for k,v in db.execute("SELECT scenario,payload FROM done")}
        s = ledger.status(db)
        used = keyed_prompts(db)
        for body in used.values():
            u = json.loads(json.loads(body)["messages"][1]["content"])
            prompt.public_only(u)
            if "replay" in u:
                runtime.validate(u["game"],u["replay"],u["state"]["round"]-1)
        actual = {}
        for r in saved.values():
            for w in r["wire"]:
                key = w["owner"], w["turn"], w["trial"]
                require(sha(used[key]) == w["wire_sha256"], "reused wrong message")
                actual[key] = actual.get(key,0)+1
        if not partial:
            require(set(used)==set(actual) and all(n in (1,2) for n in actual.values()), "unbound usage")
        tokens = db.execute("SELECT sum(ni),sum(no),sum(reason) FROM req WHERE state='ok'").fetchone()
    cases, first = {}, []
    for scenario in sorted({k[1:] for k in saved}):
        if not all(a+scenario in saved for a in ("H","V")):
            continue
        v, h = saved["V"+scenario], saved["H"+scenario]
        batch.check_pair(v,h)
        if v["fork"]:
            first.append(first_pair(v, h, used))
        cases.update({"V"+scenario:v,"H"+scenario:h})
    metrics, pairs, drafts = report.summarize(cases)
    metrics["billing"] = {k:s[k] for k in ("states","usd","estimated","drop","peak","peak_guard","protected","reasoning_saved")}
    metrics["billing"].update(input_tokens=tokens[0], output_tokens=tokens[1], reasoning_tokens=tokens[2],
                              shared=sum(c==2 for c in actual.values()))
    metrics["first"] = dict(eligible=len(first), valid=sum(p["delta"] is not None for p in first),
                            valid_choices=sum(p["changed_choice"] is not None for p in first),
                            choices_v=sum(p["V_choice"]=="install" and p["changed_choice"] is not None for p in first),
                            choices_h=sum(p["H_choice"]=="install" and p["changed_choice"] is not None for p in first),
                            action_disagreement=sum(p["different"]>0 for p in first),
                            different_choice=sum(p["changed_choice"] is True for p in first),
                            different_version=sum(p["same_version"] is False for p in first),
                            different_move_at_fork=sum(p["same_move"] is False for p in first),
                            different_auto=sum(p["same_auto"] is False for p in first),
                            different_note=sum(p["same_note"] is False for p in first),
                            different_play=sum(p["first_different_move"] is not None for p in first))
    metrics["failures"] = {k:v["failed_turn"] for k,v in cases.items() if v.get("failed")}
    return metrics, first, pairs, drafts


def write(folder, data):
    metrics, first, pairs, drafts = data
    folder.mkdir(exist_ok=True, parents=True)
    for name, items in (("first_forks", first),("pairs",pairs),("drafts",drafts)):
        with (folder / (name+".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            if items:
                w=csv.DictWriter(f, fieldnames=list(items[0]))
                w.writeheader()
                w.writerows(items)
    (folder/"result.json").write_text(json.dumps(metrics, indent=2),encoding="utf8")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--partial", action="store_true", help="Read finished pairs only and do not export.")
    parser.add_argument("--output", type=Path)
    args=parser.parse_args()
    data=audit(args.root.resolve(),args.partial)
    if args.output and not args.partial:
        write(args.output, data)
    print(dump(data[0]))
    for p in data[1]:
        print(*(p[k] for k in ("game","case","turn","different","past_delta","V_choice","H_choice","first_different_move","delta")))
