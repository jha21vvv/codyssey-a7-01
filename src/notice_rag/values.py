"""글에서 금액, 날짜, 비율을 뽑아 근거에 있는 값인지 견준다.

표기가 달라도 같은 값이면 같다: `8,496만 원` = `84,960천원` = 표의 `84,960`, `1월 12일` = `2027. 1. 12.`, `70퍼센트` = `70%`.
값이 근거에 있는지만 본다. 다른 행의 값을 옮긴 것은 잡지 못한다.
"""

import re
from itertools import combinations

# 단위 → (만이나 억 아래의 자리, 만이나 억). `8천2백만`의 8천은 뒤의 만이 붙어야 값이 된다
UNITS = {
    "억": (1, 10**8),
    "천만": (10**3, 10**4),
    "백만": (10**2, 10**4),
    "십만": (10, 10**4),
    "만": (1, 10**4),
    "천": (10**3, 1),
    "백": (10**2, 1),
    "": (1, 1),
}
NUM = r"\d[\d,]*(?:\.\d+)?"
UNIT = r"(?:억|천만|백만|십만|만|천|백)"
AMOUNT = re.compile(
    rf"(?<![\d,.])(?:(?:{NUM}\s*{UNIT}\s*)*{NUM}\s*{UNIT}?\s*원(?!하[시는신면])|{NUM}\s*억(?:\s*(?:{NUM}\s*[천백]\s*)*{NUM}\s*(?:천만|백만|십만|만)|\s*{NUM}\s*천(?!\s*[\d원]))?)"
)
PART = re.compile(rf"({NUM})\s*({UNIT}?)")
DATE = re.compile(
    r"(?:(\d{4})\s*년\s*)?(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일"
    r"|(?<!\d)(\d{4}|(?<=[‘’'])\d{2})[.\-/]\s*(\d{1,2})[.\-/]\s*(\d{1,2})(?!\d)"
    r"|(?<![\d.])(\d{1,2})\.\s*(\d{1,2})\.?\s*(?=\([월화수목금토일]\))"
)
RATIO = re.compile(r"(?<![\d,.])(\d+(?:\.\d+)?)\s*(?:%|퍼센트)")


def number(text):
    return float(text.replace(",", ""))


def amounts(text):
    """→ [(원 단위의 값, 적힌 글)]. 단위가 작아지지 않으면 다른 금액으로 본다. `2억 5천`처럼 만을 빼고 말한 것은 2억 5천만으로 읽는다."""
    out = []
    for m in AMOUNT.finditer(text):
        total, part, below, last = (
            0,
            0,
            float("inf"),
            float("inf"),
        )  # part는 만이나 억이 붙기를 기다리는 수
        for value, unit in PART.findall(m[0]):
            digit, scale = UNITS[unit]
            if unit == "천" and m[0].endswith("천"):  # `2억 5천`만 이렇게 끝난다
                scale = 10**4
            if number(value) * digit >= below or scale >= last:
                out.append((round(total + part), m[0]))
                total, part, last = 0, 0, float("inf")
            part, below = part + number(value) * digit, digit
            if scale > 1:
                total, part, below, last = total + part * scale, 0, float("inf"), scale
        out.append((round(total + part), m[0]))
    return out


def dates(text):
    """→ [((연도 또는 None, 월, 일), 적힌 글)]. 연도 없이 점으로 적은 것은 뒤에 요일이 올 때만, 두 자리 연도는 `’24.6.25`처럼 따옴표가 있을 때만 날짜로 본다."""
    out = []
    for m in DATE.finditer(text):
        year, month, day = (
            m.group(1, 2, 3) if m[2] else m.group(4, 5, 6) if m[4] else (None, *m.group(7, 8))
        )
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            year = year and int(year) + (2000 if len(year) == 2 else 0)
            out.append(((year, int(month), int(day)), m[0].strip()))
    return out


def ratios(text):
    return [(float(m[1]), m[0]) for m in RATIO.finditer(text)]


