"""Rescreen P74 functions in descending aggregate development return under the new stop rule."""
from argparse import ArgumentParser

from reports.SocialExec_20261220.p74 import author
from .panels import HERE, frozen, read, sha256_file

NAMES = {"v1": "response", "v2": "mixture"}


def register(version):
    folder = HERE/"rhs"
    if (folder/"stopped.json").exists():
        raise RuntimeError("Stopped after C")
    name = NAMES[version]
    spec = read(author.HERE/"versions.json")["versions"][name]
    candidate = author.program(name)
    assert spec["file"] == sha256_file(author.path(name)) and candidate.sha256 == spec["workspace"]
    frozen(folder/"programs"/(version+".json"),candidate.export())
    frozen(folder/"programs"/(version+"_origin.json"),dict(study="P74",name=name,**spec))
    print(version,name,candidate.sha256)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("version",choices=NAMES)
    register(parser.parse_args().version)
