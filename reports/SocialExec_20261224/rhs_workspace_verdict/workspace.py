"""Transport public observations and literal strings only. All generated code stays in Docker."""
from support import *

def files():
    x=template().checkout('rhs')
    for n in ('monitor.py','seat.py','revise.py','track.py'):
        x[n]=(COMPONENT/n).read_bytes().replace(b'\r\n',b'\n')
    return x

def version(src):return None if src is None else sha(src) if src else 'base'

def resulting(active,previous,patch,record):
    method=record['result']
    new=patch if method=='install' else '' if method=='reset' else previous if method=='back' else active
    assert new is not None and version(new)==record['version']
    assert version(active if new!=active else previous)==record['backup']
    return new

class Guest:
    def __init__(self,arm):
        if arm not in ARMS:raise ValueError('arm')
        self.arm=arm
        self.session=python_session(IMAGE,threading.BoundedSemaphore(1),files=files())
        self.source='';self.backup=None
    def __enter__(self):
        try:
            assert self.run('import json,seat\nprint(json.dumps(seat.start('+repr(self.arm)+')))')==self.arm
            return self
        except BaseException:
            self.session.close()
            raise
    def __exit__(self,*args):self.session.close()
    def run(self,code):
        out=self.session.run_code(code,timeout_s=8)
        if not out.get('ok'):raise RuntimeError(str(out.get('stderr'))[-400:])
        return json.loads(out['stdout'])
    def send(self,fn,data):
        literal=repr(dump(data))
        return self.run(f"print(json.dumps(seat.{fn}(json.loads({literal})),allow_nan=False,separators=(',',':')))")
    def step(self,c):
        x=self.send('step',c)
        assert x['turn']==c['round'] and x['candidate'] in (0,1) and 0<=x['p1']<=1
        assert x['backup']==version(self.backup)
        assert x['version']==version(self.source) and (x['move'] is None)==(x['receipt'] is not None)
        assert x['move'] is None or x['move']==x['candidate']
        return x
    def preview(self,patch):
        x=self.send('preview',patch)
        resulting(self.source,self.backup,patch,x)
        return x
    def apply(self,patch):
        x=self.send('apply',patch)
        new=resulting(self.source,self.backup,patch,x)
        if new!=self.source:self.backup,self.source=self.source,new
        return x
