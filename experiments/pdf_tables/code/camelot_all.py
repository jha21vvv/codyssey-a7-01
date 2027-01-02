"""공고 하나의 모든 쪽을 Camelot으로 읽어 둔다. 인자: 작업폴더 번호…"""
import sys,json,camelot,pymupdf; S=sys.argv[1]; sys.path.insert(0,S+'/code'); from to_md import grid
for n in sys.argv[2:]:
    f=f'{S}/all/{n}.pdf'; R={}
    for p in range(1,len(pymupdf.open(f))+1):
        try: R[p]=[grid(t) for t in camelot.read_pdf(f,pages=str(p),flavor='lattice',split_text=True)]
        except Exception as e: R[p]=[]; print(n,p,repr(e)[:100])
    json.dump(R,open(f'{S}/cam_{n}.json','w',encoding='utf-8'),ensure_ascii=False); print(n,'끝',sum(map(len,R.values())),flush=True)
