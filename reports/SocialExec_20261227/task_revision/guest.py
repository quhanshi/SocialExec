"""Offline Python guest entry, loaded only into a container without host files or network."""
import sys
import base64
import json
import zlib
import types
from copy import deepcopy
from collections import Counter


def where(err):
    import traceback
    frames=traceback.extract_tb(err.__traceback__)
    detail=[f"{x.name}@{x.lineno}" for x in frames if x.filename=="generated.py"]
    return type(err).__name__+" "+",".join(detail[-4:])


def evaluate(files,packed):
    for key in ("interaction","parts","episode","fallback_hook","starter","generated"):
        mod=types.ModuleType(key)
        sys.modules[key]=mod
        exec(compile(files[key],key+".py","exec"),mod.__dict__)
    from generated import Rules
    from interaction import Request
    from episode import _evaluate,_Input
    import fallback_hook
    status="ok"
    try:
        Rules().selftest()
    except Exception as exc:
        status=where(exc)
    data=json.loads(zlib.decompress(base64.b64decode(packed)))
    records=[]
    seen=set()
    def trace(frame,event,arg):
        if frame.f_code.co_filename!="generated.py":
            return None
        if event=="line":
            seen.add(frame.f_lineno)
        return trace
    # Running below a failed frozen assertion is for diagnosis only. It does not accept the draft.
    for states in data:
        opening=deepcopy(states[0][0])
        past=[]
        for state,delta in states:
            past.extend(("event", str(e["id"]), e, {}) for e in delta)
            actions=tuple(state["legal_moves"])
            req=Request(str(state["round"]),state,actions)
            ctx=_Input(req,opening,state["round"],tuple(past),{},None,actions)
            fallback_hook.calls.clear()
            seen.clear()
            record={}
            try:
                sys.settrace(trace)
                report=_evaluate(Rules,ctx,(),32)
                move=report["suggestion"]
                if move not in actions:
                    raise ValueError("no legal action")
                record["move"]=move
            except Exception as exc:
                record["error"]=where(exc)
            finally:
                sys.settrace(None)
            record["lines"]=sorted(seen)
            record["fallback"]=list(fallback_hook.calls)
            records.append(record)
    return dict(selftest=status,records=records)


if __name__=="__main__":
    print(json.dumps(evaluate(files,packed),allow_nan=False,separators=(",",":")))
