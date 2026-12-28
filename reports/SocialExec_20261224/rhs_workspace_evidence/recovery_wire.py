"""Length-only supplemental byte change. Preserve all messages and model settings."""
from common_io import dump, json

def extended(s):
    obj=json.loads(s)
    assert obj['max_tokens']==8192 and dump(obj)==s
    obj['max_tokens']=16384
    return dump(obj)
