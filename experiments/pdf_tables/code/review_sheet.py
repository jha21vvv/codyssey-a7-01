"""사람이 정답을 확인할 대조표(HTML 한 파일)를 만든다. 인자: 작업폴더 나올파일
쪽 그림에 정답 값의 자리를 번호로 표시한다. 이어진 표의 정답은 앞쪽의 아래 절반도 함께 보인다."""
import sys,re,io,json,html,base64,pymupdf; from PIL import Image,ImageDraw,ImageFont
import checks,checks_joined; from score_lib import n
S,OUT=sys.argv[1:3]; DPI=96; Z=DPI/72
try: FONT=ImageFont.truetype('malgunbd.ttf',11)
except OSError: FONT=ImageFont.load_default(11)
def hits(pg,s):
    """글 s가 있는 자리(네모 목록)들. 줄이 바뀌어도 찾는다."""
    W=[(pymupdf.Rect(w[:4]),n(w[4])) for w in pg.get_text('words')]; t=''; own=[]
    for i,(_,x) in enumerate(W): t+=x; own+=[i]*len(x)
    L=[]
    for m in re.finditer(re.escape(s),t):
        a,b=m.start(),m.end()
        if s[0].isdigit() and a and own[a-1]==own[a] and re.match(r'[\d,.]',t[a-1]): continue
        if s[-1].isdigit() and b<len(t) and own[b]==own[b-1] and t[b].isdigit(): continue
        q=[]
        for i in sorted(set(own[a:b])):
            r=pymupdf.Rect(W[i][0])
            if q and abs(q[-1].y0-r.y0)<4 and r.x0-q[-1].x1<12: q[-1]|=r
            else: q.append(r)
        L.append(q)
    return L
def place(pg,c):
    H=hits(pg,n(c[1].lstrip('~')))
    if len(H)<2: return H[0] if H else []
    # 열 이름 아래에 있고 줄 이름들과 높이가 가까운 것을 고른다
    X=[[r for q in hits(pg,n(h)) for r in q] for h in c[2]]; K=[[q[0] for q in hits(pg,n(k))] for k in c[3]]
    def far(q):
        r=q[0]; y=(r.y0+r.y1)/2; s=sum(120 for L in X if L and not any(h.y0<r.y0 and h.x0-12<=(r.x0+r.x1)/2<=h.x1+12 for h in L))
        return s+sum((.2 if i==0 and len(K)>1 else 1)*min([abs((k.y0+k.y1)/2-y) for k in L if k.x0<r.x0] or [90]) for i,L in enumerate(K) if L)   # 맨 앞은 여러 줄에 걸친 묶음 이름
    return min(H,key=far)
def mark(d,q,no):
    for r in q: d.rectangle([v*Z+o for v,o in zip(r,(-2,-2,2,2))],outline=(220,30,30),width=2)
    if q:
        w=8+6*len(str(no)); x,y=max(q[0].x0*Z-w-2,0),q[0].y0*Z-2; d.rectangle((x,y,x+w,y+14),fill=(220,30,30)); d.text((x+w/2,y+7),str(no),fill='white',font=FONT,anchor='mm')
def shot(pg):
    p=pg.get_pixmap(dpi=DPI); return Image.open(io.BytesIO(p.tobytes('png'))).convert('RGB')
def uri(im):
    b=io.BytesIO(); im.save(b,'WEBP',quality=48,method=4); return 'data:image/webp;base64,'+base64.b64encode(b.getvalue()).decode()
JC=checks_joined.load(); D={}; body=[]; miss=[]; no=0; esc=html.escape
for kind,C in (('한 쪽 안의 표',checks.load()),('여러 쪽에 이어진 표',JC)):
    body.append(f'<h2>{kind} · {len(C)}개</h2>')
    for key in sorted({c[0] for c in C}):
        a,p=key.split('-'); p=int(p); pg=D.setdefault(a,pymupdf.open(f'{S}/all/{a}.pdf'))[p-1]; im=shot(pg); d=ImageDraw.Draw(im); L=[]; back=shot(D[a][p-2]) if C is JC else None
        for c in (c for c in C if c[0]==key):
            no+=1; q=place(pg,c); e=d
            if not q and back: q=place(D[a][p-2],c); e=ImageDraw.Draw(back)   # 값이 앞쪽에 있고 줄 이름만 이 쪽에 있는 경우
            if not q: miss.append((no,key,c[1]))
            mark(e,q,no)
            v=c[1]; v=f'“{esc(v[1:])}…”로 시작하는 글' if v[0]=='~' else f'<b>{esc(v)}</b>'
            L.append(f'<li data-no="{no}" data-t="{esc(key+" "+c[1],quote=True)}"><div><i>{no}</i>{v}</div><small>열 이름: {esc(" › ".join(reversed(c[2])) or "(적지 않음)")}<br>같은 줄의 이름: {esc(" › ".join(c[3]) or "(적지 않음)")}</small><p><button data-v="o">맞음</button><button data-v="x">틀림</button></p></li>')
        prev=''
        if back:
            prev=f'<figcaption>{p-1}쪽 아래 절반 (이름이 여기 있을 수 있음)</figcaption><img loading="lazy" src="{uri(back.crop((0,back.height//2,back.width,back.height)))}">'
        body.append(f'<section><h3>{a}번 공고 {p}쪽</h3><div class="g"><figure>{prev}<figcaption>{p}쪽</figcaption><img loading="lazy" src="{uri(im)}"></figure><ol>{"".join(L)}</ol></div></section>')
