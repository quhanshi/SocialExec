"""Read only. Inspect public legal choices and reply shape, without filling missing permissions."""
from contextlib import closing
import json
from socialrsi.experiments.socialexec_study.journal import unpacked
from .audit import save, amd_db
from .study import AMD,GW,ledger,require
from .finish import FINAL

FIELDS = {"move","auto","edit","code","note","tested"}


def inspect(messages,text):
    state=json.loads(messages[-1]["content"])["state"]
    try:
        reply=json.loads(text)
    except (ValueError,TypeError):
        reply=None
    if not isinstance(reply,dict):
        return dict(kind="no_object",legal_manual=0,explicit_auto=0,extra_p=0,other_extra=0,format_only=0)
    move=reply.get("move")
    manual=type(move) is dict and move in state["legal_moves"]
    explicit=type(reply.get("auto")) is bool
    p="p" in reply
    extra=bool(set(reply)-FIELDS-{"p"})
    # An omitted authorization always needs a new answer. This flag does not imply recoverability.
    fmt=manual and set(reply)<={"move","auto","p"} and (p or "auto" not in reply)
    return dict(kind="run" if move=="run" else "manual" if isinstance(move,dict) else "other",
                legal_manual=int(manual),explicit_auto=int(explicit),extra_p=int(p),
                other_extra=int(extra),format_only=int(fmt))


def check(source,job,r,attempts):
    require(r.get("failure")=="no_decision" and len(attempts)==len(r["attempts"]),"missing history")
    result=[]
    for index,(msgs,text,finish) in enumerate(attempts):
        shape=inspect(msgs,text)
        result.append(dict(source=source,method=job.split("/")[0],id=r["scenario"],
                           turn=r["turn"],trial=index+1,finish=finish,**shape))
    return result


def main():
    rows=[]
    for directory in (GW,FINAL):
        with closing(ledger.open_db(directory,True)) as db:
            main=list(db.execute("SELECT scenario,payload FROM done ORDER BY scenario"))
            extra=[("sibling/"+k.split("/")[1],v) for k,v in db.execute(
                "SELECT k,v FROM pin WHERE k LIKE 'posthoc_translation/%' ORDER BY k")]
            for job,p in main+extra:
                r=json.loads(p)
                if r["score"] is not None:
                    continue
                a=[(json.loads(body)["messages"],text,finish) for body,text,finish in db.execute(
                     "SELECT body,answer,finish FROM req WHERE scenario=? AND turn=? AND state='ok' ORDER BY trial",
                     (job,r["turn"]))]
                rows.extend(check("optin" if job.startswith("sibling/") else "galaxy",job,r,a))
    for f in sorted(AMD.glob("native?/study.sqlite3")):
        with closing(amd_db(int(f.parent.name[-1]))) as db:
            for job,data in db.execute("SELECT job,data FROM results ORDER BY job"):
                r=unpacked(data)
                if r["score"] is not None:
                    continue
                a=[(unpacked(body),unpacked(text),finish) for body,text,finish in db.execute(
                    "SELECT prompt,reply,finish FROM attempts WHERE job=? AND turn=? AND state='ok' ORDER BY id",
                    (job,r["turn"]))]
                rows.extend(check("amd",job,r,a))
    if rows:
        save("failures",rows)
    print("missing",len({(r["id"],r["method"]) for r in rows}),"attempts",len(rows),
          {k:sum(r[k] for r in rows) for k in ("legal_manual","explicit_auto","extra_p","format_only")})


if __name__=="__main__":
    main()
