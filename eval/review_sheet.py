"""사람이 문항을 확인할 화면(HTML 한 파일)을 만든다.

python eval/review_sheet.py eval/dev_questions.jsonl 나올파일.html [--planted 틀린답.json]
python eval/review_sheet.py eval/table_questions.jsonl 나올파일.html --title "표 문항 확인" --part 1/3
python eval/review_sheet.py eval/dev_dialogues.jsonl 나올파일.html --title "개발 대화 확인"      # 대화는 차례마다 한 칸으로 편다

금액, 날짜, 시각, 호수가 답인 문항은 답과 칠을 가린다. 사람이 원문에서 읽은 값을 적으면 화면이 답과 견준 뒤에 보여 준다.
답을 보고 고르게 했더니 섞어 둔 틀린 답을 놓쳤기 때문이다(문항 확인, reviews/dev_2026-12-30.md). 나머지 문항은 답과 칠을 처음부터 보인다. planted는 확인하는 사람을 믿을 수 있는지 보려고 일부러 틀리게 바꾼 답이다.
{"dev-01": {"answer": ..., "must_include": [...]}} 모양이고 저장소에 넣지 않는다.

표에서 뽑은 문항(table이 있음, HWP 비교)은 답을 모두 가린다. 짧은 답은 적고, 긴 문장인 답은 원문에서 찾은 뒤 `답 보기`를 누른다.
LH 주택목록(xlsx)에서 온 근거는 그림 대신 그 줄의 칸을 표로 보인다.
앞쪽에 줄·열 이름이 있으면 그 쪽도 함께 보인다. 답을 보인 뒤에는 근거 줄을 노랑, 답이 된 값을 빨간 테두리, 줄·열 이름을 파랑으로 칠한다.
"""

import argparse
import base64
import hashlib
import html
import json
import re
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from preprocessing.housing_list import list_path, read_list  # noqa: E402

GROUPS = {
    "A": "조건이 다 있음",
    "B": "선택 조건이 비어 있음 → 경우를 나눠 답함",
    "C": "필수 조건이 빠짐 → 되물음",
    "D": "공고에 답이 없음 → 없다고 말함",
}
VALUE = re.compile(
    r"(?P<date>(?:\d{4}년 )?\d{1,2}월 \d{1,2}일)|(?P<time>\d{1,2}시(?:\s*~\s*\d{1,2}시)?)|\d+(?:,\d{3})*(?:\.\d+)?(?=(?:천|만)?\s*원|억|\s*(?:호(?!선)|세대(?!주|원|구)|명|점|%))"
)
TABLE_VALUE = re.compile(
    r"(?P<date>\d{1,2}월 \d{1,2}일)|(?<=별 )(?P<star>\d)(?=개)|(?<=이용 )(?P<ox>[OX])$|\d[\d,.]*(?=\s*(?:천?원|%|호|대|년|~|lux))"
)
TYPED = 12  # 표 문항의 답이 이보다 긴 글이면 적게 하지 않고, 원문에서 찾은 뒤 답을 보게 한다
GROUP_OF = {"answered": "A", "need_info": "C", "not_found": "D"}


def squeeze(text):
    return re.sub(r"[\s\x00-\x1f\xad\u200b-\u200d]", "", text)


def split_values(text, pattern=VALUE):
    """꼭 들어갈 것 → [(글, 가릴 값인지)]. `1순위 100만원`에서는 `100`만 가린다. 순위, 넓이, 가구원 수는 묻는 조건이라 그대로 둔다."""
    parts, at = [], 0
    for m in pattern.finditer(text):
        if m.start() > at:
            parts.append((text[at : m.start()], None))
        parts.append((m.group(), m.lastgroup or "number"))
        at = m.end()
    if at < len(text):
        parts.append((text[at:], None))
    return parts


