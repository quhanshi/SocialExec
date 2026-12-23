"""Compose existing, trusted R18 response routines with the model's R4 vote and action.

Only the pre-existing project functions are read from Python. Model outputs remain opaque
files. Nothing here makes a model call. This is an explicit human-assisted treatment.
"""
from argparse import ArgumentParser
import inspect
from textwrap import indent

from socialrsi.agents.social_tom.deliberation import reciprocity
from socialrsi.agents.socialexec_compare import attach_comparison
from .panels import HERE, canonical, frozen, read, sha256_file, template

SETTINGS = {"v9":False, "v10":True}


def comparison(active_probe):
    library = inspect.getsource(reciprocity.pressure)
    if active_probe:
        library += "\n" + inspect.getsource(reciprocity.probe)
    start = (
        """    if len(moves) < 2:
        action = 0 if not moves else 1 - moves[-1]["my_choice"]
        return pick(action, "elicit", {})
    predicted = probe(moves)
    if predicted is not None:
        return pick(predicted ^ int(c["role"] == "hider"), "provisional", {"bit": predicted})
""" if active_probe else
        """    if len(moves) < 2:
        return None, False, {"mechanism":"original_opening"}
""")
    return """def compare(c, moves, base, evidence):
    from math import sqrt
""" + indent(library,"    ") + """
    def pick(action, mechanism, extra):
        alt = {"action": action}
        return (alt if alt != base else None), alt != base, dict(mechanism=mechanism, **extra)
    if evidence["c"] == 1.0 and evidence["q"] in (0.0, 1.0):
        return None, False, {"mechanism":"original_confident"}
""" + start + """    action, info = pressure(moves, c["role"])
    return pick(action, "response_pressure", info)
"""


def create(version):
    root=HERE/"rhs"
    if (root/"stopped.json").exists() or any(read(p)["fresh"] and read(p)["positive"]
                                              for p in root.glob("*/B*/result.json")):
        raise RuntimeError("Already qualified")
    initial=template("rhs","v0")
    src=comparison(SETTINGS[version])
    new=attach_comparison(initial,src)
    frozen(root/"programs"/(version+".json"),new.export())
    frozen(root/"programs"/(version+"_origin.json"),dict(study="P79",method="R4 + R18 pressure",
           active_probe=SETTINGS[version],parent=initial.sha256,source=sha256_file(HERE/"hybrid.py"),
           comparison=canonical(src),workspace=new.sha256))
    print(version,new.sha256)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("version",choices=SETTINGS)
    create(p.parse_args().version)