# ---- 근거에 있는지 견줄 때만 더 읽는 표기. 조건을 뽑을 때(understand)는 위의 것만 쓴다
MARK = r"\s*(?:\([월화수목금토일]\))?\s*(?:\d{1,2}:\d{2})?\s*(?:[~∼～〜]|부터)\s*"  # 범위의 두 끝 사이. `4월 10일, 13일, 14일`처럼 접수기간 안의 날을 늘어놓은 맞는 답이 있어 쉼표는 읽지 않는다
PLAIN = re.compile(
    rf"(?<![\d,.])(?<!억)(?<!억 )(?:{NUM}\s*(?:천만|백만|십만|만)(?!\s*(?:원|\d|[천백억]|명|호|가구|세대|건|대|㎡|평))|\d{{1,3}}(?:,\d{{3}}){{2,}}(?![\d,]|\s*(?:원|[천백만억]))"
    r"|\d{1,3}(?:,\d{3})+(?=\s*(?:입니다|이에요|예요|이하|이상|정도)))"
)  # `5,500만입니다`, `55,000,000입니다`
FROM = re.compile(
    rf"(?<![\d,.])(?<!억)(?<!억 )({NUM})\s*({UNIT}?)(?=\s*[~∼～〜]\s*{NUM}\s*({UNIT}?)\s*원)"
)  # `9,900만~1,000만 원`의 앞
FROM_RATIO = re.compile(
    r"(?<![\d,.])(\d+(?:\.\d+)?)(?=\s*[~∼～〜]\s*\d+(?:\.\d+)?\s*(?:%|퍼센트|프로))|(?<![\d,.])(\d+(?:\.\d+)?)\s*프로(?!그|젝|세|필)"
)
DAYS = re.compile(
    rf"(?:(\d{{4}})\s*년\s*)?(?<!\d)(\d{{1,2}})\s*월\s*(\d{{1,2}})\s*일?{MARK}(\d{{1,2}})\s*일(?!\s*(?:간|이내|내|동안|안|째|후|전|차|정도))"
)  # `1월 11~13일`
SHORT_DATE = re.compile(
    r"(?<![\d.])(2\d)\.\s*(\d{1,2})\.\s*(\d{1,2})(?!\d|\.\d|\s*(?:㎡|%))"
)  # 따옴표 없는 `26.9.28.`
TO_DATE = re.compile(
    rf"(?<=\d)\.\s*\d{{1,2}}\.?{MARK}(\d{{1,2}})\.\s*(\d{{1,2}})(?!\d|\s*(?:㎡|%))"
)  # `1.11.~1.13.`의 뒤
DASH = r"[-‐‑‒–—−]"
PHONE = re.compile(
    rf"(?<![\d-])(?:0\d{{1,2}}\)?[\s.\-]*\d{{3,4}}|1[5-9]\d{{2}})\s*{DASH}\s*\d{{4}}(?![\d-])"
)  # `02-2086-9800`, `(02)2086-9800`, `1600–3456`
# 붙임표 없이 적은 번호. 앞에 전화나 부서를 뜻하는 말이 있거나 뒤에 `로 문의`가 오고, 번호 바로 뒤가 조사나 부호일 때만 읽는다. `콜센터 130석`, `전화 2026년`은 번호가 아니다
SHORT = r"1\d{2}|\d{4}"
DIALED = rf"(?:0\d{{1,2}}[\s.)]{{0,2}}\d{{3,4}}[\s.]?\d{{4}}|1[5-9]\d{{2}}[\s.]?\d{{4}}|{SHORT})"
ASKED = r"(?:전화|문의|연락|상담)"
CALLED = re.compile(
    rf"(?:콜\s*센터|고객\s*(?:만족\s*|지원\s*)?센터|상담\s*(?:센터|실|원)|전화(?:\s*번호)?|문의(?:처)?|담당(?:자|\s*부서)?|연락처|유선|대표\s*번호|ARS|국번\s*없이|[☎☏])\s*(?:번호)?(?:은|는|이|가)?[\s(:：☎☏*|]*({DIALED})"
    r"(?!\d|\s*[.~∼:/,]\s*\d)(?=\s*번?\s*(?:$|[()|*.,;!?·\]]|으로|로|에|이나|나|은|는|이|가|을|를|와|과|및|또는|도|입니다|예요))"
    rf"|(?<![\d,.\-])({DIALED})\s*번?\s*(?:으로|로|에)\s*{ASKED}"
    rf"|[가-힣A-Za-z]\s*\(\s*(?!19\d\d|20[0-4]\d)(\d{{4}})\s*\)(?=[^.!?\n]{{0,25}}{ASKED}|\s*(?:에게|으로|로)\s*확인)",
    re.M,
)  # `매입주택공급부(1234)로 문의`. 연도는 뺀다
# 단위 없이 적은 숫자(표의 칸). 단위가 붙은 `34,500만원`은 amounts가 그 단위로만 읽고, `1,609세대`는 금액이 아니다
BARE = re.compile(
    rf"(?<![\d,.])\d{{1,3}}(?:,\d{{3}})+(?!,?\d|\.\d|\s*(?:[천백만억]\s*)?원(?!룸|하[시는신면])|[^\S\n]*(?:[천백만억]|호|세대|가구|명|㎡|건|[~∼～〜]\s*{NUM}\s*[천백만억원]))"
)
IN_THOUSAND, IN_MAN = (
    re.compile(
        rf"[(（\[]\s{{0,3}}(?:단위\s{{0,3}}[:：]?\s{{0,3}})?{u}\s*원\s*[)）\]]|단위\s*[:：]\s*{u}\s*원"
    )
    for u in "천만"
)
SAID_IN_MAN = re.compile(
    r"(?:보증금|전세금?)\s*(\d{1,3}(?:,\d{3})+)\s*에\s*(?:월세?\s*)?\d{1,3}(?![\d,])"
)  # `보증금 5,000에 월세 30`


