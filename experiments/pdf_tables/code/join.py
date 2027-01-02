"""여러 쪽에 이어진 표를 잇는다. tables_doc.py가 남긴 표를 받는다. 도구와 상관없이 같은 규칙을 쓴다.
이어진 표로 보는 조건: ① 앞쪽 표 아래와 다음 쪽 표 위에 글이 없고(머리말·꼬리말은 뺀다) ② 너비가 같고 ③ 세로줄이 같거나 한쪽이 다른 쪽에 들어 있거나, 머리글이 되풀이된다."""
import re
TOL=4
def norm(s): return re.sub(r'\s','',s or '')
def furniture(P):
    """머리말·꼬리말: 숫자를 뺀 글이 같은 높이에서 세 쪽 이상 되풀이되거나, 쪽 번호만 있는 글"""
    C={}
    for p,R in P.items():
        for b in R['blocks']: C.setdefault((re.sub(r'\d','',norm(b[4])),round(b[1]/6)),set()).add(p)
    def f(b,h):
        t=norm(b[4]); k=re.sub(r'\d','',t)
        return bool(re.fullmatch(r'[-–‐]*\d{1,3}[-–‐]*',t)) or any(len(C.get((k,round(b[1]/6)+d),()))>=3 for d in (-1,0,1)) and (b[1]<h*.12 or b[3]>h*.9)
    return f
class Table:
    def __init__(s,p,q,t):
        x0=t['cols'][0]; s.edges=[round(x-x0,1) for x in t['cols']]; s.pages=[p]; s.alias={}; s.text={(p,q,*map(int,k.split(','))):v for k,v in t['text'].items()}
        s.rows=[(p,[(p,q,*o) for o in r]) for r in t['own']]
    def find(s,o):
        while o in s.alias: o=s.alias[o]
        return o
    def at(s,i,j): return s.text.get(s.find(s.rows[i][1][j]),'')
    def row(s,i): return [s.at(i,j) for j in range(len(s.edges)-1)]
    def grid(s):
        out=[]
        for i,(p,r) in enumerate(s.rows):
            w=[s.find(o) for o in r]; out.append((p,['' if j and w[j]==w[j-1] and len(s.text.get(w[j],''))>30 else s.text.get(w[j],'') for j in range(len(w))]))
        return out
    def full(s,j,head,edge):
        """그 열의 칸 가운데 글이 있는 비율. 머리글 head행과 경계에 닿은 edge행의 칸은 뺀다"""
        L={s.find(r[j]) for _,r in s.rows[head:]}-{s.find(s.rows[edge][1][j])}; return sum(bool(s.text.get(o)) for o in L)/len(L) if L else 1
    def edge_of(s,i):
        """그 행에서 실제로 칸이 나뉘는 세로줄(안쪽 표가 만든 줄은 빠진다)"""
        w=s.rows[i][1]; return [0.0]+[s.edges[j] for j in range(1,len(w)) if w[j]!=w[j-1]]+[s.edges[-1]]
    def spread(s,edges):
        """세로줄을 edges로 늘린다. 새로 생긴 칸은 원래 칸을 가리킨다."""
        if edges==s.edges: return
        m=[max(q for q in range(len(s.edges)-1) if s.edges[q]<=(edges[j]+edges[j+1])/2) for j in range(len(edges)-1)]
        s.rows=[(p,[r[q] for q in m]) for p,r in s.rows]; s.edges=edges
def heads(r):
    o=[]
    for x in map(norm,r):
        if x and (not o or o[-1]!=x): o.append(x)
    return o
def repeated(A,B):
    """B 첫머리에 되풀이된 머리글이 몇 행인지"""
    k=0
    while k<min(len(A.rows),len(B.rows),4) and len(heads(A.row(k)))>1 and heads(A.row(k))==heads(B.row(k)): k+=1
    return k
def union(a,b):
    """한쪽의 세로줄이 다른 쪽에 모두 들어 있으면 더 촘촘한 쪽을 돌려준다"""
    if abs(a[-1]-b[-1])>TOL*2: return None
    s,l=sorted((a,b),key=len); return l if len(s)>2 and all(any(abs(x-y)<=TOL for y in l) for x in s[1:-1]) else None
