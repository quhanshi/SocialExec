"""Recheck frozen inputs and the scoring ceiling without running a guest or a model."""
from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p55 import audit as old
from socialrsi.agents.social_tom.methods import _estimate_messages_tokens
from .run import (
    CONCURRENCY, HERE, LIMITS, PAIRS, REVISIONS, RUN, base, check, p, previous,
    read, reference, sha, sources, tasks_for,
)


def inspect():
    m = read(RUN/"preview_manifest.json")
    first = read(RUN/"openings.json")
    pr, _ = base.b32.restore()
    tasks = tasks_for(pr)
    ref = previous.folder("ct")/"frozen_manifest.json"
    prior = read(ref)
    old_task, = [r for r in prior["tasks"] if r["revision"]==13 and r["item_id"]=="ct_b32"]
    extra = m["extra"]
    check(sha(ref)==extra["p56_manifest"] and
          prior["extra"]["opening_hashes"][old_task["record_key"]]==extra["p56_r13_opening"] and
          pr.metadata()==extra["prefix"] and m["upstream"]==prior["upstream"], "prior drift")
    check(m["tasks"]==[t.manifest_entry() for t in tasks] and m["keys"]==[t.record_key for t in tasks] and
          set(first)==set(m["keys"]) and extra["limits"]==LIMITS and
          extra["concurrency"]==extra["docker_concurrency"]==CONCURRENCY and
          extra["probe"]==read(RUN/"probe.json") and extra["probe"]["peak_concurrency"]==CONCURRENCY and
          extra["probe"]["completed"]==len(tasks)==PAIRS*2, "preflight inputs")
    count = sources(RUN,m)
    output = []
    for rev in REVISIONS:
        guide = reference.render("ct",domain=False,revision=rev)
        opening = None
        for t in (t for t in tasks if t.revision==rev):
            s,u,b = base.expected_first(t, pr.visible, m)
            x = first[t.record_key]
            check(x==dict(system=s+"\n\n"+guide,user=u,tools=b) and x["system"].count(guide)==1 and
                  len(b)==1 and b[0]["name"]=="bash" and "## RHS" not in guide and "w.offers" not in guide and
                  "domain_tools" not in m, "wrong prompt or capabilities")
            opening = opening or x
            check(opening==x and p._digest(x)==extra["opening_hashes"][t.record_key], "different repeats")
        if rev==13:
            check(p._digest(opening)==extra["p56_r13_opening"], "different baseline")
        output.append(dict(revision=rev, samples=PAIRS, guide_chars=len(guide),
            system_tokens_estimate=_estimate_messages_tokens(opening["system"],[]),
            opening_sha256=p._digest(opening), user_sha256=p._digest(opening["user"]),
            tools_sha256=p._digest(opening["tools"]), sources=count, peak=extra["probe"]["peak_concurrency"],
            manifest_sha256=sha(RUN/"preview_manifest.json")))
    check(all(len({r[k] for r in output})==1 for k in ("user_sha256","tools_sha256")) and
          output[0]["opening_sha256"]!=output[1]["opening_sha256"],"unpaired input")
    return pr,tasks,m,output


if __name__=="__main__":
    pr,_,_,output = inspect()
    ceiling = old.check_actions(pr)
    csv_report(HERE/"preflight.csv",output)
    csv_report(HERE/"ceilings.csv",[ceiling])
    print("Inputs",[(r["revision"],r["samples"],r["guide_chars"],r["system_tokens_estimate"]) for r in output])
    print("Native", {k:ceiling[k] for k in ("actions","positive","best","best_count")})
