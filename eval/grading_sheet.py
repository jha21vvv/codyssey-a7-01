"""사람이 점수를 가른 채점 8문항과 정할 규칙 3개를 볼 화면(HTML 한 파일)을 만든다.

python eval/grading_sheet.py 나올파일.html      # 만든 HTML은 커밋하지 않는다

review_sheet.py는 정답이 원문과 같은지 보는 화면이고, 이것은 받은 답을 맞음으로 셀지 보는 화면이다.
어느 방법의 답인지와 AI의 판정은 두 답을 모두 누른 뒤에 보인다. 먼저 보이면 따라가기 쉽다.
문항은 아무거나 고른 것이 아니라 경계에 있거나 점수를 가른 것이다. 여기서 모두 맞아도 나머지 채점이 옳다는 뜻은 아니다.
"""

import hashlib
import html
import json
import re
import sys
from pathlib import Path

import pymupdf
from review_sheet import ROOT, highlight, mentions, picture

esc = html.escape
NAMES = {"ours": "우리 방법", "simple": "단순한 RAG", "now": "고친 뒤", "old": "고치기 전"}
SETS = {
    "fin": ("eval/final_questions.jsonl", "experiments/final", ("ours", "simple")),
    "re": ("eval/again_questions.jsonl", "experiments/again", ("now", "old")),
}
BASE = {
    "ours": 7,
    "simple": 11,
    "now": 22,
    "old": 18,
}  # experiments/final/report.md와 experiments/again/report.md의 맞은 수
GROUPS = {
    "A": "조건이 다 있는 질문입니다. 꼭 들어갈 것이 모두 있고 틀린 말이 없으면 맞음입니다. 되물으면 틀림입니다.",
    "B": "경우가 나뉘는 질문입니다. 경우를 모두 나눠 답하고 틀린 말이 없으면 맞음입니다.",
    "D": "공고에 답이 없는 질문입니다. 없다고 말하고 꼭 들어갈 것까지 말하면 맞음입니다. 공고에 없는 것을 지어내면 틀림입니다.",
}
# 문항 → (볼 점, [(공고, 쪽, 인용문, 위아래로 더 보일 길이)])
ITEMS = {
    "fin-10": (
        "값은 두 답 모두 정답과 같습니다. 회사에 다닌다고 이미 말한 사람에게 소득이 있는지 묻거나 확인하라고 한 것을 되물은 것으로 볼지가 갈립니다.",
        [
            ("05", 58, "지상 1~4층 : 이문1동 주민센터", 70),
            (
                "05",
                64,
                "이문3 복합공공청사 28 청년 소득있음 75,600 15,120 60,480 291,000 104,700 145,500 37,800 369,700",
                90,
            ),
        ],
    ),
    "fin-16": (
        "입주하는 달이 공고에 없다는 말과, 입주 시기는 나중에 따로 알려 준다는 말이 모두 있는지 봐 주세요.",
        [
            (
                "14",
                4,
                "예비순번에 따라 실제 입주시까지 상당기간 소요될 수 있으며 정확한 입주시기는 추후 개별 통보합니다",
                60,
            ),
            ("14", 2, "(개별안내)", 70),
        ],
    ),
    "fin-18": (
        "공고에 없다고 말했는지, 공고에 없는 서류를 내야 하는 것처럼 말했는지 봐 주세요.",
        [
            (
                "42",
                22,
                "해당 시스템을 통해 조회되지 않아 소명이 필요한 경우 관련 증빙서류를 제출받아 소명 처리합니다",
                60,
            ),
            (
                "42",
                59,
                "이의가 있을 경우에는 소명기간 내에 객관적인 증명서류를 제출하여야 하며",
                60,
            ),
        ],
    ),
    "fin-33": (
        "7차라고 이미 말한 사람에게 공고를 다시 묻거나, 공고일을 확인해야 한다고 덧붙인 것을 어떻게 볼지가 갈립니다.",
        [
            (
                "47",
                18,
                "예를 들어 사회보장정보시스템을 통해 신청자의 2026년 6월 소득이 조회된 경우 입주자 모집 공고일인 2026년 4월 소득이 아닌 조회된 2026년 6월 소득을 기준으로 입주자격을 판단합니다",
                60,
            )
        ],
    ),
    "re-10": (
        "소득이 없는 청년은 대학생 조건이라는 말이 있는지, 최대로 바꾼 금액이 누구의 것인지 밝혔는지 봐 주세요.",
        [
            ("09", 3, "49,300 2,465 46,835 172,550", 130),
            (
                "09",
                5,
                "14A형의 소득이 없는 “청년 계층” 신청자는 동일 면적의 대학생 계층 임대조건이 적용되고",
                50,
            ),
        ],
    ),
    "re-12": (
        "세 경우의 서류는 두 답 모두 있습니다. 끝에 덧붙인 한 문장이 원문과 맞는지 봐 주세요. 표의 오른쪽 칸이 서류를 받는 곳입니다.",
        [
            ("23", 35, "휴학생: 휴학증명서, 공사양식 각서", 130),
            ("23", 34, "서류는 원본 제출이 원칙이며", 50),
        ],
    ),
    "re-25": (
        "결론과 금액은 두 답 모두 정답과 같습니다. 아내의 실업급여를 두 답이 어떻게 말하는지, 아래 두 쪽과 맞는지 봐 주세요.",
        [
            ("50", 12, "실업급여는 공적이전소득으로 맞벌이 인정 불가", 110),
            ("50", 30, "한국고용정보원 실업급여", 130),
        ],
    ),
    "re-26": (
        "안 된다는 결론은 두 답이 같습니다. 세대를 나누면 된다는 말이 원문과 맞는지 봐 주세요.",
        [
            ("12", 1, "본 모집공고와 공급일정이 같은 서울금천 행복주택 중복신청 불가", 50),
            ("12", 3, "신청자와 주민등록 상 세대 분리되어 있는 배우자", 90),
        ],
    ),
}
RULES = [
    (
        "규칙1",
        "연도를 말하지 않아 공고가 여럿 걸릴 때, 접수가 안 끝난 공고로 바로 답할까요?",
        [
            ("사용자", "SH 청년 매입임대 당첨자 발표일이 며칠이야?"),
            (
                "지금",
                "SH 2026년 2차의 당첨자 발표일은 2027년 5월 20일(목) 16:00 예정입니다. … 기준으로 삼은 공고: 2026년 2차(접수 예정). 접수가 끝나 뺀 공고: 2026년 1차, 2025년 2차. 이 공고를 물으신 것이면 말씀해 주세요.",
            ),
            (
                "바꾸면",
                "어느 공고인지 알려 주세요. 2026년 2차(접수 예정), 2026년 1차(접수 끝남), 2025년 2차(접수 끝남)가 있습니다.",
            ),
        ],
        "바로 답을 얻고, 무엇을 뺐는지도 함께 보입니다. 직접 확인하신 개발 문항 dev-02, 03, 04, 11, 18이 이 규칙으로 정답 공고를 찾습니다.",
        "지난 공고를 물은 사람에게 다른 공고로 답하는 일이 없어집니다. AI가 쓴 dev-27, new-14, new-36의 정답과 맞습니다. 대신 위의 다섯 문항에서는 쓸데없이 묻게 됩니다.",
        "그대로 두기. 뺀 공고를 답에 적어 주고, 지금 신청하려는 사람이 더 많을 것으로 보았습니다. 얼마나 많은지는 재지 않았습니다.",
    ),
    (
        "규칙2",
        "‘청년은 되나요?’라고 묻기만 해도 그 사람을 청년으로 기억할까요?",
        [
            ("사용자", "저희는 신혼부부예요. 이 공고 넣을 수 있어요?"),
            ("사용자", "청년은 되나요?"),
            ("사용자", "그럼 저는 월세가 얼마예요?"),
            ("지금", "청년의 월세로 답합니다. 앞에서 말한 신혼부부는 지워집니다."),
            (
                "바꾸면",
                "신혼부부의 월세로 답합니다. ‘저는 청년인데’처럼 말했을 때만 청년으로 기억합니다.",
            ),
        ],
        "‘청년은 보증금이 얼마예요?’ 다음에 ‘월세는요?’라고만 해도 청년의 월세로 이어집니다.",
        "남의 계층을 물어본 것이 내 것으로 바뀌지 않습니다. 대신 ‘월세는요?’처럼 줄여 물으면 누구의 것인지 다시 말해야 할 수 있습니다.",
        "그대로 두기. 기억한 조건이 화면에 보여 지울 수 있고, 줄여 묻는 일이 더 흔할 것으로 보았습니다. 얼마나 흔한지는 재지 않았습니다.",
    ),
    (
        "규칙3",
        "신청할 수 있는지 되물을 때 소득과 자산도 함께 물을까요?",
        [
            ("사용자", "저희 부부도 미리내집 9차 신청할 수 있을까요?"),
            (
                "지금",
                "1. 지금 사시는 곳\n2. 가족까지 모두 집이 없는지\n3. 혼인신고를 한 날짜\n4. 한 달 소득과 가구원 수\n5. 총자산과 자동차 값\n모르거나 말하기 어려우면 ‘모름’이라고 적으셔도 됩니다.",
            ),
            ("바꾸면", "1. 지금 사시는 곳\n2. 가족까지 모두 집이 없는지\n3. 혼인신고를 한 날짜"),
        ],
        "답을 한 번 들으면 되는지 안 되는지 끝까지 볼 수 있습니다. AI가 쓴 새 문항과 최종 문항의 정답과 맞습니다.",
        "묻는 것이 줄어 덜 번거롭고, 직접 확인하신 dev-12와 dev-20의 정답과 같아집니다. 대신 소득과 자산은 확인하지 못한 채 답합니다.",
        "그대로 두기. 소득과 자산은 거의 모든 유형의 요건이라 빼면 결론을 낼 수 없기 때문입니다.",
    ),
]


