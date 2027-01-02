"""채점 함수. 글을 고르게 다듬는 n, 값이 맞는 이름에 붙었는지 보는 check"""
import re,unicodedata
def n(x):
    if x is None: return ''
    x=re.sub(r'<br\s*/?>|\*\*|`|&nbsp;|~~|</?u>|\\','',str(x)); x=x.replace('&amp;','&').replace('&lt;','<').replace('&gt;','>')
    x=re.sub(r'[·∙‧•・･]','·',x); x=re.sub(r'[–—−‐‑－]','-',x)
    x=unicodedata.normalize('NFC',x); return re.sub(r'[\s\x00-\x1f]','',x)
def has(k,t):
    a=r'(?<![\d,])(?<!\d\.)' if k[0].isdigit() else ''; b=r'(?![\d])' if k[-1].isdigit() else ''
    return re.search(a+re.escape(k)+b,t) is not None
def check(G,c,fill,rows=None):
    p,v,hs,ks=c; sub=v[0]=='~'; v=n(v.lstrip('~')); ks=[n(k) for k in ks]; best=0
    for g in G:
        w=max(map(len,g)); g=[r+['']*(w-len(r)) for r in g]
        for r,row in enumerate(g):
            if rows is not None and r not in rows: continue
            for j,t in enumerate(row):
                if not (has(v,t) if sub else t==v): continue
                best=max(best,1)
                ok=True
                for i,h in enumerate(hs):
                    f=False
                    for q in range(r):
                        x=g[q][j]
                        if not x and fill and i: x=next((g[q][z] for z in range(j,-1,-1) if g[q][z]),'')
                        if h in x and not has(v,x): f=True;break
                    ok&=f
                for k in ks:
                    f=False
                    for z in range(j):
                        x=row[z]
                        if not x and fill: x=next((g[q][z] for q in range(r,-1,-1) if g[q][z]),'')
                        if has(k,x) if k!='1순위' else k in x: f=True;break
                    ok&=f
                if ok: return 2
    return best
