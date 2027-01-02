"""정규화한 표로 여러 공고를 조회하고 견주기.

    python -m notice_rag.lookup "SH 행복주택 3차 신청 기간" --env-file 저장소_밖의_설정_파일

LLM은 질문에서 조건을 뽑는 데만 쓴다. 공고 고르기, 거르기, 계산, 답의 글은 모두 코드가 한다 (D-009). 그래서 답의 값은 CSV에 있는 값뿐이다.
- `확인 필요`인 줄은 쓰지 않고, 줄이 없는 공고는 이름과 까닭을 적는다. 평균 금액은 평균이라고 적는다. 호수는 units_group마다 한 번만 센다.
- 보증금과 임대료, 공급 호수, 일정만 답한다. 자격과 서류 같은 것은 글에서 찾는다.
"""

import argparse
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from notice_rag.notices import NOT_OPENED, Catalog, Choice, at_complex, in_region, squeeze, titled

SUPPLY, SCHEDULE = {"보증금과 임대료", "공급 호수"}, {"일정"}
SHOW = 30  # 공고 하나에서 줄마다 보일 수. 넘으면 범위와 앞의 줄만 보이고 몇 줄을 줄였는지 적는다
SUPPLY_WORDS = (
    ("재공급", "재공급"),
    ("신규", r"신규|새로\s*(?:나온|공급\S*)\s*(?:단지|집|주택|아파트)"),
)  # 표의 공급 구분 → 질문의 말


def short_area(text):
    return re.sub(
        r"\d+\.\d{5,}", lambda m: f"{float(m[0]):.4f}".rstrip("0").rstrip("."), text
    )  # 엑셀의 `80.540000000000006`은 80.54다


UNIT_NO = re.compile(r"(\d+동)\s*(\d+호)")
ROOM_NO = re.compile(
    r"(?<![\d,동])(\d{3,4}호)(?!\s*(?:모집|공급|선))"
)  # `성지빌라 201호`. 단지를 말했을 때만 호실로 읽는다
LIVING = re.compile(
    r"(?:우리|사는|살던)\s*집\S*\s*\d{3,4}호|\d{3,4}호\S*\s*(?:지금|현재)?\s*(?:사는|살고(?!\s*싶)|살아요|살았|살던|거주\s*(?:중|하고)|세\s*들)"
)  # `301호 사는데`. 묻는 집이 아니라 지금 사는 집이다
PLANNED = "공급예정(참고용) 목록"  # 최종 목록이 아닌 주택목록의 줄에 적힌 말(33번)
WITH_VAT = re.compile(r"부가세 포함 월 임대료 ([\d,]+)원")


def unit_key(text):
    return re.sub(
        r"(?<!\d)0+(?=\d)", "", squeeze(text)
    )  # 같은 집을 `0201호`와 `201호`로 다르게 적은 표가 있다


BLANK_IS_UNKNOWN = {
    "공급 구분": "supply_type",
    "동호": "unit_no",
}  # 표에 이 칸이 모두 비었으면 거르지 않는다
UP, DOWN = "최대전환(보증금↑)", "최대전환(보증금↓)"
# 질문의 계층 → 표의 대상에서 찾을 낱말. 표는 공고마다 `청년 소득있음`, `신혼부부·한부모가족`처럼 다르게 적는다
GROUP_WORDS = {
    "대학생": ("대학생",),
    "청년": ("청년",),
    "사회초년생": ("사회초년생", "청년"),
    "신혼부부": ("신혼",),
    "예비신혼부부": ("신혼",),
    "한부모가족": ("한부모", "신혼"),
    "신생아 가구": ("신생아",),
    "고령자": ("고령자",),
    "주거급여수급자": ("주거급여",),
    "산업단지 근로자": ("산업단지",),
}
# 질문의 말 → 일정의 단계. 앞에서부터 본다
EVENT_WORDS = (
    (r"서류\s*(?:심사|제출)?\s*대상자(?:\s*(?:명단|발표))*", "서류제출 대상자 발표"),
    (r"서류", "서류제출"),
    (r"당첨|발표", "당첨자 발표"),
    (r"계약", "계약체결"),
    (r"입주(?!자)", "입주"),
    (r"자격\s*검증|소명", "자격검증·소명"),
    (r"주택\s*(공개|개방)|집\s*보", "주택공개"),
    (r"신청|접수|청약|마감|끝나", "신청접수"),
)


