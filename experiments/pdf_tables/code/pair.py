"""HWP 표의 줄마다 Camelot이 PDF에서 같은 줄을 냈는지 본다(정답 없이 두 원본을 맞댄다). 인자: 작업폴더 [자세히 볼 번호…]
줄은 병합을 푼 칸들의 글을 이어진 반복만 줄인 목록. 수치 줄 = 1,000 단위 금액이나 소수가 든 줄."""
import sys,json,re,glob,os,unicodedata,difflib
from collections import Counter
S=sys.argv[1]; K=os.environ.get('K','cam'); sys.stdout.reconfigure(encoding='utf-8')
N=lambda s:re.sub(r'[^0-9A-Za-z가-힣.,%~+\-]','',unicodedata.normalize('NFKC',re.sub('[\ue000-\uf8ff]','',s or '')))
def line(r):
    o=[]
    for x in map(N,r):
        if x and (not o or o[-1]!=x): o.append(x)
    return tuple(o)
num=re.compile(r'(?<![\d.])\d{1,3}(?:,\d{3})+(?!\d)|(?<![\d.])\d+\.\d{2,4}(?![\d.])')
val=re.compile(r'[~+\-]?(?:\d{1,3}(?:,\d{3})+|\d+\.\d{2,4})(?:원|천원|만원)?(?:이하)?')
D=json.load(open(S+'/hwp_tables.json',encoding='utf-8')); T=Counter(); miss={}
for d in sorted(D):
    f=f'{S}/{K}_{d}.json'
    if not os.path.exists(f): continue
    P=[line(r) for g in (g for k in json.load(open(f,encoding='utf-8')).values() for g in k) for r in g]
    Pc=Counter(P); full=Counter(''.join(p) for p in P); c=Counter()
    hl=[line(r) for g in D[d] for r in g]; pool=Counter(Pc)
    # 줄의 숫자 순서만 본 비교도 함께 센다
    seq=lambda l:tuple(v for x in l for v in num.findall(x)); Ps=Counter(filter(None,map(seq,P)))
    Q=[tuple(x.lstrip('+-') for x in p if x not in('+','-')) for p in Pc]   # +, - 만 든 칸은 HWP와 PDF의 칸 나누기가 달라 뺀다
    sub=lambda l:any(p[i:i+len(l)]==l for p in Q if len(p)>=len(l) for i in range(len(p)-len(l)+1))
    for l in hl:
        v=[x for x in l if val.fullmatch(x)]
        if len(l)<3 or len(v)<2: continue
        m=tuple(x.lstrip('+-') for x in l if x not in('+','-')); i=min(j for j,x in enumerate(m) if val.fullmatch(x))
        k='같음' if m in Q else '바깥 글이 붙음' if sub(m) else '줄 이름이 빠짐' if sub(m[1:]) or sub(m[i:]) else '그 밖'
        c['수치줄']+=1; c[k]+=1
        if k in('줄 이름이 빠짐','그 밖'): miss.setdefault(d,[]).append((l,k,max(P,key=lambda p:difflib.SequenceMatcher(None,p,l,False).ratio(),default=())))
    T+=c; print(d,dict(c))
print('합',dict(T))
for d in sys.argv[2:]:
    for l,s,b in miss.get(d,[]): print(d,s,'\n  HWP',[x[:40] for x in l],'\n  PDF',[x[:40] for x in b])
json.dump(miss,open(S+'/pair_miss.json','w',encoding='utf-8'),ensure_ascii=False)
