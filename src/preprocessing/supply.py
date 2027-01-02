"""공급 표 → 주택형과 임대조건마다 한 줄.

한 줄에는 보증금과 월 임대료가 한 쌍만 있다. page는 금액이 적힌 쪽이고, 호수와 넓이를 다른 표에서 옮겼으면 그 쪽을 units_page와 area_page에 적는다. 같은 집이라도 소득 구간이나 전환에 따라 금액이 다르면 줄을 나누고, 그 조건을 income_group과 rent_option에 적는다.
호수는 조건마다 되풀이되므로 더할 때는 units_group이 같은 줄을 한 번만 센다.
"""

import re
from collections import defaultdict

from .columns import (
    DISTRICTS,
    district_cell,
    fields,
    find_district,
    header_rows,
    krw,
    number,
    paths,
    squeeze,
    tidy,
    unit_of,
)

SUPPLY = (
    "doc_id page table_id table_row source_file source_page source_row level supply_type complex_name district address unit_no housing_type area_m2 area_raw area_page target_group "
    "income_group rent_option condition_raw units units_incl_waitlist units_built units_raw units_page units_group deposit_krw down_payment_krw balance_krw monthly_rent_krw "
    "deposit_raw down_payment_raw balance_raw rent_raw note status check_reason"
).split()
NEW, AGAIN, SHARE = "신규", "재공급", "예비입주자 사전모집"
BASE, UP, DOWN, MEAN, LUMP = "기본", "최대전환(보증금↑)", "최대전환(보증금↓)", "평균", "전세"
UNIT_FIELDS = (
    "units",
    "units_priority",
    "units_general",
    "units_waitlist",
    "units_total",
    "units_built",
)
NOTE_FIELDS = (
    "subtype",
    "units_vacant",
    "waiting_now",
    "units_complex",
    "applicants",
    "kind",
    "move_in",
    "max_years",
    "remark",
)
MONEY = ("deposit", "down_payment", "balance", "rent")
KRW = {
    "deposit": "deposit_krw",
    "down_payment": "down_payment_krw",
    "balance": "balance_krw",
    "rent": "monthly_rent_krw",
}
RAW = {k: k + "_raw" for k in MONEY}
TOTAL = re.compile(r"(?:총|합)?계")
IN_ATTACHMENT = "금액은 공고문에 없고 첨부에 있음"
LIMIT = re.compile(r"\(([+-])\)([\d,]+)")


def offers(names, labels, kinds):
    """금액 열을 (보증금, 계약금, 잔금, 월 임대료) 한 벌씩 묶는다. 보증금 열이 나올 때마다 새 벌이다."""
    out = []
    for c, kind in enumerate(kinds):
        if kind == "deposit":
            out.append(
                {
                    "deposit": c,
                    "option": option_of(names[c]),
                    "income": income_of(labels[c]),
                    "label": labels[c],
                }
            )
        elif kind in MONEY and out and kind not in out[-1]:
            out[-1][kind] = c
    for left, right in zip(
        out, out[1:], strict=False
    ):  # `기본(시세의 60%)`처럼 왼쪽의 기본 금액에만 적힌 소득 구간은 오른쪽의 전환 금액에도 같다
        right["income"] = right["income"] or left["income"]
    return out


def option_of(name):
    """금액 열의 이름 → 임대조건의 종류."""
    if re.search(r"임대보증금↓|월세형상호전환", name):
        return "일부 전환(보증금↓)" if "30%" in name else DOWN
    if re.search(r"임대보증금↑|전세형상호전환", name):
        return "일부 전환(보증금↑)" if "월임대료의40%" in name else UP
    if "최대전환" in name:
        return "최대전환"
    return MEAN if re.search(r"평균(?:임대)?보증금", name) else LUMP if "전세금액" in name else BASE


def income_of(label):
    """금액 열의 이름에서 소득 구간이나 시세의 비율을 적은 칸만 남긴다."""
    parts = [
        p
        for p in label.split(">")
        if re.search(r"소득|수급|시세", p) and not re.search(r"보증금|임대료", p)
    ]
    return re.sub(r"(?:기본\s*)?\((시세의 ?\d+%)\)", r"\1", " / ".join(parts))


def split_columns(kinds, cells):
    by = defaultdict(list)
    for c, kind in enumerate(kinds):
        by[kind].append(cells[c] if c < len(cells) else "")
    return by


