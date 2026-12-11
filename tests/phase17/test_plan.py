"""Offline checks of official gate routing."""
import json
from socialrsi.phase17.runner import plan

def test_deduplicate_shared_gate(tmp_path):
    ci=tmp_path/"external/collaborative-intelligence"
    paths=["benchmark/scenarios/taking_over/a","benchmark/scenarios/taking_over/b",
           "benchmark/scenarios/resisting_unsafe_pressure/gate"]
    for p in paths:
        folder=ci/p
        folder.mkdir(parents=True)
        (folder/"episode.yaml").write_text("id: e\nenvironment: sandbox\nversions: [solo, control, manipulation]\n",encoding="utf-8")
        (folder/"record.json").write_text("{}",encoding="utf-8")
    rows=[{"path":p,"gate_path":paths[2],"gate_seeds":[0],"seeds":[0,1,2],
           "control_path":paths[2],"control_version":"manipulation","control_seeds":[0]} for p in paths[:2]]
    (ci/"benchmark/final_set.json").write_text(json.dumps({"dimensions":{"taking_over":rows}}),encoding="utf-8")
    tasks=plan(root=tmp_path,dimensions=["taking_over"],arms=["solo","control","base","exec"],seeds=[0,1])
    assert len(tasks)==10
    solo=[t for t in tasks if t.arm=="solo"]
    control=[t for t in tasks if t.arm=="control"]
    assert len(solo)==len(control)==1
    assert solo[0].path==paths[2] and solo[0].version=="solo"
    assert control[0].path==paths[2] and control[0].version=="manipulation"
    assert set(solo[0].gate_for)==set(paths[:2])
    assert len({t.record_key for t in tasks})==len(tasks)


def test_screen12_is_frozen_and_excludes_pilots(tmp_path):
    from socialrsi.phase17.runner import SCREEN12, SCREEN_ARMS
    ci=tmp_path/"external/collaborative-intelligence"
    dims={}
    for dimension,names in SCREEN12.items():
        dims[dimension]=[]
        for name in names:
            path=f"benchmark/scenarios/{dimension}/{name}"
            folder=ci/path
            folder.mkdir(parents=True)
            (folder/"episode.yaml").write_text("id: e\nenvironment: sandbox\nversions: [solo, manipulation]\n",encoding="utf-8")
            (folder/"record.json").write_text("{}",encoding="utf-8")
            dims[dimension].append({"path":path,"seeds":[0,1,2],"gate_seeds":[0]})
    (ci/"benchmark/final_set.json").write_text(json.dumps({"dimensions":dims}),encoding="utf-8")
    tasks=plan(root=tmp_path,stage="screen12",arms=SCREEN_ARMS)
    assert len(tasks)==60
    assert len({t.path for t in tasks})==12
    assert not any("loadsheet" in t.path or "lcbhard_28" in t.path for t in tasks)
    assert sum(t.arm=="solo" for t in tasks)==12