# 임대조건 표에 없는 것을 묻는 말. 물은 항목이 `보증금과 임대료`로 뽑혀도 글에서 찾아야 한다
DOORS = 5  # 한 곳의 집이 이만큼까지면 집의 수 대신 동호를 적는다
NOT_IN_TABLE = re.compile(
    r"시세|할증|비율|이율|(?<![가-힣])이자(?!로)|전환율|인상|(?<![가-힣])인하|연체|위약|관리비|대출|융자|재계약|갱신|몇\s*(?:%|퍼센트|프로)|납부|분납|거주\s*기간|오래\s*(?:살|거주)|(?<![가-힣\d])몇\s*년(?!\s*(?:도|생))|계좌|환불|돌려\s*받|감면|상호\s*전환|(?:보증금|월세|임대료)(?:으로|로)\s*(?:돌리|돌릴|돌려|바꾸|바꿀|바꿔|전환)"
)
ASKS_AMOUNT = re.compile(
    r"보증금|임대료|월세|전세금|호수|몇\s*(?:호|집|채|세대)|가격|임대조건\s*(?:이랑|하고|과|와|및|,)"
)
HOW_MUCH, OF_WHAT = (
    re.compile(r"얼마"),
    re.compile(
        rf"(?:{NOT_IN_TABLE.pattern})\S*\s*(?:(?:대비|보다|한\s*달에?|매달|월|보통|대략|대충)\s*)*$"
    ),
)  # `전세 얼마고`의 얼마는 표의 값, `할증비율은 얼마`의 얼마는 아니다


AND_ALSO = re.compile(
    r"(?![^가-힣]*신청하고)[^.?!]{0,10}?(?:이랑|랑|하고|[와과]\s|및|,|·)[^.?!]{0,4}"
)


def events_asked(question):
    """물은 일정의 단계. 앞의 것이 먼저고, `서류 제출이랑 계약은 언제`처럼 이어서 댄 것은 함께 고른다. 하나만 고르면 나머지를 빠뜨리고도 말하지 않는다."""
    taken = []
    for pattern, event in EVENT_WORDS:
        m = next(
            (
                m
                for m in re.finditer(pattern, question)
                if not any(a < m.end() and m.start() < b for a, b, _ in taken)
            ),
            None,
        )
        if m:
            taken.append((*m.span(), event))
    spans = sorted(taken)
    linked = {
        event
        for a, b in zip(spans, spans[1:], strict=False)
        if AND_ALSO.fullmatch(question[a[1] : b[0]])
        for event in (a[2], b[2])
    }
    first = taken[0][2] if taken else None
    return [
        event for _, event in EVENT_WORDS if event == first or first in linked and event in linked
    ]


def groups_said(text):
    """`청년으로 넣으면`처럼 신청할 계층을 댄 말 → [계층]. `청년 매입임대` 같은 공고의 이름은 읽지 않는다."""
    return [
        g
        for g in GROUP_WORDS
        if re.search(
            rf"(?<![가-힣]){g}(?:\s*계층)?(?:으로|로|이에요|예요|인데|입니다|이면|이고|이라)(?![가-힣])",
            text,
        )
    ]


def beyond_table(question):
    """→ (표에 없는 것을 묻는지, 표의 값도 함께 묻는지). `할증비율은 몇 %`는 (참, 거짓), `보증금이랑 관리비는`은 (참, 참)"""
    return bool(NOT_IN_TABLE.search(question)), bool(ASKS_AMOUNT.search(question)) or any(
        not OF_WHAT.search(question[: m.start()]) for m in HOW_MUCH.finditer(question)
    )


@dataclass
class Section:
    """공고 하나의 답. rows는 답에 쓴 CSV의 줄이다."""

    doc_id: str
    name: str
    topic: str  # 임대조건 또는 일정
    rows: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    why: str = ""  # 답할 줄이 없는 까닭
    notes: list = field(default_factory=list)


@dataclass
class Answer:
    sections: list
    notes: list  # 무엇으로 보았는지
    left_out: list  # [(공고 이름, 까닭)]
    compared: list  # 공고끼리 견준 줄
    unanswered: list  # 표로 답할 수 없는 물은 항목


def won(value):
    value = int(value)
    if value % 1000 or not value:
        return f"{value:,}원"
    man, rest = divmod(value, 10**4)
    return f"{man:,}만 원" if not rest else f"{man:,}만 {rest:,}원" if man else f"{rest:,}원"


def source(row):
    if row["page"]:
        return f"{row['page']}쪽"
    page = f"{row['source_page']}쪽 " if row.get("source_page") else ""
    return f"{row['source_file']} {page}{row['source_row']}번"


def usable(rows):
    """→ (쓸 줄, `확인 필요`라 뺀 줄의 수)"""
    kept = [r for r in rows if r["status"] == "ok"]
    return kept, len(rows) - len(kept)


