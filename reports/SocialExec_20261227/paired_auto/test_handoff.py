"""Force rare control paths in one isolated, unscored fixture. No network or paid replies."""
import json
from .checks import one, panel, plan, replay, require, selected, dump


def smoke():
    row=panel()["rhs02"]
    files=selected("rhs")
    src=files["rules.py"]
    header="    def suggest(self, c, rows):"
    require(src.count(header)==1,"fixture needs known source")
    files["rules.py"]=src.replace(header,header+'\n        if c.step == 5: raise ValueError("fixture")')
    files["rules.py"]+='\n    def review(self, view, move):\n        return view["round"] == 3\n'
    def answer(_,t,trial,msg):
        v=json.loads(msg[1]["content"])
        if t in (3,5):
            reason="review" if t==3 else "invalid"
            require(reason in v["checks"]["handoff"]["reasons"],"no handoff")
            if not v["reply_issue"]:
                return dump(dict(move="run",auto=True))
            return dump(dict(move={"action":0},auto=False))
        if t in (4,6):
            require(v["checks"]["handoff"]["reasons"]==["manual"],"missing manual turn")
        return dump(dict(move="run",auto=True))
    record=one("fixture",row,files,answer)
    ts=record["turns"]
    for idx in (2,4):
        require(len(ts[idx]["attempts"])==2 and not ts[idx]["program"] and not ts[idx]["auto"],"unexpected delegation")
    require(not ts[1]["attempts"] and not ts[6]["attempts"],"automation did not resume")
    replay(row,record)
    print("abstention, failure, blocked run, manual choice and reauthorization passed")


if __name__=="__main__":
    plan.check_images()
    smoke()
