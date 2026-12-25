"""Offline regression for the final summary log and the read-only archived driver check."""
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Condition
from types import SimpleNamespace
from unittest.mock import patch
if __package__:
    from . import study, offline_check
else:
    import study, offline_check


class Finish(unittest.TestCase):
    def test_summary_has_distinct_error_fields(self):
        task=SimpleNamespace(scenario='D01',data=SimpleNamespace(benchmark='ct'))
        meter=SimpleNamespace(stop=None,lock=Condition(),ask=None,
                              client=SimpleNamespace(close=lambda:None),refresh=lambda:None)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(study,'starter',return_value={'order':{'game':['AD01']}}), \
                patch.object(study,'items',return_value=[('A',task)]), \
                patch.object(study.ledger,'Meter',return_value=meter), \
                patch.object(study,'exercise',return_value={'game':'ct','wire':[],'payload':{'turns':[]}}), \
                patch.object(study,'log') as log:
            study.run(Path(tmp),'game')
            fields=log.call_args.kwargs
            self.assertEqual(fields['phase'],'end')
            self.assertEqual(fields['worker_errors'],0)
            self.assertEqual(fields['errors'],{})
            self.assertEqual(fields['counts'],{'A':1})

    def test_replay_writes_original_proof(self):
        task=SimpleNamespace(scenario='D01',data=SimpleNamespace(benchmark='ct'))
        m={'code':{'study.py':'as-launched'}}
        output={'wire':[], 'pair':'visible', 'opening':'same'}
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(study.plan,'check_images'), patch.object(study,'design',return_value=m), \
                patch.object(study,'items',return_value=[('A',task),('B',task)]), \
                patch.object(study,'exercise',return_value=output), patch.object(study,'log'):
            root=Path(tmp)
            with closing(study.open_db(root)) as db:
                study.ledger.pin(db,'design',m)
                for key in ['AD01','BD01']:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(key,'ct',0,study.dump(output)))
            study.replay(root)
            proof=json.loads((root/'verified.json').read_bytes())
            self.assertEqual(proof['code'],m['code'])
            self.assertEqual(proof['twins'],1)
            self.assertEqual(len(proof['rows']),2)
            self.assertEqual(proof['model_calls'],0)

    def test_unregistered_manifest_cannot_be_substituted(self):
        m={'code':{'study.py':offline_check.REPAIRED_DRIVER},'max_usd':3}
        offline_check.verify_manifest(m,m)
        with self.assertRaises(RuntimeError):
            offline_check.verify_manifest(m,{**m,'max_usd':4})


if __name__=='__main__':
    unittest.main()
