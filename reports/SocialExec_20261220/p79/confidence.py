"""Explicit researcher-written calibration of R4's advice, outside the frozen generated forecast."""
from argparse import ArgumentParser
from textwrap import indent

from socialrsi.agents.socialexec_compare import attach_comparison
from .panels import HERE, frozen, read, sha256_file, template

FOLDER = HERE/"rhs"
SETTINGS = {"v4":"shrink", "v5":"independent"}


def extend(source, mode):
    # Preserve the generated routine as a nested function. Its math is not edited.
    if mode not in SETTINGS.values():
        raise ValueError(mode)
    return """def compare(c, moves, base, evidence):
    def run_forecast():
""" + indent(source.strip(),"        ") + """
        return compare
    signal = dict(evidence)
    p, confidence = signal["p"], signal["c"]
    if not (0 <= p <= 1 and 0 <= confidence <= 1):
        raise ValueError("Invalid prior probability or reliability")
    # R4 normalizes the votes even when almost no forecast has meaningful weight.
    # For an independent check, never recount the base as support for overriding itself.
    reliability = """ + ("confidence" if mode=="shrink" else "0.0") + """
    signal["p"] = 0.5 + reliability*(p - 0.5)
    other, switch, audit = run_forecast()(c, moves, base, signal)
    audit["reported_p"] = p
    audit["used_p"] = round(signal["p"],5)
    return other, switch, audit
"""


def create(version):
    if (FOLDER/"stopped.json").exists() or any(read(p)["positive"] and read(p)["fresh"]
                                                 for p in FOLDER.glob("*/B*/result.json")):
        raise RuntimeError("Already qualified")
    generated=FOLDER/"author"/"v3"/"compare.txt"
    origin=read(FOLDER/"programs"/"v3_origin.json")
    assert sha256_file(generated)==origin["file"]
    base=template("rhs","v0")
    src=generated.read_bytes().decode()
    assert attach_comparison(base,src).sha256==origin["workspace"]
    program=attach_comparison(base,extend(src,SETTINGS[version]))
    frozen(FOLDER/"programs"/(version+".json"),program.export())
    frozen(FOLDER/"programs"/(version+"_origin.json"),dict(study="P79",method=SETTINGS[version],
               parent=origin["workspace"],source=sha256_file(HERE/"confidence.py"),workspace=program.sha256))
    print(version,program.sha256)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("version",choices=SETTINGS)
    create(parser.parse_args().version)