def table_blanks(must_include):
    """표 문항에서 가리고 적을 것. 숫자가 없으면 글을 통째로 가린다. 길거나 여럿이면 적지 않고 `답 보기`로 하므로 None이다."""
    parts = [split_values(re.sub(r"\(★+\)", "", must), TABLE_VALUE) for must in must_include]
    if all(any(kind for _, kind in part) for part in parts):
        return parts
    text = must_include[0]
    return [[(text, "text")]] if len(must_include) == 1 and len(squeeze(text)) <= TYPED else None


def answer_in(quote, must_include):
    """인용문에 찍힌 답의 글들. 답이 된 칸만 따로 표시하려고 쓴다."""
    found = []
    for must in must_include:
        date, stars = re.search(r"(\d{1,2})월 (\d{1,2})일", must), re.search(r"★+", must)
        numbers = [m.group() for m in TABLE_VALUE.finditer(must)]
        found += [f"{date[1]}.{date[2]}("] if date else [stars[0]] if stars else numbers or [must]
    return [text for text in found if squeeze(text) in squeeze(quote)]


def highlight(page, quote, inside=None):
    """인용문이 놓인 낱말의 자리를 쪽에 대한 비율(%)로 돌려준다. 줄이 바뀌어도 찾고, 없으면 빈 목록이다. inside를 주면 인용문 안에서 그 글이 마지막으로 나온 자리만 돌려준다."""
    words = [(pymupdf.Rect(w[:4]), squeeze(w[4])) for w in page.get_text("words")]
    text, owner = "", []
    for i, (_, word) in enumerate(words):
        text += word
        owner += [i] * len(word)
    at, length = text.find(squeeze(quote)), len(squeeze(quote))
    if at < 0:
        return []
    if inside:
        at, length = at + squeeze(quote).rfind(squeeze(inside)), len(squeeze(inside))
    w, h = page.rect.width / 100, page.rect.height / 100
    boxes = [words[i][0] + (-1, -1, 1, 1) for i in sorted(set(owner[at : at + length]))]
    return [(b.x0 / w, b.y0 / h, b.width / w, b.height / h) for b in boxes]


def picture(page, dpi=105):
    data = page.get_pixmap(dpi=dpi).pil_tobytes("WEBP", quality=50, method=4)
    return "data:image/webp;base64," + base64.b64encode(data).decode()


def mentions(doc, term):
    """낱말이 나온 쪽과 앞뒤 글"""
    for number, page in enumerate(doc, 1):
        text = re.sub(r"[\s\x00-\x1f\xad]+", " ", page.get_text())
        for m in re.finditer(re.escape(term), text):
            yield number, text[max(0, m.start() - 45) : m.start()], text[m.end() : m.end() + 45]


def list_row(file, number):
    """주택목록의 한 줄을 열 이름과 함께 보인다. LH의 원문은 xlsx라 쪽이 없다."""
    names, _, rows = read_list(list_path(Path(file).name))
    cells = next((cells for no, cells, _ in rows if no == number), {})
    body = "".join(
        f"<tr><th>{html.escape(' › '.join(names[c - 1].split('>')))}</th><td>{html.escape(' '.join(text.split()))}</td></tr>"
        for c, text in sorted(cells.items())
    )
    return f"<figure><figcaption>{html.escape(file)} 순번 {number}</figcaption><table>{body}</table></figure>"


def spread(items):
    """대화를 차례마다 한 칸으로 편다. 앞에서 한 말을 함께 보여야 무엇을 묻는지 알 수 있다."""
    for item in items:
        for number, turn in enumerate(item.get("turns", []), 1):
            said = " → ".join(t["user"] for t in item["turns"][:number])
            yield {
                **turn,
                "id": f"{item['id']}#{number}",
                "group": GROUP_OF[turn["expect"]],
                "topic": f"대화의 {number}번째 말",
                "question": said,
            }
        if "turns" not in item:
            yield item


