"""Optional offline check for a single Hanabi decide(x) file. No model API or game state."""
from pathlib import Path
import argparse
import json
from run import isolate


def check_source(source):
    if len(source.encode())>2400:
        raise ValueError('Candidate exceeds the existing workspace limit')
    report=isolate('tests',{'candidate':source})
    rows=report['rows']
    failed=[r for r in rows if r[-1] in ('illegal','malformed','impossible','runtime_error')]
    examples=[dict(color=c,progress=h,rank=r,slot=slot,proposal=result)
              for _,group,c,h,r,slot,result in rows if group=='pair']
    count=sum(t[-1]=='certain' for t in rows)
    if len(rows)!=146 or (report['exit'] and not failed):
        raise ValueError('Incomplete evaluation. Inspect the candidate interface or runtime error.')
    return dict(status='review' if failed else 'observed_safe_plays' if count else 'no_play_coverage',
                tests=len(rows),certain_plays=count,warnings=len(failed),
                first_warning=failed[0][2:] if failed else None,examples=examples)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('candidate',type=Path,help='A file containing only def decide(x), no other source')
    answer=check_source(cli.parse_args().candidate.read_text(encoding='utf8'))
    print(json.dumps(answer,indent=2))
    raise SystemExit(dict(observed_safe_plays=0,review=1,no_play_coverage=2)[answer['status']])
