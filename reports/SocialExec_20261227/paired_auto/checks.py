"""Local-only tests and independent checks of the original H execution window."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from ..paired_native.native import (plan, panel, play, replay, RUN, dump, require, sha, prompt,
                                     decision, Policy, opening, games, freeze)
from ..paired_native.run import selected
from .control import Delegated, reasons, resolve, loop_watch, FileError

ROOT = RUN.parent/"paired_auto_20261227"


def check_turns(data, row):
    strikes = length = 0
    auth = False
    for i,t in enumerate(data["turns"], 1):
        flags = t["reasons"]
        p = t["proposal"]
        if i==1 or not auth:
            expected = ["start" if i==1 else "manual"]
        else:
            expected = (["two_misses"] if strikes>=2 else []) + (["eight_auto"] if length>=8 else [])
            # Only the pre-review version can trigger an abstention.
            if t["first_status"] in ("invalid","review"):
                expected.append(t["first_status"])
        require(flags == expected, "unexpected request for control")
        require(bool(flags)==bool(t["attempts"]) and len(t["attempts"])<=5, "calls at wrong step")
        if flags:
            strikes = length = 0
        else:
            require(t["program"] and t["auto"] and auth, "unauthorized automation")
        if t["program"]:
            require(p["move"]==t["move"] and p["status"]=="base", "different delegated move")
            length+=1
        y = decision.new_feedback(row["benchmark"],t["feedback"])
        require(y==t["actual"]==t["watch"]["y"],"wrong public outcome")
        miss = t["program"] and y is not None and p["p"] not in (None,0.5) and (p["p"]>.5)!=y
        strikes = strikes+1 if miss else 0
        require(t["watch"]["automatic"]==length and t["watch"]["streak"]==strikes, "wrong counters")
        auth = t["auto"]


def one(k, row, files, ask, checkpoint=None):
    def request(key,turn,trial,msg):
        return ask("online/"+key+"/"+str(trial+1), turn, 3, msg)
    control = Delegated(row["benchmark"], k, files, request)
    def settle(step):
        control.settle(step)
        if checkpoint:
            checkpoint(step)
    data = play(row, files, control, settle)
    check_turns(data, row)
    return data


def smoke(k):
    row = panel()[k]
    def answer(_,t,trial,msg):
        prompt.public_only(json.loads(msg[1]["content"]))
        require(trial==3 and row["opening_sha256"] not in dump(msg) and row["item_id"] not in dump(msg),"prompt")
        view = json.loads(msg[1]["content"])
        require(view["checks"]["handoff"]["status"]=="base","policy failed "+k)
        return dump(dict(move="run",auto=True,basis="fixture"))
    data = one(k, row, selected(row["benchmark"]), answer)
    pure = json.loads((RUN/"pure"/(k+".json")).read_bytes())
    for field in ("score","initial","pair","opening","termination"):
        require(pure[field]==data[field],"reference mismatch")
    for step,orig in zip(data["turns"],pure["turns"],strict=True):
        for field in ("move","visible_sha","feedback"):
            require(step[field]==orig[field], "different program behavior")
    replay(row, data)
    counts = Counter(f for t in data["turns"] for f in t["reasons"])
    print(k,"unchanged",len(data["turns"]),dict(counts),flush=True)


def units():
    active = dict(move={"action":1},p=.8,status="base")
    watch = loop_watch.Watch("rhs")
    for i in range(1,9):
        watch.commit(i,active,None,active["move"],True)
        watch.settle([dict(opponent_choice=0 if i in (1,7,8) else 1)])
        if i<8: require(not watch.due(),"early")
    require(watch.due()==["two_misses","eight_auto"],"dual trigger")
    watch.start_window()
    require(not watch.due(),"reset")
    for flag in ("review","invalid"):
        rule = dict(active,status=flag)
        require(reasons(False,True,watch,rule)==[flag],"missing return")
        for obj in ({"move":"run","auto":True},{"move":{"action":0}},{"move":{"action":0},"auto":1}):
            try:resolve(obj,rule,"rhs",{})
            except FileError:pass
            else:raise AssertionError("unsafe delegation")
    require(reasons(False,False,watch,active)==["manual"],"manual")
    for i,p in enumerate((.9,.5,.9,.9),1):
        watch.commit(i,dict(active,p=p),None,active["move"],True)
        watch.settle([dict(opponent_choice=0)])
        require(bool(watch.due())==(i==4),"tie breaking")
    print("window, tie, manual, invalid, review and explicit authorization checks passed",flush=True)


if __name__=="__main__":
    units()
    plan.check_images()
    jobs = list(panel()) if "all" in sys.argv else ["hanabi01","ct03","rhs01","rhs02"]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(smoke,jobs))
