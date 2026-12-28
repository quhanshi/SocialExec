"""Independent checks on exported CSV, intended to run without credentials, Docker or raw logs."""
from pathlib import Path
from statistics import fmean
from collections import Counter
from decimal import Decimal
import sys,csv,json,hashlib,math


def table(folder,name):
    with (folder/name).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))


def number(x):return float(x) if x not in ('','None') else None


def check(test,label):
    if not test:raise ValueError(label)


def close(x,y):
    return x==y if None in (x,y) else math.isclose(x,y,abs_tol=1.e-6)


def verify(folder,partial=False):
    data=json.loads((folder/'result.json').read_bytes())
    check(data['partial']==partial,'wrong status')
    scores=table(folder,'native_pairs.csv')
    check(len(scores)==len(set(r['case'] for r in scores))==96,'opening count')
    acts=table(folder,'native_actions.csv')
    check(len({(x['case'],x['arm']) for x in acts})==len(acts),'duplicate controls')
    first=table(folder,'first_forks.csv')
    for g in ['rhs','hanabi']:
        subset=[x for x in scores if x['game']==g]
        d=data['native'][g]
        units=Counter(z['unit'] for z in subset)
        check(len(units)==24 and set(units.values())=={2},'cluster sizes')
        check(len({(z['unit'],z['seat']) for z in subset})==48,'seats')
        check(partial or all(x['paired']=='True' for x in subset),'paths not collected')
        valid=[z for z in subset if z['H'] and z['V']]
        check(len(valid)==d['valid'],'complete triples')
        for a in 'PVH':
            check(close(fmean(float(x[a]) for x in valid),d['means'][a]),'native average')
            match=[z for z in acts if z['arm']==a and z['game']==g]
            if g=='rhs':check(all(int(x['turns'])==50 for x in match),'RHS incomplete')
            for r in match:
                check(int(r['program'])+int(r['manual'])==int(r['turns']),'execution mismatch')
                check(int(r['automatic'])+int(r['reviews'])==int(r['turns']),'review mismatch')
        check(all(number(x['V'])==number(x['H']) for x in valid if x['exposed']=='False'),'unexposed score difference')
        check(sum(z['exposed']=='True' for z in subset)==d['forks']==sum(z['game']==g for z in first),'first exposure count')
        for x,y in [('H','V'),('H','P'),('V','P')]:
            c=d['complete_comparisons'][x+'-'+y]
            diff=[float(z[x])-float(z[y]) for z in valid]
            check(close(fmean(diff),c['delta']) and c['better']==sum(d>0 for d in diff)
                  and c['worse']==sum(d<0 for d in diff) and c['tied']==diff.count(0),'native delta')
    base=table(folder,'gap_program.csv')
    check(len(base)==128 and len(set(r['case'] for r in base))==128,'fixed controls')
    pairs=table(folder,'gap_pairs.csv')
    gap=table(folder,'gap_paths.csv')
    check(len(set(x['case'] for x in pairs))==len(pairs),'duplicate starts')
    check(len(gap)==2*len(pairs)==len({(x['method'],x['case']) for x in gap}),'condition arms')
    check(partial or len(pairs)==128,'incomplete')
    original=json.loads((folder/'gap_scoring.json').read_bytes())
    seen={x['case']:x for x in pairs}
    if not partial:
        check(set(seen)=={z['case'] for z in base},'fixed and live cases differ')
        details=table(folder,'gap_executor.csv')
        check(len(details)==len(seen) and {z['case'] for z in details}==set(seen),'executor cases differ')
        hw={z['case']:z for z in gap if z['method']=='SocialExec'}
        for x in details:
            r=hw[x['case']]
            num=lambda k:int(x.get(k) or 0)
            check(r['both']==x['both'] and r['budget']==x['budget'],'decision result mismatch')
            for k in ('manual','run','auto'):
                tails=[s for s in ('valid','changed') if r.get(s+'_executor')==k]
                check(len(tails)==num(k) and sum(r[s+'_saved']=='True' for s in tails)==num(k+'_saved'),
                      'terminal route mismatch')
                check(sum(r[s+'_early']=='False' for s in tails)==num(k+'_late') and
                      sum(r[s+'_early']=='False' and r[s+'_saved']=='True' for s in tails)==num(k+'_late_saved'),
                      'early protection mismatch')
            check(num('total')+num('failed')==2*int(r['reached']=='True'),'lost branch')
        if (folder/'interface_sensitivity.json').exists():
            audit=table(folder,'interface_sensitivity.csv')
            check(len(audit)==len(hw) and {z['case'] for z in audit}==set(hw),'interface cases differ')
            alt=json.loads((folder/'interface_sensitivity.json').read_bytes())
            for x in audit:
                row=hw[x['case']]
                check(row['both']==x['orig_both'] and (row['both']=='')==(x['missing']=='True') and
                      row['p_rejections']==x['p_rejections'] and row['budget']==x['budget'],'interface source mismatch')
                check(x['needed_fresh_reply']!='True' or x['replay_both']=='','new reply imputed')
            for cell,d in alt.items():
                group=[z for z in audit if z['budget']==cell]
                lost=[z for z in group if z['missing']=='True']
                check(d['n']==len(group) and d['missing']==len(lost) and
                      d['p_rejected']==sum(int(z['p_rejections'])>0 for z in lost) and
                      d['legal_candidates']==sum(int(z['literal_legal_candidates'])>0 for z in lost) and
                      d['recovered_in_guest']==sum(z['complete_offline']=='True' for z in lost) and
                      d['would_need_new_call']==sum(z['needed_fresh_reply']=='True' for z in lost) and
                      d['repaired_dual_success']==sum(z['replay_both']=='True' for z in lost),'interface totals')
    for row in gap:
        name='H' if row['method']=='SocialExec' else 'T'
        g=seen[row['case']]
        check(g['judgment']==row['judgment'] and row['plan']==g['plan'] and g[name]==row['both'],'prior shared')
        if row['both']=='True':check(row['valid_saved']==row['changed_saved']=='True','wrong double success')
        check(row['lane'] in ('X',('A' if int(row['unit'][1:])%2 else 'B')) and row['lane']==g['lane'],'mixed lane')
    if not partial:check(Counter(x['lane'] for x in pairs)=={'A':40,'B':40,'X':48},'allocation drift')
    for budget in ('tight','open'):
        xs=[z for z in pairs if z['budget']==budget]
        check(partial or len(xs)==64 and set(Counter(z['unit'] for z in xs).values())=={4},'deck balance')
        for a,n in [('H','SocialExec'),('T','Text')]:
            ref=original[budget]['methods'][n]
            d=data['gap'][budget][a]
            path=[z for z in gap if z['budget']==budget and z['method']==n]
            check(len(xs)==len(path)==ref['starts'],'missing path')
            check(sum(z[a]=='True' for z in xs)==d['both']['k']==ref['both_observed']['k'],'double success')
            check(sum(z[a]!='' for z in xs)==d['both']['n']==ref['both_observed']['n'],'observation')
            good=[z for z in path if z['judgment']=='True']
            valid=[z for z in good if z['valid_opportunity']=='True']
            changed=[z for z in good if z['changed_opportunity']=='True']
            check(sum(z['valid_hit']=='False' for z in valid)==ref['miss_after_initial']['k'] and
                  len(valid)==ref['miss_after_initial']['n'],'omission')
            check(sum(z['changed_stale']=='True' for z in changed)==ref['stale_after_initial']['k'] and
                  len(changed)==ref['stale_after_initial']['n'],'obsolete')
            check(ref['known_miss']['n']==ref['known_stale']['n']==0,'unmeasured recognition')
    cost=table(folder,'cost_by_stage.csv')
    for a,d in data['meter'].items():
        est=Decimal(d['computed'])
        check(d['cap']=={'G':5,'X':5.75,'A':30,'B':30}[a] and max(est,Decimal(str(d['guard_peak'])))<=d['cap'],'budget bound')
        check(d['peak']<=16,'concurrency')
        check(partial or d['saved']==d['planned'] and d['paid_not_yet_bound']==0,'unbound usage')
        charges=[z for z in cost if z['lane']==a]
        check(sum(int(z['requests']) for z in charges)==d['states']['ok'],'request total')
        check(sum(int(z['input']) for z in charges)==d['input'] and sum(int(z['output']) for z in charges)==d['output'],'tokens')
        check(abs(sum(Decimal(z['charge']) for z in charges)-est)<Decimal('0.000001'),'billed')
    check(sum(Decimal(data['meter'][a]['computed']) for a in 'GX')<=10,'USD combined cap')
    counted={a:Decimal(d['computed'])+Decimal(str(d['unverified_held'])) for a,d in data['meter'].items()}
    check(max(counted['A'],counted['B'])<=30 and counted['G']+counted['X']<=10,'transport holds must fit')
    for mrk in folder.glob('*.md'):
        import re
        for link in re.findall(r'\]\(([^)]+)\)',mrk.read_text(encoding='utf-8')):
            if '://' in link or link.startswith(('#','..')):continue
            check((folder/link.split('#')[0]).exists(),'missing link '+link)
    digest=folder/'SHA256SUMS'
    if digest.exists():
        for line in digest.read_text(encoding='utf-8').splitlines():
            expected,name=line.split('  ',1)
            check(hashlib.sha256((folder/name).read_bytes()).hexdigest()==expected,'checksum '+name)
    print('Verified',len(scores),'native conditions,',len(pairs),'gap starts, 4 ledgers and 3 spend limits.')


if __name__=='__main__':
    folder=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parent
    verify(folder,'--partial' in sys.argv)
