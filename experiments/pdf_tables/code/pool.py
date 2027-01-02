"""LH 26개의 HWP에서 표 안의 표가 몇 개이고 내용이 다른 것은 몇 개인지 센다. 인자: 작업폴더 파서폴더(imdae, 이 저장소에 없음)
box = 한 칸짜리 글상자에 든 표, nest = 여러 칸짜리 표 안의 표, top = 그 밖. 숫자가 없는 표는 뺀다."""
import sys,json,re,hashlib,unicodedata; from pathlib import Path; from collections import defaultdict
S,src=sys.argv[1:3]; sys.stdout.reconfigure(encoding='utf-8'); sys.path.insert(0,src); import imdae
from imdae.parse.hwp import read_hwp; from imdae.parse.hwpx import read_hwpx
from imdae.parse.tables import build_grid,inner_tables; from imdae.parse.raw import RawTable
H=json.load(open(S+'/hwp.json'))
for d in('11','19'): H[d]=['hwpx',f'{S}/hwpdl/{d}.hwpx']
N=lambda s:re.sub(r'[^0-9A-Za-z가-힣]','',unicodedata.normalize('NFKC',s or ''))
def walkb(t,par):
    multi=len(t.cells)>1
    if multi: yield par,build_grid(t).rows
    for c in t.cells:
        for i in inner_tables(c.items): yield from walkb(i,'nest' if multi or par=='nest' else 'box')
num=re.compile(r'\d')
ALL=[]; seen=defaultdict(lambda:defaultdict(list))
for d,(k,f) in sorted(H.items()):
    if d in('31','41'): continue
    c=defaultdict(int)
    for it in (read_hwp if k=='hwp' else read_hwpx)(Path(f)):
        if isinstance(it,RawTable):
            for par,g in walkb(it,'top'):
                if len(g)<2 or max(map(len,g))<2: continue
                t=N(''.join(x or '' for r in g for x in r))
                if not num.search(t): continue
                c[par]+=1; ALL.append((par,d,len(g),t)); seen[par][hashlib.md5(t.encode()).hexdigest()].append((d,len(g),t[:50]))
    print(d,dict(c))
for par,m in seen.items(): print(par,'표',sum(map(len,m.values())),'서로 다른 표',len(m),'한 공고에만 있는 표',sum(len({x[0] for x in v})==1 for v in m.values()))
json.dump(ALL,open(S+'/pool.json','w',encoding='utf-8'),ensure_ascii=False)
