"""공고 하나의 공급 표들을 골라 잇는다.

한 공고에 같은 집의 표가 여럿 있다: 넓이를 적은 표, 금액을 적은 표, 최대전환 금액을 적은 상세표, 우선공급 배분표, 예시표.
금액이 있는 표에서 행을 내고, 나머지는 빈 칸을 채우거나 값이 서로 같은지 확인하는 데 쓴다. 표마다 어디에 썼는지 함께 돌려준다.
"""

import re
import unicodedata
from collections import defaultdict

from .columns import DISTRICTS, fields, header_rows, number, paths, squeeze, tidy
from .supply import (
    BASE,
    IN_ATTACHMENT,
    KRW,
    UNIT_FIELDS,
    is_list,
    parse_table,
    split_columns,
    split_place,
    table_rows,
)

SEOUL = re.compile(rf"서울(?:특별)?시\s*({'|'.join(DISTRICTS)})")
RANGE = re.compile(r"\d\s*~\s*\d")
USED, FILL, CHECK, UNREAD = "행으로 옮김", "빈 칸을 채움", "값을 견줌", "읽지 못함"


def notice_places(blocks, title):
    """→ place(블록, 이름). LH 행복주택처럼 공급 표에 단지 이름이나 자치구가 없으면 절 제목, 공고 제목, 첫 쪽의 `건설위치`에서 찾는다."""
    spots = []  # (단지 이름, 자치구, 주소, 쪽)
    for b in blocks:
        if b["page_start"] > 2:
            break
        if b["kind"] == "table":
            rows, n = b["table"]["rows"], b["table"]["n_head"]
            kinds = fields(paths(rows[:n]))
            if "complex" in kinds and "address" in kinds:
                spots += [
                    (tidy(r[kinds.index("complex")]), r[kinds.index("address")], page)
                    for r, page in zip(rows[n:], b["table"]["row_pages"][n:], strict=False)
                ]
        elif SEOUL.search(b["text"]):
            head, _, rest = b["text"].partition(":")
            spots.append(
                (
                    tidy(re.sub(r"^\s*(?:[-•■]|\d+\.)\s*|행복주택|건설위치", "", head))
                    if rest
                    else "",
                    rest or b["text"],
                    b["page_start"],
                )
            )
    # 주소 뒤의 `행복주택 362호`는 뗀다
    spots = [
        (
            name,
            SEOUL.search(where)[1],
            tidy(
                re.split(r"\s*(?:\(신혼희망타운|서울\S+\s*(?:S\dBL\s*)?행복주택|행복주택)", where)[
                    0
                ]
            ),
            page,
        )
        for name, where, page in spots
        if SEOUL.search(where)
    ]

    def core(s):
        return re.sub(r"^서울|행복주택|신혼희망타운|\s", "", s)

    of_title = (
        tidy(re.split(r"신혼희망타운|행복주택", title)[0])
        if "행복주택" in title and SEOUL.search(" ".join(b["text"] for b in blocks[:15]))
        else ""
    )

    def place(block, name=""):
        if not spots:
            return name, "", "", ""
        heading = next(
            (
                tidy(re.sub(r"^[■▪•]\s*|행복주택", "", h))
                for h in reversed(block["section_path"])
                if h.startswith("■") and re.search(r"행복주택|BL$", h)
            ),
            "",
        )
        name = name or heading or of_title
        same = [s for s in spots if s[0] and core(s[0]) == core(name)] or (
            spots if len(spots) == 1 else []
        )
        return (name if not same or not same[0][0] else same[0][0]), *(
            same[0][1:] if same else ("", "", "")
        )

    return place


