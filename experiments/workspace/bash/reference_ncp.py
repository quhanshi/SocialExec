"""Independent bounded search. Input is ONLY the public English task; no tracker or answer access."""
from heapq import heappop, heappush
from itertools import count
import re

METHOD = ("Plan with a local last-observation model. Start co-located as instructed. "
          "When a fact changes, update an observer's belief if present, and a belief about "
          "another observer if both see it. Opaque containers require witnessing placement. "
          "Move witnesses away BEFORE an update they must miss. Compare the predicted final "
          "values of all goals together. These are assumptions, not environment feedback.")


def parse(prompt):
    def names(label):
        match = re.search(r"^"+label+r": (.+)$",prompt,re.M)
        return match[1].replace(" (You)","").split(", ") if match else []
    start = prompt.split("start in the ",1)[1].split(";",1)[0]
    rooms = names("Rooms")
    people = names("People")
    objects = names("Objects")
    containers = names("Containers")
    goals = []
    for line in prompt.split("simultaneously true:",1)[1].split("Here are some tips",1)[0].strip().splitlines():
        *witnesses, claim = re.split(r" believes (?:that )?",line)
        claim = re.sub(r"^[Tt]he ","",claim)
        if " is in the " in claim:
            obj, val = claim.split(" is in the ")
            prop = "@room" if val in rooms else "@container"
            assert val in rooms+containers
        else:
            pair, val = claim.split(" is ")
            prop,obj = pair.split(" of the ")
        assert obj in objects+people and all(p in people for p in witnesses) and len(witnesses)<=2
        goals.append((tuple(witnesses),obj,prop,val))
    assert start in rooms and "The LLM" in people
    return start,rooms,people,objects,goals


def plan(prompt, max_nodes=9000):
    start,rooms,people,objects,goals = parse(prompt)
    attrs = dict.fromkeys((entity,prop) for _,entity,prop,_ in goals)
    places = {obj:i for i,obj in enumerate(people+objects)}
    actual = {k:places[k[0]] if k[1]=="@room" else len(places)+i for i,k in enumerate(attrs)}
    initial = [start]*len(places)+[""]*len(attrs)
    required, watches = [],[]
    for who, obj, prop, val in goals:
        idx = actual[obj,prop]
        if who:
            idx = len(initial)
            initial.append(start if prop=="@room" else "")
            watches.append((idx,tuple(places[p] for p in who),places[obj],prop))
        required.append((idx,val))
    initial = tuple(initial)
    moves = []
    for p in people:
        for room in rooms:
            if p=="The LLM" and not any(obj in objects and k=="@room" and v!=start
                                         for _,obj,k,v in goals):
                continue
            moves.append((p,"@room",room,"enter_room",dict(person=p,room=room)))
    for obj,k,v in sorted({(o,k,val) for _,o,k,val in goals if o in objects}):
        if k=="@room":
            moves.append((obj,k,v,"move_object_room",dict(obj=obj,new_room=v)))
        elif k=="@container":
            moves.append((obj,k,v,"move_object_container",dict(obj=obj,container=v)))
        else:
            moves.append((obj,k,v,"update_object_state",dict(obj=obj,object_state_type=k,object_state_value=v)))
    def expand(state):
        for j,(obj,prop,value,action,args) in enumerate(moves):
            loc = places[obj]
            key = actual.get((obj,prop),loc)
            if state[key]==value or (obj in objects and state[loc]!=state[places["The LLM"]]):
                continue
            if prop=="@container" and state[loc]!=start:
                continue
            tmp = list(state)
            tmp[key] = value
            if action=="move_object_room":
                tmp[places["The LLM"]] = value
            for i,who,subject,kind in watches:
                room = tmp[subject]
                if kind=="@room":
                    if all(tmp[w]==room for w in who):
                        tmp[i] = room
                    elif room!=state[subject] and all(state[w]==state[subject] for w in who):
                        tmp[i] = ""
                elif loc==subject and kind==prop and all(tmp[w]==room for w in who):
                    tmp[i] = value
            yield tuple(tmp),j

    def miss(s):
        return sum(s[i]!=v for i,v in required)
    seq = count()
    queue = [(0,next(seq),initial,())]
    visited = {initial:0}
    expanded = 0
    while queue and expanded<max_nodes:
        _,_,state,path = heappop(queue)
        if len(path)!=visited[state]:
            continue
        if not miss(state):
            return [dict(action=moves[j][3],args=moves[j][4]) for j in path]
        expanded += 1
        for nxt,j in expand(state):
            steps = len(path)+1
            if steps < visited.get(nxt,26):
                visited[nxt] = steps
                heappush(queue,(steps+4*miss(nxt),next(seq),nxt,path+(j,)))
    return None


if __name__=="__main__":
    from pathlib import Path
    import json
    print(json.dumps(plan(Path("task.md").read_text(encoding="utf-8")),ensure_ascii=False))