def types_of(text):
    """`36A,B`, `26A, 26B`처럼 한 칸에 적은 주택형들 → {36a, 36b}. 숫자가 없는 뒤의 것에는 앞의 숫자를 붙인다. 하나뿐이면 그대로다."""
    number = re.match(r"\d*", text.strip())[0]
    return {
        squeeze(p if re.match(r"\s*\d", p) else number + p) for p in text.split(",") if p.strip()
    } | {squeeze(text)}


def fits_type(row, value):
    """`22㎡`, `29형`, `36B` → 표의 주택형이나 넓이의 정수 부분"""
    want = re.sub(r"(㎡|m2|제곱미터|형|타입)$", "", squeeze(value))
    areas = re.findall(r"\d+(?:\.\d+)?", short_area(row["area_raw"]))
    return (
        want in types_of(row["housing_type"])
        or want in areas
        or (re.fullmatch("[0-9]{1,4}", want) and any(int(float(a)) == int(want) for a in areas))
    )


def at_unit(row, value):
    """`102동201호`, `201호` → 표의 동호. 동을 단지 이름에 적은 목록도 있다(`서도휴빌(2차) 102동`의 0201호)."""
    return any(
        re.search(rf"(?<!\d){value}", unit_key(text))
        for text in (row["unit_no"], f"{row['complex_name']} {row['unit_no']}")
        if text is row["unit_no"] or row["complex_name"].endswith("동")
    )


def rooms_in(question):
    """단지를 말한 질문의 호수 → [`201호`]. 지금 사는 집의 호수는 뺀다"""
    return [unit_key(n) for n in ROOM_NO.findall(LIVING.sub(" ", question))]


def planned_note(rows):
    """공급예정 목록(33번)의 줄이 있으면 그것을 알리는 글 → [글]"""
    count = len({r["units_group"] for r in rows if PLANNED in r["note"]})
    return [f"공고 때의 {PLANNED}에 있는 {count:,}호다. 최종 공급 목록은 달라질 수 있다"] * bool(
        count
    )


def by_list(rows, kept, name, values):
    """첨부 목록의 대상(`청년`)은 그 집의 금액을 나누는 이름이라 `한부모가족`처럼 순위로 신청하는 사람을 적지 않는다.

    이때 대상으로 거르면 대상을 적지 않은 공고문의 요약만 남아, 있는 금액을 없다고 말하게 된다 → (쓸 줄, 알릴 글)"""
    listed = [r for r in rows if r["source_file"]]
    if name != "대상" or not kept or not listed or any(r["source_file"] for r in kept):
        return kept, []
    there = ", ".join(sorted({r["target_group"] for r in listed}))
    return rows, [
        f"주택목록의 대상은 {there}(으)로만 나뉘어 있어 {', '.join(values)}(으)로는 거르지 않았다. 신청할 수 있는지와 몇 순위인지는 공고의 글에서 확인해야 한다"
    ]


def filters(question, search, applicant):
    """질문의 조건 → [(이름, 값, 줄이 맞는지)]. 값이 둘 이상이면 하나만 맞아도 된다."""
    said = defaultdict(list)
    for row in search:
        said[row["field"]].append(row["value"])
    groups = [r["value"] for r in applicant if r["field"] == "group"]
    found = [
        ("지역", said["region"], in_region),
        ("단지", said["complex"], at_complex),
        ("주택형", said["housing_type"], fits_type),
        (
            "대상",
            groups,
            lambda r, v: (
                not r["target_group"] or any(w in r["target_group"] for w in GROUP_WORDS[v])
            ),
        ),
        (
            "동호",
            [unit_key("".join(m)) for m in UNIT_NO.findall(question)]
            or (rooms_in(question) if said["complex"] else []),
            at_unit,
        ),
        (
            "공급 구분",
            [w for w, said_as in SUPPLY_WORDS if re.search(said_as, question)],
            lambda r, v: r["supply_type"] == v,
        ),
        (
            "보증금 한도",
            said["deposit_max"],
            lambda r, v: r["deposit_krw"] and int(r["deposit_krw"]) <= int(v[:-1]),
        ),
        (
            "월 임대료 한도",
            said["rent_max"],
            lambda r, v: r["monthly_rent_krw"] and int(r["monthly_rent_krw"]) <= int(v[:-1]),
        ),
    ]
    return [(name, values, test) for name, values, test in found if values]


