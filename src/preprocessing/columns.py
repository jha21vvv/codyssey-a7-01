"""표의 열 이름을 속성에 잇는 사전과 단위 바꾸기.

열 이름은 빈칸을 빼고 위에서 아래로 이은 것(`임대조건>임대보증금(천원)>계약금(20%)`)으로 견준다.
값은 원문의 글을 그대로 옮긴 뒤 여기 있는 단위로만 바꾼다. 단위를 모르면 바꾸지 않는다.
"""

import re

UNITS = {"원": 1, "천원": 1_000, "만원": 10_000}
DISTRICTS = (
    "종로구 중구 용산구 성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구 은평구 서대문구 마포구 양천구 강서구 구로구 금천구 "
    "영등포구 동작구 관악구 서초구 강남구 송파구 강동구"
).split()

# (열 이름의 꼴, 속성). 위에 있는 것이 먼저다. `>` 뒤의 마지막 칸만 볼 때는 END로 맞춘다
END = r"(?:^|>)"
COLUMNS = [
    (r"임대료구분", "rent_class"),
    # 금액
    (r"한도", "limit"),
    (rf"{END}(?:평균)?월?임대료(?:시세의\d+%)?(?:\(원\))?$", "rent"),
    (rf"{END}계약금(?:\([^)]*\))?(?:\d+%)?$|계약금[^>]*>\d+%$", "down_payment"),
    (rf"{END}잔금(?:\([^)]*\))?(?:\d+%)?$|잔금[^>]*>\d+%$", "balance"),
    (r"보증금|전세금액", "deposit"),
    # 넓이. 표마다 전용면적을 부르는 이름이 다르다. 청년안심주택의 평면유형은 면적표의 주거전용과 같은 값이다
    (rf"주거전용$|면적[^>]*>전용면적$|{END}평면유형", "area"),
    (rf"{END}전용면적", "area_type"),
    (r"면적\(|면적$|공용", "other_area"),
    # 호수
    (r"우선배정|고령자$|장애인$|노부모부양자$|국가유공자등$|자녀이상가구$", "quota"),
    (r"(?:공급호수|공가입주자(?:\(A\))?)>우선(?:공급)?$", "units_priority"),
    (r"(?:공급호수|공가입주자(?:\(A\))?)>일반(?:공급)?$", "units_general"),
    (r"건설호수", "units_built"),
    (r"공가호수", "units_vacant"),
    (r"(?:기존|현재)예비자", "waiting_now"),
    (
        rf"금회모집$|모집예비자|예비자모집|예비입주자수|공급할예비입주자|{END}예비$|모집호수\(예비\)",
        "units_waitlist",
    ),
    (r"합계\(A\+B\)|^계$", "units_total"),
    (rf"공급호수(?:\([호실]\))?(?:>계)?$|{END}모집호수$", "units"),
    (r"총세대수", "units_complex"),
    (r"모집인원", "applicants"),
    # 이름과 조건
    (r"자치구", "district"),
    (r"단지위치|주소$", "address"),
    (rf"{END}(?:단지명?|대상단지|주택단지|대상주택|단지이름|주택명)(?:\(위치\))?$", "complex"),
    (rf"{END}주택타입$|{END}주택유형$", "subtype"),
    (rf"{END}(?:공급유형|공급형별|주택형)", "housing_type"),
    (r"신청자격|공급구분|공급대상", "target"),
    (r"성별", "gender"),
    (r"신규/재공급|^구분$", "supply_type"),
    (r"^유형$", "kind"),
    (rf"{END}동$", "building_no"),
    (rf"{END}호$", "room_no"),
    (r"비고", "remark"),
    (r"입주시작|입주예정|입주\(예정\)", "move_in"),
    (r"최대거주기간", "max_years"),
    # 표에는 있지만 옮기지 않는 것
    (
        r"난방|구조|승강기|주차|방\(개\)|방개수|^방$|연?번$|입주연도|최초입주|세대당계약면적|주택시설정보|주택기본정보$|소유$",
        "skip",
    ),
]


def squeeze(text):
    return re.sub(r"\s+", "", text)


HEADER_WORDS = re.compile(r"자치구|대상단지|단지명|주택형|주택명")


