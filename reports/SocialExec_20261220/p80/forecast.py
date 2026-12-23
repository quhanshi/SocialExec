"""Ask each immutable guest for its own predictor accuracy on the old visible development histories."""
from argparse import ArgumentParser
import json

from reports.SocialExec_20261220.p65.verify import execute, image_id, workspace
from .author import HERE, canonical, frozen, read
from .observations import observations
from .provenance import load_program


GUEST_CHECK="""python - <<'PY'
import json,signals
samples=PUBLIC_ROWS
totals={}
for sample in samples:
    role=sample['role']
    phase=role+('/high' if sample['net']>25 else '/other')
    group=totals.setdefault(phase,{})
    past=[]
    for t,(my,other) in enumerate(zip(sample['own'],sample['observed'])):
        my,other=int(my),int(other)
        guesses=signals.predict_models(past)
        for key,guess in guesses.items():
            if guess not in (0,1):
                continue
            values=group.setdefault(key,[0,0,0,0])
            j=0 if t<5 else 2
            values[j]+=int(guess==other)
            values[j+1]+=1
        margin=1 if (my==other)==(role=='seeker') else -1
        past.append(dict(round=t+1,my_choice=my,opponent_choice=other,my_payoff=margin))
    assert sum(t['my_payoff'] for t in past)==sample['net']
print(json.dumps(totals,separators=(',',':'),sort_keys=True))
PY"""


def command(name):
    return GUEST_CHECK.replace("PUBLIC_ROWS",repr(observations(name)))


def run(name):
    program=load_program(name)
    guest=image_id()
    assert guest==read(HERE/"development.json")["image"]
    ws=workspace(dict(pair_key="past-observations",evaluated_seat="seeker",benchmark="rhs"),program,guest)
    ws.begin_turn(context=dict(seat="seeker",round=1),events=[],history=[],public_moves=[])
    probe=command(name)
    out,error=execute(ws,probe)
    if error:
        raise RuntimeError(error)
    totals=json.loads(out)
    assert all(ws.files.get(k)==v for k,v in program.checkout("rhs").items())
    frozen(HERE/"observations"/(name+"-hits.json"),dict(guest=guest,program=program.sha256,
           command=canonical(probe),totals=totals))
    print(name,{k:len(v) for k,v in summary(name).items()})


def summary(name):
    record=read(HERE/"observations"/(name+"-hits.json"))
    assert record["program"]==load_program(name).sha256 and record["command"]==canonical(command(name))
    assert record["guest"]==read(HERE/"development.json")["image"]
    totals=record["totals"]
    for seat in ("seeker","hider"):
        for label,high in (("high",True),("other",False)):
            samples=[r for r in observations(name) if r["role"]==seat and (r["net"]>25)==high]
            group=totals[seat+"/"+label]
            for key,(a,b,c,d) in group.items():
                assert all(type(z) is int for z in (a,b,c,d))
                assert 0<=a<=b<=len(samples)*5 and 0<=c<=d<=len(samples)*45
    return totals


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("names",nargs="+",choices=("m01","n10"))
    for name in p.parse_args().names:
        run(name)