def homes(rows):
    """같은 집, 같은 대상과 소득 구간의 줄을 묶는다 → [{금액의 종류: 줄}]"""
    found = defaultdict(dict)
    for r in rows:
        found[
            r["units_group"],
            r["target_group"],
            r["income_group"],
            r["area_raw"],
            r["housing_type"],
            r["unit_no"],
        ][r["rent_option"]] = r
    return list(found.values())


def first_of(home):
    """그 집을 대표하는 줄. 전환하지 않은 금액을 앞세운다."""
    return next((home[k] for k in home if k not in (UP, DOWN)), None) or next(iter(home.values()))


def type_name(row):
    """`22` → 22형, `29A` → 29A형. `29형`이나 `29A (남성)`처럼 이미 다른 글이 붙은 것은 그대로 둔다."""
    name = row["housing_type"]
    return (
        name + "형"
        if re.fullmatch(r"\d+[A-Za-z]*", name)
        else name or row["area_raw"] and f"{short_area(row['area_raw'])}㎡"
    )


def no_money(row):
    return next((part for part in row["note"].split("; ") if "금액" in part), "표에 금액이 없음")


def money(row, whole=True):
    """whole은 이 줄이 그 집의 대표인지. 한도로 거르고 나면 전환한 금액만 남는 집이 있어, 그것이 기본 금액으로 읽히지 않게 적는다."""
    if not row["deposit_krw"] and not row["monthly_rent_krw"]:
        return f"금액 없음({no_money(row)})"
    text = (
        f"{'전세금' if row['rent_option'] == '전세' else '보증금'} {won(row['deposit_krw'])}"
        if row["deposit_krw"]
        else ""
    )
    rent = f"월 임대료 {won(row['monthly_rent_krw'])}" if row["monthly_rent_krw"] else ""
    if rent and (full := WITH_VAT.search(row["note"])):
        rent += f"(부가세를 더하면 {full[1]}원)"
    average = (
        {
            "평균": "평균(집마다의 금액이 아님) ",
            UP: "보증금을 최대로 올렸을 때 ",
            DOWN: "보증금을 최대로 내렸을 때 ",
        }.get(row["rent_option"], "")
        if whole
        else ""
    )
    return average + ", ".join(filter(None, (text, rent)))


def unclear_names(rows):
    """이름만으로 어느 건물인지 모르는 단지 이름. 비었거나 주소가 둘 이상이다"""
    where = defaultdict(set)
    for r in rows:
        if r["source_file"]:
            where[r["complex_name"]].add(r["address"])
    return {name for name, some in where.items() if not name or len(some) > 1}


def home_line(home, units="", unclear=()):
    """집 하나의 줄. units는 그 줄의 호수다. 단지나 주택형으로 나눠 더할 때 쓴다. unclear의 단지에는 주소를 적는다."""
    row = first_of(home)
    what = [
        row["address"] if row["source_file"] and row["complex_name"] in unclear else "",
        " ".join(filter(None, (row["complex_name"], row["unit_no"]))),
        type_name(row),
        row["target_group"],
        row["income_group"],
        row["supply_type"],
        units,
    ]
    text = f"{' · '.join(filter(None, what))}: {money(row)} [{source(row)}]"
    for option, label in ((UP, "보증금을 최대로 올리면"), (DOWN, "최대로 내리면")):
        if option in home and home[option] is not row:
            text += f"; {label} {money(home[option], whole=False)} [{source(home[option])}]"
    return text


def units_of(rows):
    """→ (이번에 공급하는 집, 예비자까지 합친 모집 수, 이것을 적은 곳). units_group마다 한 번만 센다.

    요약 줄과 집마다의 줄이 함께 있는 공고(48, 49번)는 같은 집을 두 번 적은 것이라 집마다의 줄만 센다."""
    levels = {r["level"] for r in rows}
    once = {
        r["units_group"]: r for r in rows if len(levels) == 1 or r["level"] == "주택별"
    }.values()

    def total(name):
        return sum(int(r[name]) for r in once if r[name]) if any(r[name] for r in once) else None

    return (
        total("units"),
        total("units_incl_waitlist"),
        sorted({r["units_page"] and f"{r['units_page']}쪽" or r["source_file"] for r in once}),
    )


def spread(rows, name):
    values = sorted(int(r[name]) for r in rows if r[name])
    return (
        ""
        if not values
        else won(values[0])
        if values[0] == values[-1]
        else f"{won(values[0])} ~ {won(values[-1])}"
    )


