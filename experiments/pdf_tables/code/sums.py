"""채점에 쓰지 않은 쪽까지: 계약금+잔금=계, 전용+공용+기타=합계 가 맞는 행을 센다."""
import sys,re; S,n,a,b=sys.argv[1:5]; sys.path.insert(0,S+'/code'); sys.stdout.reconfigure(encoding='utf-8')
import camelot,pdfplumber,pymupdf; from to_md import grid
f=f'{S}/pdf/{n}.pdf'; num=lambda s: float(s.replace(',','')) if re.fullmatch(r'[\d,]+(\.\d+)?',(s or '').strip()) else None
def ck(g):
    ok=bad=0; ex=[]
    for r in g:
        v=[num(x) for x in r]
        M=[i for i,x in enumerate(r) if x and re.fullmatch(r'\d{1,3}(,\d{3})+',x.strip())]
        A=[i for i,x in enumerate(r) if x and re.fullmatch(r'\d+\.\d\d',x.strip())]
        t=[]
        if len(M)>=3: t.append(abs(v[M[0]]-v[M[1]]-v[M[2]])<=1)
        if len(A)==4: t.append(abs(sum(v[i] for i in A[:3])-v[A[3]])<.03)
        if t: ok+=all(t); bad+=not all(t); ex+= [r] if not all(t) else []
    return ok,bad,ex
for p in range(int(a),int(b)+1):
    gs=[grid(t) for t in camelot.read_pdf(f,pages=str(p),flavor='lattice',split_text=True)]
    mu=[t.extract() for t in pymupdf.open(f)[p-1].find_tables().tables]
    c=[ck(g) for g in gs]; m=[ck(g) for g in mu]
    print(n,p,'camelot 맞음/틀림',sum(x[0] for x in c),sum(x[1] for x in c),'| pymupdf',sum(x[0] for x in m),sum(x[1] for x in m),[e for x in c for e in x[2]][:2])
