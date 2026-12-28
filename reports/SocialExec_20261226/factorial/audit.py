"""Reconcile the old, wider study manifest with the actual H receipts being reused."""
from contextlib import closing
from pathlib import Path
import json
from socialrsi.experiments.socialexec_skill.commitment import study
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_loop import ledger
from .panel import panel, TEST, reference


def old_design(folder):
    with closing(ledger.open_db(study.ROOT/folder,True)) as db:
        return json.loads(db.execute("select v from pin where k='design'").fetchone()[0])


def inspect(jobs):
    old_gap=old_design("gap")
    current_gap=study.manifest("gap",study.panel("gap"))
    old=old_design("native_comparison")
    history=old_design("native_reference")
    require(history["source"]==sha(dump(old)) and old["source"]==sha(dump(old_gap)), "different source")
    require(history["code"]==sha(Path(reference.__file__).read_bytes()), "H wrapper drift")
    changed=[k for k in old_gap if old_gap[k]!=current_gap[k]]
    require(set(changed)<={"native"},"other code changes")
    items=study.panel("native")
    current=study.manifest("native",items)
    for k in ("stage","model","effort","route","workspace","order","panel"):
        require(old[k]==current[k],"mismatched H control input "+k)
    for k,v in current["code"].items():
        require(old["code"][k]==v,"changed source "+k)
    baseline=dict(items)
    for k in TEST:
        for field in ("program_sha256","partner","seat","opening","environment_seed","base_unit","pair_key"):
            require(jobs[k].spec[field]==baseline[k].spec[field], "incompatible pair "+k)
    return dict(drift=changed, original_native=old["native"],current_native=current["native"],
                history_hash=current["workspace"],history_source=history["source"],matched=len(TEST))


if __name__=="__main__":
    print(dump(inspect(panel())))
