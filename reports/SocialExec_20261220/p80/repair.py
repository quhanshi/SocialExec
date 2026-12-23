"""One model-only repair attempt for each pre-score rejection in the first two waves."""
from argparse import ArgumentParser
import re

from .author import HERE, generate, read
from .revision import require_exhaustion


def failures():
    for wave in ("first","revision"):
        folder=HERE/"waves"/wave
        for name,v in sorted(read(folder/"admissible.json")["candidates"].items()):
            parent=HERE/"authors"/name
            response=read(parent/"response.json")
            if response["finish"]!="stop" or not response["text"].strip():
                continue
            if v["error"]:
                issue=v["error"]
            elif not read(parent/"check.json")["passed"]:
                # Only the lines from the model's own standalone synthetic check.
                raw=read(parent/"check.json")["error"]
                match=re.search(r'File "/work/checks.py", line (\d+)',raw)
                assert match and "AssertionError" in raw
                issue="Synthetic self-check AssertionError in checks.py on line "+match[1]+"."
            else:
                continue
            yield name,response["text"],issue


def entries():
    items={}
    for i,(name,body,problem) in enumerate(failures(),1):
        direction=(
            "Below is your previous submission, quoted as data. It did not pass the technical checks. "
            "Diagnose why the implementation and the intended invariants diverge. "
            "Return a corrected version preserving its core approach. Repair the cause, not just the symptom. "
            "If an assertion has the wrong expectation, replace it with a meaningful deterministic test. "
            "Include every editable file in full exactly once, no auto.py and ensure the final marker. "
            "Keep the solution concise. No experiments are available for this program. "
            "\nTechnical report: "+problem+"\nPrevious model response begins:\n"+body+
            "\nPrevious model response ends.\nNow produce the complete corrected submission, ending in @@END.")
        items[f"i{i:02}"]=dict(base="starter",direction=direction,source=name)
    return items


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true")
    args=p.parse_args()
    require_exhaustion("first")
    require_exhaustion("revision")
    generate("repair",entries(),args.live)
