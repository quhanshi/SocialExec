"""Verify the archive and recompute all derived tables and the interactive view, without services."""
from common_io import *
import check,test_evidence,unittest
import matched_local,controlled,interaction,model_scores,cue_cases,review_impact,sensitivity,decompose,render
import sys

def main():
    check.main()
    suite=unittest.defaultTestLoader.loadTestsFromModule(test_evidence)
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful():raise SystemExit('Evidence tests failed')
    counts={}
    sources=[matched_local,controlled,interaction,model_scores,cue_cases,review_impact,sensitivity,decompose]
    for module in sources:
        for key,rows in module.make().items():
            assert key not in counts and rows,key
            counts[key]=len(rows)
            table(TABLES/(key+'.csv'),rows)
    assert set(counts)=={f.stem for f in TABLES.glob('*.csv')}
    render.render()
    print(dump(dict(verified_tables=len(counts),rows=sum(counts.values()),tests=result.testsRun,
         python=sys.version.split(' ')[0],html=sha((HERE/'index.html').read_bytes()))))
if __name__=='__main__':main()
