"""Workspace-side test/repair/authorize protocol. No host-selected actions."""
import json
import os
import subprocess
import sys

from parent_seat import Seat as OriginalSeat, digest, run


def pytest_report(game, code):
    # The subprocess receives only this function and a game name. It has no seat object.
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONDONTWRITEBYTECODE='1')
    try:
        child = subprocess.run(
            [sys.executable, '-B', '-c', 'import public_checks; public_checks.main()'],
            input=json.dumps([game, code]), text=True, capture_output=True, timeout=6, env=env,
            check=True)
        report = json.loads(child.stdout)
        if report['status'] not in ('invalid', 'failed', 'pass', 'warning', 'uncovered'):
            raise ValueError('bad report')
        return report
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        # Infrastructure problems do not become either a test pass or a gameplay mistake.
        raise RuntimeError('pytest unavailable: ' + type(exc).__name__) from None


class Seat(OriginalSeat):
    def __init__(self, game, direct=False):
        super().__init__(game, direct)
        self.draft = None
        self.serial = 0

    def preview(self, reply):
        self.draft = None
        self.serial += 1
        code = reply.get('code')
        if type(code) is not str or not code.strip() or len(code.encode()) > 2400:
            raise ValueError('need def decide(x), at most 2400 UTF-8 bytes')
        x, active, previous, *_ = self.pending
        report = pytest_report(self.b, code)
        report['source_sha256'] = digest(code)
        if report['status'] in ('warning', 'uncovered', 'pass'):
            result = run(x, code)
            report['preview'] = result
            if result['status'] == 'invalid':
                report.update(status='failed', issue='invalid on current observation')
            else:
                # A fresh test invalidates the last ticket, including a failed retest.
                key = [self.b, self.turn, self.serial, digest(active), digest(previous), report]
                ticket = digest(json.dumps(key, sort_keys=True))[:16]
                report['ticket'] = ticket
                self.draft = (ticket, code, report['status'])
        return dict(request=True, turn=self.turn, version=digest(active),
                    backup=digest(previous), tested=report)

    def validate(self, reply):
        if type(reply) is not dict:
            raise ValueError('JSON object required')
        edit = reply.get('edit', 'keep')
        if edit == 'test' or (edit == 'install' and 'code' in reply):
            # An old-style install is only a preview. move/auto/note are not applied or saved.
            self.draft = None
            if set(reply) - {'edit', 'code', 'move', 'auto', 'note'}:
                raise ValueError('send only edit=test and code; authorize later without code')
            return self.preview(reply)
        if edit == 'install':
            if not self.draft or reply.get('tested') != self.draft[0]:
                raise ValueError('need latest ticket from this turn; never send code when authorizing')
            _, code, status = self.draft
            if status == 'warning' and reply.get('accept_warning') is not True:
                raise ValueError('inspect warning, repair, keep, or explicitly set accept_warning=true')
            if 'accept_warning' in reply and type(reply['accept_warning']) is not bool:
                raise ValueError('boolean accept_warning required')
            reply = {k:v for k,v in reply.items() if k not in ('tested', 'accept_warning')}
            reply['code'] = code
        result = super().validate(reply)
        self.draft = None
        return result