def income_meanings(blocks):
    """→ meaning(글, 대상). 임대료 구분 A~D와 `시세의 60%`가 누구의 금액인지 공고의 설명 표와 글에서 찾아 붙인다."""
    classes, rates = {}, {}
    for b in blocks:
        if b["kind"] == "table":
            rows, n = b["table"]["rows"], b["table"]["n_head"]
            head = [squeeze(c) for c in rows[n - 1]]
            if "임대료구분" in head and "임대료수준" in head:
                for r in rows[n:]:
                    for c, who in enumerate(head):
                        if "계층" in who:
                            classes[squeeze(r[0]), who[:2]] = (
                                f"{tidy(r[0])}({tidy(r[1])}): {tidy(r[c])}"
                            )
        lines = (
            [c for r in b["table"]["rows"][: b["table"]["n_head"]] for c in r]
            if b["kind"] == "table"
            else [b["text"]]
        )
        for text in map(tidy, lines):
            if m := re.search(r"시중 시세 (\d+)% ?: ?(.*(?:소득|수급).*)$", text):
                rates.setdefault(m[1], m[2])
            elif m := re.search(
                r"((?:수급|월평균소득).*?(?:인 자|이내|이하|\))) ?: ?시세의 (\d+)%", text
            ):
                rates.setdefault(m[2], m[1])

    def meaning(text, target):
        if (squeeze(text), target[:2]) in classes:
            return classes[squeeze(text), target[:2]]
        m = re.fullmatch(r"(?:시중 ?)?시세의? ?(\d+)%", text)
        return f"{text}: {rates[m[1]]}" if m and m[1] in rates else text

    return meaning


def before(blocks, i, n=4):
    """표 앞의 가까운 글들. 표를 만나면 멈춘다."""
    out = []
    for b in reversed(blocks[max(0, i - n) : i]):
        if b["kind"] == "table":
            break
        out.append(b["text"])
    return out[::-1]


def supply_rows(blocks, doc_id, title):
    """→ (행, 표마다의 쓰임 [(블록, 쓰임, 까닭)], 견줄 표 [(역할, 행들)], 사전에 없는 열 [(블록, 이름)], 읽은 표)"""
    place, meaning, parsed, uses = notice_places(blocks, title), income_meanings(blocks), [], []
    for i, b in enumerate(blocks):
        if b["kind"] == "table":
            near = before(blocks, i)
            if p := parse_table(b, " ".join(near)):
                p["before"] = near
                parsed.append(p | {"role": role_of(p)})
            elif b["keep"] and money_heads(b):
                uses.append((b, UNREAD, "보증금과 임대료의 열이 있는 듯한데 읽지 못함"))
    main = [p for p in parsed if p["role"] == "공급"]
    if any(
        p["block"]["keep"] for p in main
    ):  # 같은 내용의 표가 공고 끝의 목록에 또 있으면 앞의 것을 쓴다
        for p in main:
            if not p["block"]["keep"]:
                p["role"] = "되풀이"
    main = [p for p in main if p["role"] == "공급"]
    rows, checks = [], []
    for p in parsed:
        role, b = p["role"], p["block"]

        def make():
            return table_rows(p, doc_id, p["before"], place, meaning)

        if role in ("공급", "목록"):
            rows += make()
            uses.append((b, USED, role))
        elif role == "호수" and not main:
            partner = next((q for q in parsed if q["role"] == "금액" and keys(q) <= keys(p)), None)
            if partner:
                rows += joined(
                    make(), table_rows(partner, doc_id, partner["before"], place, meaning)
                )
                uses += [
                    (b, FILL, "호수와 넓이를 금액 표에 붙임"),
                    (partner["block"], USED, "금액"),
                ]
                partner["role"] = "이음"
            else:
                rows += make()
                uses.append((b, USED, role))
        elif role != "금액":
            checks.append((role, make()))
            uses.append((b, CHECK, role))
    for p in parsed:
        if p["role"] == "금액":
            extra, base = detail_rows(rows, table_rows(p, doc_id, p["before"], place, meaning))
            rows += extra
            checks.append(("상세", base))
            uses.append((p["block"], USED if extra else CHECK, "상세"))
    fill_area(rows, blocks, uses)
    fill_place(rows)
    of_type = {same(r["housing_type"]): r["supply_type"] for r in rows if r["level"] == "주택형별"}
    lists = list(dict.fromkeys(r["table_id"] for r in rows if r["level"] == "주택별"))
    for r in rows:
        if lists and r["level"] == "주택별":
            r["supply_type"] = r["supply_type"] or of_type.get(same(r["housing_type"]), "")
        elif lists:
            r["note"] = "; ".join(
                filter(
                    None,
                    [
                        r["note"].replace(IN_ATTACHMENT, "").strip("; "),
                        f"호별 금액은 {', '.join(lists)}",
                    ],
                )
            )
    one_home = {}  # 소득 구간마다 목록이 따로 있는 공고(48, 50): 같은 집은 호수를 한 번만 센다. 호실은 `0201호`와 `201호`를 같게 본다
    for r in rows:
        if r["level"] == "주택별":
            home = (
                same(r["complex_name"]),
                same(r["address"]),
                re.sub(r"(?<!\d)0+(?=\d)", "", same(r["unit_no"])),
            )
            r["units_group"] = one_home.setdefault(home, r["units_group"])
    unknown = [(p["block"], name) for p in parsed for name in p["unknown"]]
    return rows, uses, checks, unknown, parsed