def tidy(cell):
    """칸의 글을 한 줄로. 열이 좁아 한 글자씩 띄운 이름(`광 진 구`)은 붙인다."""
    text = " ".join(cell.split())
    return (
        text.replace(" ", "")
        if re.fullmatch(r"(?:[가-힣] )+[가-힣]", text)
        else re.sub(r"\s*·\s*", "·", text)
    )


def header_rows(table):
    """머리글 줄. 본문의 첫 줄이 아직 열 이름이면(`연번 | 자치구 | …`) 함께 센다."""
    rows, n = [list(map(squeeze, r)) for r in table["rows"]], table["n_head"]
    while (
        n < len(rows)
        and sum(bool(HEADER_WORDS.fullmatch(c)) for c in rows[n]) >= 2
        and not any(re.search(r"\d{2}", re.sub(r"\d+%", "", c)) for c in rows[n])
    ):
        n += 1
    return n


def paths(rows, norm=squeeze):
    """머리글 줄 → 열마다의 이름(위에서 아래로, 되풀이는 뺌). 두 열에 걸친 머리글이 왼쪽에만 적혔으면 금액 열은 왼쪽 것을 이어받는다."""
    rows = [[norm(c) for c in r] for r in rows]
    width = max(map(len, rows), default=0)
    money = [
        any(re.search(r"보증금|임대료(?!구분)|전세금액|계약금|잔금", squeeze(r[c])) for r in rows)
        for c in range(width)
    ]
    for row in rows:
        for c in range(1, width):
            if not row[c] and money[c] and money[c - 1]:
                row[c] = row[c - 1]
    out = []
    for c in range(width):
        path = []
        for row in rows:
            if row[c] and (not path or squeeze(path[-1]) != squeeze(row[c])):
                path.append(row[c])
        out.append(">".join(path))
    return out


def fields(names):
    """열 이름 → 속성. 사전에 없으면 None.

    `대상주택`이 두 열이면 앞은 자치구다. 주거전용이 따로 있으면 `전용면적`은 넓이를 줄여 적은 주택형이고, 없으면 넓이다.
    """
    out = [
        next((field for pattern, field in COLUMNS if re.search(pattern, name)), None)
        for name in names
    ]
    for c in range(1, len(out)):
        if names[c] == names[c - 1] == "대상주택":
            out[c - 1] = "district"
    for c, field in enumerate(out):
        if field == "area_type":
            out[c] = (
                "housing_type"
                if "area" in out and "housing_type" not in out
                else "area"
                if "area" not in out
                else "other_area"
            )
    return out


def unit_of(name, around=""):
    """금액 열의 단위. 열 이름의 `(천원)`을 아래에서 위로 찾고, 없으면 표 바로 앞의 `(단위 : 원)`을 본다. 모르면 None."""
    for part in reversed(name.split(">")):
        if m := re.search(r"\((천원|만원|원)\)", part):
            return m[1]
    m = re.search(r"단위[:：](천원|만원|원)\)?", squeeze(around))
    return m and m[1]


def number(text):
    """`1,230`, `5166`, `28호`, `16.19` → 수. `-`는 0. 범위나 글이 섞인 것은 None."""
    text = squeeze(text)
    if text in ("-", "–", "－"):
        return 0
    m = re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:호|세대|실|개|명|㎡)?", text)
    return m and (float(m[1].replace(",", "") + m[2]) if m[2] else int(m[1].replace(",", "")))


def krw(text, unit):
    """단위가 있는 열의 금액 → 원. 단위나 수를 모르면 None."""
    value = number(text)
    return (
        None
        if value is None or unit not in UNITS or squeeze(text) in ("-", "–", "－")
        else round(value * UNITS[unit])
    )


def find_district(text):
    """글에 있는 서울의 자치구. 둘 이상이면 고르지 않는다."""
    found = [d for d in DISTRICTS if re.search(rf"(?<![가-힣]){d}(?![가-힣])", tidy(text))]
    return found[0] if len(found) == 1 else ""


def district_cell(text):
    """자치구 열의 칸. 좁은 열에서 갈린 `동대 문구`와 `구`를 뺀 `강북`도 읽는다. 서울이 아닌 `의정부시`는 적힌 대로 둔다."""
    text = re.sub(r"\(.*\)", "", squeeze(text))
    return next((d for d in DISTRICTS if text == d or len(d) > 2 and text == d[:-1]), text)
