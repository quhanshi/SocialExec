"""Read-only comparison. Live, resume and budget verification still require exact current hashes."""
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha

# The archived launch and this exact release differ only in the last status message's
# duplicated keyword and in the read-only replay check that calls this function.
ORIGINAL_MANIFEST = 'fbe0eb3c2945bf9490643f1c5ba0af00d91f77451b38f437c11e1666eaef843a'
REPAIRED_DRIVER = '1a88733def0dba3d96a98d379f712e0e18b3f26afb5319de9dc0d365296fdc4e'


def verify_manifest(recorded, current):
    if dump(recorded) == dump(current):
        return
    require(sha(dump(recorded)) == ORIGINAL_MANIFEST, 'unknown archived design')
    require(current['code']['study.py'] == REPAIRED_DRIVER, 'unknown replay driver')
    expected = {**recorded, 'code': {**recorded['code'], 'study.py': REPAIRED_DRIVER}}
    require(dump(expected) == dump(current), 'non-logging design change')
