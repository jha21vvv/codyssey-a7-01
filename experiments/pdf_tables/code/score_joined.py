"""이어진 표 채점: 이어진 곳을 맞혔는지, 이어진 쪽의 값이 맞는 이름·열 이름에 붙었는지, 합계가 맞는지. 인자: 작업폴더 [자세히 볼 도구]"""
import sys,json,glob,re; sys.stdout.reconfigure(encoding='utf-8'); S=sys.argv[1]
import checks_joined as Q; from join import joined,Table
from score_lib import n,check
C=Q.load(); N=sorted(Q.JOIN)
def total(T,page,h,gu):
    best=None
    for t in T:
        if t.pages[0]!=page: continue
        G=t.grid(); K=len(G[0][1])
        for j in range(K):
            r0=next((i for i in range(min(4,len(G))) if n(h) in n(G[i][1][j])),None)
            if r0 is None: continue
            s=0; seen=set()
            for i in range(r0+1,len(G)):
                o=t.find(t.rows[i][1][j]); x=n(G[i][1][j]); L=[n(z) for z in G[i][1][:j]]
                if o in seen or not any(L) or any(z=='계' or '합계' in z for z in L) or (gu and gu not in L[0]): continue
                seen.add(o); m=re.fullmatch(r'([\d,]+)호?',x); s+=int(m[1].replace(',','')) if m else 0
            best=s if best is None or abs(s)>abs(best) else best
    return best
for tool in ('camelot+pymupdf','camelot','pymupdf','pdfplumber-edge','pdfplumber'):
    ok=miss=wrong=0; bad=[]; before=after=0; sums=[]; sec=pages=0; D={}
    for a in N:
        P={}
        for f in sorted(glob.glob(f'{S}/td/{tool}_{a}_*.json')): P.update({int(k):v for k,v in json.load(open(f,encoding='utf-8')).items()})
        sec+=sum(r['sec'] for r in P.values()); pages+=len(P)
        single={p:[Table(p,q,t) for q,t in enumerate(R['tables'])] for p,R in P.items()}
        T,J=joined(P); D[a]=T; j=set(J)-set(Q.BOX.get(a,[])); w=set(Q.JOIN[a]); ok+=len(j&w); miss+=len(w-j); wrong+=len(j-w); bad+=[f'{a} 놓침 {sorted(w-j)} 잘못 {sorted(j-w)}'] if w^j else []
        for c in (c for c in C if c[0][:2]==a):
            p=int(c[0][3:]); G1=[[list(map(n,r)) for _,r in t.grid()] for t in single[p]]
            G2=[([list(map(n,r)) for _,r in t.grid()],[i for i,(q,_) in enumerate(t.rows) if q==p]) for t in T if p in t.pages]
            x=max([check([g],c,False) for g in G1] or [0]); y=max([check([g],c,False,rows=r) for g,r in G2] or [0]); before+=x==2; after+=y==2
            if y<2 and tool in sys.argv[2:]: bad.append(f'  {["값없음","연결틀림"][y]} {c}')
    for a,p,h,gu,v in Q.SUMS: sums.append(f'{total(D[a],p,h,gu)}/{v}')
    print(tool.ljust(16),f'이은 곳 {ok}/{ok+miss} 잘못 {wrong} | 값 잇기 전 {before} 이은 뒤 {after}/{len(C)} | 합계 {" ".join(sums)} | 쪽당 {sec/pages:.2f}초')
    for b in bad: print('   ',b)
