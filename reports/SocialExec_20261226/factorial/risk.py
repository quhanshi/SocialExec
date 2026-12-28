"""A small, separately metered follow-up. The four primary arms are frozen."""
import ast
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import tomllib

from socialrsi.experiments.socialexec_loop import ledger, gateway, plan
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from .draft import TARGET as MAIN, CAP, HERE, DRAFTS, TASK, TEMPLATE
from .panel import SCREEN
from .run import getpin

ROOT=MAIN/"optional_play"
LIMIT=150_000_000
QUESTION="success"
BRIEF="""Write a short deterministic decision component for two-player Hanabi. Maximize team score.
A fixed program already takes plays that are certain under the visible knowledge masks. Otherwise
it proposes one legal non-play action in c.view['alternative']. You may propose a PLAY instead,
or return None to keep that action. Handle incomplete knowledge using only observable information.
Do not hardcode teammate names, deals, or time indices. Compare the cost of a mistake with the benefit
and the available alternative. Avoid blind fallback to the first move.
Implement a single class Risk(Program) with these four instance methods, plus private helpers if needed:
- predict(self,c,field,given) returns {0:probability of misfire, 1:probability of success} for the
  given legal PLAY. field is 'success'. Use all the plausible colors and ranks. Sum to one.
- value(self,c,field,action,outcome) returns a finite number for each outcome 0 or 1 on this PLAY.
- suggest(self,c,rows): rows includes only legal PLAY actions. Each row contains 'action', as well as
  row['predictions']['success'] (your distribution) and row['values']['success'] (the expected value
  computed by the engine using your value function). Use the computed values. Return one row action
  or None. You can decline every play. Never return a non-play.
- selftest(self): a tiny meaningful test with assertions for one normal and one boundary case.
A normal Python class with methods only. No external state, I/O, imports, decorators, introspection,
randomness or globals. math, Counter and deepcopy are available. Keep it simple, around 40 lines.
Limit analysis and leave room for a valid JSON answer. Do not output any explanation."""


def prompt():
    public=TASK[TASK.index("You cannot see"):TASK.index("The attached starter")]
    starter=(TEMPLATE/"full/starter.py").read_text(encoding="utf8")
    return [dict(role="system",content='Return exactly {"code":"class Risk(Program):\\n..."} as JSON.'),
            dict(role="user",content=public+"\n"+starter+"\n"+BRIEF)]


def source(text):
    code=json.loads(text)["code"].strip()+"\n"
    require(len(code.encode())<=11000,"size")
    tree=ast.parse(code)
    require(len(tree.body)==1 and isinstance(tree.body[0],ast.ClassDef),"class only")
    cls=tree.body[0]
    required={"predict","value","suggest","selftest"}
    require(cls.name=="Risk" and len(cls.bases)==1 and isinstance(cls.bases[0],ast.Name)
            and cls.bases[0].id=="Program" and not cls.keywords and not cls.decorator_list,
            "class signature")
    require(all(isinstance(m,ast.FunctionDef) and not m.decorator_list for m in cls.body)
            and required<={m.name for m in cls.body},"missing methods")
    forbidden={"open","eval","exec","compile","getattr","setattr","delattr","print","input","globals",
               "vars","locals","breakpoint","help","dir","__import__"}
    for n in ast.walk(tree):
        require(not isinstance(n,(ast.Import,ast.ImportFrom,ast.Global,ast.Nonlocal,ast.With,ast.AsyncWith))
                and getattr(n,"id","") not in forbidden and not getattr(n,"attr","").startswith("__"),
                "unsupported syntax")
    return code  # Inert text. Never import this code on the host.


def read_draft(db,name):
    return source(ledger.offline(db)("risk/"+name,1,2,prompt()))


def generate():
    with ledger.exclusive(MAIN),closing(ledger.open_db(MAIN,True)) as prev,ledger.exclusive(ROOT),closing(
            ledger.open_db(ROOT)) as db:
        require(prev.execute("SELECT count(*) FROM done").fetchone()[0]==36,"finish main pilot")
        require(not prev.execute("SELECT 1 FROM req WHERE state='held'").fetchone(),"initial study active")
        protected=prev.execute("SELECT sum(reserved) FROM req").fetchone()[0]
        require(protected+LIMIT<=CAP,"exceeds shared budget")
        main_drop=Decimal(ledger.status(prev)["drop"])
        require(gateway.nano(main_drop)+LIMIT<=CAP,"insufficient balance margin")
        spec=dict(model=plan.MODEL,effort="low",drafts=DRAFTS,screen=SCREEN,
                  base=sha((MAIN/"fallback.json").read_bytes()),selection="total score then A B C",
                  prompt=sha(gateway.wire(prompt(),2)),code=sha(Path(__file__).read_bytes()),
                  prior_guard=protected,prior_debit=str(main_drop),cap=LIMIT)
        require(not (ROOT/"CLOSED").exists(),"finished")
        var="GALAXYWAVE_API_KEY"
        previous=os.environ.get(var)
        try:
            line=Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
            os.environ[var]=tomllib.loads(line.lstrip("# ").strip())["api_key"]
            require(ledger.binding(gateway.safe_account())==getpin(prev,"account"),"wrong account")
            meter=ledger.Meter(ROOT,db,spec,cap=LIMIT)
        finally:
            if previous is None: os.environ.pop(var,None)
            else: os.environ[var]=previous
        try:
            for name in DRAFTS:
                text=meter.ask("risk/"+name,1,2,prompt())
                try:
                    s=source(text)
                    print(name,len(s.encode()),sha(s))
                except (KeyError,ValueError,TypeError,RuntimeError,SyntaxError) as e:
                    print(name,"invalid",type(e).__name__)
        finally:
            meter.client.close()
            meter.refresh()
            ledger.log(**ledger.status(db))


if __name__=="__main__":
    generate()