def fits_calendar(month, day):
    return 1 <= int(month) <= 12 and 1 <= int(day) <= 31


KINDS = ("금액", "날짜", "비율", "전화")


def items(text, bare=True):
    """→ [(종류, 값, 적힌 글)]. 범위의 두 끝, `원`이 없는 금액, 전화번호까지 읽는다. bare가 거짓이면 단위가 전혀 없는 `1,170,000`은 읽지 않는다(근거의 것은 bare_amounts가 단위를 보고 읽는다)."""
    text = text.replace("**", "")  # `**3,450**만원`
    phones = PHONE.findall(text) + ["".join(m) for m in CALLED.findall(PHONE.sub("◇", text))]
    out = [("금액", a, t) for a, t in amounts(text)] + [
        ("전화", re.sub(r"\D", "", t), t) for t in phones
    ]
    for m in PLAIN.finditer(text):
        found = amounts(m[0] + "원") if bare or m[0].endswith("만") else []
        out += [
            ("금액", a, m[0]) for a, _ in found if a >= 10**5
        ]  # `3만 충족하면`의 3만은 금액이 아니다
    for m in FROM.finditer(text):
        out += [
            ("금액", a, m[0])
            for a, _ in amounts(m[1] + (m[3] if m[2] in ("", m[3][:1]) else m[2]) + "원")
        ]  # `100~200만 원`의 앞은 100만, `5천~8천만 원`의 앞은 5천만이다
    out += [("날짜", d, t) for d, t in dates(text)] + [("비율", r, t) for r, t in ratios(text)]
    out += [("비율", float(m[1] or m[2]), m[0]) for m in FROM_RATIO.finditer(text)]
    for m in DAYS.finditer(text):
        out += [
            ("날짜", (m[1] and int(m[1]), int(m[2]), int(day)), m[0].strip())
            for day in m.group(3, 4)
            if fits_calendar(m[2], day)
        ]
    out += [
        ("날짜", (2000 + int(m[1]), int(m[2]), int(m[3])), m[0])
        for m in SHORT_DATE.finditer(text)
        if fits_calendar(m[2], m[3])
    ]
    out += [
        ("날짜", (None, int(m[1]), int(m[2])), f"{m[1]}. {m[2]}")
        for m in TO_DATE.finditer(text)
        if fits_calendar(m[1], m[2])
    ]
    return list({i[:2]: i for i in reversed(out)}.values())[
        ::-1
    ]  # 같은 값은 먼저 읽은 글로 한 번만 센다


