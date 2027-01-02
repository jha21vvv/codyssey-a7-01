"""Camelot이 못 찾은 표만 PyMuPDF로 채운다. 인자: 작업폴더 번호들. td/camelot+pymupdf_*.json 을 만든다.
Camelot(lattice)은 줄이 만나는 점이 4개 이하인 표를 버려서, 옆선 없이 세로줄이 하나뿐인 2열짜리 작은 표를 놓친다."""
import sys,json,glob; from join import norm
def cover(a,b):
    w=min(a[2],b[2])-max(a[0],b[0]); h=min(a[3],b[3])-max(a[1],b[1]); return max(w,0)*max(h,0)/max((a[2]-a[0])*(a[3]-a[1]),1)
def real(t): return len(t['own'])>1 and len(t['own'][0])>1 and sum(bool(norm(v)) for v in t['text'].values())>=4
def add(C,M):
    """C에 없는 자리의 M 표를 더한다. 더한 표를 돌려준다."""
    new=[t for t in M['tables'] if real(t) and all(cover(t['bbox'],c['bbox'])<.2 and cover(c['bbox'],t['bbox'])<.2 for c in C['tables'])]
    C['tables']=sorted(C['tables']+new,key=lambda t:(t['bbox'][1],t['bbox'][0])); C['sec']=round(C['sec']+M['sec'],3); return new
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8'); S=sys.argv[1]
    for n in sys.argv[2:]:
        g=lambda t:{int(k):v for f in glob.glob(f'{S}/td/{t}_{n}_*.json') for k,v in json.load(open(f,encoding='utf-8')).items()}
        C,M=g('camelot'),g('pymupdf'); L=[(p,t) for p in sorted(C) for t in add(C[p],M[p])]
        json.dump(C,open(f'{S}/td/camelot+pymupdf_{n}_01.json','w',encoding='utf-8'),ensure_ascii=False)
        print(n,len(L),'개 더함 |',' ; '.join(f"{p}쪽 {len(t['own'])}x{len(t['own'][0])} {norm(next(v for v in t['text'].values() if norm(v)))[:10]}" for p,t in L))
