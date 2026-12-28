"""Generate only the choice between legal discards. No benchmark answers in the prompt."""
import ast
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import textwrap
import tomllib

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from ..factorial.draft import TARGET as MAIN, CAP, TASK, TEMPLATE
from ..factorial.panel import SCREEN
from ..factorial.run import getpin

HERE = Path(__file__).resolve().parent
LIB = TEMPLATE / "modular"
ROOT = MAIN.parent / "modular_discard_20261227_v1"
LIMIT = 150_000_000
NAMES = ("A", "B", "C")
ARMS = ("free", "joint", "split")
PARTS = ("weight", "value", "suggest")
CALLS = tuple(key for i, name in enumerate(NAMES)
              for key in ("free/"+name, "joint/"+name, "split/"+PARTS[i]))
NAMESPACE = "modular_discard_extra_development_v1"
SEEDS = tuple(920_000_000 + int(sha(f"{NAMESPACE}/{i}")[:10], 16) % 70_000_000 for i in range(12))
PUBLIC = TASK[TASK.index("You cannot see"):TASK.index("The attached starter")]
INTRO = """You are writing a deterministic Python decision component for two-player Hanabi.
Maximize team score with an unknown partner. A frozen strategy has ALREADY decided to DISCARD.
Choose WHICH card to discard among all legal discards. Do not change that decision type. Each choice
earns one token. Consider only information visible now and public rules; no lookahead into hidden cards.
""" + PUBLIC + """c.view is the current public state described above. Use only c.view, no other state.
Colors and ranks in own_card_knowledge constrain the card: any provided color and rank are exact;
the plausible lists also exclude identities. The cards in partner_hand, discard_pile and one card
per already built rank of each color are outside your hand. All indices are zero based.
No partner names, time-specific rules, deck seeds, outside data, IO, imports, decorators, globals,
randomness or introspection. Builtins, math and Counter available. Ordinary instance methods, no
annotations or top-level helpers. Each method independent, local helper functions allowed.
Return valid JSON with a single key "variants" holding a LIST of Python source STRINGS.
Write unindented def lines as if at top level. No class statement, Markdown, explanations or tests.
Use short simple Python. Keep total source under 5000 bytes. Keep analysis brief.
"""
FREE = """def choose(self, c, actions): actions is a tuple of legal DISCARD dictionaries. Assess them
using any calculation you like. Return exactly one of these dictionaries, even on ties."""
BRIEFS = {
    "weight": """def weight(self, c, action, outcome): outcome is a (color, rank) tuple, a possible identity
of the card at action['card_index']. Return a nonnegative finite relative weight. Zero for any impossible
identity under the masks or no remaining copies. Positive total over the 25 identities of each slot.
The host normalizes these weights. Do not compute a sum or normalize them yourself.""",
    "value": """def value(self, c, field, action, outcome): field is 'identity'. If the card at
action['card_index'] actually were the (color, rank) tuple outcome, how good would discarding it be?
Return a finite numeric utility. Higher is better. Keep values comparable between slots.
The host integrates over identities, so do NOT multiply by probability here.""",
    "suggest": """def suggest(self, c, rows): each legal DISCARD has a row with keys 'action' (the native
dictionary), 'values' (a dict mapping 'identity' to the computed expected utility, higher is better)
and 'rank' (1 for highest expected utility; exact ties share a rank). Return the 'action' dictionary of
a top-ranked row, breaking ties as you think best. Assume each row has a finite computed utility.""",
}
SIGNATURES = dict(choose=3, weight=4, value=5, suggest=3)


def messages(key):
    arm, item = key.split("/")
    if arm == "split":
        request = ("Write THREE distinct alternative implementations of just the following method."
                   " One implementation per string, each with the same signature. Keep each short.\n"+BRIEFS[item])
    else:
        brief = FREE if arm == "free" else "\n".join(BRIEFS.values())
        request = ("Write ONE variant, a single string containing all requested methods.\n"+brief)
    return [dict(role="system", content="Write concise, runnable Python. Output a JSON object only."),
            dict(role="user", content=INTRO+request)]


def method_list(body, expected):
    """Parse structure only. No imports, eval, or execution of generated text on the host."""
    require(type(body) is str and 0 < len(body.encode()) <= 6000, "bad source length")
    source = textwrap.dedent(body).strip()+"\n"
    tree = ast.parse(source)
    require(all(isinstance(f, ast.FunctionDef) for f in tree.body) and
            sorted(f.name for f in tree.body) == sorted(expected), "wrong method list")
    for f in tree.body:
        args = f.args
        require(not (args.vararg or args.kwarg or args.posonlyargs or args.defaults or args.kwonlyargs)
                and len(args.args) == SIGNATURES[f.name] and args.args[0].arg == "self", "signature")
    banned = {"eval","exec","__import__","open","globals","locals","vars","getattr","setattr","delattr",
              "input","print","compile","breakpoint","help","dir","type","super","classmethod","staticmethod"}
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef):
            require(not n.decorator_list and n.returns is None, "decorated or annotated function")
        require(not isinstance(n, (ast.ClassDef, ast.With, ast.AsyncWith, ast.Import, ast.ImportFrom,
                                   ast.AsyncFunctionDef, ast.Global, ast.Nonlocal))
                and not (isinstance(n, ast.arg) and n.annotation is not None)
                and getattr(n,"id","") not in banned and not getattr(n,"id","").startswith("__")
                and not getattr(n,"attr","").startswith("__"), "forbidden constructs")
    return source


