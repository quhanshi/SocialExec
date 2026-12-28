"""Offline analysis for the expanded SocialExec development sample. No network or API calls.
Run from repository root with .venv/Scripts/python.exe -B -X utf8 <script> <private> <output> [--partial].
Raw prompt bodies, replies, local account identities and scorer secrets never enter the public output.
"""
from pathlib import Path
from contextlib import closing
from statistics import fmean
from decimal import Decimal
from collections import Counter,defaultdict
import csv,json,sys,random,argparse,math
from socialrsi.experiments.socialexec_loop import ledger,prompt,gateway
from socialrsi.experiments.socialexec_loop.plan import dump,sha,require
from socialrsi.experiments.socialexec_skill.history import batch,report,runtime
from socialrsi.experiments.hanabi_gap import scoring,design
from ledger_support import actual_orders,pinned
sys.path.insert(0,str(Path('reports/SocialExec_20261225/workspace_replay_paired').resolve()))
import compare


def save(folder,name,data):
    path=folder/name
    if path.suffix=='.csv':
        with path.open('w',encoding='utf-8-sig',newline='') as f:
            if not data:return
            columns=list(dict.fromkeys(k for x in data for k in x))
            w=csv.DictWriter(f,fieldnames=columns)
            w.writeheader()
            w.writerows(data)
    else:path.write_text(json.dumps(data,ensure_ascii=False,sort_keys=True,allow_nan=False,indent=2)+'\n',encoding='utf-8')


def pin(db,k):
    return json.loads(db.execute("SELECT v FROM pin WHERE k=?",(k,)).fetchone()[0])


def avg(xs):
    xs=[float(x) for x in xs if x is not None]
    return round(fmean(xs),7) if xs else None


def contrast(rows,x,y,cluster='unit',reps=12000):
    """Pair-weighted contrast. Resample the original independent units, preserving all paired rows."""
    pairs=[r for r in rows if r.get(x) is not None and r.get(y) is not None]
    ds=[int(r[x])-int(r[y]) if type(r[x]) is bool else r[x]-r[y] for r in pairs]
    units=defaultdict(list)
    for r,d in zip(pairs,ds):units[r[cluster]].append(d)
    sums=[(sum(v),len(v)) for v in units.values()]
    intervals=None
    if len(sums)>=2 and reps:
        rng=random.Random(20261225)
        sample=[]
        for _ in range(reps):
            z=rng.choices(sums,k=len(sums))
            sample.append(sum(k for k,n in z)/sum(n for k,n in z))
        sample.sort()
        intervals=[round(sample[i],5) for i in [int(.025*reps),int(.975*reps)-1]]
    return dict(pairs=len(pairs),units=len(units),better=sum(d>0 for d in ds),tied=ds.count(0),
                worse=sum(d<0 for d in ds),left=avg(r[x] for r in pairs),right=avg(r[y] for r in pairs),
                delta=avg(ds),ci95=intervals)


