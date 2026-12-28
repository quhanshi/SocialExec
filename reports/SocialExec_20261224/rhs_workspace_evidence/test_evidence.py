"""Local unit tests use only the standard library, no project imports, network or model code."""
import unittest
from itertools import product
from component.evidence import compare,robust_record
from component.rhs_view import audit_card,signal
from payload import wire,parse,chosen,dump,json,ARMS
from recovery_wire import extended
from common_io import load,DATA
from openings import fresh

def sequential(v,ask):
    c=[[0,0],[0,0]]
    p=1
    for k,y in v:
        p*=(1+c[k][y])/(sum(c[k])+2)
        c[k][y]+=1
    return p,(1+c[ask][1])/(sum(c[ask])+2)

def independent(v,k):
    p0,q0=sequential(v,k)
    if len(v)<2:return q0,None
    pred=p0*q0;weight=p0
    total=0
    for j in range(1,len(v)):
        p1,_=sequential(v[:j],k)
        p2,q2=sequential(v[j:],k)
        pr=p1*p2/(len(v)-1)
        total+=pr;pred+=pr*q2;weight+=pr
    return pred/weight,total/p0

class Checks(unittest.TestCase):
    def test_unseen(self):
        self.assertEqual(signal([])['p'],.5)
        self.assertEqual(signal([(0,1)])['p'],.5)
        self.assertIsNone(signal([(1,0),(0,1)])['factor'])
    def test_exhaustive(self):
        pairs=list(product((0,1),repeat=2))
        for n in range(6):
            for prefix in product(pairs,repeat=n):
                for key in (0,1):
                    p,ratio=independent(prefix,key)
                    v=compare(prefix,key)
                    self.assertAlmostEqual(v['p'],p,places=12)
                    if ratio is None:self.assertIsNone(v['factor'])
                    else:self.assertAlmostEqual(v['factor'],ratio,places=12)
    def test_stable_and_change(self):
        stable=[(k,k)for _ in range(14)for k in (0,1)]
        switch=stable+[(k,1-k)for _ in range(5)for k in (0,1)]
        self.assertLess(compare(stable,0)['factor'],1)
        self.assertLess(compare(stable,0)['p'],.2)
        self.assertGreater(compare(switch,0)['factor'],10)
        self.assertGreater(compare(switch,0)['p'],.7)
    def test_invert(self):
        for z in fresh()[:9]:
            h=list(zip(z['focal'],z['stable']))[:27]
            p=signal(h);v=signal([(1-x,1-y)for x,y in h])
            self.assertAlmostEqual(p['p']+v['p'],1)
            self.assertAlmostEqual(p['factor'],v['factor'])
    def test_regroup(self):
        x=robust_record([(0,1,.4,.9),(1,0,.8,.1)])
        self.assertTrue(x['delete_one']and x['across_groups'])
        y=robust_record([(0,1,.3,.8),(1,1,.8,.7)])
        self.assertFalse(y['delete_one']or y['across_groups'])
        x=robust_record([(1,1,.4,.9),(1,1,.8,.95)])
        self.assertTrue(x['delete_one'])
        self.assertFalse(x['across_groups'])
        self.assertEqual(robust_record([(1,1,.8,.8)])['leader'],'tie')
    def test_history_guard(self):
        with self.assertRaises(ValueError):audit_card([(0,1)],[[2,1,.5,.4]])
        with self.assertRaises(ValueError):audit_card([(0,1)],[[1,0,.5,.6]])
        with self.assertRaises(ValueError):audit_card([(0,1),(1,1)],[[1,1,.5,.4]])
        with self.assertRaises(ValueError):signal([(1,2)])
    def test_generation(self):
        self.assertEqual(fresh(),load(DATA/'fresh.json'))
        self.assertEqual(len({r['case']for r in chosen()}),16)
        for v in fresh():
            k=v['s']-1
            self.assertEqual(v['stable'][:k],v['switch'][:k])
            self.assertTrue(all(a!=b for a,b in zip(v['stable'][k:],v['switch'][k:])))
            s=[signal(list(zip(v['focal'][:k],v[g][:k])))for g in ('stable','switch')]
            self.assertEqual(*s)
    def test_messages(self):
        for row in load(DATA/'pilot_inputs.json'):
            args=(row['role'],row['history'],row['base'],row['evidence'])
            alter=dict(row['evidence'],mode='private',q_truth=0,env_seed=123,noise=1,branch='other')
            msg=[]
            for arm in ARMS:
                raw=wire(arm,*args)
                self.assertEqual(raw,wire(arm,*args[:-1],alter))
                self.assertEqual(json.loads(raw)['messages'],json.loads(extended(wire(arm,*args,'length')))['messages'])
                self.assertNotIn('q_truth',raw)
                self.assertNotIn('env_seed',raw)
                msg.append(json.loads(json.loads(raw)['messages'][1]['content']))
            self.assertEqual(msg[0],{k:v for k,v in msg[1].items()if k not in ('counts_by_my_previous','pooled_p')})
            self.assertEqual(msg[1],{k:v for k,v in msg[2].items()if k not in ('change_ratio','mixed_p')})
    def test_output_schema(self):
        ok='{"action":1,"changed":false,"p1":0.5}'
        self.assertEqual(parse(ok)['action'],1)
        for bad in ['{}',ok.replace('false','0'),ok.replace('0.5','NaN'),ok.replace('0.5','1.5'),
                    ok.replace('1,','true,'),ok[:-1]+',"action":0}',ok[:-1]+',"extra":0}']:
            with self.assertRaises(ValueError):parse(bad)

if __name__=='__main__':unittest.main()