def extract(key, reply, index):
    arm, item = key.split("/")
    parts = json.loads(reply)["variants"]
    require(type(parts) is list and len(parts)==(3 if arm=="split" else 1), "wrong number of variants")
    expected = (item,) if arm=="split" else (("choose",) if arm=="free" else PARTS)
    return method_list(parts[index if arm=="split" else 0], expected)


def candidate(db, arm, name):
    require(arm in ARMS and name in NAMES, "unknown candidate")
    keys = ["split/"+p for p in PARTS] if arm=="split" else [arm+"/"+name]
    sources = [extract(k,ledger.offline(db)(k,1,0,messages(k)),NAMES.index(name)) for k in keys]
    return "class Candidate(Program):\n"+textwrap.indent("\n".join(sources),"    ")


def design():
    return dict(study=NAMESPACE, model=plan.MODEL, effort="low", limit=LIMIT, screen=SCREEN, seeds=SEEDS,
                calls={k:sha(gateway.wire(messages(k),0)) for k in CALLS}, order=CALLS,
                arms=ARMS, candidates=NAMES, split_join="by index only, no cross product",
                select="pass independent probes, complete six games, maximize sum then A B C",
                primary="split vs guarded; secondary against free, joint, H22 and H22-discard",
                diagnostics="old 42 non-screen and 24 previously seen extension conditions",
                confirm="24 new paired development conditions, 12 decks, all six partners at both seats",
                baseline=sha((MAIN/"fallback.json").read_bytes()), images=plan.IMAGES,
                files={p.name:sha(p.read_bytes()) for p in (Path(__file__), LIB/"engine.py", LIB/"starter.py",
                       HERE/"probes.py", HERE/"guest.py")})


def previous():
    """Reconcile the eight preceding journals and retain the earlier transport reserves."""
    stages = ("gap","gap_comparison","sibling","native_comparison","native_reference","native_forks")
    folders = [MAIN.parent/"commitment_20261226_v2"/k for k in stages] + [MAIN,MAIN/"optional_play"]
    first = end = identity = None
    protected = 0
    for folder in folders:
        with closing(ledger.open_db(folder,True)) as db:
            current = getpin(db,"account")
            if identity is None:
                identity = current
            require(current==identity and not db.execute("SELECT 1 FROM req WHERE state='held'").fetchone(),
                    "account or activity changed")
            wallet = list(db.execute("SELECT val FROM wallet ORDER BY rowid"))
            start = Decimal(wallet[0][0])
            if first is None:
                first = start
            require(end is None or abs(end-start)<Decimal("0.0000001"),"non-contiguous historical charges")
            end = Decimal(wallet[-1][0])
            if folder in (MAIN,MAIN/"optional_play"):
                require((folder/"CLOSED").exists(),"previous generation not closed")
                protected += db.execute("SELECT sum(reserved) FROM req").fetchone()[0]
    require(protected+LIMIT<=CAP and gateway.nano(first-end)+LIMIT<=10*gateway.UNIT,"shared budget")
    return identity, first, end, protected


def main(live):
    account, first, end, protected = previous()
    manifest = design()
    print("prior debit",round(first-end,8),"protected in recent journals",protected/gateway.UNIT,
          "new cap",LIMIT/gateway.UNIT,"design",sha(dump(manifest)),flush=True)
    if not live:
        return
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        require(not (ROOT/"CLOSED").exists(),"finished")
        var = "GALAXYWAVE_API_KEY"
        previous_key = os.environ.get(var)
        try:
            line = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
            os.environ[var] = tomllib.loads(line.lstrip("# ").strip())["api_key"]
            require(ledger.binding(gateway.safe_account())==account, "account changed")
            meter = ledger.Meter(ROOT,db,manifest,cap=LIMIT)
        finally:
            if previous_key is None:
                os.environ.pop(var,None)
            else:
                os.environ[var] = previous_key
        try:
            start = Decimal(db.execute("SELECT val FROM wallet ORDER BY rowid LIMIT 1").fetchone()[0])
            require(abs(start-end)<Decimal("0.0000001") and
                    gateway.nano(first-start)+LIMIT<=10*gateway.UNIT, "balance changed before run")
            for key in CALLS:
                reply = meter.ask(key,1,0,messages(key))
                try:
                    for i in range(3 if key.startswith("split/") else 1):
                        extract(key,reply,i)
                    print(key,"parsed",flush=True)
                except (ValueError,TypeError,SyntaxError,RuntimeError,KeyError,IndexError):
                    print(key,"invalid or incomplete",flush=True)
        finally:
            meter.client.close()
            meter.refresh()
            ledger.log(**ledger.status(db))


if __name__=="__main__":
    import sys
    require(sys.argv[1:] in ([],["--live"]),"use --live only for approved generation")
    main(bool(sys.argv[1:]))
