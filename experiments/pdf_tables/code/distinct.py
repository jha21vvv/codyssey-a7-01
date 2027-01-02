"""pair.py의 결과에서 되풀이된 줄을 빼고 다시 센다.
인자: 작업폴더(hwp_tables.json, 방법마다 pair_miss.json을 옮겨 둔 miss_cam.json·miss_o1.json)"""
import sys,json,re,unicodedata
S=sys.argv[1]; sys.stdout.reconfigure(encoding='utf-8')
c=open(__file__.replace('distinct.py','pair.py'),encoding='utf-8').read(); exec(c[c.index('N=lambda'):c.index('num=')]+c[c.index('val='):c.index('D=json')])
D=json.load(open(S+'/hwp_tables.json',encoding='utf-8'))
R=[(d,l) for d in D for g in D[d] for r in g for l in [line(r)] if len(l)>=3 and sum(bool(val.fullmatch(x)) for x in l)>=2]
M=[{(d,tuple(x[0])) for d,m in json.load(open(f'{S}/miss_{k}.json',encoding='utf-8')).items() for x in m} for k in('cam','pymupdf')]
print('줄',len(R),'이런 줄이 있는 공고',len({d for d,_ in R}))
for nm,f in(('행복주택',lambda d:d<'20'),('신혼·신생아 매입임대',lambda d:d>='20')):
    u=lambda s:len({l for d,l in s if f(d)})
    print(nm,'서로 다른 줄',u(R),'| 틀린 줄 Camelot',u(M[0]),'PyMuPDF',u(M[1]),'둘 다',u(M[0]&M[1]))
