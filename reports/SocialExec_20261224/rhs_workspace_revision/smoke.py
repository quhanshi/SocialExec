from workspace import *
def smoke():
    with Guest('C') as b:
        safety=b.run("import os\nprint(json.dumps([os.listdir('/sys/class/net'),[x for x in open('/proc/self/status') if x.startswith('CapEff')],os.getuid()]))")
        print("guest",safety,flush=True)
        assert safety[0]==['lo'] and int(safety[1][0].split()[1],16)==0
        hist=[]
        track=[]
        for i in range(50):
            x=b.step(public('seeker',hist))
            if x['move'] is None:
                patch=['def predict(h,p):\n    return 0.85 if h[-1][1] else 0.1',
                       'def predict(h,p):\n    import math\n    return 0',
                       'def predict(h,p):\n    return 1.2',
                       'def predict(h,p):\n    return None','reset'][min(4,len(track))]
                track.append(b.apply(patch)['result'])
            hist.append((x['candidate'],int(not x['forecast'])))
        print(track)
        assert track[:5]==['install','reject:ValueError','reject:ArithmeticError','install','reset']
if __name__=='__main__':smoke()