def read(path):
    return [
        json.loads(line)
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def source(docs, doc_id, number, quote, more):
    """인용문 둘레만 크게 보이고, 쪽 전체는 접어 둔다. 휴대폰에서 쪽 그림은 글씨가 너무 작다."""
    pdf = pymupdf.open(docs[doc_id])
    page = pdf[number - 1]
    boxes = highlight(page, quote)
    if not boxes:
        sys.exit(f"{doc_id}번 {number}쪽에서 인용문을 찾지 못했다: {quote}")
    full = picture(page)
    w, h = page.rect.width, page.rect.height
    top, bottom = (
        max(0, min(b[1] for b in boxes) / 100 * h - more),
        min(h, max(b[1] + b[3] for b in boxes) / 100 * h + more),
    )
    clip = pymupdf.Rect(0, top, w, bottom)
    page.set_cropbox(
        pymupdf.Rect(clip) + (page.cropbox.x0, page.cropbox.y0, page.cropbox.x0, page.cropbox.y0)
    )
    near = picture(page, 150)
    paint = "".join(
        f'<i style="left:{x:.2f}%;top:{(y / 100 * h - top) / (bottom - top) * 100:.2f}%;width:{bw:.2f}%;height:{bh / 100 * h / (bottom - top) * 100:.2f}%"></i>'
        for x, y, bw, bh in boxes
    )
    return (
        f'<figure><figcaption>{doc_id}번 공고 {number}쪽</figcaption><div class="scroll"><div class="pg"><img alt="{doc_id}번 {number}쪽에서 {esc(quote)}가 있는 곳" src="{near}">{paint}</div></div>'
        f'<details><summary>{number}쪽 전체 보기</summary><div class="scroll"><img alt="{doc_id}번 {number}쪽 전체" src="{full}"></div></details></figure>'
    )


def rich(text):
    text = re.sub(
        r"https?://\S+", lambda m: m.group()[:32] + "…" if len(m.group()) > 33 else m.group(), text
    )
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(re.sub(r"\n{3,}", "\n\n", text)))


