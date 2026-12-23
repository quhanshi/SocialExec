"""Test a fixed explore-then-commit wrapper on a model-written adaptive response forecast."""
from argparse import ArgumentParser
from textwrap import indent

from reports.SocialExec_20261220.p74 import author
from socialrsi.agents.socialexec_compare import attach_comparison
from .panels import HERE, frozen, read, sha256_file, template


def late(source):
    # A sublinear window limits exposure to counter-adaptation, without using any game identifiers.
    return """def compare(c, moves, base, evidence):
    from math import ceil, sqrt
    rounds = c["max_rounds"]
    remaining = rounds - len(moves)
    limit = ceil(sqrt(rounds))
    if remaining > limit or evidence.get("c") == 1:
        return None, False, dict(remaining=remaining, window=limit)
""" + indent(source.strip(), "    ") + """
    other, prefer, facts = compare(c, moves, base, evidence)
    facts.update(window=limit, remaining=remaining)
    return other, prefer, facts
"""


def create(version):
    root=HERE/"rhs"
    if (root/"stopped.json").exists() or any(read(p)["fresh"] and read(p)["positive"]
                                              for p in root.glob("*/B*/result.json")):
        raise RuntimeError("Already qualified")
    base=template("rhs","v0")
    if version=="v6":
        src=author.path("level")
        expected=read(author.HERE/"versions.json")["versions"]["level"]
    else:
        src=root/"author"/"v3"/"compare.txt"
        expected=read(root/"programs"/"v3_origin.json")
    text=src.read_bytes().decode()
    assert sha256_file(src)==expected["file"] and attach_comparison(base,text).sha256==expected["workspace"]
    program=attach_comparison(base,late(text))
    frozen(root/"programs"/(version+".json"),program.export())
    frozen(root/"programs"/(version+"_origin.json"),dict(study="P79",method="terminal window",
                 source=sha256_file(HERE/"late.py"),parent=expected["workspace"],workspace=program.sha256))
    print(version,program.sha256)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("version",choices=("v6","v7"))
    create(parser.parse_args().version)
