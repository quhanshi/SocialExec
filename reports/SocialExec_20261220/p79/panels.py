"""Fixed, disjoint groups for each task. Only metadata is used to choose openings."""
from collections import Counter
from functools import lru_cache
from pathlib import Path

from reports.SocialExec_20261220.p66.core import canonical, digest, frozen, read, sha256_file, work
from reports.SocialExec_20261220.p67 import design as original, text
from reports.SocialExec_20261220.p69 import design as pilot
from socialrsi.workspace.initial import InitialWorkspace

HERE = Path(__file__).resolve().parent
ROOT = original.ROOT
RUN = ROOT / "runs/socialexec_p79"
GAMES = original.GAMES
SIZE = {"ct": 10, "rhs": 2, "hanabi": 3}
SLOTS = ("B", "C", "B2", "B3")
NATIVE = original.STRATEGIES
IMAGES = read(original.HERE / "local_lock.json")["images"]


@lru_cache(maxsize=None)
def groups(game):
    # Use the already registered order, without inspecting any scores.
    assert game in SIZE
    past = read(original.HERE / "holdout.json")[game]
    pool = list(original.pool(game))
    available = sorted({t.item_id for t in pool} - set(past["exclude_from_formal_evaluation"]),
                       key=lambda name: digest("P67-20261222|" + game + "|" + name))
    assert canonical(sorted(available)) == past["remaining_items_sha256"]
    assert len(available) == past["remaining_count"]
    first = [c for c in pilot.panel() if c.game == game]
    old = {t.pair_key:t for t in pool}
    a = [old[c.pair] for c in first]
    assert len(a) == SIZE[game] and all(c.task.opening_sha256==t.opening_sha256 for c,t in zip(first,a,strict=True))
    items = list(dict.fromkeys(t.item_id for t in a))
    assert len(items) == {"ct":5, "rhs":1, "hanabi":3}[game]
    pattern = [(t.evaluated_seat, t.other_roles, t.repeat) for t in a]
    assert not any(t.repeat for t in a)
    index = {(t.item_id,t.evaluated_seat,t.other_roles,t.repeat):t for t in pool}
    out = dict(A=a)
    dismissed = set(past["exclude_from_formal_evaluation"])
    used_seeds = {t.env_seed for t in pool if t.item_id in dismissed}
    used_views = {t.opening_sha256 for t in pool if t.item_id in dismissed}
    for slot in SLOTS:
        if len(available) <= len(items):
            break
        changes = dict(zip(items,available[:len(items)],strict=True))
        del available[:len(items)]
        new = [index[changes[t.item_id],t.evaluated_seat,t.other_roles,t.repeat] for t in a]
        assert len({t.pair_key for t in new}) == SIZE[game]
        assert [(t.evaluated_seat,t.other_roles,t.repeat) for t in new] == pattern
        assert not {t.env_seed for t in new} & used_seeds
        assert not {t.opening_sha256 for t in new} & used_views
        assert all(t.item_id not in dismissed for t in new)
        assert all(t.arm=="text_base" and t.effort=="low" and t.model==pilot.MODEL
                   and t.budget_policy.max_tokens_per_call==32768 for t in new)
        dismissed.update(t.item_id for t in new)
        used_seeds.update(t.env_seed for t in new)
        used_views.update(t.opening_sha256 for t in new)
        out[slot] = new
    assert len(available)>0 and {"A","B","C","B2"} <= out.keys()
    return out


def arrange():
    schedule = {}
    for game in GAMES:
        schedule[game] = {stage: [t.manifest_entry() for t in tasks]
                          for stage,tasks in groups(game).items()}
    return frozen(HERE/"design.json",dict(schedule=schedule,plan=sha256_file(HERE/"PLAN.md"),
                  code=sha256_file(Path(__file__)),protocol=text.policy_hashes(),images=IMAGES,
                  baseline={g:work(n).sha256 for g,n in NATIVE.items()}))


def portion(game, stage):
    tasks = groups(game)[stage]
    assert [t.manifest_entry() for t in tasks] == read(HERE/"design.json")["schedule"][game][stage]
    return [(dict(task=t.manifest_entry(),wave=stage),t) for t in tasks]


def template(game, version):
    if not version.isalnum() or not version.isascii():
        raise ValueError("Use a short task-local ID")
    if version=="v0":
        result=work(NATIVE[game])
        assert result.sha256 == read(HERE/"design.json")["baseline"][game]
        return result
    return InitialWorkspace.read(HERE/game/"programs"/(version+".json"),game)


def positive(pairs, game):
    if len(pairs)!=SIZE[game] or len({r["pair"] for r in pairs})!=SIZE[game]:
        return False
    return all(r["valid"] for r in pairs) and sum(r["delta"] for r in pairs)>0


def summary(game, version, stage, program, pairs):
    assert {r["pair"] for r in pairs}=={t.pair_key for t in groups(game)[stage]}
    by_item = Counter()
    for r in pairs:
        by_item[r["item"]] += r["delta"]
    n = len(pairs)
    w = sum(r["delta"]>0 for r in pairs)
    l = sum(r["delta"]<0 for r in pairs)
    def average(k):
        return sum(r[k] for r in pairs)/n
    leave = {item:sum(r["delta"] for r in pairs if r["item"]!=item) /
             sum(r["item"]!=item for r in pairs) for item in by_item} if len(by_item)>1 else {}
    return dict(game=game,version=version,stage=stage,program=program,n=n,
                score=average("score"),text=average("text"),delta=average("delta"),
                wtl=f"{w}/{n-w-l}/{l}",positive=positive(pairs,game),
                reference_only=stage=="C",totals=dict(by_item),omit=leave,rows=canonical(pairs))


if __name__=="__main__":
    lock = arrange()
    for g in GAMES:
        print(g, {s:len(ts) for s,ts in lock["schedule"][g].items()}, "distinct openings locked")
