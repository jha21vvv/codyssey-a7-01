"""쪽 맨 아래에서 끝난 표 다음 쪽의 맨 위에 열 수가 같은 표가 있으면 쪽을 넘는 표로 센다(어림). 인자: 작업폴더"""
import sys,re,json,pymupdf,unicodedata,hashlib; from concurrent.futures import ProcessPoolExecutor
S=sys.argv[1]; N=lambda s:re.sub(r'[^0-9A-Za-z가-힣]','',unicodedata.normalize('NFKC',s or ''))
def one(n):
    o=[]; prev=None
    for p,pg in enumerate(pymupdf.open(f'{S}/all/{n}.pdf'),1):
        T=sorted(pg.find_tables().tables,key=lambda t:t.bbox[1]); h=pg.rect.height
        if prev and T:
            a=T[0]; above=N(pg.get_text(clip=pymupdf.Rect(0,0,pg.rect.width,a.bbox[1])))
            if len(re.sub(r'\d','',above))<=3 and a.col_count==prev[0]:
                t=N(''.join(x or '' for r in a.extract() for x in r)); o.append((p-1,p,a.col_count,a.row_count,hashlib.md5(t.encode()).hexdigest(),t))
        prev=None
        if T:
            b=max(T,key=lambda t:t.bbox[3]); below=N(pg.get_text(clip=pymupdf.Rect(0,b.bbox[3],pg.rect.width,h)))
            if len(re.sub(r'\d','',below))<=3: prev=(b.col_count,)
    return n,o
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    L=[f'{i:02d}' for i in [*range(9,23),*range(26,31),32,*range(34,40)]]; A=[]
    with ProcessPoolExecutor(6) as e:
        for n,o in e.map(one,L): print(n,len(o),[f'{x[0]}-{x[1]}쪽' for x in o]); A+=[(n,*x) for x in o]
    print('공고',len(L),'쪽 넘는 곳',len(A),'서로 다른',len({x[5] for x in A}))
    json.dump([('cross',x[0],f'{x[1]}-{x[2]}',x[6]) for x in A],open(S+'/cross.json','w',encoding='utf-8'),ensure_ascii=False)
