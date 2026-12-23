"""Submit a pre-registered author wave with a longer socket timeout for long code replies."""
from argparse import ArgumentParser
from types import SimpleNamespace
from unittest.mock import patch

from socialrsi.adapters.models.tool_chat import ToolChat

from . import author, calibrate, discovery, empirical, feedback, learning, mend, opening
from .author import HERE, RUN, canonical, frozen, read

TIMEOUT=420.0


class AuthorClient(ToolChat):
    def __enter__(self):
        session=super().__enter__()
        # SDK transport property. The request body and all inference parameters stay unchanged.
        session._client.timeout=TIMEOUT
        return session


def submit(wave,live):
    assert __debug__ and author.MAX_TOKENS==32768
    if wave=="learning":
        learning.check_exhausted(feedback.PRIOR_WAVES[:-1])
        jobs=learning.entries()
    elif wave=="feedback":
        learning.check_exhausted(feedback.PRIOR_WAVES)
        jobs=feedback.entries()
    elif wave=="mend":
        learning.check_exhausted(mend.PRIOR_WAVES)
        jobs=mend.entries()
    elif wave=="discovery":
        learning.check_exhausted(discovery.PRIOR_WAVES)
        jobs=discovery.entries()
    elif wave=="empirical":
        learning.check_exhausted(empirical.PRIOR_WAVES)
        jobs=empirical.entries()
    elif wave=="opening":
        learning.check_exhausted(opening.PRIOR_WAVES)
        jobs=opening.entries()
    elif wave=="calibrate":
        learning.check_exhausted(calibrate.PRIOR_WAVES)
        jobs=calibrate.entries()
    else:
        raise ValueError(wave)
    if not live:
        author.generate(wave,jobs,False)
        return
    root=HERE/"waves"/wave
    spec=read(root/"plan.json")
    assert spec==author.manifest(wave,jobs,{n:author.prompt(x) for n,x in jobs.items()})
    if (root/"versions.json").exists():
        raise RuntimeError("Already submitted")
    transport=root/"transport.json"
    if not transport.exists():
        done=sorted(n for n in jobs if (HERE/"authors"/n/"response.json").exists())
        journal=RUN/"authors"/wave/"requests.jsonl"
        previous=len(journal.read_text(encoding="utf-8").splitlines()) if journal.exists() else 0
        frozen(transport,dict(plan=canonical(spec),timeout_s=TIMEOUT,completed=done,previous_attempts=previous))
    # Local to this author process. No change to the benchmark or the text client.
    with patch.object(author,"suite",SimpleNamespace(ToolChat=AuthorClient)):
        author.generate(wave,jobs,True)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("wave",choices=("learning","feedback","mend","discovery","empirical","opening","calibrate"))
    p.add_argument("--live",action="store_true")
    args=p.parse_args()
    submit(args.wave,args.live)