page='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>표 정답 확인</title><style>
:root{color-scheme:light}body{font:15px/1.5 system-ui,"Malgun Gothic",sans-serif;margin:0;background:#f4f5f7;color:#1c2330}header{position:sticky;top:0;background:#fff;border-bottom:1px solid #d5d9e0;padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}header b{font-size:16px}main{max-width:1240px;margin:auto;padding:12px 16px}h2{margin:28px 0 8px;font-size:19px}h3{margin:0 0 8px;font-size:16px}section{background:#fff;border:1px solid #d5d9e0;border-radius:8px;padding:12px;margin:0 0 16px}.g{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:14px}figure{margin:0}img{max-width:100%;border:1px solid #e1e4ea;display:block;margin-bottom:8px}figcaption{color:#5a6475;font-size:13px}ol{list-style:none;margin:0;padding:0;display:grid;gap:8px;align-content:start}li{border:1px solid #d5d9e0;border-radius:6px;padding:8px 10px}li.o{background:#e9f6ec;border-color:#86c596}li.x{background:#fdecec;border-color:#e08a8a}i{font-style:normal;background:#dc1e1e;color:#fff;border-radius:3px;padding:1px 6px;margin-right:7px;font-size:13px}small{color:#475063}p{margin:6px 0 0;display:flex;gap:6px}button{font:inherit;font-size:14px;border:1px solid #aab2c0;background:#fff;border-radius:5px;padding:5px 14px;cursor:pointer}li.o [data-v=o]{background:#2e8b46;color:#fff}li.x [data-v=x]{background:#c62f2f;color:#fff}@media(max-width:800px){.g{grid-template-columns:1fr}}</style>
<header><b>표 정답 확인</b><span id="s"></span><button id="c">결과 복사</button></header><main><p style="display:block">그림의 빨간 번호가 정답으로 적은 값의 자리입니다. 값과 이름이 그림과 같으면 <b>맞음</b>, 다르면 <b>틀림</b>을 누르세요. 누른 것은 이 브라우저에 저장됩니다. 끝나면 <b>결과 복사</b>를 눌러 붙여 넣으면 됩니다.</p>BODY</main><script>
const K='pdf-table-review-1',L=[...document.querySelectorAll('li')];let M={};try{M=JSON.parse(localStorage.getItem(K)||'{}')}catch(e){}
function f(){let o=0,x=0;for(const l of L){const v=M[l.dataset.no];l.className=v||'';o+=v=='o';x+=v=='x'}document.getElementById('s').textContent=`맞음 ${o} · 틀림 ${x} · 남음 ${L.length-o-x} / ${L.length}`}
document.addEventListener('click',e=>{const b=e.target.closest('button[data-v]');if(!b)return;const n=b.closest('li').dataset.no;M[n]==b.dataset.v?delete M[n]:M[n]=b.dataset.v;try{localStorage.setItem(K,JSON.stringify(M))}catch(e){}f()});
document.getElementById('c').onclick=async e=>{const x=L.filter(l=>M[l.dataset.no]=='x').map(l=>`${l.dataset.no}. ${l.dataset.t}`),r=L.filter(l=>!M[l.dataset.no]).length,t=`표 정답 확인: 맞음 ${L.length-x.length-r}, 틀림 ${x.length}, 보지 않음 ${r}\\n`+x.join('\\n');try{await navigator.clipboard.writeText(t)}catch(_){const a=document.createElement('textarea');a.value=t;document.body.append(a);a.select();document.execCommand('copy');a.remove()}e.target.textContent='복사됨';setTimeout(()=>e.target.textContent='결과 복사',1500)};f()</script></html>'''
open(OUT,'w',encoding='utf-8').write(page.replace('BODY','\n'.join(body))); print(no,'개, 자리를 못 찾은 것',miss)
