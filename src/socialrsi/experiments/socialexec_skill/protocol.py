"""One variable on the wire: the exact same policy writing guide in all three tasks."""
from pathlib import Path
import json
import re
from socialrsi.experiments.socialexec_loop import gateway, plan, prompt, workspace
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_loop_hanabi.runtime import check_view

HERE = Path(__file__).resolve().parent
GUIDE = (HERE / 'SKILL.md').read_text(encoding='utf8').strip()
CAP = 3 * gateway.UNIT
LIMITS = ('A','B')
HINTS = dict(rhs='total n score prior pred model mode',hanabi='lives safe deck why tok score rule chosen',
             ct='credible opp_goal own_gain incoming_gain propose demand')
STATS = dict(rhs='p lag counts static n weight factor',hanabi='PLAY REVEAL_COLOR REVEAL_RANK DISCARD',ct='propose')
USER = set('game state history reasons base active previous stats hint audit note active_rule previous_rule'.split())
BAD = re.compile(r'(?:sk-[A-Za-z0-9_-]{16,}|Authorization:\s*Bearer\s+\S+)', re.I)


def checked(msgs, game):
    require(len(msgs)==2 and msgs[0]==dict(role='system',content=prompt.rules(game)+'\n'+prompt.INSTRUCTION)
            and set(msgs[1])=={'role','content'} and msgs[1]['role']=='user','unexpected envelope')
    u=json.loads(msgs[1]['content'])
    prompt.public_only(u)
    require(u['game']==game and set(u)-{'retry'}==USER,'unexpected message fields')
    s=u['state']
    require(set(s)==(set(prompt.STATE[game].split())|{'seat','people','round'})-{'round_history'},
            'state schema')
    require(all(set(r)==set(prompt.FIELDS[game].split()) for r in u['history']), 'history schema')
    if game=='hanabi':
        check_view({'state':s, 'history':u['history']})
    if game=='ct':
        require(set(s['rules'])==set('action_cost orthogonal_moves_only unused_chip_points start net_step_points '
                'no_deal_keeps_initial goal_bonus pay_entered_color offer_resolution_order'.split()), 'board rules')
    require(set(u['hint'])<=set(HINTS[game].split()) and set(u['stats'])<=set(STATS[game].split()),
            'program output schema')
    require(set(u['base'])=={'move','p'} and set(u['audit'])=={'recent','automatic','previous','active','streak'},
            'forecast schema')
    for k in ('active','previous'):
        if u[k] is not None:
            require(set(u[k]) <= {'status','move','p','error'},'unexpected strategy fields')
    for key in ('active_rule','previous_rule'):
        code=u[key]
        require(code in (None,'base') or (isinstance(code,str) and len(code.encode())<=2400
                and re.search(r'\bdef\s+decide\b', code)), 'bad model revision')
    require(not BAD.search(msgs[1]['content']), 'sensitive string rejected')
    return u


def augment(msgs, arm, game):
    require(arm in LIMITS,'unknown arm')
    checked(msgs,game)
    extra = '\n\n'+GUIDE if arm=='B' else ''
    return [dict(role='system',content=msgs[0]['content']+extra),dict(msgs[1])]


def items(phase):
    require(phase=='game', 'only native paired games authorized')
    jobs=plan.jobs()
    # Fixed round-robin by task, alternating within each task. No outcome-dependent selection.
    for i,j in enumerate(jobs):
        arms = ('A','B')
        for a in (arms if i%2==0 else tuple(reversed(arms))):
            yield a,j


def design():
    jobs=plan.jobs()
    base=plan.fingerprint(jobs)
    base.pop('max_usd')
    require(len(jobs)==36 and all(j.spec['split']=='screen' for j in jobs),'development only')
    require(plan.WORKERS==16 and plan.MODEL=='deepseek-v4.1-flash-1214','route')
    require(not any(k in GUIDE.lower() for k in ('hanabi','rhs','trail','hide and seek','firework','chip','slot','discard')),
            'task name or tactic in guide')
    files={f:sha((HERE/f).read_bytes()) for f in ('study.py','protocol.py','SKILL.md')}
    checks={j.scenario:sha(dump({k:sha(v) for k,v in workspace.checkout(j.data).items()})) for j in jobs}
    return dict(parent=base, protocol='skill_paired_02', hanabi_ranks=plan.hanabi_faces.SCHEMA, max_usd=3, code=files, start_files=checks,
                guide=sha(GUIDE), model=plan.MODEL, worker_limit=16,
                order={stage:[a+j.scenario for a,j in items(stage)] for stage in ('game',)},
                metrics='paired native payoff per task; installs, exercised overrides, handoffs, failure, requests')
