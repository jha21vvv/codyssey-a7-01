"""HWP·HWPX의 표를 imdae 파서(이 저장소에 없음)로 꺼낸다. 인자: 작업폴더 파서폴더
out/hwp-{쪽}은 그 쪽에 실린 표만(글자 조각의 70% 이상이 쪽 글에 있는 표) 골라 PDF 도구와 같은 조건으로 채점한다."""
import sys,json,time,re,os; from pathlib import Path
S,src=sys.argv[1:3]; sys.path.insert(0,src); import imdae; print(imdae.__file__)
from imdae.parse.hwp import read_hwp; from imdae.parse.hwpx import read_hwpx
from imdae.parse.tables import build_grid,inner_tables; from imdae.parse.raw import RawTable
import pymupdf
H=json.load(open(S+'/hwp.json'))
for d in ('11','19'): H[d]=['hwpx',f'{S}/hwpdl/{d}.hwpx']
for d in ('31','41'):
    if os.path.exists(f'{S}/hwpdl/{d}.hwp'): H[d]=['hwp',f'{S}/hwpdl/{d}.hwp']
def walk(t):
    if len(t.cells)>1: yield build_grid(t).rows
    for c in t.cells:
        for i in inner_tables(c.items): yield from walk(i)
D={}; sec={}
for d,(k,f) in sorted(H.items()):
    t=time.time(); its=(read_hwp if k=='hwp' else read_hwpx)(Path(f))
    D[d]=[g for i in its if isinstance(i,RawTable) for g in walk(i)]; sec[d]=round(time.time()-t,2); print(d,k,len(D[d]),'표',sec[d],'초')
json.dump(D,open(S+'/hwp_tables.json','w',encoding='utf-8'),ensure_ascii=False)
sys.path.insert(0,S+"/code"); from checks import PAGES
R={}
for p in PAGES:
    n=p[:2]; gs=[]
    if n in D:
        N=lambda s:re.sub(r"[^0-9A-Za-z가-힣]","",s); w=N(pymupdf.open(f"{S}/page/{p}.pdf")[0].get_text())
        for g in D[n]:
            c={N(x) for r in g for x in r if len(N(x))>1}
            if c and sum(x in w for x in c)>=.7*len(c): gs.append(g)
    R[p]={"tables":gs,"sec":0,"err":None if n in D else "HWP 없음"}
json.dump(R,open(S+"/out/hwp-direct.json","w",encoding="utf-8"),ensure_ascii=False); print({p:len(R[p]["tables"]) for p in PAGES})
