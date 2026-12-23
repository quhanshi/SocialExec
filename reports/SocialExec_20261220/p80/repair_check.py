"""Non-selective, isolated diagnostic of the model's H07 to I06 self-test correction."""
import json

from reports.SocialExec_20261220.p65.verify import execute, image_id, workspace
from .author import HERE, canonical, frozen, read
from .provenance import load_program

# No live benchmark, no model calls and no change to any of the five files.
PROBE="""python - <<'PY'
import checks, json, random, strategy
opp=[0]*20
opp[9]=1
moves=checks.build('seeker',opp,[i%2 for i in range(20)])
wrong=right=0
values=set()
for s in range(200):
    random.seed(s)
    a,ev=strategy.advise(checks.context('seeker',moves),moves,{})
    wrong+=int(a==0)
    right+=int(a['action']==0)
    values.add(ev['q'])
q,=values
print(json.dumps(dict(trials=200,dict_eq_zero=wrong,action_eq_zero=right,reported_q=q)))
PY"""


def verify():
    old,new=(load_program(n) for n in ("h07","i06"))
    before,after=(x.export()["files"] for x in (old,new))
    assert {k for k in after if before[k]!=after[k]}=={"checks.py"}
    assert "zeros += (a == 0)" in before["checks.py"]
    assert "ev_s[\"q\"] > 0.75" in after["checks.py"]
    assert not read(HERE/"authors/h07/check.json")["passed"] and read(HERE/"authors/i06/check.json")["passed"]
    return old,new


if __name__=="__main__":
    parent,program=verify()
    guest=image_id()
    assert guest==read(HERE/"development.json")["image"]
    item=dict(pair_key="synthetic",evaluated_seat="seeker",benchmark="rhs")
    ws=workspace(item,program,guest)
    ws.begin_turn(context=dict(seat="seeker",round=1),events=[],history=[],public_moves=[])
    out,err=execute(ws,PROBE)
    if err:
        raise RuntimeError(err)
    observation=json.loads(out)
    assert all(ws.files.get(k)==v for k,v in program.checkout("rhs").items())
    result=frozen(HERE/"repair_check.json",dict(parent=parent.sha256,program=program.sha256,guest=guest,
                   command=canonical(PROBE),observation=observation,changed_files=["checks.py"]))
    print(result["observation"])