RULE = re.compile(r"\|(?:\s*:?-{3,}:?\s*\|)+")  # 머리글 아래의 구분선
UNIT_NAME = re.compile(
    r"[(（\[]\s{0,3}(?:단위\s{0,3}[:：]?\s{0,3})?([천만]?)\s{0,3}원\s{0,3}[)）\]]"
)  # 열 이름의 `(천원)`, `(천 원)`


def row_cells(line):
    return re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))


def unit_in(*cells):
    """칸에 적힌 단위. 없거나 둘 이상이면 None"""
    found = {UNITS[u][0] * UNITS[u][1] for cell in cells for u in UNIT_NAME.findall(cell)}
    return found.pop() if len(found) == 1 else None


def with_units(text):
    """→ [(글 토막, 단위 또는 None)]. 표의 칸은 그 열 이름에 적힌 단위로, 열에 없으면 그 줄의 다른 칸에 적힌 단위로 읽는다. 알 수 없으면 None.

    글자 수로 자른 청크라 표의 첫 줄은 앞이, 마지막 줄은 뒤가 잘려 있다. 남은 칸이 어느 열인지 확실할 때만 맞춘다.
    """
    lines, out, units = text.rstrip().split("\n"), [], None
    for n, line in enumerate(lines):
        above, last = lines[n - 1].strip() if n else "", n == len(lines) - 1
        cells = row_cells(line)
        if RULE.fullmatch(line.strip()):
            names = row_cells(above)
            if RULE.fullmatch(
                above
            ):  # 구분선의 중간에서 시작한 청크는 앞에 되풀이한 열 이름을 그대로 쓴다
                pass
            elif len(names) == len(cells):
                units = [unit_in(name) for name in names]
            elif units and len(units) != len(cells):  # 머리글의 중간에서 시작한 것도 그렇다
                units = None
            continue
        if (
            "|" not in line or not last and RULE.fullmatch(lines[n + 1].strip())
        ):  # 표 밖의 줄이나 머리글
            units = units if "|" in line or not line.strip() else None
            out.append((line, None))
            continue
        whole, mine = len(units or ()), [None] * len(cells)
        opened, closed = line.startswith("|"), line.rstrip().endswith("|")
        if whole == len(cells):
            mine = units
        elif whole > len(cells):
            if closed and (not opened or above.endswith(line.strip())):  # 앞이 잘린 줄
                mine = units[-len(cells) :]
            elif (
                opened
                and last
                and (not closed or RULE.fullmatch(above) or len(row_cells(above)) == whole)
            ):  # 뒤가 잘린 줄
                mine = units[: len(cells)]
        row_unit = unit_in(*cells)
        out += [(cell, unit or row_unit) for cell, unit in zip(cells, mine, strict=False)]
    return out


def bare_amounts(text):
    """단위 없이 적은 숫자가 될 수 있는 금액. 글 하나(청크)씩 본다.

    표의 칸은 그 열의 단위로만 읽는다. 단위를 알 수 없으면 원과 천원으로 모두 읽는데, 열 이름에 `(만원)`이 있는 글은 만원과 원으로, `(천원)`도 함께 있으면 셋으로 읽는다.
    """
    man = bool(IN_MAN.search(text))
    units = (
        1,
        *([10**3] if not man or IN_THOUSAND.search(text) else []),
        *([10**4] if man else []),
    )
    return {
        round(number(n) * u)
        for piece, unit in with_units(text)
        for n in BARE.findall(piece)
        for u in ((unit,) if unit else units)
    } | {round(number(n) * 10**4) for n in SAID_IN_MAN.findall(text)}