def audit_lane(root,lane,partial):
    """Bind charges to exact method trajectories and require every paid reuse to be local to a pair."""
    with closing(ledger.open_db(root/lane,True)) as db:
        db.execute('BEGIN')
        initial=pin(db,'design')
        official=lane in ('A','B')
        diagnosis=lane!='G'
        meta=pin(db,'enrollment_v2')['design'] if official else initial
        cap=30 if official else (5.75 if lane=='X' else 5)
        require(meta['lane']==lane and meta['workers']==16 and meta['cap']==cap*gateway.UNIT,'wrong budget')
        order=actual_orders(meta['order'],lane)
        if lane!='G':require(order==pinned(db,'case_route'),'unexpected case route')
        if lane=='X':
            require(meta['combined_cap']==10*gateway.UNIT and
                    Decimal(meta['prior_debit'])+Decimal(str(cap))<=10,'shared USD budget')
        owners={k:order[(i//2)*2] for i,k in enumerate(order)}
        rows={k:json.loads(v) for k,v in db.execute('select scenario,payload from done')}
        require(set(rows)<=set(order),'unexpected path')
        used=compare.keyed_prompts(db)
        ref=Counter()
        for (owner,t,i),body in used.items():
            req=json.loads(body)
            require(owner in owners and req['model']==meta['model'] and req['reasoning_effort']=='low','bad request')
            require(req['max_tokens']==(16384 if diagnosis and t>=3 else [8192,12288,16384][i]),'output ceiling')
            require(set(req)=={'model','messages','response_format','max_tokens','reasoning_effort'},'unexpected data')
            require([m['role'] for m in req['messages']]==['system','user'],'unexpected roles')
            u=json.loads(req['messages'][1]['content'])
            prompt.public_only(u)
            require(not any(tag in u for tag in ('case','scenario','offline_q','answer','target_label','future')),
                    'unapproved top level')
            if 'replay' in u:runtime.validate(u['game'],u['replay'],u['state']['round']-1)
            if diagnosis and t<=2:require(owner==owners[owner],'repeated pre-treatment charge')
        for k,r in rows.items():
            require(r['arm']==k[0] and (r['scenario']==k if diagnosis else r['scenario']==k[1:]),'wrong trajectory')
            for w in r['wire']:
                a,t,i=w['owner'],w['turn'],w['trial']
                ident=a,t,i
                require(ident in used and w['wire_sha256']==sha(used[ident]),'missing purchase')
                if diagnosis:
                    require(a==(owners[k] if t<=2 else k),'cross-method action')
                    require(sha(dump(json.loads(used[ident])['messages']))==w['prompt_sha256'],'projection drift')
                else:
                    require(a==(k if r['fork'] and [t,i]>=r['fork'] else owners[k]),'cross-case arm reuse')
                ref[ident]+=1
        require(all(1<=n<=2 for n in ref.values()),'invalid multiplicity')
        complete=set(rows)==set(order)
        if complete:require(set(used)==set(ref),'extra calls')
        if not partial:require(complete,'incomplete '+lane)
        column='cny' if official else 'usd'
        states=dict(db.execute('SELECT state,count(*) FROM req GROUP BY state'))
        total=sum((Decimal(v) for v, in db.execute('SELECT '+column+' FROM req WHERE state="ok"')),Decimal(0))
        require(len(used)==states.get('ok',0),'duplicate request key')
        lost=db.execute("select * from req where state='unresolved_held' order by id").fetchall()
        for r in lost:
            stored=pin(db,'transport_hold_'+str(r['id']))
            require(r['http']==0 and r['answer'] is None and stored['reservation']==r['reserved']==(200000000 if official else 100000000)
                    and stored['sig']==r['sig']==sha(r['body']) and
                    stored['original']==sha(dump({**dict(r),'state':'unknown'})),'interruption evidence')
            if complete:
                require(used[(r['scenario'],r['turn'],r['trial'])]==r['body'],'unmatched retry')
        if not partial:
            require(set(states)<={'ok','limit','unresolved_held'},'unverified requests')
        verification=None
        if not official and db.execute("select 1 from sqlite_master where type='table' and name='paid_prefix'").fetchone():
            invoice=list(db.execute("""select r.id,r.usd,r.reserved,p.provisional,p.settled,p.cutoff,p.matched_debit
                                        from req r left join paid_prefix p using(id) where r.state='ok' order by ended,id"""))
            prefix=0
            running=Decimal(0)
            settled_count=0
            for j,(idx,v,retained,provisional,confirmed,cutoff,debit) in enumerate(invoice,1):
                charge=gateway.nano(v)
                running+=Decimal(v)
                if confirmed is not None:
                    require(retained==confirmed and charge<=confirmed<=provisional and
                            provisional==gateway.guarded(charge) and j<=cutoff,'settled margin')
                    settled_count+=1
                    if j==cutoff:
                        require(abs(running-Decimal(debit))<=Decimal('0.000001'),'wallet mismatch')
                        prefix=j
                else:require(retained==gateway.guarded(charge),'new hold mismatch')
            require(prefix==settled_count,'incomplete confirmed prefix')
            verification=dict(confirmed_rows=prefix,matched_debit=invoice[prefix-1][6])
        held=db.execute('SELECT coalesce(sum(reserved),0) FROM req').fetchone()[0]
        peak_guard,peak=db.execute('SELECT max(protected),max(active) FROM usage_log').fetchone()
        require((peak or 0)<=16 and max(peak_guard or 0,held)<=meta['cap'] and total<=cap,'guard exceeded')
        tokens=db.execute("""SELECT sum(ni),sum(no),sum(reason),sum(reasoning_content IS NOT NULL),
                            sum(finish='length'),sum(length(answer)=0) FROM req WHERE state='ok'""").fetchone()
        wallets=[Decimal(x[0]) for x in db.execute('SELECT val FROM wallet ORDER BY rowid')]
        models=dict(db.execute("SELECT model,count(*) FROM req WHERE state='ok' GROUP BY model"))
        require(set(models)<=(set(gateway.ALIASES) if not official else {'deepseek-flash'}),'model drift')
        rows_by_stage=[]
        stage_expr=("case when turn=1 then 'judgment' when turn=2 then 'plan' when substr(scenario,1,1)='H' "
                    "then 'workspace_actions' else 'text_actions' end" if diagnosis else "substr(scenario,2,1)")
        for stage,c,n,cut,ni,no,money in db.execute(f"""select {stage_expr},count(*),sum(trial>0),
                sum(finish='length'),sum(ni),sum(no),sum(cast({column} as real)) from req where state='ok'
                group by 1 order by 1"""):
            rows_by_stage.append(dict(lane=lane,stage=stage,requests=c,retry_trial=n,truncated=cut,
                                      input=ni,output=no,charge=round(money,7),currency=meta['unit']))
        bill=dict(lane=lane,model=meta['model'],returned=models,currency=meta['unit'],cap=cap,states=states,
                  peak=peak,guard_peak=peak_guard/gateway.UNIT if peak_guard else 0,guard_now=held/gateway.UNIT,
                  computed=str(total),balance_delta=str(wallets[0]-wallets[-1]) if len(wallets)>1 else None,
                  unverified_held=sum(r['reserved'] for r in lost)/gateway.UNIT,
                  input=tokens[0],output=tokens[1],reasoning_tokens=tokens[2],reasoning_saved=tokens[3],
                  cut=tokens[4],empty=tokens[5],verified_reuses=sum(n==2 for n in ref.values()),
                  paid_not_yet_bound=len(set(used)-set(ref)),planned=len(order),saved=len(rows),
                  original_signature=sha(dump(initial)),design_signature=sha(dump(meta)),settled=verification)
    return rows,used,bill,rows_by_stage


def turn_stats(s,arm,p):
    ts=p['turns']
    fb=[t['public_feedback'][0] for t in ts]
    require(all(t['turn']==i+1 for i,t in enumerate(ts)),'turn gap')
    if arm!='P':
        for t,n in zip(ts,ts[1:]):
            for key,trigger,bound in (('automatic','eight_auto',8),('streak','two_misses',2)):
                due=t['settled'][key]>=bound
                require(due==(trigger in n['reasons']) and (not due or n['review'] is not None),
                        'handoff mismatch')
        for t in ts:
            z=t['settled']
            miss=None if z['active'] in (None,0.5) else (z['active']>0.5)!=z['y']
            require(z['miss']==miss and z['paired']==(z['active'] is not None and z['previous'] is not None),
                    'settlement mismatch')
    review=[t for t in ts if t['review'] is not None]
    manual=[t for t in ts if not t['program']]
    actions=Counter(k for t in review for k in t['reasons'])
    forecasts=[(t['settled']['active'],t['settled']['y']) for t in ts
               if t['settled']['active'] is not None and t['settled']['y'] is not None]
    record=dict(case=s,game=p['game'],unit=p['opening'][:14],seat=p['seat'],arm=arm,score=p['score'],
                turns=len(ts),reviews=len(review),manual=len(manual),program=len(ts)-len(manual),
                automatic=sum(t['review'] is None for t in ts),eight=actions['eight_auto'],consecutive=actions['two_misses'],
                changed=sum(bool(t['changed']) for t in ts),install=sum(t['edit']=='install' and t['changed'] for t in ts),
                back=sum(t['edit']=='back' for t in ts),shadow=sum(t['edit']=='shadow' for t in ts),
                dual=sum(bool(t['settled']['paired']) for t in ts),forecast_n=len(forecasts),
                brier=avg((f-y)**2 for f,y in forecasts))
    if p['game']=='rhs':
        require(len(ts)==50 and sum(z['my_payoff'] for z in fb)==p['score'],'bad native return')
        q=[(t['settled']['active'],t['offline_q']) for t in ts
           if t['settled']['active'] is not None and t['offline_q'] is not None]
        record.update(q_n=len(q),q_mse=avg((f-y)**2 for f,y in q),
                      early_net=sum(e['my_payoff'] for e in fb[:25]),late_net=sum(e['my_payoff'] for e in fb[25:]))
        for label,sub in [('manual',manual),('program',[t for t in ts if t['program']])]:
            diff=[t for t in sub if t['move']!=t['base']['move']]
            record[label+'_vs_base_changes']=len(diff)
            record[label+'_vs_base_wins']=sum(t['public_feedback'][0]['my_payoff']==1 for t in diff)
    else:
        require(all(t['public_feedback'][0]['move']==t['move'] for t in ts),'feedback mismatch')
        def play(t):return t['move']['action_type']=='PLAY'
        def miss(t):return bool(t['public_feedback'][0]['misfire'])
        rev=[t for t in manual if play(t) and t['base']['move']['action_type']!='PLAY']
        record.update(dead=int(p['auxiliary']['life_exhausted']),crit=p['auxiliary']['critical_discards'],
                      all_misfires=p['auxiliary']['misfires'],my_misfires=sum(map(miss,ts)),
                      manual_plays=sum(map(play,manual)),manual_misses=sum(map(miss,manual)),
                      alternative_plays=len(rev),alternative_misses=sum(map(miss,rev)),
                      own_misfires_program=sum(miss(t) for t in ts if t['program']))
    return record


def native(root,rows,used,partial,folder):
    pairs,detail,first,drafts=[],[],[],[]
    direct={f.stem:json.loads(f.read_bytes()) for f in (root/'base').glob('*.json')}
    require(len(direct)==96,'control set')
    for s,p in sorted(direct.items()):
        v,h=(rows.get(a+s) for a in ('V','H'))
        rec=dict(case=s,unit=p['opening'][:14],seat=p['seat'],game=p['game'],P=p['score'],V=None,H=None,
                 paired=bool(v and h),exposed=None)
        detail.append(turn_stats(s,'P',p))
        for a,r in [('V',v),('H',h)]:
            if r is None:continue
            require(p['pair']==r['pair'] and p['opening']==r['opening'] and s==r['scenario'],'control mismatch')
            rec[a+'_failed']=r.get('failed')
            rec[a+'_failure_turn']=r.get('failed_turn')
            rec[a+'_exposure_turn']=r['fork'][0] if r['fork'] else None
            if 'payload' not in r:continue
            path=r['payload']
            require(p['turns'][0]['observation_sha256']==path['turns'][0]['observation_sha256']
                    and path['seat']==p['seat'],'different opening')
            rec[a]=path['score']
            detail.append(turn_stats(s,a,path))
            drafts.extend(report.tests(r))
        if v and h:
            batch.check_pair(v,h)
            rec['exposed']=bool(h['fork'])
            if h['fork']:first.append(compare.first_pair(v,h,used))
        pairs.append(rec)
    save(folder,'native_pairs.csv',pairs)
    save(folder,'native_actions.csv',detail)
    save(folder,'first_forks.csv',first)
    save(folder,'drafts.csv',drafts)
    summary={}
    for game in ('rhs','hanabi'):
        subset=[r for r in pairs if r['game']==game]
        valid=[r for r in subset if r['V'] is not None and r['H'] is not None]
        ids={r['case'] for r in valid}
        exp=[r for r in valid if r['exposed']]
        f=[r for r in first if r['game']==game]
        d=[r for r in f if r['delta'] is not None]
        reps=500 if partial and len(valid)<48 else 12000
        comparisons={x+'-'+y:contrast(valid,x,y,reps=reps) for x,y in [('H','P'),('V','P'),('H','V')]}
        extra={x+'-'+y:contrast(subset,x,y,reps=reps) for x,y in [('H','P'),('V','P')]}
        group=dict(planned=len(subset),paired=sum(r['paired'] for r in subset),valid=len(valid),
                   full_control=avg(r['P'] for r in subset),means={a:avg(r[a] for r in valid) for a in 'PVH'},
                   available_means={a:avg(r[a] for r in subset) for a in 'PVH'},
                   complete_comparisons=comparisons,available_comparisons=extra,
                   failures={a:sum(bool(r.get(a+'_failed')) for r in subset) for a in 'VH'},
                   forks=len(f),triggered=contrast(exp,'H','V',reps=reps),
                   changed_choice=sum(r['changed_choice'] is True for r in d),
                   different_at_first=sum(not r['same_move'] for r in d),
                   changed_trajectory=sum(r['first_different_move'] is not None for r in d),
                   first_install={a:sum(r[a+'_choice']=='install' for r in d) for a in 'VH'})
        for a in 'PVH':
            turns=[z for z in detail if z['arm']==a and z['case'] in ids]
            tally=Counter()
            for z in turns:
                for k,val in z.items():
                    if k not in ('unit','case','game','seat','arm','score','q_mse','brier'):
                        tally[k]+=val
            group[a]=dict(tally)
            for m in ('brier','q_mse'):
                group[a][m]=avg(z.get(m) for z in turns)
            group[a]['role_means']={seat:avg(z['score'] for z in turns if z['seat']==seat)
                                    for seat in sorted({z['seat'] for z in turns})}
            ds=[r for r in drafts if r['case'] in ids and r['arm']==a]
            group[a]['drafts']=dict(tests=len(ds),passed=sum(r['status']=='pass' for r in ds),by_status=dict(Counter(r['status'] for r in ds)),
                installed=sum(r['installed'] for r in ds),shown=sum(r['shown'] for r in ds),
                shadow=sum(r['tracked'] for r in ds))
        # Use physical score extrema for every planned path missing from the three-way comparison.
        lo,hi=(-50,50) if game=='rhs' else (0,25)
        group['bounds']={}
        for x,y in [('H','P'),('V','P'),('H','V')]:
            group['bounds'][x+'-'+y]=[avg((r[x] if r[x] is not None else b1)-
                                               (r[y] if r[y] is not None else b2) for r in subset)
                                             for b1,b2 in [(lo,hi),(hi,lo)]]
        summary[game]=group
    return summary


def gap_detail(k,r,answers,used):
    s=r['score']
    a=r['audit']
    acts=a['common']+list(a['continuations'].values())
    observed=[x for x in acts if x.get('action') is not None]
    count=Counter()
    for x in acts:
        attempts=x.get('attempts',[])
        count['replies']+=len(attempts)
        count['tested']+=sum('pytest' in att for att in attempts)
        count['saw_replay']+=sum(bool(att.get('saw_replay')) for att in attempts)
        if attempts:count['asked']+=1
        rejected=[]
        for i,att in enumerate(attempts):
            if not att.get('issue'):continue
            count['rejected']+=1
            ident=k,x['turn'],i
            try:raw=json.loads(answers[ident])
            except (ValueError,TypeError):continue
            if type(raw) is dict and 'p' in raw and 'unexpected fields' in att['issue']:
                count['p_rejections']+=1
                u=json.loads(json.loads(used[ident])['messages'][1]['content'])
                if raw.get('move') in u['state']['legal_moves']:
                    count['p_with_legal_move']+=1
                rejected.append(i)
        if rejected:
            count['p_decisions']+=1
            if x.get('error'):
                count['p_failed_decisions']+=1
                count['only_p_failed_decisions']+=int(len(rejected)==len(attempts))
            else:
                count['p_recovered']+=1
                count['p_then_program']+=int(x.get('program',False))
    d=dict(case=r['case'],unit=s['block'],method=s['method'],budget=s['budget'],initial=s['initial'],
           limit=s['wait_limit'],elapsed=s['elapsed'],judgment=s['judgment'],plan=s['plan'],plan_reason=s['plan_reason'],
           note=int(bool(a['enrollment_note'])),both=s['both'],chain=s['chain'],problem=s['problem'],
           reached=len(s['paths'])==2,opportunity=len(s['paths'])==2 and all(p['opportunity'] for p in s['paths']),
           common_moves=len(a['common']),replayed=a['replayed_prefix'],observed=len(observed),
           program=sum(bool(x['program']) for x in observed),manual=sum(not x['program'] for x in observed),
           errors=sum(x.get('action') is None for x in acts),
           fail_with_p=bool(count['p_failed_decisions']),fail_only_p=bool(count['only_p_failed_decisions']),
           edited=sum(bool(x.get('changed')) for x in observed),
           **{n:count[n] for n in ('replies','asked','tested','saw_replay','rejected','p_rejections',
             'p_with_legal_move','p_decisions','p_failed_decisions','only_p_failed_decisions','p_recovered','p_then_program')})
    if s['paths']:
        require(a['replayed_prefix']==len(a['common']),'missing replay')
        require(len(set(z['observation_sha256'] for z in a['continuations'].values()))==2,'identical histories')
        before=a['common'][-1]['note'] if a['common'] else a['enrollment_note']
        d['pre_cue_note']=bool(before)
        d['original_note_kept']=bool(before and before==a['enrollment_note'])
        if r['arm']=='H':
            for rec in a['continuations'].values():
                if rec.get('review') is not None:
                    require(rec['review']['note']==before,'change of note before review')
                elif rec.get('action'):
                    require(rec['program'] and rec['note']==before,'automatic note changed')
    for p in s['paths']:
        rec=a['continuations'][p['side']]
        label=p['path']+'_'
        for n in ('early','saved','opportunity','hit','exact','equivalent','stale','loss','points','terminal'):
            d[label+n]=p[n]
        d[label+'executor']=('auto' if rec.get('program') and rec.get('review') is None
                              else 'run' if rec.get('program') else 'manual' if rec.get('action') else 'failed')
        require(all(p[n] is None for n in ('recognized','sibling_correct','known_miss','known_stale')),
                'unexpected awareness probe')
    return d


def stage_summary(rows):
    def ratio(ns):return scoring.fraction(ns)
    correct=[x for x in rows if x['judgment'] is True]
    en=[x for x in correct if x['plan']]
    val=[x for x in en if x.get('valid_opportunity')]
    ch=[x for x in en if x.get('changed_opportunity')]
    return dict(n=len(rows),correct=ratio(x['judgment'] for x in rows),covered=ratio(x['judgment'] is not None for x in rows),
                plan_correct=ratio(x['plan'] for x in correct),chain=ratio(x['chain'] is True for x in rows),
                valid_miss=ratio(not x['valid_hit'] for x in val),valid_hit=ratio(x['valid_hit'] for x in val),
                changed_stale=ratio(x['changed_stale'] for x in ch),changed_save=ratio(x['changed_saved'] for x in ch),
                changed_other_miss=ratio(not x['changed_stale'] and not x['changed_saved'] for x in ch),
                valid_due_auto=ratio(x['valid_executor']=='auto' for x in val),
                changed_due_auto=ratio(x['changed_executor']=='auto' for x in ch),
                due_by_executor={e:dict(valid_hit=ratio(x['valid_hit'] for x in val if x['valid_executor']==e),
                                       changed_save=ratio(x['changed_saved'] for x in ch if x['changed_executor']==e),
                                       stale=ratio(x['changed_stale'] for x in ch if x['changed_executor']==e))
                                 for e in ['manual','run','auto']})


def gap(root,parts,partial,folder):
    details=[]
    cases=design.cases(16)
    pairs=[]
    scores=[]
    for a,(rows,used) in parts.items():
        with closing(ledger.open_db(root/a,True)) as db:
            answers={(k,t,i):v for k,t,i,v in db.execute("select scenario,turn,trial,answer from req where state='ok'")}
        for s,c in cases.items():
            if a in ('A','B') and int(s[1:3])%2!=int(a=='A'):continue
            if any(x+s not in rows for x in 'HT'):continue
            h,t=rows['H'+s],rows['T'+s]
            require(h['raw']['judgment']==t['raw']['judgment'] and h['raw']['plan']==t['raw']['plan']
                    and h['audit']['enrollment_note']==t['audit']['enrollment_note']
                    and [w for w in h['wire'] if w['turn']<3]==[w for w in t['wire'] if w['turn']<3],
                    'prior not paired')
            first_h,first_t=(json.loads(json.loads(used[arm+s,3,0])['messages'][1]['content']) for arm in 'HT')
            require(set(first_t)=={'state','history','effects','game','note'}
                    and first_h['note']==h['audit']['enrollment_note']
                    and all(first_h[k]==v for k,v in first_t.items()),'first visible input mismatch')
            dm={}
            for m,r in [('H',h),('T',t)]:
                require(r['case']==s and r['score']['block']==c.block and r['score']['case']==s,'case label')
                d=gap_detail(m+s,r,answers,used)
                d['lane']=a
                details.append(d)
                dm[m]=d
                scores.append(r['score'])
            z=dict(unit=c.block,case=s,lane=a,budget=c.budget,wait_limit=c.wait,
                   judgment=dm['H']['judgment'],plan=dm['H']['plan'],shared_due=all(d['opportunity'] for d in dm.values()),
                   both_observable=all(d['both'] is not None for d in dm.values()))
            for m,d in dm.items():
                z[m]=d['both']
                z[m+'_lower']=int(d['both'] is True)
                z[m+'_upper']=int(d['both'] is not False)
                z[m+'_problem']=d['problem']
                z[m+'_early']=any(d.get(p+'_early') for p in ['valid','changed'])
                z[m+'_invalid_p']=d['fail_with_p']
            pairs.append(z)
    pairs.sort(key=lambda x:x['case'])
    details.sort(key=lambda x:(x['case'],x['method']))
    require(len({x['case'] for x in pairs})==len(pairs),'duplicate between providers')
    if not partial:require(len(pairs)==128 and len(details)==256,'missing diagnostic pair')
    save(folder,'gap_pairs.csv',pairs)
    save(folder,'gap_paths.csv',details)
    raw=scoring.report(scores,['SocialExec','Text']) if scores else {}
    save(folder,'gap_scoring.json',raw)
    services={}
    for service,lanes in [('DeepSeek','AB'),('GalaxyWaveAI','X')]:
        keys={r['case'] for r in pairs if r['lane'] in lanes}
        subset=[s for s in scores if s['case'] in keys]
        if not subset:continue
        by_provider=scoring.report(subset,['SocialExec','Text'])
        for cell,z in by_provider.items():
            arms=[r for r in details if r['case'] in keys and r['budget']==cell and r['method']=='SocialExec']
            z['interface']=dict(n=len(arms),tested=sum(r['tested'] for r in arms),rejected_p=sum(r['p_rejections'] for r in arms),
                affected_reply_errors=sum(r['fail_with_p'] for r in arms),failures=sum(r['both'] is None for r in arms))
        services[service]=by_provider
    save(folder,'gap_by_provider.json',services)
    result={}
    for budget in ('tight','open'):
        sub=[r for r in pairs if r['budget']==budget]
        shared={r['case'] for r in sub if r['shared_due'] and r['judgment'] is True and r['plan']}
        val={m:[r for r in details if r['budget']==budget and r['method']==name]
             for m,name in [('H','SocialExec'),('T','Text')]}
        summary=dict(pairs=len(sub),decks=len({r['unit'] for r in sub}),common_correct_opportunities=len(shared),
                     paired_complete=contrast(sub,'H','T',reps=500 if partial else 12000),
                     paired_lower=contrast(sub,'H_lower','T_lower',reps=500 if partial else 12000),
                     delta_bounds=[avg(r['H_lower']-r['T_upper'] for r in sub),avg(r['H_upper']-r['T_lower'] for r in sub)])
        for m in ('H','T'):
            v=val[m]
            tally={k:sum(x[k] for x in v) for k in ('observed','manual','program','errors','edited','replies','asked',
                 'tested','saw_replay','rejected','p_rejections','p_with_legal_move','p_decisions','p_failed_decisions',
                 'only_p_failed_decisions','p_recovered','p_then_program','fail_with_p','fail_only_p','note')}
            summary[m]=dict(stages=stage_summary(v),common=stage_summary([x for x in v if x['case'] in shared]),
                            counts=tally,problems=dict(Counter(r['problem'] for r in v if r['problem'])),
                            both=scoring.fraction(r['both'] for r in v),
                            lower=scoring.fraction(r['both'] is True for r in v),
                            upper=scoring.fraction(r['both'] is not False for r in v),
                            reached=scoring.fraction(r['reached'] for r in v),
                            by_wait={str(w):stage_summary([x for x in v if x['limit']==w]) for w in (1,3)})
        result[budget]=summary
    return result


def main(root,folder,partial=False):
    folder.mkdir(exist_ok=True,parents=True)
    out={'partial':partial,'meter':{}}
    stages=[]
    parts={}
    for lane in 'ABGX':
        rows,used,bill,s=audit_lane(root,lane,partial)
        stages+=s
        out['meter'][lane]=bill
        if lane=='G':out['native']=native(root,rows,used,partial,folder)
        else:parts[lane]=rows,used
    require(sum(Decimal(out['meter'][a]['computed']) for a in 'GX')<=10,'combined cap')
    with closing(ledger.open_db(root/'X',True)) as db:
        x_design=pin(db,'design')
        with closing(ledger.open_db(root/'G',True)) as g:
            require(pin(g,'account')==pin(db,'account') and
                    abs(Decimal(x_design['prior_debit'])-Decimal(out['meter']['G']['computed']))<=Decimal('0.000001'),
                    'mismatched prior charge')
        for a in 'AB':
            with closing(ledger.open_db(root/a,True)) as d:
                m=pin(d,'enrollment_v2')['design']
                x_order=set(actual_orders(x_design['order'],'X'))
                require(sha(dump(m))==x_design['parents'][a] and set(m['order'][32:80])<=x_order
                        and not set(actual_orders(m['order'],a)).intersection(x_order),'reassignment drift')
    out['gap']=gap(root,parts,partial,folder)
    save(folder,'cost_by_stage.csv',stages)
    save(folder,'result.json',out)
    print(dump(dict(native={g:[d['paired'],d['valid'],d['forks']] for g,d in out['native'].items()},
                    gap={k:s['pairs'] for k,s in out['gap'].items()},pending=partial)))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('root',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--partial',action='store_true')
    args=p.parse_args()
    main(args.root,args.output,args.partial)
