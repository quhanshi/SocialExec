"""Run only inside an isolated throwaway guest. No project imports or native game."""
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import pytest


class Events:
    def __init__(self):
        self.events=[]
    def pytest_runtest_logreport(self,report):
        if report.when=='call' or report.failed:
            self.events.append([report.nodeid,report.outcome])


def tests():
    events=Events()
    with redirect_stderr(StringIO()),redirect_stdout(StringIO()):
        rc=pytest.main(['play_cases.py','-q','--tb=no','-p','no:cacheprovider'],plugins=[events])
    mod=sys.modules.get('play_cases')
    if rc not in (0,1) or mod is None or len(events.events)!=len(mod.RECORDS) or not mod.RECORDS:
        raise RuntimeError(f'collection failed rc={rc}, events={len(events.events)}, rows={len(mod.RECORDS) if mod else 0}')
    return dict(pytest=pytest.__version__,exit=int(rc),events=events.events,rows=mod.RECORDS)


def recorded(evidence):
    # No future code enters the original decision: later revisions are checked only retrospectively.
    import play_cases
    from loop_edit import evaluate
    out=[]
    for sid,item in evidence.items():
        for version in item['versions']:
            source=play_cases.CANDIDATES[version]
            x=item['x']
            kind=play_cases.observe(source,x)
            raw=evaluate(source,json.loads(json.dumps(x)))
            move=raw.get('move',x['base']['move']) if raw is not None else x['base']['move']
            out.append(dict(case=sid,version=version,kind=kind,move=move))
    return dict(replay=out)


def main():
    kind=sys.argv[1]
    if kind=='tests':
        answer=tests()
    elif kind=='replay':
        answer=recorded(json.loads(Path('snapshots.json').read_text()))
    else:
        raise RuntimeError('unknown job')
    print(json.dumps(answer,separators=(',',':')))


if __name__=='__main__':
    main()
