"""공고 하나의 모든 표를 도구 하나로 읽어 같은 모양으로 남긴다. 인자: 작업폴더 도구 번호 첫쪽 끝쪽
표 = {bbox, cols: 세로줄 자리, own: 칸마다 속한 병합 칸 [행,열], text: 병합 칸의 글}. blocks는 표 밖 글을 보려고 PyMuPDF로 읽는다."""
import sys,json,time,warnings,logging; warnings.filterwarnings('ignore'); logging.disable(logging.WARNING)
import pymupdf; from to_md import owners,clean
def by_boxes(rows,texts):
    """PyMuPDF·pdfplumber: 칸의 네모로 병합을 되살린다. 덮인 칸은 None으로 온다."""
    B=[(i,j,c) for i,r in enumerate(rows) for j,c in enumerate(r) if c]
    if not B: return None
    K=len(rows[0]); xs=[min((c[0] for i,j,c in B if j==q),default=None) for q in range(K)]; ys=[min((c[1] for i,j,c in B if i==q),default=None) for q in range(len(rows))]
    own=[]
    for i in range(len(rows)):
        L=[]
        for j in range(K):
            o=[i,j]
            if not rows[i][j] and xs[j] is not None and ys[i] is not None:
                o=next(([a,b] for a,b,c in B if c[0]-1<=xs[j]<c[2]-1 and c[1]-1<=ys[i]<c[3]-1),[i,j])
            L.append(o)
        own.append(L)
    return {'cols':[round(x,1) for x in xs]+[round(max(c[2] for *_,c in B),1)],'own':own,'text':{f'{i},{j}':clean(texts[i][j]) for i,j,_ in B}}
def read(tool,f,D,p):
    if tool=='camelot':
        import camelot; H=D[p-1].rect.height; L=[]
        for t in camelot.read_pdf(f,pages=str(p),flavor='lattice',split_text=True):
            own,txt=owners(t); x0,y0,x1,y1=t._bbox
            L.append({'bbox':[x0,H-y1,x1,H-y0],'cols':[round(c[0],1) for c in t.cols]+[round(t.cols[-1][1],1)],'own':own,'text':{f'{i},{j}':'\n'.join(dict.fromkeys(v)) for (i,j),v in txt.items()}})
        return L
    if tool=='pymupdf': T=[(t.bbox,[r.cells for r in t.rows],t.extract()) for t in D[p-1].find_tables().tables]
    else:
        g=D.pages[p-1]; kw={}
        if tool=='pdfplumber-edge':   # 옆선이 없는 표: 가로선의 양 끝을 세로선으로 더해 준다(run.py와 같다)
            hs=[e for e in g.edges if e['orientation']=='h' and e['width']>g.width*.08]
            kw={'explicit_vertical_lines':[min(e['x0'] for e in hs),max(e['x1'] for e in hs)]} if hs else {}
        T=[(t.bbox,[r.cells for r in t.rows],t.extract()) for t in g.find_tables(kw)]
    L=[]
    for b,rows,texts in T:
        t=by_boxes(rows,texts)
        if t: L.append({'bbox':list(b),**t})
    return L
if __name__=='__main__':
    S,tool,n,a,b=sys.argv[1:6]; f=f'{S}/all/{n}.pdf'; M=pymupdf.open(f); D=M
    if tool.startswith('pdfplumber'): import pdfplumber; D=pdfplumber.open(f)
    R={}
    for p in range(int(a),min(int(b),len(M))+1):
        s=time.time(); L=read(tool,f,D,p); s=time.time()-s
        for t in L: t['bbox']=[round(v,1) for v in t['bbox']]
        L.sort(key=lambda t:(t['bbox'][1],t['bbox'][0]))
        R[p]={'h':M[p-1].rect.height,'sec':round(s,3),'tables':L,'blocks':[[*(round(v,1) for v in q[:4]),q[4]] for q in M[p-1].get_text('blocks') if q[6]==0 and q[4].strip()]}
    json.dump(R,open(f'{S}/td/{tool}_{n}_{int(a):02d}.json','w',encoding='utf-8'),ensure_ascii=False); print(tool,n,a,len(R),'쪽',round(sum(r['sec'] for r in R.values()),1),'초',sum(len(r['tables']) for r in R.values()),'표')
