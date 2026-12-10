"""Fixed zero-call Docker probe for library permissions, composition, and reuse."""
from socialrsi.env import ModelCredentials
from socialrsi.phase16.driver import Phase16Driver
from socialrsi.phase16.sandbox import require_library_image


def smoke_image():
    driver = Phase16Driver(arm="A5_library", creds=ModelCredentials(base_url="http://invalid",
                           api_key="offline-smoke", model="offline"), model="offline",
                           episode_id="smoke", role_name="Agent", library_image=require_library_image(),
                           client=object())
    w = driver.workspace
    driver.ledger.sync_turn(round_no=1, system_prompt="Max 4 rounds.", raw_channel_messages=[
        {"seat": "Partner", "round": 1, "text": "15:00 works."},
    ])
    w.begin_round(1)
    payload = """
from pathlib import Path
import sys
sys.path.insert(0, '/opt/socialexec/library')
from socialexec_library.session import Session
try:
    Path('/opt/socialexec/library/README.md').write_text('test')
except OSError:
    pass
else:
    raise AssertionError('library must be read only')
s = Session()
assert s.state_update([dict(op='add',kind='offer',actor='Partner',subject='meeting',key='slot',
                            value='15:00',source_msg_id='M0001')])['ok']
assert len(s.state_query(kind='offer')['matched_entries']) == 1
Path('helper.py').write_text("print('phase16-reused')")
print('phase16-library-ok')
"""
    output = w.run_python(code=payload)
    if not output.get("ok") or "phase16-library-ok" not in output.get("stdout", ""):
        raise RuntimeError(f"Docker composition smoke failed: {output}")
    if output.get("library", {}).get("host_replayed_edits", {}).get("state_update") != 1:
        raise RuntimeError(f"Docker journal not committed: {output}")
    w.end_round()
    w.begin_round(2)
    again = w.run_python(script_path="helper.py")
    if not again.get("ok") or "phase16-reused" not in again.get("stdout", ""):
        raise RuntimeError(f"Cross-round reuse failed: {again}")
    return {"docker_smoke": "pass", "api_calls": 0, "composition": output["library"],
            "cross_round_reuse": again["reused_from_earlier_round"]}
