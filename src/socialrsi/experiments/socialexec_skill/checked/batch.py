"""Opt-in screen driver using the existing gateway, holds, ledger and original Skill control."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from decimal import Decimal, InvalidOperation
import json
import time

from socialrsi.experiments.socialexec_loop import archive, gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill import protocol, study
from . import runtime

NAME = 'workspace_pytest_screen_02'
MAX_USD = 5  # One shared upper bound for both arms, including retries and resume.


def budget(amount):
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        raise ValueError('invalid dollar limit') from None
    if not value.is_finite() or not Decimal('0.10') <= value <= MAX_USD:
        raise ValueError(f'explicit shared budget between 0.10 and {MAX_USD} USD required')
    nano = value * gateway.UNIT
    if nano != int(nano):
        raise ValueError('budget precision exceeds ledger precision')
    return int(nano)


def panel(n=12, paired=False):
    require(type(n) is int and 1 <= n <= 12 and type(paired) is bool, 'invalid panel')
    for i, job in enumerate(plan.jobs()[:3*n]):
        require(job.spec['split'] == 'screen', 'not a development opening')
        arms = (('B', 'V') if i % 2 == 0 else ('V', 'B')) if paired else ('V',)
        for arm in arms:
            yield arm, job


def manifest(n, paired, cap):
    require(type(cap) is int and ledger.RESERVE <= cap <= MAX_USD * gateway.UNIT <= gateway.CAP, 'unsafe budget')
    tasks = list(panel(n, paired))
    files = {p.relative_to(runtime.HERE).as_posix(): sha(p.read_bytes())
             for p in runtime.HERE.rglob('*.py') if not p.name.startswith('test_')}
    files['SKILL.md'] = sha(runtime.GUIDE)
    starts = {j.scenario: sha(dump({k: sha(v) for k,v in runtime.checkout(j.data).items()}))
              for a,j in tasks if a == 'V'}
    return dict(protocol=NAME, hanabi_ranks=plan.hanabi_faces.SCHEMA, parent_sha256=sha(dump(protocol.design())), code=files,
                n=n, paired=paired, cap=cap, model=plan.MODEL, workers=plan.WORKERS,
                workspaces=starts, order=[a+j.scenario for a,j in tasks])


def exercise(arm, job, request, progress=lambda *args: None):
    if arm == 'B':
        return study.exercise(arm, job, request, progress)
    require(arm == 'V' and job.spec['split'] == 'screen', 'unknown arm or split')
    sigs = []

    def ask(s, turn, trial, msgs):
        require(s == job.scenario, 'scenario mismatch')
        progress(turn, 'asking_'+str(trial))
        sigs.append(dict(turn=turn, trial=trial, wire_sha256=sha(gateway.wire(msgs, trial))))
        return request(arm+s, turn, trial, msgs)

    row = dict(arm=arm, scenario=job.scenario, game=job.data.benchmark, pair=job.data.pair_key,
               opening=job.data.opening_sha256, wire=sigs)
    try:
        data = runtime.episode(job, ask, lambda t, result: progress(t, 'acting'))
    except runtime.NoDecision as exc:
        return dict(**row, failed='no_decision_in_three_replies',
                    failed_turn=exc.turn, failed_attempts=exc.attempts)
    require(len(sigs) == sum(len(t['attempts']) for t in data['turns']), 'unbound response')
    return dict(**row, payload=data)


def counts(rows):
    result = Counter()
    for row in rows:
        if row['arm'] != 'V':
            continue
        if 'failed' in row:
            result['failed_games'] += 1
            continue
        result['games'] += 1
        for t in row['payload']['turns']:
            reports = [a['pytest'] for a in t['attempts'] if 'pytest' in a]
            if not reports:
                continue
            result['tested_turns'] += 1
            result['tests'] += len(reports)
            result.update(r['status'] for r in reports)
            if t['edit'] == 'install':
                result['authorized'] += 1
                if reports[-1]['status'] == 'warning':
                    result['accepted_warnings'] += 1
                if (reports[-1]['status'] == 'pass'
                        and any(r['status'] in ('invalid', 'failed', 'warning') for r in reports[:-1])):
                    result['retested_pass_and_installed'] += 1
            else:
                result['not_installed'] += 1
    return dict(result)


def summary(db):
    s = study.summary(db)
    s['pytest_completed_paths'] = counts(json.loads(r[0]) for r in db.execute('SELECT payload FROM done'))
    return s


def execute(db, meter, todo):
    def one(arm, job):
        key, name = arm+job.scenario, job.data.benchmark

        def progress(t, status):
            with meter.lock:
                db.execute('INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)',
                           (key, name, time.time(), t, status, arm))
        try:
            with meter.lock:
                if meter.stop:
                    raise ledger.Halt(meter.stop)
                progress(0, 'opening')
            row = exercise(arm, job, meter.ask, progress)
            with meter.lock:
                db.execute('INSERT INTO done VALUES(?,?,?,?)', (key, name, time.time(), dump(row)))
                progress(len(row.get('payload', {}).get('turns', [])), 'done')
                ledger.log(phase='saved', case=key, result=row.get('failed', 'ok'), requests=len(row['wire']))
        except ledger.Halt:
            progress(0, 'paused')
            raise
        except Exception as exc:
            with meter.lock:
                progress(0, 'error')
                meter.stop = 'infrastructure '+type(exc).__name__+' at '+key
                meter.lock.notify_all()
            raise

    errors = []
    with ThreadPoolExecutor(max_workers=plan.WORKERS) as pool:
        for future in as_completed([pool.submit(one, a, j) for a,j in todo]):
            if future.exception():
                errors.append(future.exception())
    if errors or meter.stop:
        raise ledger.Halt(meter.stop or 'incomplete') from None


def run(root, n, paired, cap):
    require(not (root/'CLOSED').exists() and not (root/'PAUSE').exists(), 'closed or paused')
    plan.check_images()
    spec = manifest(n, paired, cap)
    with ledger.exclusive(root), closing(ledger.open_db(root)) as db:
        require(not (root/'CLOSED').exists() and not (root/'PAUSE').exists(), 'closed or paused')
        ledger.pin(db, 'design', spec)
        ledger.pin(db, 'limits', [cap, ledger.RESERVE, '1.25'])
        done = {r[0] for r in db.execute('SELECT scenario FROM done')}
        require(done <= set(spec['order']), 'foreign row')
        todo = [(a,j) for a,j in panel(n, paired) if a+j.scenario not in done]
        if not todo:
            ledger.log(phase='complete', **summary(db))
            return
        # One CLI process owns exactly one locked ledger, as in study.pin_limit.
        prior, ledger.CAP = ledger.CAP, cap
        try:
            meter = ledger.Meter(root, db, spec)
            try:
                execute(db, meter, todo)
            finally:
                meter.client.close()
                try:
                    meter.refresh()
                except Exception:
                    ledger.log(phase='balance_pending')
                ledger.log(phase='end', guard=meter.stop, **summary(db))
        finally:
            ledger.CAP = prior


def design_from_db(db):
    data = json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
    require(data.get('protocol') == NAME, 'different study')
    require(dump(data) == dump(manifest(data['n'], data['paired'], data['cap'])), 'protocol drift')
    return data


def replay(root):
    plan.check_images()
    with ledger.exclusive(root), closing(ledger.open_db(root, True)) as db:
        spec = json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
        rows = dict(db.execute('SELECT scenario,payload FROM done'))
        legacy = spec.get("protocol") == "workspace_pytest_screen_01"
        if legacy:
            archive.verify(root, spec, "workspace_pytest_screen_01", rows)
        else:
            spec = design_from_db(db)
        require(rows and set(rows) <= set(spec['order']), 'missing or foreign results')

        def verify(item):
            arm, job = item
            key = arm+job.scenario
            with archive.replay_indices(legacy), closing(ledger.open_db(root, True)) as local:
                row = exercise(arm, job, ledger.offline(local))
                require(dump(row) == rows[key], 'replay mismatch '+key)
                sigs = [r[0] for r in local.execute(
                    "SELECT sig FROM req WHERE scenario=? AND state='ok' ORDER BY id", (key,))]
                require(sigs == [w['wire_sha256'] for w in row['wire']], 'stray response '+key)
                return key, sha(rows[key])

        tasks = [(a,j) for a,j in panel(spec['n'], spec['paired']) if a+j.scenario in rows]
        with ThreadPoolExecutor(max_workers=8) as pool:
            proof = dict(rows=dict(pool.map(verify, tasks)), design=sha(dump(spec)), model_calls=0)
        if not (root/'CLOSED').exists():
            (root/'verified.json').write_text(dump(proof), encoding='utf8')
        ledger.log(phase='verified', rows=len(rows), model_calls=0)


def seal(root):
    with ledger.exclusive(root), closing(ledger.open_db(root, True)) as db:
        spec = design_from_db(db)
        proof = json.loads((root/'verified.json').read_bytes())
        rows = {k: sha(v) for k,v in db.execute('SELECT scenario,payload FROM done')}
        require(proof['design'] == sha(dump(spec)) and proof['rows'] == rows
                and set(rows) == set(spec['order']), 'complete verified panel required')
        s = summary(db)
        limit = Decimal(spec['cap']) / gateway.UNIT
        require(set(s['states']) <= {'ok','limit','denied'} and s['peak'] <= spec['workers']
                and Decimal(str(s['peak_guard'])) <= limit and Decimal(str(s['protected'])) <= limit,
                'unresolved or over limit')
        require(s['drop'] is not None and 0 <= Decimal(s['drop']) <= limit
                and abs(Decimal(s['drop'])-Decimal(s['estimated'])) <= Decimal('0.0000001'),
                'wallet not reconciled')
        with (root/'CLOSED').open('x', encoding='utf8') as f:
            f.write(dump(s))
        ledger.log(phase='closed', **s)