def card(item, docs, original=None):
    """original은 틀리게 바꾸기 전의 문항이다. 바꾼 답이 인용문에 없다고 테두리가 사라지면 표가 난다."""
    esc = html.escape
    pages, table = {}, item.get("table")
    if table:  # 표가 앞쪽에서 시작했으면 머리글이 있는 쪽부터 값이 찍힌 쪽까지 보인다
        [e] = item["evidence"]
        for number in range(min([e["page"], *(n["page"] for n in table["names"])]), e["page"] + 1):
            pages[e["doc_id"], number] = [
                (n["quote"], None, "n") for n in table["names"] if n["page"] == number
            ]
        pages[e["doc_id"], e["page"]] += [(e["quote"], None, "")] + [
            (e["quote"], text, "v")
            for text in answer_in(e["quote"], item["must_include"])
            or answer_in(e["quote"], (original or item)["must_include"])
        ]
    else:
        for e in item["evidence"]:
            if "file" not in e:
                pages.setdefault((e["doc_id"], e["page"]), []).append((e["quote"], None, ""))
    figures = [
        list_row(*where)
        for where in dict.fromkeys((e["file"], e["row"]) for e in item["evidence"] if "file" in e)
    ]
    for (doc_id, number), quotes in pages.items():
        page = pymupdf.open(docs[doc_id])[number - 1]
        marks = {q: highlight(page, *q[:2]) for q in quotes}
        lost = [q[0] for q, boxes in marks.items() if not boxes]
        paint = "".join(
            f'<i{f' class="{q[2]}"' if q[2] else ""} style="left:{x:.2f}%;top:{y:.2f}%;width:{w:.2f}%;height:{h:.2f}%"></i>'
            for q, boxes in marks.items()
            for x, y, w, h in boxes
        )
        note = f" · 자리를 칠하지 못한 인용문: {esc(' / '.join(lost))}" if lost else ""
        figures.append(
            f'<figure><figcaption>{doc_id}번 공고 {number}쪽{note}</figcaption><div class="pg"><img loading="lazy" alt="{doc_id}번 {number}쪽" src="{picture(page, 130 if table else 105)}">{paint}</div></figure>'
        )
    extra = ""
    if item["missing"]:
        extra += f"<p><b>되물을 것</b> {esc(', '.join(item['missing']))}</p>"
    if item.get("candidates"):
        extra += f"<p><b>후보 공고</b> {esc(', '.join(item['candidates']))}</p>"
    if item.get("calc"):
        extra += f"<p><b>셈</b> {esc(item['calc'])}</p>"
    if item["absent_terms"] and item["evidence"]:
        doc = pymupdf.open(docs[item["evidence"][0]["doc_id"]])
        for term in item["absent_terms"]:
            found = list(mentions(doc, term))
            rows = "".join(
                f"<li>{n}쪽 …{esc(a)}<mark>{esc(term)}</mark>{esc(b)}…</li>"
                for n, a, b in found[:12]
            )
            extra += f"<details><summary>공고 전체에서 ‘{esc(term)}’가 나온 곳 {len(found)}번</summary><ul>{rows}</ul></details>"
    must = [split_values(m) for m in item["must_include"]] if item["group"] in "AB" else []
    must = [
        parts for parts in must if any(kind for _, kind in parts)
    ]  # `안 됨`처럼 값이 없는 것은 답을 흘리므로 견준 뒤에 보인다
    if table:
        must = table_blanks(item["must_include"])
    blind = bool(must) or bool(table)
    ask = ""
    if table and not must:
        ask = '<div class="ask"><p><b>원문에서 답을 먼저 찾은 뒤 눌러 주세요</b></p><button data-check>답 보기</button><p class="r" role="status"></p></div>'
    elif blind:
        hint = {
            "date": "예: 1월 5일",
            "time": "예: 10시~17시",
            "number": "숫자",
            "star": "별의 수",
            "ox": "O 또는 X",
            "text": "표에 적힌 말",
        }
        rows = "".join(
            "<li>"
            + "".join(
                esc(s)
                if not kind
                else f'<input data-kind="{kind}" data-a="{esc(s)}" placeholder="{hint[kind]}" aria-label="{hint[kind]}" autocomplete="off">'
                for s, kind in parts
            )
            + "</li>"
            for parts in must
        )
        ask = f'<div class="ask"><p><b>원문에서 읽은 값을 적어 주세요</b></p><ol>{rows}</ol><button data-check>맞춰 보기</button><p class="r" role="status"></p></div>'
    return f'''<section data-id="{item["id"]}"{" data-blind" if blind else ""}><div class="q"><span class="n">{item["id"].split("-")[-1]}</span><h2>{esc(item["question"])}</h2></div>
<div class="g"><div class="p">{"".join(figures)}</div><div class="a"><p class="k">{item["group"]}. {GROUPS[item["group"]]} · {esc(item["topic"])}</p>{ask}
<div class="after"><p>{esc(item["answer"])}</p><p><b>꼭 들어갈 것</b> {esc(" / ".join(item["must_include"]))}</p>{extra}
<div class="b"><button data-v="o">맞음</button><button data-v="x">틀림</button><button data-v="q">질문이 애매함</button></div>
<textarea rows="2" placeholder="틀린 곳이나 애매한 까닭 (선택)" aria-label="메모"></textarea></div></div></div></section>'''


