"""Independent checks on revealed history. No model, engine truth or partner policy is imported."""
from collections import defaultdict
from statistics import mean

from .guest.public_play import PublicPlay, key
from socialrsi.experiments.socialexec_loop.plan import require


class Clues:
    """Reconstruct a partner's clue masks from scratch from a sequence of our public actions."""
    def __init__(self):
        self.slots = None
        self.seen = 0

    def step(self, s, move, feedback):
        if self.slots is None:
            self.slots = []
        hand = s["partner_hand"]
        while len(self.slots) < len(hand):
            self.slots.append({"color":set("RYGWB"), "rank":set(range(5))})
        require(len(self.slots)==len(hand), "slot count mismatch")
        for slot, known in zip(self.slots, s["partner_card_knowledge"],strict=True):
            for prop in ("color","rank"):
                require(slot[prop]==set(known[f"plausible_{prop}s"]), "clue history mismatch")
        self.seen += 1
        attr = {"REVEAL_COLOR":"color","REVEAL_RANK":"rank"}.get(move["action_type"])
        if attr:
            for slot,card in zip(self.slots,hand,strict=True):
                if card[attr]==move[attr]:
                    slot[attr].intersection_update([move[attr]])
                else:
                    slot[attr].discard(move[attr])
        if len(feedback)>1:
            other = feedback[1]["move"]
            if other["action_type"] in ("PLAY","DISCARD"):
                self.slots.pop(other["card_index"])


def prediction_miss(p, y):
    if y is None or p==0.5:
        return None
    return int(p>0.5)!=y


def check_history(rows, *, historical):
    """Sequential check. No feedback is accessed before both forecasts have been fixed."""
    observer = PublicPlay()
    masks = Clues()
    groups = defaultdict(lambda: [0,0])
    results = []
    for i,t in enumerate(rows,1):
        s,m = t["state"],t["command"]
        frame = observer.prepare(s)
        n,yes = groups[m["action_type"]]
        old = (1+yes)/(2+n)
        new = observer.commit(m)
        slot = m["card_index"] if m["action_type"]=="PLAY" else None
        blocked = slot in frame["impossible"]
        probability = None if slot is None else frame["play_chance"][slot]
        # The two forecasters have now committed on exactly the same move.
        feedback = t["feedback"]
        require(feedback[0]["move"]==m and feedback[0]["player"]==s["seat"],"misaligned move")
        y = None if len(feedback)<2 else int(feedback[1]["move"]["action_type"]=="PLAY")
        require(y==t["old_y"], "misaligned response")
        observer.observe(y)
        masks.step(s,m,feedback)
        if y is not None:
            groups[m["action_type"]] = [n+1,yes+y]
        if historical:
            if t["automatic"]:
                require(t["before"]==m and abs(t["old_p"]-old)<1e-9 and
                        prediction_miss(old,y)==t["old_miss"],"old forecast mismatch")
            if t["before"]!=m:
                require(t["old_scoreable"] is None,"old policy evaluated on a changed move")
        else:
            require(t["automatic"] and t["before"]==m, "unexpected change to frozen action")
            require(abs(new-t["new_p"])<1e-9, "guest and offline forecast differ")
        misfire = feedback[0]["misfire"]
        require(not blocked or misfire, "incorrect logical impossibility")
        require(slot not in frame["certain"] or not misfire, "incorrect logical certainty")
        results.append(dict(turn=i, automatic=t["automatic"], before=t["before"],move=m,
                            trigger=t["source"], p_old=old,p_new=new,y=y,misfire=misfire,
                            blocked=blocked,our_play_chance=probability,
                            known_play_mass=frame["replies"][key(m)][0]))
    require(masks.seen==len(rows), "verification coverage")
    return results


def follow(rows, field):
    """Counter replay with identical moves and immediate re-delegation at each review."""
    count = streak = 0
    reviews = []
    for r in rows:
        reasons=[]
        if streak>=2:
            reasons.append("two_misses")
        if count>=8:
            reasons.append("eight_auto")
        if reasons:
            reviews.append((r["turn"],reasons))
            streak = count = 0
        miss = prediction_miss(r[field],r["y"])
        count += 1
        streak = streak+1 if miss else 0
    return reviews


def metrics(rows, historical):
    selected = [r for r in rows if r["automatic"]]
    data = [r for r in selected if r["y"] is not None]
    common = [r for r in data if r["p_old"]!=.5 and r["p_new"]!=.5]
    require(data and common, "missing scored opportunities")
    out = dict(turns=len(rows),auto=len(selected),n=len(data),common=len(common),
               actual_plays=sum(r["y"] for r in data), common_plays=sum(r["y"] for r in common))
    for k in ("old","new"):
        p="p_"+k
        directional=[r for r in data if r[p]!=.5]
        out[k]=dict(brier=round(mean((r[p]-r["y"])**2 for r in data),8),
                    directional=len(directional),errors=sum(prediction_miss(r[p],r["y"]) for r in directional),
                    common_errors=sum(prediction_miss(r[p],r["y"]) for r in common),
                    common_false_positive=sum(r[p]>.5 and not r["y"] for r in common),
                    common_false_negative=sum(r[p]<.5 and r["y"] for r in common),
                    common_predicted_play=sum(r[p]>.5 for r in common))
    if not historical:
        by_case=defaultdict(list)
        for r in rows:
            by_case[r["case"]].append(r)
        for k in ("old","new"):
            triggers=[]
            for group in by_case.values():
                checks=follow(group,"p_"+k)
                if k=="new":
                    logged=[(t["turn"],t["trigger"]) for t in group[1:] if t["trigger"]]
                    require(logged==checks,"incorrect runtime handoff")
                triggers.extend(checks)
            out[k]["two_misses"]=sum("two_misses" in causes for _,causes in triggers)
            out[k]["period"]=sum("eight_auto" in causes for _,causes in triggers)
            out[k]["total"]=len(triggers)
    return out
