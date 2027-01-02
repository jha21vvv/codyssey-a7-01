"""매입임대의 첨부 주택목록(LH는 xlsx, SH는 pdf) → 주택과 임대조건마다 한 줄 (D-019, D-040).

집마다의 금액이 공고문에 없고 이 목록에만 있다. 출처는 파일 이름과 목록의 순번(pdf면 쪽도)으로 적는다. xlsx는 새 의존성을 더하지 않으려고 표준 라이브러리로 읽는다.
"""

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .columns import find_district, krw, number, tidy
from .housing_pdf import read_pdf
from .supply import BASE, DOWN, NEW, UP

ROOT = Path(__file__).resolve().parents[2]
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


PLANNED = "공급예정(참고용) 목록"  # 최종 목록이 아닌 것(33번). 호수를 공급 호수로 세지 않는다


def list_record(name, root=ROOT):
    """공고 번호나 목록의 파일 이름 → data/housing_lists.jsonl의 기록. 목록이 없는 공고면 None.

    파일 이름은 앞의 공고 번호만 본다. 2027-01-02 전에 쓴 문항과 기록은 `28_LH_공급주택목록.xlsx`처럼 팀이 이름을 정하기 전의 이름을 적는다(D-039).
    """
    records = map(
        json.loads, (root / "data/housing_lists.jsonl").read_text(encoding="utf-8").splitlines()
    )
    return next((r for r in records if r["doc_id"] == name[:2]), None)


def list_path(name, root=ROOT):
    """공고 번호나 목록의 파일 이름 → 목록의 자리"""
    record = list_record(name, root)
    return record and root / "data" / record["file"]


def letters(n):
    """1 → A, 27 → AA"""
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def position(ref):
    """`AB12` → (12, 28)"""
    col, row = re.fullmatch(r"([A-Z]+)(\d+)", ref).groups()
    n = 0
    for c in col:
        n = n * 26 + ord(c) - 64
    return int(row), n


def read_sheet(path):
    """첫 시트 → {(줄, 열): 글}. 합친 칸은 첫 칸의 글을 모든 칸에 채운다."""
    with zipfile.ZipFile(path) as book:
        shared = [
            "".join(t.text or "" for t in item.iter(NS + "t"))
            for item in ET.fromstring(book.read("xl/sharedStrings.xml"))
        ]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    cells = {}
    for cell in sheet.iter(NS + "c"):
        value = cell.find(NS + "v")
        text = (
            "".join(t.text or "" for t in cell.iter(NS + "t"))
            if value is None
            else shared[int(value.text)]
            if cell.get("t") == "s"
            else value.text
        )
        if text and text.strip():
            cells[position(cell.get("r"))] = text
    for merged in sheet.iter(NS + "mergeCell"):
        (top, left), (bottom, right) = map(position, merged.get("ref").split(":"))
        if (top, left) in cells:
            for r in range(top, bottom + 1):
                for c in range(left, right + 1):
                    cells[r, c] = cells[top, left]
    return cells


# 열 이름(빈칸을 빼고 위에서 아래로 이은 것)의 꼴 → 속성. 위에 있는 것이 먼저다
COLUMNS = [
    (r"순번|(?:^|>)(?:연번|번호)$", "no"),
    (r"(?:^|>)[^>]*보증금[^>]*$", "deposit"),
    (r"(?:^|>)월?임대료(?:\(원\)|\(VAT미포함\))?$", "rent"),
    (r"임대료\(VAT포함\)$", "rent_with_vat"),
    (r"지자체|열람|공용|면적계", "skip"),
    (r"(?:^|>)지번주소$", "lot"),
    (r"주소", "address"),
    (r"(?:^|>)(?:자치구|구)$", "district"),
    (r"(?:^|>)(?:구분|신규/재공급)$", "supply_type"),
    (r">동$", "building"),
    (r"(?:^|>)호$", "room"),
    (r"주택군|주택명|대표단지명", "complex"),
    (r"전용면적", "area"),
    (r"공급형|(?:^|>)주택형(?:\(공개\))?$", "housing_type"),
    (r"성별", "gender"),
    (r"방수|층수|승강기|주택유형", "note"),
    (r"주택구조|방개수|(?:^|>)유형$|일반형/전세형|장애인호실|지하철역|도보거리|예상관리비", "note"),
    (r"주민공동시설|주차|연락처", "skip"),
]
# SH 청년의 목록은 같은 집의 금액을 대상과 순위마다 다르게 적는다. 대상은 머리글에만 있다
WHO = re.compile(r"청년|대학생(?:[^(>/]*[가-힣])?")
UNIT = "원"  # 열 이름에 단위가 없는 목록이 있다. 값이 10원 단위까지 적혀 있고, 단위를 적은 목록(38, 39)은 모두 `(원)`이다


def read_list(path):
    """→ (열마다의 이름, 열마다의 속성, [(순번, {열: 글}, pdf의 쪽)]). xlsx는 첫 열이 1인 줄부터 집이고 그 위는 머리글이다."""
    if path.suffix == ".pdf":
        names, homes = read_pdf(path)
        rows = [
            (int(row[0].lstrip("A")), {c: text for c, text in enumerate(row, 1) if text}, page)
            for page, row in homes
        ]
        return names, kinds_of(names), rows
    cells = read_sheet(path)
    width = max(c for _, c in cells)
    first = min(r for (r, c), text in cells.items() if c == 1 and text.strip() == "1")
    top = min(r for (r, c), text in cells.items() if c == 1 and "순번" in text)
    names = []
    for c in range(1, width + 1):
        path_ = dict.fromkeys(
            " ".join(cells[r, c].split()) for r in range(top, first) if (r, c) in cells
        )
        names.append(">".join(path_))
    rows = [
        (int(cells[r, 1]), {c: cells[r, c] for c in range(1, width + 1) if (r, c) in cells}, "")
        for r in range(first, max(r for r, _ in cells) + 1)
        if cells.get((r, 1), "").strip().isdigit()
    ]
    return names, kinds_of(names), rows