def missing_items(answer, sources):
    """답의 값 가운데 sources(근거와 질문)의 어디에도 없는 것 → [(종류, 값, 적힌 글)]"""
    text = "\n".join(sources)
    found = {kind: {v for k, v, _ in items(text, bare=False) if k == kind} for kind in KINDS}
    found["금액"] |= {a for source in sources for a in bare_amounts(source.replace("**", ""))}
    found["전화"] |= set(
        re.findall(r"(?<![\d,.\-])\d{3,4}(?![\d\-]|,\d|\.\d)", text)
    )  # 근거의 짧은 번호는 전화라는 말과 떨어져 있어도 된다

    def same_day(a, b):
        return a[1:] == b[1:] and (None in (a[0], b[0]) or a[0] == b[0])

    def known(kind, value):
        return (
            any(same_day(value, d) for d in found[kind]) if kind == "날짜" else value in found[kind]
        )

    told = [
        u for u, name in ((10**3, IN_THOUSAND), (10**4, IN_MAN)) if name.search(answer)
    ]  # 답에 `(천원)`이라고 밝히고 숫자만 적은 것

    def in_told(kind, value, text):
        return (
            kind == "금액"
            and re.fullmatch(r"[\d,]+", text)
            and any(value * u in found[kind] for u in told)
        )

    answered = [i for line in answer.splitlines() for i in items(line)]  # 줄을 넘는 값은 없다
    return sorted(
        (i for i in answered if not known(*i[:2]) and not in_told(*i)),
        key=lambda i: KINDS.index(i[0]),
    )


def unsupported(answer, sources):
    """답의 금액·날짜·비율·전화번호 가운데 sources(근거와 질문)의 어디에도 없는 것 → [적힌 글]"""
    return list(dict.fromkeys(t for _, _, t in missing_items(answer, sources)))


# 셈을 드러내는 말. 이것이 없으면 값이 우연히 맞아떨어져도 셈으로 보지 않는다
ADDED = re.compile(r"[+＋=]|더하|더한|합치|합쳐|합친|합하|합해|합한|합산|합계|총합|합은|합이")
SUBTRACTED = re.compile(r"[−=]|\d\S*\s-\s|빼|뺀|차이|차액|보다")
MULTIPLIED = re.compile(
    r"[×=]|\d\s*[x*]\s*\d|곱|의\s*\d+(?:\.\d+)?\s*%|\(\s*약?\s*\d+(?:\.\d+)?\s*%\s*\)"
)  # `계약금(10%): 100만 원`
RATES_WORKED = re.compile(r"[+＋=]|더하|더한|가산|%p|포인트|빼|뺀|차이|보다")
MONTHS, YEARLY = (
    re.compile(r"(\d+)\s*(?:개월|달)"),
    re.compile(r"연봉|연\s*소득|연간|1년"),
)  # `20만 원 × 12개월`, `연봉 3,600만 원이면 월 300만 원`
RATE_A_YEAR = r"(?:원|만|억)\s*\)?\s*[×x*]\s*(?:연\s*)?(\d+(?:\.\d+)?)\s*(?:%|퍼센트)\s*\)?\s*[÷/]\s*12(?!\d|\s*월)(?:\s*개월)?\s*\)?\s*[=≒≈]\s*(?:매?월\s*)?(?:약\s*)?"  # `1,200만원 × 3.5% ÷ 12개월 = 35,000원`. 보증금을 바꿀 때 달라지는 월세
A_TWELFTH = r"([원만억])\s*\)?\s*[÷/]\s*12(?!\d|\s*월)(?:\s*개월)?\s*\)?\s*[=≒≈]\s*(?:매?월\s*)?(?:약\s*)?"  # `420,000원 ÷ 12 = 35,000원`
GAP = r"\s*(?:만큼|정도|가량)?\s*(?:을|를|이|가|씩)?\s*(?:더\s*)?(?:많|(?:넘|초과)(?!으면|하면|는\s*경우|할|하는|\s*시)|높|낮|적[습은어게]|부족|모자|남[습은아았]|(?:의\s*)?여유|저렴|덜|더\s|못\s*미|싸|쌉|비싸|비쌉|비싼|넉넉|아[끼낄]|줄어|늘어|올[랐라]|내[렸려])"  # `273,027원 많습니다`
RATE_THEN = r"(?<![\d,.])(\d+(?:\.\d+)?)\s*(?:%|퍼센트)\s*\)?\s*(?:에\s*해당(?:하는|되는)|이면|면|는|은|인|이|가|로|:|\()?\s*(?:약\s*)?"  # `계약금 10%는 500만 원`, `잔금 90%(4,500만 원)`. 비율에 바로 이어 적은 금액
LIMIT_IS = re.compile(
    r"(?:기준|한도|상한)(?:액|금액)?\s*(?:은|는)\s((?:[^.?!]|\.(?=\d))*)"
)  # `소득 기준은 월 550만 원 이하입니다`
REST = r"(?:나머지|잔금|잔액)\S{0,3}\s*"  # `나머지 900만 원은 입주할 때`


