"""Pre-score import of model outputs. Preserve all editable files from the receipt verbatim."""
import ast
import re

from .author import (ALLOWED, BLOCK, EDITABLE, HERE, InitialWorkspace, canonical,
                     extract, frozen, read, sha256_file, starter)


def rebuild(packet):
    if packet["finish"]!="stop":
        raise ValueError("Response truncated")
    raw=packet["text"]
    echoed=False
    # A verbatim echo of the read-only entrypoint is redundant, not a proposed replacement.
    if "@@FILE auto.py" in raw:
        parts=re.split(r"(?m)^@@FILE[ \t]+([^\s]+)[ \t]*\r?\n",raw)
        pairs=list(zip(parts[1::2],parts[2::2],strict=True))
        if [k for k,_ in pairs].count("auto.py")!=1:
            raise ValueError("unexpected entrypoint sections")
        before=parts[0]
        for k,body in pairs:
            if k=="auto.py":
                if body.strip("\r\n")!=starter()["auto.py"].strip("\r\n"):
                    raise ValueError("fixed entrypoint does not match")
            else:
                before+="@@FILE "+k+"\n"+body
        raw=before
        echoed=True
    files=extract(raw)
    seeded=False
    for name in EDITABLE:
        source=files[name]
        if any(x in source.lower() for x in BLOCK):
            raise ValueError("unexpected program marker")
        if not name.endswith(".py"):
            continue
        for node in ast.walk(ast.parse(source,filename=name)):
            if isinstance(node,ast.Import) and any(a.name not in ALLOWED for a in node.names):
                raise ValueError("unexpected import")
            if isinstance(node,ast.ImportFrom) and (node.module not in ALLOWED or node.level):
                raise ValueError("unexpected import from")
            if isinstance(node,ast.Name) and node.id in {"open","eval","exec","compile","__import__","globals","locals"}:
                raise ValueError("dynamic access")
            if isinstance(node,ast.Attribute):
                if node.attr.startswith("__"):
                    raise ValueError("unexpected attribute")
                if node.attr=="seed":
                    if name!="checks.py" or not isinstance(node.value,ast.Name) or node.value.id!="random":
                        raise ValueError("policy must not reset random")
                    seeded=True
    result=InitialWorkspace.build("rhs",files)
    return result,dict(echoed_auto=echoed,test_seed=seeded)


def load_program(name):
    if not re.fullmatch(r"[a-z][0-9]{2,3}",name):
        raise ValueError("Invalid workspace name")
    packet=read(HERE/"authors"/name/"response.json")
    rec=read(HERE/"authors"/name/"request.json")
    assert rec["name"]==packet["name"]==name and packet["stamp"]==rec["stamp"]
    plan=read(HERE/"waves"/rec["wave"]/"plan.json")
    assert rec["plan"]==canonical(plan) and rec["stamp"]==plan["inputs"][name]
    program,_=rebuild(packet)
    assert InitialWorkspace.read(HERE/"programs"/(name+".json"),"rhs")==program
    return program


def prepare(wave):
    folder=HERE/"waves"/wave
    versions=read(folder/"versions.json")
    candidates={}
    for name,initial in sorted(versions["records"].items()):
        packet=read(HERE/"authors"/name/"response.json")
        assert initial["source"]==canonical(packet)
        record=dict(workspace=None,initial=initial["error"],error=None)
        try:
            ws,flags=rebuild(packet)
        except (SyntaxError,ValueError,TypeError) as error:
            record["error"]=str(error)[:170]
        else:
            assert initial["workspace"] in (None,ws.sha256)
            frozen(HERE/"programs"/(name+".json"),ws.export())
            assert load_program(name)==ws
            record.update(workspace=ws.sha256,**flags)
        candidates[name]=record
    frozen(folder/"admissible.json",dict(verifier=sha256_file(HERE/"provenance.py"),candidates=candidates))
    return candidates
