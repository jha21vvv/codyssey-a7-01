"""HWP 비교의 문항을 몇 개까지 뽑을 수 있는지와 문항 수마다 판정을 통과할 확률을 센다. 인자: 작업폴더
먼저 pool.py와 cross.py를 돌려 pool.json, cross.json을 만든다. 거의 같은 표 = 세 글자 조각의 80% 이상이 겹치는 표(교집합/합집합)."""
import sys,json,random; from math import comb,factorial as F; from statistics import median
S=sys.argv[1]; sys.stdout.reconfigure(encoding='utf-8'); L=lambda n:json.load(open(f'{S}/{n}.json',encoding='utf-8'))
P=L('pool')+L('cross'); FORM=('수집하는개인정보','제공받는자','신청자와의관계동의자','제출서류내용발급처금융정보')   # 동의서 서식
def groups(kinds):
    C=[]
    for k,d,_,t in P:
        if k not in kinds: continue
        g={t[i:i+3] for i in range(len(t)-2)}
        for h,ds,_ in C:
            if len(g&h)>=.8*len(g|h): ds.add(d); break
        else: C.append((g,{d},t))
    return C
K={}
for nm,ks in(('표 안의 표',('box','nest')),('쪽을 넘는 표',('cross',)),('그 밖의 표',('top',))):
    c=groups(ks); K[nm]=[ds for _,ds,t in c if not t.startswith(FORM)]
    print(nm,sum(p[0] in ks for p in P),'개 | 거의 같은 것끼리 묶으면',len(c),'| 동의서 서식을 빼면',len(K[nm]))
# 최종 공고로 빠질 수 있는 덩어리(함께 두어야 하는 공고는 한 덩어리). 13, 27(과 30)은 개발용이라 빠지지 않는다
G=['09','10','11','12','14','15','16','17','18','19','20 21 22 26','28 32','29','34','35','36','37','38 39']
def match(cl,cap):   # 묶음마다 한 문항, 공고마다 cap개까지일 때 가장 많이 뽑는 수
    use={}
    def go(i,seen):
        for k in((d,s) for d in sorted(cl[i]) for s in range(cap)):
            if k in seen: continue
            seen.add(k)
            if k not in use or go(use[k],seen): use[k]=i; return True
        return False
    return sum(go(i,set()) for i in range(len(cl)))
random.seed(1); print('최종 공고를 무작위로 300번 골라 뺀 뒤 (가장 적을 때, 아래 10%, 가운데)')
for nf in(4,5,6):
    R=[]
    while len(R)<300:
        g=G[:]; random.shuffle(g); f=[]
        for x in g:
            if len(f)+len(x.split())<=nf: f+=x.split()
        if len(f)<nf: continue
        a=[[s-set(f) for s in K[k] if s-set(f)] for k in('표 안의 표','쪽을 넘는 표')]
        R.append((len(a[0]),len(a[1]),match(a[0]+a[1],4),match(a[0]+a[1],5)))
    q=[(min(c),sorted(c)[30],median(c)) for c in zip(*R)]
    print(f'  LH {nf}개를 빼면: 표 안의 표 {q[0]}, 쪽을 넘는 표 {q[1]}, 둘을 함께 뽑으면 공고당 4문항 {q[2]}, 5문항 {q[3]}')
sig=lambda u,d:u>d and 2*sum(comb(u+d,i) for i in range(d+1))/2**(u+d)<.05
pw=lambda n,u,d:sum(F(n)/(F(i)*F(j)*F(n-i-j))*u**i*d**j*(1-u-d)**(n-i-j) for i in range(n+1) for j in range(n+1-i) if sig(i,j))
Q=((.1,0),(.15,0),(.2,0),(.25,0),(.2,.03),(.25,.03)); print('어려운 문항 수마다 양측 부호검정을 통과할 확률. 열은 (좋아질 확률, 나빠질 확률)'); print('     ',*Q)
for n in(30,40,50,60): print(f'  {n}',*[f'{pw(n,*x):.2f}'.rjust(9) for x in Q])
