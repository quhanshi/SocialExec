"""Reconstruct a stopped seat from a read-only local cache. No credentials, no requests."""
from argparse import ArgumentParser
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import author
from . import play


class CacheEnd(Exception):
    pass


def missing(*args, **kwargs):
    raise CacheEnd


def probe(index, arm):
    case, = (c for c in d.panel() if c.index == index)
    job = play.key(case,arm)
    seal = d.read(play.HERE/"preflight.json")
    template = author.package(seal["protocol"]["names"][case.game])
    with TemporaryDirectory(dir=play.RUN) as name:
        folder = Path(name)
        paths = sorted((play.RUN/"memo"/job).glob("*.json"))
        for p in paths:
            d.frozen(folder/"memo"/job/p.name,d.read(p))
        meter = Meter(folder)
        with patch.object(play,"RUN",folder), patch.object(d.suite,"ToolChat",lambda _:nullcontext(missing)), (
                meter.scope(record_key=job,attempt=1,evaluated_model=d.MODEL)):
            try:
                play.play(case,template,arm,None,object(),seal["starts"][job])
            except CacheEnd:
                turns = len(list((folder/"turns"/job).glob("*.json")))
                print("Local prefix verified",job,len(paths),"receipts",turns,"turns. Next call would be fresh.")
            else:
                print("Local episode verified",job,len(paths),"receipts")
        assert not meter.spent


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("index",type=int)
    parser.add_argument("arm",choices=play.ARMS)
    args = parser.parse_args()
    probe(args.index,args.arm)
