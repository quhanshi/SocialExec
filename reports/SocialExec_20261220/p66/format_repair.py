"""Recover only a missing final sentinel after a complete stop. Keep model files unchanged."""
from __future__ import annotations

import argparse
from .core import HERE, RUN, digest, frozen, read, work
from .generate import parse


def repair(name):
    r=read(HERE/"receipts"/(name+".json"))
    answer=read(RUN/"model"/r["wave"]/"responses"/(name+".json"))
    raw=answer["text"]
    if r["issue"]!="Missing @@END" or answer["finish_reason"]!="stop" or digest(raw)!=r["raw_sha256"]:
        raise ValueError("Only complete, stopped responses can be normalized")
    assert raw.rsplit("@@FILE ",1)[-1].startswith("GUIDE.md")
    template=parse(raw.rstrip()+"\n@@END",work(r["parent"]))
    parent=work(r["parent"]).export()["files"]
    for path,data in template.export()["files"].items():
        assert data==parent[path] or ("@@FILE "+path+"\n"+data.strip()) in raw
    new=name+"m"
    repair=dict(record_key=new,source=name,sha256=template.sha256,raw_sha256=r["raw_sha256"],
                change="append missing protocol sentinel only")
    frozen(HERE/"formats"/(new+".json"),repair)
    frozen(HERE/"snapshots"/(new+".json"),{**template.export(),"generation":repair})
    print(name,new,template.sha256)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("names",nargs="+")
    for item in ap.parse_args().names:
        repair(item)