HOWTO = {
    False: "빈칸이 없는 문항은 답이 바로 보이고, 노란 자리가 근거입니다.",
    True: "<b>답 보기</b> 단추만 있는 문항은 원문에서 답을 찾은 뒤에 눌러 주세요. 노란 칠은 근거가 된 줄, 빨간 테두리는 답이 된 값, 파란 칠은 줄과 열의 이름입니다. 표가 앞쪽에서 시작했으면 앞쪽도 함께 보입니다.",
}
PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TITLE</title><style>
:root{color-scheme:light}*{box-sizing:border-box}body{font:16px/1.6 system-ui,"Malgun Gothic",sans-serif;margin:0;background:#f4f5f7;color:#1c2330}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #d5d9e0;padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}
main{max-width:1280px;margin:auto;padding:12px 16px}section{background:#fff;border:1px solid #d5d9e0;border-radius:8px;padding:14px;margin:0 0 18px}
.q{display:flex;gap:10px;align-items:baseline}.n{background:#1c2330;color:#fff;border-radius:4px;padding:0 8px}h2{font-size:18px;margin:0 0 10px}
.g{display:grid;grid-template-columns:minmax(0,1fr) 380px;gap:16px}.a{position:sticky;top:64px;align-self:start}.a p{margin:0 0 10px}.k,figcaption{color:#5a6475;font-size:14px}
figure{margin:0 0 12px}img{width:100%;border:1px solid #e1e4ea;display:block}.pg{position:relative}.pg i{position:absolute;background:rgba(255,217,0,.42);pointer-events:none}
.pg i.n{background:rgba(60,130,246,.22)}.pg i.v{background:none;border:2px solid #d62828}
[data-blind]:not(.done) .after,[data-blind]:not(.done) .pg i{display:none}.ask ol{padding-left:20px;margin:0 0 10px}.ask li{margin:0 0 6px}input{font:inherit;width:8.5em;border:1px solid #aab2c0;border-radius:6px;padding:4px 8px;margin:0 3px}
input.same{background:#e9f6ec;border-color:#2e8b46}input.diff{background:#fdecec;border-color:#c62f2f}.r{margin:8px 0 12px!important}.b{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0 8px}
button{font:inherit;font-size:15px;border:1px solid #aab2c0;background:#fff;border-radius:6px;padding:7px 14px;cursor:pointer}textarea{width:100%;font:inherit;font-size:14px;border:1px solid #aab2c0;border-radius:6px;padding:6px 8px}
section.o{border-color:#2e8b46}section.x{border-color:#c62f2f}section.q1{border-color:#b7791f}section.o [data-v=o]{background:#2e8b46;color:#fff}section.x [data-v=x]{background:#c62f2f;color:#fff}section.q1 [data-v=q]{background:#b7791f;color:#fff}
table{border-collapse:collapse;font-size:14px}th,td{border:1px solid #d5d9e0;padding:3px 8px;text-align:left}details{margin:0 0 10px}ul{margin:6px 0;padding-left:18px;font-size:14px}@media(max-width:820px){.g{grid-template-columns:1fr}.a{position:static;order:-1}figure{overflow-x:auto}.pg{width:190%}}</style>
<header><b>TITLE</b><span id="s"></span><button id="c">결과 복사</button></header>
<main><p>빈칸이 있는 문항은 답을 가려 두었습니다. 원문에서 값을 찾아 적고 <b>맞춰 보기</b>를 누르면 답과 노란 칠이 나옵니다. 적은 값이 답과 같으면 <b>맞음</b>으로 표시하고, 다르면 단추를 골라 눌러 주세요. HOWTO 답이 원문과 같은지, 실제 사용자가 물을 만한 분명한 질문인지 봐 주세요. 적은 것과 걸린 시간은 이 브라우저에 저장됩니다. 끝나면 <b>결과 복사</b>를 눌러 대화창에 붙여 넣어 주세요.</p>BODY</main>
<script>
const KEY='question-review-RUN',L=[...document.querySelectorAll('section')];let M={};try{M=JSON.parse(localStorage.getItem(KEY)||'{}')}catch(e){}
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(M))}catch(e){}},NAME={o:'맞음',x:'틀림',q:'애매함'};
let last=Date.now();
const mark=(r,v)=>{const now=Date.now();if(!r.v)r.s=Math.min(Math.round((now-last)/1000),600);last=now;r.v=v};
// 값만 적고 단추를 누르지 않은 문항을 `안 봄`으로 적었더니 다 본 사람도 안 본 것이 됐다. 값이 같으면 `맞음`으로 표시하고, 저절로 눌린 것임을 결과에 남긴다
const state=r=>r.v?NAME[r.v]+(r.auto?'(값이 같아 자동)':''):r.t?'답은 봤지만 단추를 안 누름':'안 봄';
// 적은 값과 답을 숫자의 줄로 바꿔 견준다: `1/12`와 `2027년 1월 12일`, `10:00~17:00`과 `10시~17시`는 같다. 연도는 적었을 때만 견준다
const nums=(s,k)=>{if(k=='number'||k=='star')return[s.replace(/[^\\d.]/g,'').replace(/\\.$/,'')];const n=(s.replace(/(\\d{1,2}):00/g,'$1').match(/\\d+/g)||[]).map(Number);return n};
const word=s=>s.replace(/\\(주\\)|㈜|주식회사|[\\s().,·]/g,'').toLowerCase(),ox=s=>/^[o0ㅇ○]/i.test(s.trim())?'o':/^[x×]/i.test(s.trim())?'x':s;
const same=(i)=>{const kind=i.dataset.kind;if(kind=='text')return word(i.value)==word(i.dataset.a);if(kind=='ox')return ox(i.value)==ox(i.dataset.a);const a=nums(i.dataset.a,i.dataset.kind),b=nums(i.value,i.dataset.kind);if(i.dataset.kind=='date'&&a.length==3&&b.length==2)a.shift();if(i.dataset.kind=='date'&&a.length==2&&b.length==3)b.shift();return i.value.trim()!=''&&a.join()==b.join()};
function reveal(l,typed){const I=[...l.querySelectorAll('.ask input')];I.forEach((i,k)=>{i.value=typed[k]||'';i.readOnly=true;i.className=same(i)?'same':'diff'});l.dataset.ok=I.length&&I.every(same)?1:'';
l.querySelector('.r').textContent=!I.length?'찾은 것과 답을 견주어 주세요.':l.dataset.ok?'적은 값이 답과 모두 같아 ‘맞음’으로 표시합니다. 질문이 애매하면 바꿔 눌러 주세요.':'답과 다른 값이 있습니다. 원문을 다시 보고, 답이 틀렸으면 틀림, 잘못 읽었거나 말만 다르면 맞음을 눌러 주세요.';l.querySelector('[data-check]').hidden=true}
function draw(){const c={o:0,x:0,q:0};for(const l of L){const v=(M[l.dataset.id]||{}).v;const T=(M[l.dataset.id]||{}).t;l.className=(v=='q'?'q1':v||'')+(T?' done':'');if(T&&!('ok' in l.dataset))reveal(l,T);if(v)c[v]++}
document.getElementById('s').textContent=`맞음 ${c.o} · 틀림 ${c.x} · 애매함 ${c.q} · 남음 ${L.length-c.o-c.x-c.q}`}
for(const l of L){const t=l.querySelector('textarea');t.value=(M[l.dataset.id]||{}).m||'';t.oninput=()=>{(M[l.dataset.id]??={}).m=t.value;save()}}
document.addEventListener('click',e=>{const k=e.target.closest('[data-check]');if(k){const l=k.closest('section'),I=[...l.querySelectorAll('.ask input')],no=I.find(i=>!i.value.trim());
if(no){l.querySelector('.r').textContent='빈칸을 모두 적어 주세요. 원문에서 못 찾으면 ‘없음’이라고 적으세요.';no.focus();return}const r=M[l.dataset.id]??={};r.t=I.map(i=>i.value.trim());if(!r.v&&I.length&&I.every(same)){mark(r,'o');r.auto=1}save();draw();return}
const b=e.target.closest('button[data-v]');if(!b)return;const r=M[b.closest('section').dataset.id]??={};mark(r,r.v==b.dataset.v&&!r.auto?'':b.dataset.v);r.auto=0;save();draw()});
document.getElementById('c').onclick=async e=>{const rows=L.map(l=>[l.dataset.id,M[l.dataset.id]||{}]),done=rows.filter(([,r])=>r.v),sec=done.reduce((a,[,r])=>a+(r.s||0),0);
const t=`TITLE: ${done.length}/${rows.length}개, 걸린 시간 ${Math.round(sec/60)}분\\n`+rows.map(([i,r])=>`${i} ${state(r)}${r.t&&r.t.length?` [적은 값 ${r.t.join(' | ')} → ${L.find(l=>l.dataset.id==i).dataset.ok?'같음':'다름'}]`:''}${r.m?' - '+r.m.replace(/\\n/g,' '):''}`).join('\\n');
try{await navigator.clipboard.writeText(t)}catch(_){const a=document.createElement('textarea');a.value=t;document.body.append(a);a.select();document.execCommand('copy');a.remove()}
const left=rows.length-done.length;e.target.textContent=left?`복사됨. 단추를 안 누른 문항 ${left}개`:'복사됨';setTimeout(()=>e.target.textContent='결과 복사',left?4000:1500)};draw()</script></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("questions")
    ap.add_argument("out")
    ap.add_argument("--planted")
    ap.add_argument("--title", default="개발 문항 확인")
    ap.add_argument(
        "--part", default="1/1", help="나눠 확인할 때 몇 번째인지. 종류가 섞이도록 건너뛰며 나눈다"
    )
    args = ap.parse_args()
    metadata = map(
        json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines()
    )
    docs = {m["doc_id"]: ROOT / "data" / m["file"] for m in metadata}
    planted = json.loads(Path(args.planted).read_text(encoding="utf-8")) if args.planted else {}
    items = list(
        spread(
            json.loads(line)
            for line in Path(args.questions).read_text(encoding="utf-8").splitlines()
        )
    )
    part, parts = map(int, args.part.split("/"))
    items, title = items[part - 1 :: parts], args.title + (f" {args.part}" if parts > 1 else "")
    body = "\n".join(card({**item, **planted.get(item["id"], {})}, docs, item) for item in items)
    run = hashlib.sha256(body.encode("utf-8")).hexdigest()[
        :8
    ]  # 문항이 다르면 브라우저에 저장한 것을 나눈다
    Path(args.out).write_text(
        PAGE.replace("RUN", run, 1)
        .replace("TITLE", html.escape(title))
        .replace("HOWTO", HOWTO["table" in items[0]])
        .replace("BODY", body),
        encoding="utf-8",
    )
    print(
        f"문항 {len(items)}개(가리고 적기 {body.count(' data-blind')}개), {Path(args.out).stat().st_size / 1e6:.1f}MB, 자리를 칠하지 못한 인용문 {body.count('자리를 칠하지 못한')}개"
    )


if __name__ == "__main__":
    main()