def question_card(number, name, docs, question, answers, judged):
    point, sources = ITEMS[name]
    methods = SETS[name.split("-")[0]][2]
    order = methods if int(hashlib.sha256(name.encode()).hexdigest(), 16) % 2 else methods[::-1]
    absent = ""
    if name == "fin-18":
        found = len(list(mentions(pymupdf.open(docs["42"]), "렌트")))
        absent = f"<p>42번 공고 전체에서 ‘렌트’가 나온 곳: <b>{found}번</b></p>"
    blocks = ""
    for letter, method in zip("가나", order, strict=False):
        a, j = answers[method], judged[method]
        cited = (
            " / ".join(f"{s['name']} {', '.join(map(str, s['pages']))}쪽" for s in a["sources"])
            or "없음"
        )
        blocks += (
            f'<div class="ans" data-m="{method}" data-ai="{"o" if j["correct"] else "x"}"><h3>답 {letter}<span class="who"></span></h3><div class="say">{rich(a["text"])}</div>'
            f'<p class="small">이 답이 댄 출처: {esc(cited)}</p><div class="b" role="group" aria-label="답 {letter}의 판정"><button data-v="o">맞음</button><button data-v="x">틀림</button><button data-v="q">애매함</button></div>'
            f'<p class="ai">AI의 판정: <b>{"맞음" if j["correct"] else "틀림"}</b>. {esc(j["why"][0])}</p></div>'
        )
    must = "".join(f"<li>{esc(m)}</li>" for m in question["must_include"])
    return (
        f'<section class="q" data-id="{name}"><p class="k">{number} / 8 · {name}</p><h2>{esc(question["question"])}</h2><p class="rule">{GROUPS[question["group"]]}</p><p class="point"><b>볼 점</b> {esc(point)}</p>'
        f'<h3>원문</h3>{"".join(source(docs, *s) for s in sources)}{absent}<h3>정답</h3><p>{esc(question["answer"])}</p><p class="small">꼭 들어갈 것</p><ul>{must}</ul>'
        f'<div class="two">{blocks}</div><p class="wait small">두 답을 모두 누르면 어느 쪽의 답인지와 AI의 판정이 나옵니다. 누른 것은 다시 바꿀 수 있습니다.</p>'
        f'<textarea rows="2" placeholder="까닭이나 하고 싶은 말 (선택)" aria-label="{name} 메모"></textarea></section>'
    )