def kinds_of(names):
    return [
        next((k for pattern, k in COLUMNS if re.search(pattern, re.sub(r"\s", "", name))), None)
        if name
        else "skip"
        for name in names
    ]


def place(address, lot, complex_name):
    """주소 칸 → (주소, 건물의 동). SH는 `강동대로55길 40 (성내동, 서도휴빌) 102동 201호`처럼 동호까지 적는다. 단지 이름에 이미 있는 동은 다시 적지 않는다."""
    address = re.sub(r"(?<=\s)\S*\d호$", "", address).strip()
    building = re.search(r"\)\s*(\S+동)$", address)
    address = f"{address}, {lot}" if lot else address
    return address, building[1] if building and building[1] not in complex_name else ""


def list_rows(path, doc_id, group, planned=False):
    """주택목록 → 행. group은 목록에 없는 공급 대상(`신혼·신생아Ⅰ`)이다. planned는 최종 목록이 아닌 것이다. 사전에 없는 열의 이름은 함께 돌려준다."""
    names, kinds, homes = read_list(path)
    is_pdf = path.suffix == ".pdf"

    def of(kind):
        return [c for c, k in enumerate(kinds, 1) if k == kind]

    def after(kind, c):
        return next((x for x in of(kind) if x > c), None)

    pairs = [
        (
            c,
            after("rent", c),
            after("rent_with_vat", c),
            *((BASE, *rank_of(names[c - 1])) if is_pdf else (*condition(names[c - 1]), "")),
        )
        for c in of("deposit")
    ]
    out = []
    for no, cells, page in homes:

        def get(kind):
            value = tidy(cells.get(next(iter(of(kind)), 0), ""))
            return "" if value == "-" else value

        area = number(get("area"))
        address, building = get("address"), get("building")
        if is_pdf:
            address, building = place(address, get("lot"), get("complex"))
        # 33번에는 단지 이름의 열이 없고 주소의 괄호에 적혀 있다: `(성내동, 서도휴빌)`
        bracket = re.search(r"\([^(),]+, ?([^()]+)\)", address)
        complex_name = get("complex") or (bracket[1].strip() if bracket else "")
        unit_no = " ".join(
            v if v.endswith(s) else v + s for v, s in ((building, "동"), (get("room"), "호")) if v
        )
        row = {
            "doc_id": doc_id,
            "source_file": path.name,
            "source_page": page,
            "source_row": no,
            "table_id": path.stem,
            "table_row": no,
            "level": "주택별",
            "supply_type": get("supply_type").replace("신규공급", NEW),
            "complex_name": complex_name,
            "district": get("district") or find_district(address),
            "address": address,
            "unit_no": unit_no,
            "housing_type": get("housing_type"),
            "area_m2": area and round(area, 4),
            "area_raw": get("area"),
            "units": None if planned else 1,
            "units_raw": "" if planned else "주택마다 한 줄",
            "units_group": f"{path.stem}#{no}",
        }
        about = [PLANNED] * planned + [
            f"{names[c - 1].split('>')[-1]} {tidy(cells[c])}"
            for c in of("note")
            if tidy(cells.get(c, "")) not in ("", "-")
        ]
        for deposit, rent, vat, option, income, who in pairs:
            paid, monthly = tidy(cells.get(deposit, "")), tidy(cells.get(rent, ""))
            if {paid, monthly} == {"-"}:  # 그 대상에게 내놓지 않는 집이다(23번의 17호)
                continue
            full = [f"부가세 포함 월 임대료 {tidy(cells[vat])}원"] if cells.get(vat) else []
            out.append(
                row
                | {
                    "target_group": " ".join(filter(None, [who or group, get("gender")])),
                    "income_group": income,
                    "rent_option": option,
                    "condition_raw": " > ".join(names[deposit - 1].split(">")[:-1]),
                    "deposit_krw": krw(paid, UNIT),
                    "monthly_rent_krw": krw(monthly, UNIT),
                    "deposit_raw": paid and f"{paid}({UNIT})",
                    "rent_raw": monthly and f"{monthly}({UNIT})",
                    "note": "; ".join(about + full),
                }
            )
    return out, [f"{letters(c)} {names[c - 1]}" for c, k in enumerate(kinds, 1) if k is None]


def condition(name):
    """`그 외(소득70%이하)>임대료→보증금 최대전환시>임대보증금` → (임대조건의 종류, 소득 구간)"""
    parts = [p for p in name.split(">")[:-1] if p != "임대조건"]
    text = re.sub(r"\s", "", ">".join(parts))
    option = (
        UP
        if re.search(r"임대료→보증금(?:으로)?최대전환", text)
        else DOWN
        if re.search(r"보증금→임대료(?:로)?최대전환", text)
        else BASE
        if "기본" in text
        else "전세형"
        if "전세형" in text
        else ""
    )
    return option, " / ".join(p for p in parts if not re.search(r"최대\s*전환|기본", p))


def rank_of(name):
    """SH 목록의 금액 열 → (순위나 소득 구간, 대상). `3순위 청년 (시세 50% 적용, 기본 보증금)>보증금` → (`3순위 (시세 50% 적용)`, 청년)"""
    parts = [p for p in name.split(">")[:-1] if p != "보증금 및 임대료(원)"]
    who = next((m[0] for p in parts if (m := WHO.search(p))), "")
    parts = [re.sub(r",\s*(?:별도|기본) 보증금", "", p.replace(who, "")) for p in parts]
    return " / ".join(" ".join(p.split()) for p in parts if p.strip()), who