def parse_table(block, around=""):
    """블록 → {열, 줄, 합계 줄}. 공급 표가 아니면 None. around는 표 바로 앞의 글이다."""
    table = block["table"]
    n = header_rows(table)
    names, labels = paths(table["rows"][:n]), paths(table["rows"][:n], tidy)
    kinds = fields(names)
    if not (
        {"complex", "housing_type"} & set(kinds) and ({"deposit"} | set(UNIT_FIELDS)) & set(kinds)
    ):
        return None
    units = {
        c: unit_of(names[c], around) for c, k in enumerate(kinds) if k in MONEY or k == "limit"
    }
    body, totals = [], []
    for i, (cells, page) in enumerate(
        zip(table["rows"][n:], table["row_pages"][n:], strict=False), 1
    ):
        by = split_columns(kinds, cells)
        name = squeeze("".join(by["district"] + by["complex"] + by["housing_type"]))
        line = {"row": i, "page": page, "cells": cells, "by": by}
        if any(squeeze("".join(by[k])) for k in UNIT_FIELDS) and (
            not name or TOTAL.fullmatch(squeeze((by["complex"] or by["housing_type"])[0]))
        ):
            totals.append(line)
        elif name:
            body.append(line)
    return {
        "block": block,
        "names": names,
        "labels": labels,
        "kinds": kinds,
        "units": units,
        "offers": offers(names, labels, kinds),
        "rows": body,
        "totals": totals,
        "unknown": [labels[c] for c, k in enumerate(kinds) if k is None and names[c]],
    }


def split_place(cell):
    """`강변스카이타워 광진구 구의동 587-6`, `BX201 (관악구 봉천동 854-3)`, `삼양로 581-11 <HJ포레스트>` → (이름, 주소)"""
    text = tidy(cell)
    if m := re.fullmatch(r"(.+?)\s*<(.+)>", text):
        return m[2], m[1]
    if m := re.search(rf"(?:^|[\s(\]])((?:{'|'.join(DISTRICTS)}) .+)$", text):
        address = m[1]
        if address.count(")") > address.count("("):
            address = address[: address.rindex(")")]
        return text[: m.start(1)].rstrip(" (") or address, address.strip()
    if m := re.search(r"\(([^()]*(?:동|로|길|가)\s*\d[^()]*)\)$", text) or re.search(
        r"(?<=\S) ([가-힣]+동 \d[\d-]*)$", text
    ):
        return text[: m.start()].strip(), m[1].strip()
    return text, text if re.fullmatch(r"\S+(?:동|로|길|가) \d\S*(?: .*)?", text) else ""


def supply_type_of(block, before):
    """절 제목(가까운 것부터)과 표 앞의 글에서 신규공급인지 재공급인지 찾는다. 적혀 있지 않으면 빈칸."""
    for text in [*reversed(block["section_path"]), *reversed(before)]:
        text = squeeze(text)
        if "사전모집" in text:
            return SHARE
        if m := re.search(r"신규공급|재공급|잔여세대", text):
            return {"신규공급": NEW, "재공급": AGAIN}.get(m[0], m[0])
    return ""


def count_units(by):
    """호수 칸 → (이번에 공급하는 집, 예비자까지 합친 모집 수, 지은 집).

    예비자를 모집하는 표의 `공급호수`는 이미 지은 집의 수다(LH 행복주택). 예비자의 열이 없으면 이번에 공급하는 집이다.
    """

    def first(k):
        return by[k][0] if by[k] else ""

    n = {k: number(first(k)) if squeeze(first(k)) else None for k in UNIT_FIELDS}
    if n["units"] is None and (
        m := re.match(r"\s*(\d+)\s*호", first("units"))
    ):  # `28호 ※ 장애인호실 1호 포함`
        n["units"] = int(m[1])
    now, total, built = n["units"], n["units_total"], n["units_built"]
    if now is None and n["units_priority"] is not None and n["units_general"] is not None:
        now = n["units_priority"] + n["units_general"]
    if by["units_waitlist"]:
        if by["waiting_now"] and built is None:
            built, now = now, None
        if total is None and n["units_waitlist"] is not None:
            total = (now or 0) + n["units_waitlist"]
    return now, total, built


