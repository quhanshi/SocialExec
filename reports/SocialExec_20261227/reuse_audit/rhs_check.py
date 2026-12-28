"""Count fallback calls in isolated guests. Change only the action representation for a diagnostic arm."""
from .check import n, json, PANEL, records, ThreadPoolExecutor, save
from ..paired_native.prepare import dev

TRACE = """
import seat
usage = []
fallback = seat.Rules.fallback
def counted(self, c, rows):
    usage.append(c.step)
    return fallback(self, c, rows)
seat.Rules.fallback = counted
"""

def inspect(policy, code):
    out = policy.guest.run_code(code, timeout_s=9)
    n.require(out.get("ok") and not out.get("truncated"), "guest inspection failed")
    return out["stdout"].strip()


def trace(k, r, files, record=None):
    seat = r["evaluated_seat"]
    if record:
        n.require((record["pair"],record["opening"],record["initial"]) ==
                  (r["pair_key"],r["opening_sha256"],n.sha(files["rules.py"])), "wrong inputs")
    with n.opening(r) as (game,state), n.Policy(files) as agent:
        inspect(agent,TRACE)
        for i in range(1,51):
            obs = n.prompt.observation(game,state,seat,i)
            if i==1:
                initial = obs["state"]
            action = agent.compute(obs,initial)
            n.require(n.decision.legal("rhs",obs["state"],action), "invalid proposal")
            if record:
                t = record["turns"][i-1]
                n.require(t["visible_sha"]==n.sha(n.dump(obs)) and t["suggestion"]==action, "different advice")
                action = t["move"]
            n.games.advance(game,state,seat,action)
            if record:
                n.require(game.workspace_moves(state,seat)==obs["history"]+t["feedback"], "feedback changed")
        n.require(game.is_terminal(state), "missing rounds")
        score = game.score(state)["primary_score"]
        n.require(not record or record["score"]==score, "score changed")
        calls = json.loads(inspect(agent,"print(json.dumps(usage))"))
        n.require(len(calls)==len(set(calls)), "multiple calls per step")
        return len(calls),score


def main():
    n.plan.check_images()
    files = n.bundle(n.HERE/"selected"/"rhs")
    old = "        if a in acts:\n            return a\n"
    new = "        for candidate in acts:\n            if candidate == {'action': a}:\n                return candidate\n"
    n.require(files["rules.py"].count(old)==1,"unexpected source")
    mapped = {**files,"rules.py":files["rules.py"].replace(old,new)}
    cases = {k:r for k,r in {**dev(),**PANEL}.items() if r["benchmark"]=="rhs"}
    def run(k):
        r = cases[k]
        screen = k.startswith("D")
        folder = "screen/rhs/C_brief" if screen else "pure"
        record = json.loads((n.RUN/folder/(k+".json")).read_bytes())
        original, before = trace(k,r,files,record)
        changed, after = trace(k,r,mapped)
        return dict(key=k,panel="selection" if screen else "paired",seat=r["evaluated_seat"],
                    partner=r["other_roles"],seed=r["env_seed"],fallback=original,score=before,
                    mapped_fallback=changed,mapped_score=after,delta=after-before)
    def online(pair):
        k, data = pair
        count,score = trace(k,PANEL[k],files,data)
        return dict(key=k,steps=len(data["turns"]),fallback=count,score=score)
    actual = records("Delegated")
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(online,[(k,actual[k]) for k in ("rhs01","rhs02")]))
        print(rows,flush=True)
        save("rhs_delegated.csv",rows)
        rows = []
        for row in pool.map(run,cases):
            print(row["key"],row["fallback"],row["score"],row["mapped_fallback"],row["mapped_score"],flush=True)
            rows.append(row)
        save("rhs_program.csv",rows)


if __name__=="__main__":
    main()
