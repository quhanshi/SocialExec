"""Three independent DeepSeek completions of the actual starter, billed with play."""
from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import ast
import json
import os
import tomllib

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from ..commitment import reference
from .panel import panel, SCREEN, TEST, BLOCKS

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent/"template_review"
TARGET = Path("runs/hanabi_gap_v2/factorial_20261226_v1")
CAP = 3_200_000_000
DRAFTS = ("A","B","C")
TASK = """Fill the starter for two-player Hanabi. Maximize final team score (0..25) with an unknown teammate.
Produce a strong robust deterministic strategy using only public rules, observed play and the following schema.
You cannot see your own cards. A PLAY succeeds iff native rank 0..4 equals its color's current
fireworks count. Success advances that color, completing a color earns a token. Third misfire scores zero.
DISCARD earns a token. Hints cost 1 of max 8 tokens and reveal all matching partner cards to that partner;
other slots exclude that property. Slot 0 is oldest. On play/discard, close the gap, append draw if possible.
After last draw each player gets one more action. Each color has copies [3,2,2,2,1] indexed by rank 0..4.
c.view keys:
 seat ('P0' or 'P1'), round, people, rank_copies, deck_size, life_tokens, information_tokens,
 fireworks (dict letter R,Y,G,W,B to number 0..5), discard_pile, partner_hand (each is list of
 {'color':letter,'rank':int}), own_card_knowledge, partner_card_knowledge (lists parallel to hands:
 {'color':letter or None, 'rank':int or None,'plausible_colors':list[str],'plausible_ranks':list[int]}),
 legal_moves (same actions as c.space): dictionaries with action_type PLAY or DISCARD with card_index,
 or REVEAL_RANK with rank and target_offset=1, or REVEAL_COLOR with color and target_offset=1.
The attached starter is already defined. Write only class Rules(Program) implementing its methods as
needed. The real template engine calls seed(opening_view), then update(memory,event_id,visible) in
chronological order for each public move visible={'id':int,'player':'P0' or 'P1','move':action,'misfire':bool}.
c.history is a tuple of ('event', id, visible, {}) items. c.step starts at 1.
Implement objects and matches for hint effects: use {slot: attributes} with integer partner slot keys.
For each legal action the engine computes a row {'action':action, 'hits':set of affected objects,
'unknown':set, 'predictions':{},'values':{},'counts':{}} using your matches(obj,action) -> True/False/None.
Use rows and your own helper calculations in suggest(self,c,rows) to ALWAYS return one legal row action.
This pilot uses the host's existing forecasting and decision protocol, so skip predict/value/group_key,
condition and propose. Include a small deterministic selftest(self) with meaningful assert(s) for your
own methods. All methods must be ordinary Python. No external state. No imports. math, Counter and
deepcopy are available. No I/O, eval, introspection, randomness, decorators or global assignments.
No annotations needed. Keep your code under 12000 UTF-8 bytes. Do not copy the starter into your answer."""

def messages():
    starter=(TEMPLATE/"full/starter.py").read_text(encoding="utf8")
    return [dict(role="system",content='Return one JSON object {"code":"class Rules(Program):\\n..."} with valid Python source. No markdown.'),
            dict(role="user",content=TASK+"\n\n"+starter)]

def design():
    jobs=panel()
    return dict(study="hanabi_starter_x_authority_development_v1",original="H",model=plan.MODEL,
                effort="low",generation=sha(gateway.wire(messages(),0)),drafts=DRAFTS,blocks=BLOCKS,
                screening="highest mean over six different openings among complete candidates; break ties A B C",
                screen=SCREEN,openings={k:jobs[k].spec for k in SCREEN+TEST},
                images=plan.IMAGES,files={p.name:sha(p.read_bytes()) for p in (Path(__file__), HERE/"panel.py")},
                cap=CAP)

@contextmanager
def session():
    with ledger.exclusive(TARGET), closing(ledger.open_db(TARGET)) as db:
        require(not (TARGET/"CLOSED").exists(), "finished")
        # Only this process ever sees the prior authorized key. Never pass it to a guest.
        var="GALAXYWAVE_API_KEY"
        orig=os.environ.get(var)
        spec=design()
        try:
            line=Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
            os.environ[var]=tomllib.loads(line.lstrip("# ").strip())["api_key"]
            with closing(ledger.open_db(reference.TARGET,True)) as old:
                bound=json.loads(old.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0])
            require(ledger.binding(gateway.safe_account())==bound, "different account")
            meter=ledger.Meter(TARGET,db,spec,cap=CAP)
        finally:
            if orig is None: os.environ.pop(var,None)
            else: os.environ[var]=orig
        try:
            yield meter
        finally:
            meter.client.close()
            meter.refresh()
            ledger.log(phase="end",guard=meter.stop,**ledger.status(db))

def source(answer):
    code=json.loads(answer)["code"].strip()+"\n"
    require(len(code.encode())<=12000, "oversize")
    tree=ast.parse(code)
    require(len(tree.body)==1, "only class")
    cls=tree.body[0]
    require(isinstance(cls,ast.ClassDef) and cls.name=="Rules" and len(cls.bases)==1
            and isinstance(cls.bases[0],ast.Name) and cls.bases[0].id=="Program" and not cls.keywords
            and not cls.decorator_list,"subclass")
    require(all(isinstance(f,ast.FunctionDef) and not f.decorator_list for f in cls.body)
            and {"objects","matches","suggest","selftest"} <= {f.name for f in cls.body}, "methods")
    for n in ast.walk(tree):
        require(not isinstance(n,(ast.Import,ast.ImportFrom,ast.Global,ast.Nonlocal,ast.With,ast.AsyncWith))
                and not getattr(n,"attr","").startswith("_"+"_")
                and getattr(n,"id","") not in {"eval","exec","compile","open","__import__","globals","locals",
                "getattr","setattr","delattr","vars","breakpoint","print","input","help","dir"},"restricted")
    return code  # Plain data. Execute only inside the existing network-disabled workspace.

def candidate(db,name):
    return source(ledger.offline(db)("draft/"+name,1,0,messages()))

if __name__=="__main__":
    with session() as m:
        def gen(k):
            raw=m.ask("draft/"+k,1,0,messages())
            try:
                code=source(raw)
                print(k,sha(code),len(code.encode()),"bytes")
            except (ValueError,KeyError,RuntimeError,SyntaxError,TypeError) as exc:
                print(k,"invalid",type(exc).__name__,str(exc)[:60])
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(gen,DRAFTS))