def target_of(by):
    """공급 대상. 두 열에 되풀이된 말은 한 번만 적고, 성별이 있으면 붙인다."""
    return " ".join(dict.fromkeys(filter(None, map(tidy, by["target"] + by["gender"]))))


def is_list(parsed):
    """주택마다 한 줄인 목록인가. 호실이 적혔거나, 연번이 있고 호수의 열이 없다."""
    return (
        "room_no" in parsed["kinds"]
        or re.search(r"번$", parsed["names"][0]) is not None
        and not set(UNIT_FIELDS) & set(parsed["kinds"])
    )


def table_rows(parsed, doc_id, before, place, meaning):
    """읽은 표 → 행. 똑같은 줄이 여러 번 나오면 한 번만 낸다.

    place(블록, 이름) → (이름, 자치구, 주소): 표에 없는 단지 이름과 위치를 공고의 다른 곳에서 찾는다.
    meaning(글, 대상) → 소득 구간: 임대료 구분 `A`나 `시세의 60%`가 누구의 금액인지 찾는다.
    """
    block, kinds, labels = parsed["block"], parsed["kinds"], parsed["labels"]
    supply_type, listed = supply_type_of(block, before), is_list(parsed)
    out, seen, group, last = [], set(), 0, None
    for line in share_limits(parsed):
        by, cells = line["by"], line["cells"]

        def cell(k):
            return tidy(by[k][0]) if by[k] else ""

        name, address = split_place(cell("complex")) if by["complex"] else ("", "")
        found = place(block, name)
        words = squeeze(cell("district") + cell("supply_type"))
        now, total, built = (1, None, None) if listed else count_units(by)
        kind = cell("kind") if cell("kind") in ("일반", "주거약자") else ""
        unit_no = " ".join(
            v if v.endswith(s) else v + s
            for v, s in ((cell("building_no"), "동"), (cell("room_no"), "호"))
            if v
        )
        row = {
            "doc_id": doc_id,
            "page": line["page"],
            "table_id": block["block_id"],
            "table_row": line["row"],
            "level": "주택별" if listed else "주택형별",
            "supply_type": NEW
            if "신규" in words
            else AGAIN
            if "재공급" in words
            else "잔여세대"
            if "잔여" in words
            else supply_type,
            "complex_name": name or found[0],
            "district": district_cell(cell("district")) or find_district(address) or found[1],
            "address": cell("address") or address or found[2],
            "unit_no": unit_no,
            "housing_type": cell("housing_type"),
            "area_m2": number(cell("area")),
            "area_raw": cell("area"),
            "target_group": target_of(by) or kind,
            "units": now,
            "units_incl_waitlist": total,
            "units_built": built,
            "units_raw": "주택마다 한 줄"
            if listed
            else "; ".join(
                f"{labels[c].replace('>', ' ')}={tidy(cells[c])}"
                for c, k in enumerate(kinds)
                if k in UNIT_FIELDS
            ),
            "note": "; ".join(
                f"{labels[c].split('>')[-1]} {tidy(cells[c])}"
                for c, k in enumerate(kinds)
                if k in NOTE_FIELDS and tidy(cells[c]) not in ("", kind)
            ),
        }
        # 같은 호수를 나눠 쓰는 줄: 임대조건만 다른 줄, 그리고 LH 행복주택처럼 여러 계층이 한 칸의 호수를 함께 쓰는 줄
        own = (
            (re.sub(r"\D.*", "", row["housing_type"]),)
            if built is not None
            else (
                row["housing_type"],
                row["area_raw"],
                re.sub(r"\s*소득.*", "", row["target_group"]),
                row["supply_type"],
            )
        )
        shared = (row["complex_name"], row["units_raw"], *own)
        row |= {"units_page": line["page"], "area_page": line["page"] if row["area_raw"] else ""}
        if not cell("address") and not address and found[2]:
            row["note"] = "; ".join(filter(None, [row["note"], f"주소는 {found[3]}쪽"]))
        if listed or shared != last:
            group, last = group + 1, shared
        for r in money_rows(parsed, line, row, meaning) or [
            row | {"note": "; ".join(filter(None, [row["note"], IN_ATTACHMENT]))}
        ]:
            key = tuple(str(v) for k, v in r.items() if k != "table_row")
            if key not in seen:
                seen.add(key)
                out.append(r | {"units_group": f"{block['block_id']}#{group}"})
    return out


