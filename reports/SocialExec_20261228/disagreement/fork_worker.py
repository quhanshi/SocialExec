"""Scorer-only checkpoint extension. Runs in the existing isolated tomsup venv."""
from copy import deepcopy
from pathlib import Path
import json
import random
import runpy
import sys

import numpy as np


def main():
    upstream = Path(__file__).resolve().parents[3]/"src/socialrsi/adapters/benchmarks/rhs/tomsup_worker.py"
    module = runpy.run_path(str(upstream))
    if module["ts"].__version__!="1.4.1":
        raise RuntimeError("wrong opponent version")
    session = module["_RHSSession"]()
    saved = None
    for line in sys.stdin:
        req = json.loads(line)
        cmd = req["cmd"]
        if cmd=="quit":
            return
        if cmd=="reset":
            saved = None
            result = session.reset(**{k:req[k] for k in ("opponent_name","opp_agent_index","seed")})
        elif cmd=="step_round":
            result = session.step_round(req["eval_choice"])
        elif cmd=="snapshot":
            saved = deepcopy(session),random.getstate(),np.random.get_state()
            result = {"turn":session.round_idx+1}
        elif cmd=="restore" and saved is not None:
            session = deepcopy(saved[0])
            if req["seed"] is None:
                random.setstate(saved[1])
                np.random.set_state(saved[2])
            else:
                random.seed(req["seed"])
                np.random.seed(req["seed"])
            result = {"turn":session.round_idx+1}
        else:
            raise ValueError("invalid command")
        print(json.dumps(dict(ok=True,id=req["id"],result=result)),flush=True)


if __name__=="__main__":
    main()