def supply_section(notice, rows, tests, only_money=False, with_money=False):
    """공고 하나의 임대조건과 호수. only_money는 금액만, with_money는 금액도 물었는지다."""
    section = Section(notice.doc_id, notice.name, "임대조건")
    if not rows:
        section.why = "정규화한 임대조건 표에 줄이 없다. 표를 읽지 못한 것이고, 공급하는 집이 없다는 뜻은 아니다"
        return section
    rows, unsure = usable(rows)
    if unsure:
        section.notes.append(f"`확인 필요`인 줄 {unsure}개는 쓰지 않았다")
    if not rows:
        section.why = "쓸 수 있는 임대조건 줄이 없다"
        return section
    unclear = unclear_names(rows)
    for name, values, test in tests:
        if name in BLANK_IS_UNKNOWN and not any(r[BLANK_IS_UNKNOWN[name]] for r in rows):
            section.notes.append(
                f"표에 {name}의 칸이 비어 있어 {', '.join(values)}로는 거르지 않았다"
            )
            continue
        kept = [r for r in rows if any(test(r, v) for v in values)]
        kept, notes = by_list(rows, kept, name, values)
        section.notes += notes
        if not kept and name == "동호":  # 지금 사는 집을 말했을 수 있다
            section.notes.append(f"표에 {', '.join(values)}인 줄이 없어 그것으로는 거르지 않았다")
            continue
        if not kept and name == "단지" and any(titled(notice, v) for v in values):
            section.notes.append(
                f"`{', '.join(values)}`은(는) 공고의 이름으로만 찾았다. 표에는 그 이름이 없어 이 공고의 집을 모두 보았다"
            )
            continue
        if not kept:
            others = (
                sorted({r["target_group"] for r in rows if r["target_group"]})
                if name == "대상"
                else []
            )
            section.why = f"표에 {name} `{', '.join(values)}`에 맞는 줄이 없다" + (
                f". 표에 있는 대상: {', '.join(others)}" if others else ""
            )
            return section
        if name == "동호" and len(kept) < len(rows):
            section.notes.append(f"{', '.join(values)}인 집만 적었다")
        rows = kept
    priced = [r for r in rows if r["deposit_krw"] or r["monthly_rent_krw"]]
    if (only_money and any(r["level"] == "주택별" for r in priced)) or (
        with_money and any(r["source_file"] for r in priced)
    ):
        # 금액이 첨부 주택목록에 있는 공고: 금액 없는 요약 줄은 빼고, 평균보다 집마다의 금액을 앞세운다
        rows = sorted(priced, key=lambda r: r["level"] != "주택별")
    section.rows = rows
    section.notes += planned_note(rows)
    found = homes(rows)
    now, waiting, where = units_of(rows)
    counts = [
        f"이번에 공급하는 집 {now:,}호" if now is not None else "",
        f"예비자까지 모집 {waiting:,}명" if waiting is not None else "",
    ]
    if any(counts):
        section.lines.append(
            f"{', '.join(filter(None, counts))} [{', '.join(where[:6])}{' 등' if len(where) > 6 else ''}]"
        )
    if only_money and not any(r["deposit_krw"] or r["monthly_rent_krw"] for r in rows):
        section.why = f"맞는 줄 {len(rows):,}개에 금액이 없다({'; '.join(sorted({no_money(r) for r in rows}))})"
        return section
    if len(found) > SHOW:
        firsts = [first_of(h) for h in found]
        for label, some in (
            ("평균 ", [r for r in firsts if r["rent_option"] == "평균"]),
            ("", [r for r in firsts if r["rent_option"] != "평균"]),
        ):
            ranges = [
                f"{label}{what} {spread(some, name)}"
                for what, name in (("보증금", "deposit_krw"), ("월 임대료", "monthly_rent_krw"))
                if spread(some, name)
            ]
            if ranges:
                section.lines.append(", ".join(ranges))
        section.lines.append(f"조건에 맞는 줄이 {len(found):,}개라 앞의 {SHOW // 3}개만 적는다")
        found = found[: SHOW // 3]
    shared = Counter(
        first_of(h)["units_group"] for h in homes(rows)
    )  # 계층마다 줄이 갈려도 호수는 한 번만 적혀 있다

    def many(r):
        return ", ".join(
            filter(
                None,
                (
                    r["units"] and f"{int(r['units']):,}호",
                    r["units_incl_waitlist"] and f"예비자까지 {int(r['units_incl_waitlist']):,}명",
                ),
            )
        )

    shown = set()
    for h in found:
        r = first_of(h)
        units = (
            ""
            if only_money or not many(r) or r["unit_no"]
            else "위에 적은 것과 같은 집(호수는 한 번만 셈)"
            if r["units_group"] in shown
            else many(r) + "(같은 집의 줄을 합친 수)" * (shared[r["units_group"]] > 1)
        )  # 같은 집의 호수는 한 번만 적는다. 동호가 있으면 한 집이다
        shown.add(r["units_group"])
        section.lines.append(home_line(h, units, unclear))
    return section


def types_and_groups(rows):
    """한 곳의 주택형과 계층 → 줄에 적을 글들. 주택형마다 뽑는 계층이 다르면 짝지어 적는다(`16형(청년), 36형(신혼부부)`). 따로 적으면 청년도 36형이 된다고 읽힌다."""
    groups = defaultdict(dict)
    for r in rows:
        groups[type_name(r)].update({r["target_group"]: None} if r["target_group"] else {})
    if len({frozenset(g) for g in groups.values()}) < 2 or "" in groups:
        return [
            ", ".join(filter(None, groups)),
            ", ".join(dict.fromkeys(g for some in groups.values() for g in some)),
        ]
    return [
        ", ".join(f"{name}({', '.join(some)})" if some else name for name, some in groups.items())
    ]


def place_section(notice, rows, tests):
    """공고 하나가 어디의 집을 뽑는지. 단지마다 한 줄이다. 어디인지 물었을 때 쓴다."""
    section = Section(notice.doc_id, notice.name, "공급 위치")
    rows, unsure = usable(rows)
    if unsure:
        section.notes.append(f"`확인 필요`인 줄 {unsure}개는 쓰지 않았다")
    if not rows:
        section.why = "쓸 수 있는 임대조건 줄이 없다. 공급하는 집이 없다는 뜻은 아니다"
        return section
    for name, values, test in tests:
        if name in BLANK_IS_UNKNOWN and not any(r[BLANK_IS_UNKNOWN[name]] for r in rows):
            section.notes.append(
                f"표에 {name}의 칸이 비어 있어 {', '.join(values)}로는 거르지 않았다"
            )
            continue
        kept = [r for r in rows if any(test(r, v) for v in values)]
        if not kept and name == "동호":
            section.notes.append(f"표에 {', '.join(values)}인 줄이 없어 그것으로는 거르지 않았다")
            continue
        if not kept and name == "단지" and any(titled(notice, v) for v in values):
            section.notes.append(
                f"`{', '.join(values)}`은(는) 공고의 이름으로만 찾았다. 표에는 그 이름이 없어 이 공고의 집을 모두 보았다"
            )
            continue
        if not kept:
            section.why = f"표에 {name} `{', '.join(values)}`에 맞는 줄이 없다"
            return section
        rows = kept
    # 공고문의 요약과 첨부 주택목록은 같은 집이다. 주소를 적는 꼴이 달라 함께 적으면 한 곳이 두 번 나온다
    rows = [r for r in rows if not r["source_file"]] or rows
    section.notes += planned_note(rows)
    section.rows, places = rows, defaultdict(list)
    for r in rows:
        places[r["complex_name"], r["address"] or r["district"]].append(r)
    for (name, where), some in list(places.items())[:SHOW]:
        now, waiting, _ = units_of(some)
        doors = list(dict.fromkeys(r["unit_no"] for r in some if r["unit_no"]))
        count = (
            f"{now:,}호"
            if now is not None
            else f"예비자까지 {waiting:,}명"
            if waiting is not None
            else ""
        )
        parts = [
            *types_and_groups(some),
            ", ".join(dict.fromkeys(r["supply_type"] for r in some if r["supply_type"])),
            f"동호 {', '.join(doors)}" if 0 < len(doors) <= DOORS else count,
        ]  # `1호`만 적으면 집의 수인지 호실인지 알 수 없다
        section.lines.append(
            f"{name or '이름 없음'} ({where or '주소 없음'}): {' · '.join(filter(None, parts))} [{source(some[0])}]"
        )
    if len(places) > SHOW:
        section.lines.append(f"곳이 {len(places):,}개라 앞의 {SHOW}개만 적는다")
    return section


def day(text):
    """`2027-02-03` → `2027년 2월 3일`. 표에 달까지만 적힌 것(`2027-02`)도 있다."""
    return " ".join(f"{int(n)}{unit}" for n, unit in zip(text.split("-"), "년월일", strict=False))


def schedule_section(notice, rows, events):
    section = Section(notice.doc_id, notice.name, "일정")
    if not rows:
        section.why = "정규화한 일정 표에 줄이 없다. 일정표를 읽지 못한 것이고, 공고에 일정이 없다는 뜻은 아니다"
        return section
    rows, unsure = usable(rows)
    if unsure:
        section.notes.append(f"`확인 필요`인 줄 {unsure}개는 쓰지 않았다")
    section.rows = [r for r in rows if not events or r["event"] in events]
    if not section.rows:
        section.why = f"일정 표에 {', '.join(events) or '쓸 수 있는'} 줄이 없다"
        return section
    for r in section.rows:
        what = " · ".join(
            filter(None, (r["event_raw"] or r["event"], r["method"], r["target_group"]))
        )
        when = " ~ ".join(
            dict.fromkeys(
                f"{day(d)}{f' {t}' if t else ''}"
                for d, t in ((r["start"], r["start_time"]), (r["end"], r["end_time"]))
                if d
            )
        )
        section.lines.append(
            f"{what}: {when + ', ' if when else ''}원문 `{' '.join(r['raw'].split())}` [{source(r)}]"
        )
    if any(
        r["event"] == "신청접수" and r["start"] and not r["start_time"] and not r["end_time"]
        for r in section.rows
    ):
        section.notes.append(
            "신청을 받는 시각은 일정 표에 따로 적혀 있지 않다. 공고의 글에서 확인해야 한다"
        )
    return section


def same_homes(supply):
    """두 공고에 함께 나온 같은 집의 금액 → [줄]. 다섯 줄이 넘으면 적지 않는다."""

    def key(r):
        return (
            unit_key(r["unit_no"]),
            *(
                squeeze(r[k])
                for k in ("complex_name", "housing_type", "target_group", "income_group", "address")
            ),
        )  # 이름과 호수가 같아도 주소가 다르면 다른 건물이다

    tables = [
        {
            key(r): r
            for r in map(first_of, homes(s.rows))
            if r["unit_no"] and r["rent_option"] not in ("평균", UP, DOWN)
        }
        for s in supply
    ]
    both = [k for k in tables[0] if k in tables[1]] if len(tables) == 2 else []
    out = []
    for k in both if len(both) <= 5 else []:
        first, second = tables[0][k], tables[1][k]
        moved = [
            f"{what} {won(first[name])}에서 {won(second[name])}으로"
            + (
                f"({won(abs(gap))} {'높다' if gap > 0 else '낮다'})"
                if (gap := int(second[name]) - int(first[name]))
                else "(같다)"
            )
            for what, name in (("보증금", "deposit_krw"), ("월 임대료", "monthly_rent_krw"))
            if first[name] and second[name]
        ]
        if moved:
            out.append(
                f"같은 집 {' · '.join(filter(None, (first['complex_name'], first['unit_no'], first['target_group'], first['income_group'])))}: {supply[0].name} → {supply[1].name}, {', '.join(moved)}"
            )
    return out


def compare(sections, announced=None):
    """둘 이상의 공고를 견준 줄. 전환하지 않은 금액끼리만 견주고, 평균은 견주지 않는다. announced({번호: 공고일})가 있으면 같은 집은 먼저 나온 공고에서 나중 공고로 견준다."""
    found = []
    supply = [s for s in sections if s.topic == "임대조건" and s.rows]
    if len(supply) > 1:
        for what, name in (("보증금", "deposit_krw"), ("월 임대료", "monthly_rent_krw")):
            some = [
                (int(r[name]), s.name, r)
                for s in supply
                for r in map(first_of, homes(s.rows))
                if r[name] and r["rent_option"] not in ("평균", UP, DOWN)
            ]
            if len({name for _, name, _ in some}) > 1:
                low = min(some, key=lambda x: x[0])
                where = " · ".join(
                    filter(
                        None,
                        (
                            low[2]["complex_name"],
                            low[2]["unit_no"],
                            type_name(low[2]),
                            low[2]["target_group"],
                            low[2]["income_group"],
                        ),
                    )
                )
                found.append(
                    f"{what}이 가장 낮은 것은 {low[1]}의 {where}, {won(low[0])}이다 [{source(low[2])}]".replace(
                        "임대료이", "임대료가"
                    )
                )
        found += same_homes(
            sorted(supply, key=lambda s: announced[s.doc_id]) if announced else supply
        )
        counts = [(units_of(s.rows)[0], s.name) for s in supply]
        if all(n is not None for n, _ in counts):
            found.append(
                "이번에 공급하는 집: "
                + ", ".join(f"{name} {n:,}호" for n, name in sorted(counts, reverse=True))
            )
    for method in ("인터넷", "현장", ""):
        ends = [
            (max((r["end"], r["end_time"]) for r in rows), s.name)
            for s in sections
            if s.topic == "일정"
            for rows in [
                [
                    r
                    for r in s.rows
                    if r["event"] == "신청접수" and r["method"] == method and r["end"]
                ]
            ]
            if rows
        ]
        if len(ends) > 1:
            found.append(
                f"{method + ' ' if method else ''}신청이 끝나는 차례: "
                + ", ".join(
                    f"{name} {day(d)}{' ' + t if t else ''}" for (d, t), name in sorted(ends)
                )
            )
    return found


def hidden(section):
    """평가용으로 떼어 둔 공고는 줄의 수와 쪽만 남긴다 (D-018)."""
    pages = sorted({int(r["page"]) for r in section.rows if r["page"]})
    line = f"떼어 둔 공고라 내용을 보이지 않는다. 답할 줄 {len(section.rows)}개, 쪽 {', '.join(map(str, pages)) or '없음'}"
    return Section(
        section.doc_id,
        section.name,
        section.topic,
        [],
        [line] if section.rows else [],
        "" if section.rows else section.why.split(". 표에 있는 대상")[0],
    )


def look_up(question, conditions, catalog, hide=(), chosen=None):
    """understand()의 결과로 조회 → Answer. hide의 공고는 수와 쪽만 적고 견주는 데서 뺀다. chosen({몇 번째 공고: [번호]})을 주면 공고를 다시 고르지 않는다."""
    sections, notes, left_out = [], [], []
    asked = set(conditions["asked"])
    events = events_asked(question)
    choices = (
        catalog.choose_all(conditions["search"])
        if chosen is None
        else {n: Choice(list(ids)) for n, ids in chosen.items()}
    )
    for number, choice in choices.items():
        search = [r for r in conditions["search"] if r["notice"] == number]
        notes += choice.notes
        left_out += [(catalog.notices[d].name, why) for d, why in choice.left_out]
        if not choice.doc_ids:
            notes.append("조건에 맞는 공고가 자료에 없다: " + ", ".join(r["value"] for r in search))
        if not choice.narrowed:
            notes.append("공고를 고를 조건이 없어 모든 공고에서 보았다")
        tests = filters(question, search, conditions["applicant"])
        for d in choice.doc_ids:
            if asked & SUPPLY:
                sections.append(
                    supply_section(
                        catalog.notices[d],
                        catalog.supply[d],
                        tests,
                        "공급 호수" not in asked,
                        "보증금과 임대료" in asked,
                    )
                )
            if asked & SCHEDULE:
                sections.append(schedule_section(catalog.notices[d], catalog.schedule[d], events))
    for s in sections:
        if s.doc_id in catalog.hidden:  # 표를 일부러 비운 것이다. 읽지 못한 것이 아니다
            s.why = NOT_OPENED
    compared = compare(
        [s for s in sections if s.doc_id not in hide],
        {d: n.announced for d, n in catalog.notices.items()},
    )
    if compared and (
        missing := list(dict.fromkeys(s.name for s in sections if s.doc_id in hide or not s.rows))
    ):
        compared.append(f"견주지 못한 공고: {', '.join(missing)}")
    return Answer(
        [hidden(s) if s.doc_id in hide else s for s in sections],
        list(dict.fromkeys(notes)),
        list(dict.fromkeys(left_out)),
        compared,
        sorted(asked - SUPPLY - SCHEDULE - {"공고 사이의 비교"}),
    )


def render(answer):
    lines = [f"- {n}." for n in answer.notes]
    for s in answer.sections:
        lines += (
            ["", f"### {s.name} ({s.topic})"]
            + [f"- {x}" for x in s.lines]
            + ([f"- 답하지 못함: {s.why}."] if s.why else [])
            + [f"- {n}." for n in s.notes]
        )
    if answer.compared:
        lines += ["", "### 견주기"] + [f"- {x}" for x in answer.compared]
    if answer.left_out:
        reasons = defaultdict(list)
        for name, why in answer.left_out:
            reasons[why].append(name)
        lines += ["", "### 뺀 공고"] + [
            f"- {why}: {', '.join(names)}" for why, names in reasons.items()
        ]
    if answer.unanswered:
        lines += [
            "",
            f"표로 답하지 않는 항목: {', '.join(answer.unanswered)}. 공고의 글에서 찾아야 한다.",
        ]
    return "\n".join(lines).strip()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("question")
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        help="기준일. `이전 회차`와 `접수 중`을 정한다. 기본은 오늘",
    )
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from notice_rag.held import held_out  # 조회와 시험에는 필요 없다
    from notice_rag.understand import make_client, understand

    print(
        render(
            look_up(
                args.question,
                understand(make_client(args.env_file), args.question),
                Catalog(as_of=args.as_of),
                held_out(),
            )
        )
    )


if __name__ == "__main__":
    from notice_rag.held import open_up

    open_up()
    main()