def in_order(line):
    """한 줄의 금액을 적힌 차례대로. 같은 금액이 두 번 나오면 두 번 센다(`480만 + 200만 + 110만 = 790만 원`)"""
    found, taken = [], []
    for m in [*AMOUNT.finditer(line), *PLAIN.finditer(line)]:
        if not any(start < m.end() and m.start() < end for start, end in taken):
            taken.append(m.span())
            found += [(m.start(), a) for a, _ in amounts(m[0] if m.re is AMOUNT else m[0] + "원")]
    return [a for _, a in sorted(found, key=lambda x: x[0])]


def unexplained_items(answer, sources, said=()):
    """missing_items 가운데 셈이 드러난 것을 뺀 나머지. 셈으로 보는 것은 다음뿐이고, 쓰는 값은 모두 근거에 있거나 앞에서 셈한 것이어야 한다.

    셈의 재료는 답에 적힌 값이다. said(사용자의 말과 파악한 조건)를 주면 거기 적힌 금액도 쓴다. `계약금 10%는 얼마예요?`에 밑값을 되풀이하지 않고 답할 수 있다.
    다만 `기준은 … 이하`라고 적은 값은 사용자의 금액을 더하거나 빼거나 12배 해서 맞아도 셈으로 보지 않는다. 공고의 기준은 근거에 있어야 한다.
    근거에만 있는 값은 쓰지 않는다. 값이 많아 우연히 맞아떨어지기 쉽다.

    - 더하기: 같은 줄의 바로 앞에 이어 적은 금액의 합. 더한다는 말이 있으면 답의 어디든 이어 적은 금액의 합(`합치면 790만 원입니다(110만 원, 480만 원, 200만 원)`)
    - 빼기: 뺀다는 말이나 `보다`가 있거나 값의 앞에 `나머지`, 뒤에 `많다, 넘는다`가 붙은, 금액 둘의 차이
    - 곱하기: 같은 줄에 있는 금액과 비율의 곱. 곱한다는 말이 있으면 다른 줄의 금액도, 비율에 바로 이어 적은 금액이면 사용자가 말한 금액도 된다. 적힌 개월을 곱한 것, `금액 × 비율 ÷ 12 = `의 바로 뒤에 적은 몫과, 연 소득을 말한 줄에서 12로 곱하거나 나눈 것
    - 비율: 더하거나 뺀다는 말이 있는 줄에 함께 적힌 비율 둘의 합과 차이
    """
    answer = answer.replace("**", "")
    left, lines = missing_items(answer, sources), answer.splitlines()

    def near(value, some):
        return any(abs(value - x) <= 1 for x in some)

    given = {a for text in said for a, _ in amounts(text)}
    given_sums = (
        [sum(some) for n in (2, 3) for some in combinations(sorted(given), n)]
        if len(given) <= 8
        else []
    )  # `저 300만 원, 남편 250만 원` → `합쳐 550만 원`
    for _ in range(2):  # 더한 값에서 다시 뺀 값(기준을 넘은 금액)도 읽는다
        if not left:
            break
        bad, fine = {i[:2] for i in left}, set()
        whole = [a for line in lines for a in in_order(line)]

        def good(some):
            return all(("금액", a) not in bad or ("금액", a) in fine for a in some)

        written = {
            v for line in lines for k, v, _ in items(line) if k == "금액" and (k, v) not in bad
        }
        money = written | given
        for line in lines:
            row, rates = (
                in_order(line),
                {v for k, v, _ in items(line) if k == "비율" and (k, v) not in bad},
            )
            for kind, value, text in items(line):
                if (kind, value) not in bad:
                    continue
                if kind == "금액":
                    limit = (m := LIMIT_IS.search(line)) and re.search(
                        rf"^(.*?){re.escape(text)}\s*(?:이하|이내|미만)", m[1]
                    )
                    limit = bool(limit) and not amounts(limit[1])  # 기준이라고 적은 첫 금액이다
                    ahead = row[: row.index(value)] if value in row else row
                    runs = [sum(ahead[n:]) for n in range(len(ahead) - 1) if good(ahead[n:])]
                    if ADDED.search(line):
                        runs += [] if limit else given_sums
                        runs += [
                            sum(whole[n:m])
                            for n in range(len(whole))
                            for m in range(n + 2, min(n + 8, len(whole)) + 1)
                            if value not in whole[n:m] and good(whole[n:m])
                        ]
                    gaps = (
                        [abs(a - b) for a, b in combinations(written if limit else money, 2)]
                        if SUBTRACTED.search(line)
                        or re.search(re.escape(text) + GAP, line)
                        or re.search(REST + re.escape(text), line)
                        else []
                    )
                    parts = [
                        a * r / 100
                        for a in (
                            money if MULTIPLIED.search(line) else [a for a in row if a in money]
                        )
                        for r in rates
                    ]
                    parts += [
                        a * float(m[1]) / 100
                        for m in re.finditer(RATE_THEN + re.escape(text), line)
                        if float(m[1]) in rates
                        for a in given
                    ]
                    parts += [
                        a * float(m[1]) / 1200
                        for m in re.finditer(RATE_A_YEAR + re.escape(text), line)
                        if float(m[1]) in rates
                        for a in in_order(line[: m.start(1)])[-1:]
                        if a in money
                    ]  # 식에 적은 그 금액과 비율로만 셈한다
                    parts += [
                        a / 12
                        for m in re.finditer(A_TWELFTH + re.escape(text), line)
                        for a in in_order(line[: m.end(1)])[-1:]
                        if good([a])
                    ]  # 앞의 식에서 나온 1년치를 12로 나눈 것
                    parts += (
                        [a * int(n) for a in money for n in MONTHS.findall(line)]
                        if MULTIPLIED.search(line)
                        else []
                    )
                    parts += (
                        [x for a in (written if limit else money) for x in (a * 12, a / 12)]
                        if YEARLY.search(line)
                        else []
                    )
                    if near(value, runs + gaps + parts):
                        fine.add((kind, value))
                elif (
                    kind == "비율"
                    and RATES_WORKED.search(line)
                    and near(
                        value * 100,
                        [x * 100 for a, b in combinations(rates, 2) for x in (a + b, abs(a - b))],
                    )
                ):
                    fine.add((kind, value))
        left = [i for i in left if i[:2] not in fine]
    return left


def unexplained(answer, sources, said=()):
    return list(dict.fromkeys(t for _, _, t in unexplained_items(answer, sources, said)))
