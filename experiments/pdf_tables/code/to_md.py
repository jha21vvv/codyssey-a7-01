"""PDF 한 쪽 → Markdown. 표는 Camelot(lattice)로 읽고, 글은 PyMuPDF로 읽어 위에서 아래로 끼운다.
병합된 칸은 '칸 사이에 줄이 없을 때만' 채운다. 원래 빈 칸은 빈 채로 둔다."""
import re,camelot,pymupdf
def clean(s): return re.sub(r'[\x00-\x09\x0b-\x1f]','',s or '').strip()
def owners(t):
    """칸마다 자기가 속한 병합 칸(맨 왼쪽 위 칸의 번호)과, 병합 칸마다의 글"""
    C=t.cells; R,K=len(C),len(C[0]); g=[[clean(c.text) for c in r] for r in C]; own=[[(i,j) for j in range(K)] for i in range(R)]
    for i in range(R):
        for j in range(K):
            if j and not C[i][j].left and not C[i][j-1].right: own[i][j]=own[i][j-1]
            elif i and not C[i][j].top and not C[i-1][j].bottom: own[i][j]=own[i-1][j]
    txt={}
    for i in range(R):
        for j in range(K):
            if g[i][j]: txt.setdefault(own[i][j],[]).append(g[i][j])
    return own,txt
def grid(t):
    own,txt=owners(t); R,K=len(own),len(own[0])
    out=[['\n'.join(dict.fromkeys(txt.get(own[i][j],[]))) for j in range(K)] for i in range(R)]
    for i in range(R):          # 옆으로 합친 긴 글은 한 번만 적는다(짧은 열 이름만 되풀이)
        for j in range(K-1,0,-1):
            if own[i][j]==own[i][j-1] and len(out[i][j])>30: out[i][j]=''
    return out
def md_table(g):
    e=lambda s:s.replace('|','\\|').replace('\n','<br>')
    L=['| '+' | '.join(map(e,r))+' |' for r in g]
    return '\n'.join([L[0],'|'+'---|'*len(g[0])]+L[1:])
def page_md(path,no=1):
    ts=[t for t in camelot.read_pdf(path,pages=str(no),flavor='lattice',split_text=True) if len(t.cells)*len(t.cells[0])>1]
    pg=pymupdf.open(path)[no-1]; H=pg.rect.height; items=[]; boxes=[]
    for t in ts:
        x0,y0,x1,y1=t._bbox; b=pymupdf.Rect(x0,H-y1,x1,H-y0); boxes.append(b); items.append((b.y0,md_table(grid(t))))
    for b in pg.get_text('blocks'):
        r=pymupdf.Rect(b[:4]); m=pymupdf.Point((r.x0+r.x1)/2,(r.y0+r.y1)/2)
        if b[6]==0 and not any(m in q for q in boxes) and clean(b[4]): items.append((r.y0,clean(b[4])))
    return '\n\n'.join(x for _,x in sorted(items,key=lambda z:z[0]))