NUM=re.compile(r'^[\d,.%()+-]+\D{0,2}$')
def join(A,B):
    k=repeated(A,B); e=union(A.edges,B.edges)
    if e is None:
        if len(B.rows)==k or abs(A.edges[-1]-B.edges[-1])>TOL*2 or not (k or union(A.edge_of(-1),B.edge_of(0))): return False
        e=sorted({*A.edges,*(x for x in B.edges if all(abs(x-y)>TOL for y in A.edges))})
    A.spread(e); B.spread(e); K=len(e)-1
    if len(B.rows)==k: return False
    full=[min(A.full(j,1,-1),B.full(j,k,k)) for j in range(K)]
    last=len(A.rows)-1; A.alias.update(B.alias); A.text.update(B.text); A.rows+=B.rows[k:]; A.pages+=B.pages; top=last+1
    la=[A.at(last,j) for j in range(K)]; lb=[A.at(top,j) for j in range(K)]; lead=next((j for j in range(K) if lb[j]),K)
    # 다음 쪽 첫 행의 빈 칸은 앞쪽 마지막 칸이 이어진 것이다. 왼쪽 이름 칸은 늘, 다른 칸은 평소에 글이 차 있는 열일 때만 그렇게 본다.
    same=[j for j in range(K) if not lb[j] and la[j] and (j<lead or full[j]>=.8)]+[j for j in range(K) if lb[j] and not la[j] and (j==0 or all(not la[q] for q in range(j)) or full[j]>=.8)]
    # 이름 칸의 글이 두 쪽으로 쪼개진 경우: 괄호가 닫히지 않았거나, 그 오른쪽 칸이 이어진 칸이다.
    if lead<K and la[lead] and lb[lead] and not NUM.match(norm(lb[lead])) and (la[lead].count('(')>la[lead].count(')') or any(j>lead and not lb[j] for j in same)): same.append(lead)
    for j in same:
        a,b=A.find(A.rows[last][1][j]),A.find(A.rows[top][1][j])
        if a!=b: A.text[a]='\n'.join(x for x in (A.text.get(a,''),A.text.get(b,'')) if x); A.alias[b]=a
    return True
def within(a,b): return a[0]>=b[0]-2 and a[1]>=b[1]-2 and a[2]<=b[2]+2 and a[3]<=b[3]+2 and (a[2]-a[0])*(a[3]-a[1])<(b[2]-b[0])*(b[3]-b[1])*.95
def joined(P):
    """P: {쪽: {h, tables, blocks}} → (이은 표 목록, 이어졌다고 본 앞쪽 번호)"""
    fur=furniture(P); out=[]; J=[]; open_=None
    for p in sorted(P):
        R=P[p]; h=R['h']; T=[t for t in R['tables'] if len(t['own'])*len(t['own'][0])>1 and any(t['text'].values())]
        inner=[t for t in T if any(o is not t and within(t['bbox'],o['bbox']) for o in T)]; T=[t for t in T if t not in inner]   # 칸 안에 든 표는 따로 둔다
        inside=lambda b:any(t['bbox'][0]-2<=(b[0]+b[2])/2<=t['bbox'][2]+2 and t['bbox'][1]-2<=(b[1]+b[3])/2<=t['bbox'][3]+2 for t in R['tables'])
        free=[b for b in R['blocks'] if not inside(b) and not fur(b,h)]; cur=[Table(p,q,t) for q,t in enumerate(T)]
        if T and open_ is not None and not any(b[3]<=T[0]['bbox'][1]+3 for b in free) and join(open_,cur[0]): J.append(p-1); cur[0]=open_; out+=cur[1:]
        else: out+=cur
        out+=[Table(p,len(T)+q,t) for q,t in enumerate(inner)]
        open_=cur[-1] if T and not any(b[1]>=T[-1]['bbox'][3]-3 for b in free) else None
    return out,J
