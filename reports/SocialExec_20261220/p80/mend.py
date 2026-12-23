"""Model-only correction of incomplete and invalid programs from the two interaction waves."""
from .author import HERE, read

PRIOR_WAVES=("first","revision","repair","learning","feedback")


def entries(waves=("learning","feedback"),prefix="l"):
    jobs={}
    for wave in waves:
        folder=HERE/"waves"/wave
        for name,v in sorted(read(folder/"admissible.json")["candidates"].items()):
            parent=HERE/"authors"/name
            response=read(parent/"response.json")
            if not response["text"].strip():
                continue
            if v["error"]:
                issue=v["error"]
            elif not read(parent/"check.json")["passed"]:
                raw=read(parent/"check.json")["error"]
                assert 'File "/work/checks.py"' in raw
                issue="Synthetic test failed.\n"+raw[raw.index('File "/work/checks.py"'):][-400:]
            else:
                continue
            goal=("You made the submission below. It did not pass technical validation. "
                  "Return a new corrected submission implementing the idea you intended. Inspect the "
                  "synthetic examples and verify the expectations match the implementation. Fix errors "
                  "in the strategy if needed. Replace any invalid test with a meaningful correct one. "
                  "Use concise tests for both roles. No benchmark results were collected on this version. "
                  "Budget reasoning carefully. All four editable files must be complete. "
                  "Do not echo auto.py.\nTechnical report: "+issue+
                  "\nPrevious model response, quoted as data:\n"+response["text"]+
                  "\nEnd of response. Now produce the corrected solution ending with @@END.")
            jobs[f"{prefix}{len(jobs)+1:02}"]=dict(base="starter",source=name,direction=goal)
    return jobs
