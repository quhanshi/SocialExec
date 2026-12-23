"""A fixed panel of two roles per seed with a distinct last, unscored-for-selection group."""
from functools import lru_cache

from reports.SocialExec_20261220.p67 import text, design as original
from reports.SocialExec_20261220.p79 import panels
from .author import HERE, MODEL, MAX_TOKENS, canonical, read, sha256_file, frozen
from .develop import development

PRIOR=panels.HERE
OLD={"A":"A","oldB":"B","oldC":"C"}
VALIDATION=("B",)+tuple("B"+str(i) for i in range(2,8))
SEATS=(("hider","ToM2"),("seeker","WSLS"))


@lru_cache(maxsize=1)
def batches():
    assert (PRIOR/"rhs/stopped.json").exists()
    before=read(PRIOR/"holdout.json")["rhs"]
    known=set(before["exclude_from_formal_evaluation"])
    pool=list(original.pool("rhs"))
    available={t.item_id for t in pool}-known
    assert len(available)==3 and canonical(sorted(available))==before["remaining_items_sha256"]
    lookup={(t.item_id,t.evaluated_seat,t.other_roles,t.repeat):t for t in pool}
    initial={"A":tuple(panels.groups("rhs")["A"]), "B":tuple(panels.groups("rhs")["B2"]),
             "C":tuple(panels.groups("rhs")["B3"])}
    assert [ts[0].item_id for ts in initial.values()]==["rhs_s06","rhs_s08","rhs_s09"]
    assert {initial[s][0].item_id for s in ("B","C")} < available
    for name,s in OLD.items():
        initial[name]=tuple(panels.groups("rhs")[s])
    for i,s in enumerate(VALIDATION[1:]):
        key=("rhs_s07","rhs_s11")[i%2]
        initial[s]=tuple(lookup[key,role,other,1+i//2] for role,other in SEATS)
    for name,tasks in initial.items():
        assert tuple((t.evaluated_seat,t.other_roles) for t in tasks)==SEATS
        assert len({(t.item_id,t.env_seed,t.opening_sha256) for t in tasks})==1
        assert all(t.split=="holdout" and t.arm=="text_base" and t.model==MODEL and t.effort=="low"
                   and t.budget_policy.max_tokens_per_call==MAX_TOKENS==32768 for t in tasks)
        if name in OLD:
            assert [t.manifest_entry() for t in tasks]==read(PRIOR/"design.json")["schedule"]["rhs"][OLD[name]]
    seeds={tasks[0].env_seed for tasks in initial.values()}
    assert len(seeds)==len(initial)
    assert seeds.isdisjoint(t["env_seed"] for t in development())
    assert len({initial[s][0].opening_sha256 for s in ("A","B","C","oldB","oldC")})==5
    previously={t.env_seed for t in pool if t.item_id in known and t.item_id not in ("rhs_s07","rhs_s11")}
    assert previously.isdisjoint(initial[s][0].env_seed for s in VALIDATION+("C",))
    return initial


def specs(stage):
    return [(dict(task=t.manifest_entry(),wave=stage),t) for t in batches()[stage]]


def seal():
    assert __debug__ and text.policy_hashes()==read(PRIOR/"design.json")["protocol"]
    data={s:[t.manifest_entry() for t in tasks] for s,tasks in batches().items()}
    return frozen(HERE/"schedule.json",dict(schedule=data,baseline=text.policy_hashes(),
        plan=sha256_file(HERE/"PLAN.md"),protocol=sha256_file(HERE/"protocol.py"),
        previous=sha256_file(PRIOR/"holdout.json"),model=MODEL,effort="low",max_tokens=MAX_TOKENS))


def next_validation():
    for stage in VALIDATION:
        p=HERE/"gates"/stage/"outcome.json"
        if not p.exists():
            return stage
        if read(p)["positive"]:
            return None
    raise RuntimeError("No untried registered secondary seed")


def passed(scores):
    if len(scores)!=len(SEATS) or {(row["seat"],row["other"]) for row in scores}!=set(SEATS):
        return False
    return (all(r["score"] is not None and r["text"] is not None for r in scores)
            and sum(r["score"]-r["text"] for r in scores)>0)


if __name__=="__main__":
    s=seal()
    print("Locked",canonical(s),list(s["schedule"]))
