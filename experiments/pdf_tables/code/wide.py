"""나머지 45개 공고: 계약금·잔금이 있는 쪽을 공고마다 2쪽까지 읽어 금액·면적 검산."""
import sys,glob,os,re; S,k,m=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]); sys.path.insert(0,S+'/code'); sys.stdout.reconfigure(encoding='utf-8')
src=open(S+'/code/sums.py',encoding='utf-8').read()
import camelot,pymupdf; from to_md import grid
num=lambda s: float(s.replace(',','')) if re.fullmatch(r'[\d,]+(\.\d+)?',(s or '').strip()) else None
exec(src[src.index('def ck'):src.index('for p in range')])
fs=[f for f in sorted(glob.glob(S+'/all/*.pdf')) if os.path.basename(f)[:2] not in('08','13','25','27','45')][k::m]
for f in fs:
    d=pymupdf.open(f); ps=[]
    for i,p in enumerate(d):
        t=re.sub(r'\s','',p.get_text())
        if '계약금' in t and '잔금' in t and len(re.findall(r'\d{1,3},\d{3}',t))>12: ps.append(i+1)
    for p in ps[:2]:
        c=[ck(grid(t)) for t in camelot.read_pdf(f,pages=str(p),flavor='lattice',split_text=True)]; u=[ck(t.extract()) for t in d[p-1].find_tables().tables]
        z=lambda x:(sum(a[0] for a in x),sum(a[1] for a in x))
        print(os.path.basename(f)[:2],p,'camelot',*z(c),'pymupdf',*z(u),[e for a in c for e in a[2]][:1],flush=True)
    if not ps: print(os.path.basename(f)[:2],'해당 쪽 없음')
