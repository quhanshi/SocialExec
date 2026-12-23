"""Hold the 20-round Director utterances fixed, branch only on the last visible shortlist."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

from socialrsi.adapters.benchmarks.craft import CraftAdapter, load_craft_structures
from socialrsi.adapters.benchmarks.craft.upstream import load_upstream_modules
from socialrsi.runtime.storage import read_jsonl

SOURCE=Path("runs/craft/craft_ac_screen_pair_utf8_v3")
HERE=Path(__file__).resolve().parent
CELL="(2,1)"


def replay(spec, episode, *, branch=False, alternate=False):
    adapter=CraftAdapter()
    state=adapter.initialize(spec,seed=episode["env_seed"])
    trace=json.loads((SOURCE/episode["trace"]).read_bytes())
    assert trace["record_key"] == episode["record_key"]
    candidates, n, stalled = [],0,[]
    for event in trace["events"]:
        if event["kind"]=="craft_terminal":
            continue
        actor=adapter.current_actor(state)
        changed=False
        if actor == "Builder":
            assert state.round_no == event["round"]
            view = adapter.seat_view(state,actor).extra_visible
            assert state.round_director_msgs == event["delivered_messages"]
            choices=view["oracle_moves"]
            if event["action"] == "clarify":
                raw="CLARIFY:"+event["clarification"]
                if len(choices)==1 and choices[0].get("position")==CELL:
                    stalled.append(state.round_no)
            else:
                m=event["move"]
                if "confirmation" in m:
                    parts=[m["action"].upper()]
                    if m["action"]=="place":
                        parts.append(m["block"])
                    parts.extend([m["position"],str(m["layer"])])
                    if m.get("span_to"):
                        parts.append(m["span_to"])
                    raw=":".join([*parts,"CONFIRM",m["confirmation"]])
                else:
                    raw=json.dumps(m)
            if state.round_no==20:
                candidates=choices
                assert len(choices)==1 and event["action"]=="clarify"
                if branch:
                    raw=json.dumps(choices[0])
                    changed=True
        else:
            assert actor==event["seat"] and state.round_no == event["round_no"]
            raw="<message>"+event["message"]+"</message>"
        action,err,_=adapter.parse_action(state,actor,raw)
        assert action,err
        before=len(state.events)
        adapter.execute_action(state,action)
        stored=state.events[before]
        assert stored["kind"]==event["kind"]
        if actor!="Builder":
            assert stored["message"] == event["message"]
        elif not changed:
            assert stored["action"]==event["action"] and stored["ok"]==event["ok"]
            if event["action"] != "clarify" and not alternate:
                assert stored["move"] == event["move"], (stored["move"],event["move"])
                assert abs(stored["overall_progress_after"] - event["overall_progress_after"])<1e-10
            n+=1
        else:
            assert stored["ok"]
    assert adapter.is_terminal(state)
    score=adapter.score(state)["primary_score"]
    if not branch and not alternate:
        assert abs(score-episode["primary_score"])<1e-10
    return dict(arm=episode["arm_alias"], score=score, unchanged_builder_actions=n,
                final_candidate=candidates[0], originally_asked_with_one_candidate=stalled,
                target_cell=spec.structure[CELL], final_cell=state.game_state.current_structure[CELL])


def main():
    views=load_upstream_modules()["get_director_views"]
    item=next(s for s in load_craft_structures(split="screen") if s.structure_id=="structure_008")
    actual=views(item.structure,spans=item.spans)
    changed=deepcopy(item.structure)
    assert changed[CELL]==["bs"]
    changed[CELL]=["rs"]
    alt=replace(item,structure=changed,director_views=views(changed,spans=item.spans))
    assert alt.director_views==actual and set(actual)=={"D1","D2","D3"}
    rows=[]
    for ep in read_jsonl(SOURCE/"episodes.jsonl"):
        assert ep["item_id"]==item.structure_id and ep["evaluated_seat"]=="D1"
        baseline=replay(item,ep)
        final=replay(item,ep,branch=True)
        # Synthetic recoloring only checks the information channel. It is not a scored game.
        other=replay(alt,ep,branch=True,alternate=True)
        assert final["final_candidate"]["block"]=="bs" and other["final_candidate"]["block"]=="rs"
        rows.append(dict(original=baseline, final_only=final, synthetic_color=other["final_candidate"]["block"]))
        print(ep["arm_alias"],baseline["score"],"->",final["score"],baseline["originally_asked_with_one_candidate"])
    assert len(rows)==2
    (HERE/"last_move.json").write_text(json.dumps(rows,indent=2),encoding="utf-8")


if __name__=="__main__":
    main()
