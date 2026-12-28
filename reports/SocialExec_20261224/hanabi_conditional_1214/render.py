from offline import *
def build(folder,totals,extra,stages,rows):
    data=dict(scores={g:totals[g]for g in ('tight','open') if g in totals},extra=extra,stages=stages,
                rows=rows,n=len(rows)//2)
    assert len(data['scores'])==2
    template=(HERE/'viewer.html').read_text(encoding='utf8')
    assert template.count('__DATA__')==1
    out=template.replace('__DATA__',dump(data).replace('<',r'\u003c'))
    output_bytes(folder/'index.html',out.encode('utf8'))
if __name__=='__main__':
    from collect import snapshot
    import breakdown,evidence,inspection
    inputs,rs,ans,rec,cost=snapshot()
    t,ss,pp=compare(rs,ans,CACHE)
    extra,mix,details,cells=breakdown.build(ss,pp,rec)
    st,chain,cks=evidence.stages(ss,pp,rs,CACHE)
    au,ws=inspection.audit(ss,pp,rs,cks,rec,CACHE)
    build(HERE/sys.argv[1],t,extra,st,ws)
    print('rendered',len(ws),'windows')
