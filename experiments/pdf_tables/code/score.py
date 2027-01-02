"""값 / 연결(빈 병합 칸을 위·왼쪽에서 채운 뒤) / 채우기 전 연결 을 센다."""
import sys,json,glob,os
S=sys.argv[1]; sys.path.insert(0,S+'/code'); from checks import load,PAGES; from score_lib import n,check
sys.stdout.reconfigure(encoding='utf-8')
C=load(); T=[os.path.basename(f)[:-5] for f in sorted(glob.glob(S+'/out/*.json'))]; A={}
print('도구'.ljust(22),'값 연결 채우기전 | 초 |',' '.join(PAGES))
for t in T:
    R=json.load(open(f'{S}/out/{t}.json',encoding='utf-8'))
    G={p:[[[n(c) for c in r] for r in x] for x in R[p]['tables'] if x] for p in PAGES}
    f=[check(G[c[0]],c,True) for c in C]; w=[check(G[c[0]],c,False) for c in C]; A[t]=f
    per=[f"{sum(a==2 for a,c in zip(f,C) if c[0]==p)}/{sum(c[0]==p for c in C)}" for p in PAGES]
    print(t.ljust(22),sum(a>0 for a in f),sum(a==2 for a in f),sum(a==2 for a in w),'|',round(sum(R[p]['sec'] for p in PAGES),1),'|',' '.join(x.rjust(5) for x in per))
for t in sys.argv[2:]:
    print('##',t)
    for a,c in zip(A[t],C):
        if a<2: print('  ',['값없음','연결틀림'][a],c)