def money_heads(block):
    """머리글의 서로 다른 칸에 보증금(전세금)과 임대료(잔금)가 있는가"""
    heads = {
        squeeze(c) for r in block["table"]["rows"][: max(block["table"]["n_head"], 1)] for c in r
    }
    named = [
        {h for h in heads if len(h) < 30 and re.search(pattern, h)}
        for pattern in (r"보증금|전세금", r"임대료|잔금")
    ]
    return all(named) and len(named[0] | named[1]) > 1


def role_of(p):
    """공급: 호수와 금액. 목록: 주택마다 한 줄. 호수: 금액 없음. 금액: 호수 없음. 그 밖은 견주기에만 쓴다."""
    kinds = set(p["kinds"])
    if any("예시" in h for h in p["block"]["section_path"]):
        return "예시"
    if (
        "quota" in kinds
        or any("우선배정" in squeeze(t) for t in p["before"])
        or not {"deposit", "housing_type", "area"} & kinds
    ):
        return "배분"
    if "deposit" in kinds:
        if any(RANGE.search(r["cells"][o["deposit"]]) for r in p["rows"] for o in p["offers"]):
            return "범위"
        return "목록" if is_list(p) else "공급" if kinds & set(UNIT_FIELDS) else "금액"
    return "호수"


def keys(p):
    return {squeeze(r["by"]["housing_type"][0]) for r in p["rows"] if r["by"]["housing_type"]}


def joined(units, prices):
    """호수의 표와 금액의 표를 주택형으로 잇는다(17번). 쪽과 표 번호는 금액 표의 것이고, 호수가 온 표는 비고에 적는다."""
    of = {squeeze(u["housing_type"]): u for u in units}
    out = []
    for r in prices:
        u = of[squeeze(r["housing_type"])]
        take = {
            k: u[k]
            for k in (
                "target_group",
                "area_m2",
                "area_raw",
                "units",
                "units_incl_waitlist",
                "units_built",
                "units_raw",
                "units_group",
                "supply_type",
                "units_page",
                "area_page",
            )
        }
        out.append(r | take | {"note": f"호수·넓이·대상은 {u['page']}쪽의 {u['table_id']}"})
    return out


def same(text):
    return squeeze(
        unicodedata.normalize("NFKC", text)
    )  # 표마다 다르게 적은 괄호(`（`)와 띄어쓰기를 맞춘다


def same_home(r):
    return (same(r["complex_name"]), same(r["housing_type"]), same(r["target_group"]))


