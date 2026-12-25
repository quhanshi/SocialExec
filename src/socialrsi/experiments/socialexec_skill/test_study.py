"""No wallet, provider or Docker access. Exercise cost accounting and the controlled comparison."""
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from socialrsi.experiments.socialexec_loop import ledger, gateway, plan, prompt
if __package__:
    from . import protocol, study
else:
    import protocol, study


def sample():
    visible=dict(people=2,round=1,seat='hider',role='hider',round_no=1,max_rounds=50,cumulative_payoff=0)
    ans=dict(move={'action':0},p=.5)
    u=dict(game='rhs',state=visible,history=[],reasons=['start'],base=ans,active={**ans,'status':'base'},
           previous=None,note='',active_rule='base',previous_rule=None,hint={},stats={},
           audit=dict(active=None,previous=None,automatic=0,streak=0,recent=[]))
    return [dict(role='system',content=prompt.RULES['rhs']+'\n'+prompt.INSTRUCTION),
            dict(role='user',content=plan.dump(u))]


class Comparison(unittest.TestCase):
    def test_only_one_variable(self):
        msgs=sample()
        for a,b in [('A','B')]:
            m=protocol.augment(msgs,a,'rhs')
            n=protocol.augment(msgs,b,'rhs')
            self.assertEqual(m[1],n[1])
            self.assertEqual(m[0]['content'],n[0]['content'].replace('\n\n'+protocol.GUIDE,''))
        self.assertEqual(protocol.augment(msgs,'A','rhs'),msgs)
        with self.assertRaises(RuntimeError):
            list(protocol.items('probe'))
        for a in 'CD':
            with self.assertRaises(RuntimeError):
                protocol.augment(msgs,a,'rhs')

    def test_no_hidden_keys(self):
        for k in ('q_truth','environment_seed','future','seed','true_hand','opponent_goal','item_id'):
            msgs=sample()
            u=json.loads(msgs[1]['content'])
            u['state'][k]=1
            msgs[1]['content']=plan.dump(u)
            with self.assertRaises(RuntimeError):
                protocol.augment(msgs,'B','rhs')

    def test_bad_game(self):
        with self.assertRaises(RuntimeError):
            protocol.augment(sample(),'B','hanabi')

    def test_unrecognized_arm(self):
        with self.assertRaises(RuntimeError):
            protocol.augment(sample(),'E','rhs')

    def test_panel(self):
        for phase in ('game',):
            q=list(protocol.items(phase))
            self.assertEqual(len(q),72)
            for (a,j),(b,k) in zip(q[::2],q[1::2]):
                self.assertNotEqual(a,b)
                self.assertEqual(j.data.opening_sha256,k.data.opening_sha256)
                self.assertEqual(j.spec['split'],'screen')
                self.assertEqual(j.data.pair_key,k.data.pair_key)


class Accounting(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.db=ledger.open_db(self.root)
        self.addCleanup(self.db.close)
        old=ledger.CAP
        study.pin_limit()
        self.addCleanup(setattr,ledger,'CAP',old)
        for name,fn in [('safe_account',lambda:SimpleNamespace(api_key='unit-only')),
                        ('balance',lambda a:Decimal('100'))]:
            p=patch.object(ledger,name,fn)
            p.start()
            self.addCleanup(p.stop)
        p=patch.object(ledger.httpx,'Client')
        self.fake=p.start()
        self.addCleanup(p.stop)
        r={'model':plan.MODEL,'choices':[{'finish_reason':'stop','message':{'content':'{}'}}],
           'usage':{'prompt_tokens':100,'completion_tokens':5,'cost':.08}}
        self.fake.return_value.post.return_value=SimpleNamespace(status_code=200,content=plan.dump(r))
        self.meter=ledger.Meter(self.root,self.db,{'test':1})
        self.meter.delay=0

    def test_cap_including_resume(self):
        self.assertEqual(ledger.CAP,3*gateway.UNIT)
        for i in range(30):
            self.assertEqual(self.meter.ask('AD01' if i%2 else 'BD01',i+1,0,sample()),'{}')
        s=ledger.status(self.db)
        self.assertEqual(s['peak_guard'],3)
        self.assertEqual(s['protected'],3)
        with self.assertRaises(ledger.Halt):
            self.meter.ask('BD01',33,0,sample())
        m=ledger.Meter(self.root,self.db,{'test':1})
        with self.assertRaises(ledger.Halt):
            m.ask('AD01',33,0,sample())
        self.assertEqual(self.fake.return_value.post.call_count,30)

    def test_no_double_charge(self):
        for _ in range(3):
            self.assertEqual(self.meter.ask('AD01',1,0,sample()),'{}')
        self.assertEqual(self.fake.return_value.post.call_count,1)
        with self.assertRaises(RuntimeError):
            self.meter.ask('AD01',1,0,protocol.augment(sample(),'B','rhs'))
        with self.assertRaises(RuntimeError):
            ledger.Meter(self.root,self.db,{'test':2})

    def test_unverified_stops(self):
        self.fake.return_value.post.return_value=SimpleNamespace(status_code=200,content='{}')
        with self.assertRaises(ledger.Halt):
            self.meter.ask('AD01',1,0,sample())
        with self.assertRaises(ledger.Halt):
            ledger.Meter(self.root,self.db,{'test':1})
        self.assertEqual(ledger.status(self.db)['protected'],.10)

    def test_pause(self):
        (self.root/'PAUSE').touch()
        with self.assertRaises(ledger.Halt):
            self.meter.ask('AD01',1,0,sample())
        self.fake.return_value.post.assert_not_called()


if __name__=='__main__':
    unittest.main()