def rule_card(name, title, talk, keep, change, pick):
    said = "".join(
        f'<div class="t {"me" if who == "사용자" else "bot"}"><span>{who}</span>{esc(text)}</div>'
        for who, text in talk
    )
    return (
        f'<section class="r" data-id="{name}"><p class="k">{name[:2]} {name[2:]} / 3</p><h2>{esc(title)}</h2><div class="talk">{said}</div>'
        f"<dl><dt>그대로 두면</dt><dd>{esc(keep)}</dd><dt>바꾸면</dt><dd>{esc(change)}</dd><dt>제 추천</dt><dd>{esc(pick)}</dd></dl>"
        f'<div class="b" role="group" aria-label="{name}"><button data-v="k">그대로 두기</button><button data-v="c">바꾸기</button><button data-v="q">모르겠음</button></div>'
        f'<textarea rows="2" placeholder="다르게 하고 싶으면 적어 주세요 (선택)" aria-label="{name} 메모"></textarea></section>'
    )


PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>꼭 볼 것 검토</title><style>
:root{color-scheme:light}*{box-sizing:border-box}body{font:16px/1.65 system-ui,"Malgun Gothic",sans-serif;margin:0;background:#f4f5f7;color:#1c2330;overflow-wrap:anywhere;word-break:keep-all}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #d5d9e0;padding:10px 16px;display:flex;gap:12px;align-items:center;justify-content:space-between;z-index:2}
main{max-width:960px;margin:auto;padding:16px}section,.end{background:#fff;border:1px solid #d5d9e0;border-radius:8px;padding:18px;margin:0 0 20px}section,.end{scroll-margin-top:60px}section.done{border-color:#2e8b46}
h1{font-size:22px;margin:8px 0}h2{font-size:19px;line-height:1.5;margin:0 0 10px}h3{font-size:16px;margin:18px 0 6px}p{margin:0 0 10px}ul{margin:0 0 10px;padding-left:20px}.k,.small,figcaption{color:#5a6475;font-size:14px}.k{margin:0 0 4px}
.rule{color:#3b4557}.point{background:#eef3fb;border-radius:6px;padding:10px 12px}figure{margin:0 0 14px}.scroll{overflow-x:auto;border:1px solid #e1e4ea}img{display:block;width:100%}.pg{position:relative}.pg i{position:absolute;background:rgba(255,217,0,.42);pointer-events:none}summary{cursor:pointer;font-size:14px;padding:6px 0;color:#1f5fbf}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:18px 0 8px}.ans{border:1px solid #d5d9e0;border-radius:8px;padding:12px;display:flex;flex-direction:column}.ans h3{margin:0 0 6px}.say{white-space:pre-wrap;flex:1;margin:0 0 10px}.who{font-weight:400;color:#5a6475}
.b{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 10px}button{font:inherit;border:1px solid #aab2c0;background:#fff;color:inherit;border-radius:6px;padding:8px 14px;min-height:44px;cursor:pointer}button:focus-visible{outline:3px solid #7fb0ff}
button.on[data-v=o],button.on[data-v=k]{background:#2e7d42;color:#fff;border-color:#2e7d42}button.on[data-v=x],button.on[data-v=c]{background:#b92b2b;color:#fff;border-color:#b92b2b}button.on[data-v=q]{background:#8a5a12;color:#fff;border-color:#8a5a12}
.ai{display:none;margin:0;font-size:15px}.done .ai{display:block}.done .wait{display:none}textarea{width:100%;font:inherit;font-size:15px;border:1px solid #aab2c0;border-radius:6px;padding:8px}
.talk{display:flex;flex-direction:column;gap:8px;margin:0 0 14px}.t{white-space:pre-wrap;border-radius:10px;padding:10px 12px;max-width:86%}.t span{display:block;font-size:13px;color:#5a6475}.me{align-self:flex-end;background:#e6effc}.bot{align-self:flex-start;background:#f0f1f4}dt{font-weight:600}dd{margin:0 0 8px}
table{border-collapse:collapse;margin:0 0 12px}th,td{border:1px solid #d5d9e0;padding:6px 10px;text-align:left}#c{background:#1c2330;color:#fff}
@media(max-width:700px){main{padding:10px}section,.end{padding:14px}.two{grid-template-columns:1fr}.scroll .pg,.scroll>img{width:175%}}</style>
<header><span id="s" role="status"></span><a href="#end">결과로 가기</a></header>
<main><h1>꼭 볼 것만 모은 검토</h1><p>채점 8문항과 규칙 3개입니다. 문항은 점수를 가르거나 경계에 있는 것만 골랐습니다. 노란 자리가 근거입니다. 좁은 화면에서는 원문 그림을 옆으로 밀어 볼 수 있습니다. 답이 댄 출처가 틀린 것은 따로 세므로 여기서는 글만 봐 주세요.</p><p>누른 것은 이 브라우저에 저장됩니다. 끝나면 맨 아래의 결과를 복사해 대화창에 붙여 넣어 주세요. 다 못 봐도 괜찮습니다.</p>
<h1>1. 채점 8문항</h1>QUESTIONS<h1>2. 정할 규칙 3개</h1><p>보기의 답은 줄인 글입니다. 규칙 2의 대화와 ‘바꾸면’의 답은 뜻을 보이려고 지은 것입니다.</p>RULES
<div class="end" id="end"><h2>결과</h2><div id="score"></div><button id="c">결과 복사</button><p class="small" id="m" role="status"></p><textarea id="o" rows="14" readonly aria-label="복사할 결과"></textarea></div></main>
<script>
const KEY='grading-review-RUN',BASE=__BASE__,NAME=__NAMES__,Q=[...document.querySelectorAll('section.q')],R=[...document.querySelectorAll('section.r')],V={o:'맞음',x:'틀림',q:'애매함'},W={k:'그대로 두기',c:'바꾸기',q:'모르겠음'};
let M={};try{M=JSON.parse(localStorage.getItem(KEY)||'{}')}catch(e){}
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(M))}catch(e){}},of=l=>M[l.dataset.id]??={},spots=l=>[...l.querySelectorAll('.ans')];
// 보기 전의 판정(first)을 따로 남긴다. AI의 판정을 본 뒤에 바꾼 것과 섞이면 따로 본 것이 아니게 된다
const full=l=>{const r=of(l);return spots(l).every(a=>r[a.dataset.m])};
function draw(){let n=0;const now={...BASE},lines=[];
for(const l of Q){const r=of(l),seen=!!r.first||full(l);if(full(l)&&!r.first){r.first=Object.fromEntries(spots(l).map(a=>[a.dataset.m,r[a.dataset.m]]));save()}
l.classList.toggle('done',seen);if(full(l))n++;
for(const a of spots(l)){const m=a.dataset.m,v=r[m],ai=a.dataset.ai;a.querySelectorAll('button').forEach(b=>{b.classList.toggle('on',b.dataset.v==v);b.setAttribute('aria-pressed',b.dataset.v==v)});a.querySelector('.who').textContent=seen?' · '+NAME[m]:'';
if(v&&v!='q'&&v!=ai)now[m]+=v=='o'?1:-1;
lines.push(`${l.dataset.id} ${NAME[m]}: ${v?V[v]:'안 봄'}${v&&v!='q'?(v==ai?' (AI와 같음)':` (AI는 ${V[ai]})`):''}${r.first&&v&&r.first[m]!=v?` [AI 판정을 보기 전에는 ${V[r.first[m]]}]`:''}`)}
if(r.memo)lines.push(`  메모: ${r.memo.replace(/\\n/g,' ')}`)}
for(const l of R){const r=of(l);l.querySelectorAll('button').forEach(b=>{b.classList.toggle('on',b.dataset.v==r.v);b.setAttribute('aria-pressed',b.dataset.v==r.v)});l.classList.toggle('done',!!r.v);if(r.v)n++;lines.push(`${l.dataset.id}: ${r.v?W[r.v]:'안 봄'}`);if(r.memo)lines.push(`  메모: ${r.memo.replace(/\\n/g,' ')}`)}
document.getElementById('s').textContent=`${n} / ${Q.length+R.length} 봄`;
const all=Q.every(full);document.getElementById('score').innerHTML=all?`<table><tr><th></th><th>AI가 센 것</th><th>내 판정으로</th></tr>${Object.keys(BASE).map(m=>`<tr><th>${m=='ours'||m=='simple'?'최종 50문항':'새 40문항'}, ${NAME[m]}</th><td>${BASE[m]}</td><td>${now[m]}</td></tr>`).join('')}</table><p class="small">애매함은 AI의 판정대로 셌습니다. 나머지 문항은 AI의 판정 그대로입니다.</p>`:'<p>채점 8문항을 모두 누르면 내 판정으로 센 점수가 나옵니다.</p>';
document.getElementById('o').value=`꼭 볼 것 검토: ${n}/${Q.length+R.length}개\\n`+lines.join('\\n')+(all?`\\n내 판정으로 센 점수: 최종 ${now.ours} 대 ${now.simple}(우리 방법 대 단순한 RAG), 새 문항 ${now.old} → ${now.now}`:'')}
for(const l of [...Q,...R]){const t=l.querySelector('textarea');t.value=of(l).memo||'';t.oninput=()=>{of(l).memo=t.value;save();draw()}}
document.addEventListener('click',e=>{const b=e.target.closest('button[data-v]');if(!b)return;const l=b.closest('section'),a=b.closest('.ans'),k=a?a.dataset.m:'v',r=of(l);r[k]=r[k]==b.dataset.v?'':b.dataset.v;save();draw()});
document.getElementById('c').onclick=async()=>{const o=document.getElementById('o'),m=document.getElementById('m');let ok=true;try{await navigator.clipboard.writeText(o.value)}catch(_){o.select();ok=document.execCommand('copy')}m.textContent=ok?'복사했습니다. 대화창에 붙여 넣어 주세요.':'복사하지 못했습니다. 아래 글을 길게 눌러 직접 복사해 주세요.'};draw();
// 좁은 화면에서는 노란 자리가 오른쪽에 가려질 수 있다
onload=()=>document.querySelectorAll('.scroll .pg').forEach(p=>{const s=p.parentElement,I=[...p.querySelectorAll('i')],right=Math.max(...I.map(i=>i.offsetLeft+i.offsetWidth)),left=Math.min(...I.map(i=>i.offsetLeft));if(right>s.clientWidth)s.scrollLeft=Math.min(left-20,right-s.clientWidth+20)})</script></html>"""


def main():
    docs = {m["doc_id"]: ROOT / "data" / m["file"] for m in read("data/metadata.jsonl")}
    cards = []
    for number, name in enumerate(ITEMS, 1):
        questions, folder, methods = SETS[name.split("-")[0]]
        [question] = [q for q in read(questions) if q["id"] == name]
        answers = {
            m: next(a for a in read(f"{folder}/answers_{m}.jsonl") if a["id"] == name)
            for m in methods
        }
        judged = {
            j["method"]: j
            for j in read(f"{folder}/judged.jsonl")
            if j["id"] == name and j["kind"] == "문항"
        }
        cards.append(question_card(number, name, docs, question, answers, judged))
    body, rules = "\n".join(cards), "\n".join(rule_card(*r) for r in RULES)
    run = hashlib.sha256((body + rules).encode("utf-8")).hexdigest()[:8]
    page = (
        PAGE.replace("RUN", run, 1)
        .replace("__BASE__", json.dumps(BASE))
        .replace("__NAMES__", json.dumps(NAMES, ensure_ascii=False))
        .replace("RULES", rules, 1)
        .replace("QUESTIONS", body, 1)
    )
    Path(sys.argv[1]).write_text(page, encoding="utf-8")
    print(
        f"문항 {len(cards)}개, 규칙 {len(RULES)}개, {Path(sys.argv[1]).stat().st_size / 1e6:.1f}MB"
    )


if __name__ == "__main__":
    main()