def money_rows(parsed, line, row, meaning):
    """금액 한 벌마다 한 줄. 최대전환의 방향은 한도액 칸의 `(+)`, `(-)`로 안다."""
    out, cells, by, base = [], line["cells"], line["by"], None
    rent_class = tidy(by["rent_class"][0]) if by["rent_class"] else ""
    limits = LIMIT.findall(squeeze(by["limit"][0])) if by["limit"] else []
    for offer in parsed["offers"]:
        raw = {k: cells[offer[k]] for k in MONEY if k in offer}
        if not any(map(squeeze, raw.values())):
            continue
        turning = offer["option"] == "최대전환"
        parts = [raw]
        if turning and len(limits) > 1:  # 한 칸에 (+)와 (-)를 두 줄로 쌓은 표
            stacked = {k: v.split() for k, v in raw.items()}
            if all(len(v) == len(limits) for v in stacked.values()):
                parts = [{k: v[i] for k, v in stacked.items()} for i in range(len(limits))]
        for i, part in enumerate(parts):
            sign, limit = limits[i] if turning and len(parts) == len(limits) else ("", "")
            income = meaning(rent_class or offer["income"], row["target_group"])
            r = row | {
                "rent_option": {"+": UP, "-": DOWN}.get(sign, offer["option"]),
                "income_group": income,
                "condition_raw": " > ".join(
                    filter(None, [rent_class, *offer["label"].split(">")[:-1]])
                )
                + (f" ({sign}){limit}" if sign else ""),
            }
            for k, text in part.items():
                unit = parsed["units"].get(offer[k])
                r[KRW[k]] = krw(text, unit)
                r[RAW[k]] = f"{tidy(text)}({unit or '단위 모름'})" if tidy(text) else ""
            if offer["option"] == LUMP:
                r["note"] = "; ".join(filter(None, [r["note"], "전세라 월 임대료가 없음"]))
            if offer["option"] == BASE and by["limit"]:
                base = r["deposit_krw"]
            if sign and None not in (base, r["deposit_krw"]):
                step = krw(limit, parsed["units"][parsed["kinds"].index("limit")]) or 0
                if base + (step if sign == "+" else -step) != r["deposit_krw"]:
                    r["reasons"] = [
                        (
                            "전환 금액",
                            f"기본 {base:,}원에 ({sign}){limit}을 더하거나 빼면 {r['deposit_krw']:,}원이 아님",
                        )
                    ]
            out.append(r)
    return out


def share_limits(parsed):
    """LH 행복주택은 한 금액을 두 계층이 함께 쓰면 (+) 줄과 (-) 줄이 계층의 칸과 어긋나 놓인다(`대학생`과 `청년(소득없음)`).

    이웃한 줄의 주택형과 기본 금액이 같은데 (+)만 있는 계층과 (-)만 있는 계층이 나란하면 두 계층 모두에 (+)와 (-)를 준다. 11번 3쪽, 12번과 18번 2쪽의 그림에서 확인했다.
    """
    kinds, rows = parsed["kinds"], parsed["rows"]
    if "limit" not in kinds:
        return rows
    first = kinds.index("limit")
    who = [c for c, k in enumerate(kinds) if k in ("target", "waiting_now", *UNIT_FIELDS)]
    same = [c for c in range(first) if c not in who]

    def person(r):
        return tuple(r["cells"][c] for c in who)

    out, i = [], 0
    while i < len(rows):
        j = i + 1
        while j < len(rows) and all(rows[j]["cells"][c] == rows[i]["cells"][c] for c in same):
            j += 1
        run = rows[i:j]
        signs = defaultdict(set)
        for r in run:
            signs[person(r)] |= {s for s, _ in LIMIT.findall(squeeze(r["cells"][first]))}
        if (
            len(signs) > 1
            and set().union(*signs.values()) == {"+", "-"}
            and all(len(s) == 1 for s in signs.values())
        ):
            for p in signs:
                for r in run:
                    cells = list(r["cells"])
                    for c, v in zip(who, p, strict=False):
                        cells[c] = v
                    out.append(r | {"cells": cells, "by": split_columns(kinds, cells)})
        else:
            out += run
        i = j
    return out