def detail_rows(rows, detail):
    """상세표에서 최대전환 금액만 행으로 더한다. 호수, 넓이, 위치는 같은 집의 공급 표에서 옮긴다. → (더할 행, 견줄 기본 금액)"""
    homes = defaultdict(list)
    for r in rows:
        if r.get("rent_option") == BASE:
            homes[same_home(r)].append(r)
    out, base = [], [r for r in detail if r["rent_option"] == BASE]
    of_line = {r["table_row"]: r for r in base}
    for r in detail:
        if r["rent_option"] == BASE:
            continue
        found = homes.get(same_home(r), [])
        exact = [
            h
            for h in found
            if r["table_row"] in of_line
            and h[KRW["deposit"]] == of_line[r["table_row"]][KRW["deposit"]]
        ]
        home = (exact or found or [None])[0]
        if home:
            take = {
                k: home[k]
                for k in (
                    "supply_type",
                    "district",
                    "address",
                    "area_m2",
                    "area_raw",
                    "units",
                    "units_incl_waitlist",
                    "units_built",
                    "units_raw",
                    "units_group",
                    "units_page",
                    "area_page",
                )
            }
            r = r | take | {"note": f"호수·넓이·위치는 {home['page']}쪽의 {home['table_id']}"}
        else:
            r = r | {"reasons": [("필수 속성", "같은 집을 공급 표에서 찾지 못함")]}
        out.append(r)
    return out, base


def fill_area(rows, blocks, uses):
    """공급 표의 넓이가 비었거나 `36.49A`처럼 이름이면 같은 공고의 넓이 표에서 찾는다. 값이 하나일 때만 area_m2에 넣고, 여럿이면 원문만 적는다."""
    for b in blocks if any(r["area_m2"] is None for r in rows) else ():
        need = [
            r
            for r in rows
            if r["area_m2"] is None and not re.search(r"\d ?~ ?\d|, ", r["area_raw"])
        ]
        if b["kind"] != "table" or b["block_id"] in {r["table_id"] for r in need}:
            continue
        t = b["table"]
        n = header_rows(t)
        names, kinds = paths(t["rows"][:n], tidy), fields(paths(t["rows"][:n]))
        area = [c for c, k in enumerate(kinds) if k == "area"] or [
            c for c, name in enumerate(names) if re.search(r"대지|건축", name)
        ]
        if (
            not area
            or not {"complex", "housing_type"} & set(kinds)
            or {"deposit", "rent", "quota"} & set(kinds)
        ):
            continue
        found, page_of = defaultdict(list), {}
        for cells, page in zip(t["rows"][n:], t["row_pages"][n:], strict=False):
            by = split_columns(kinds, cells)
            name = split_place(by["complex"][0])[0] if by["complex"] else ""
            kind = "".join(by["housing_type"][:1]).split("(")[0]
            text = (
                tidy(cells[area[0]])
                if kinds[area[0]] == "area"
                else ", ".join(f"{names[c].split('>')[-1]} {tidy(cells[c])}" for c in area)
            )
            key = (same(name), same(kind), same(" ".join(dict.fromkeys(map(tidy, by["target"])))))
            if text not in found[key]:
                found[key].append(text)
            page_of.setdefault(key, page)
        hit = False
        for r in need:
            name, kind, target = same_home(r)
            key = next(
                (
                    k
                    for k in ((name, kind, target), (name, kind, ""), ("", kind, target))
                    if k in found
                ),
                None,
            )
            values = found[key] if key else []
            if values and (len(values) == 1 or not r["area_raw"]):
                r["area_raw"], hit = ", ".join(values), True
                r["area_m2"] = number(values[0]) if len(values) == 1 else None
                r["area_page"] = page_of[key]
                r["note"] = "; ".join(
                    filter(None, [r["note"], f"넓이는 {page_of[key]}쪽의 {b['block_id']}"])
                )
        if hit:
            uses[:] = [u for u in uses if u[0] is not b] + [(b, FILL, "넓이")]


def fill_place(rows):
    """주소에 자치구를 빼고 적은 집은, 같은 공고의 다른 주소에서 그 동이 든 자치구가 하나일 때만 채운다."""
    of = defaultdict(set)
    for r in rows:
        if m := re.search(r"구 (\S+동)(?= |$)", r["address"]):
            of[m[1]].add(r["district"])
    for r in rows:
        m = not r["district"] and re.search(r"(?:^|, )(\S+동) \d", r["address"])
        if m and len(of[m[1]]) == 1:
            r["district"] = next(iter(of[m[1]]))
            r["note"] = "; ".join(
                filter(None, [r["note"], "자치구는 같은 공고의 다른 주소에서 찾음"])
            )
