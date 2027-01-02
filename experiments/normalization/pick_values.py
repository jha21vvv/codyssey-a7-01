"""대조할 값 100개를 뽑고, 일부러 틀린 값 10개를 섞어, 대조하는 AI에게 줄 쪽 그림과 행을 작업폴더에 만든다. 규칙은 check_rules.md의 3절.

    PYTHONPATH=src python experiments/normalization/pick_values.py 20270120 작업폴더

작업폴더/batch1~5에 tasks.md와 그림이 생긴다. 어느 것이 섞은 값인지는 작업폴더/key.json에만 있다.
"""
import json
import random
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import date
from pathlib import Path

import pymupdf

from preprocessing.normalize import HELD_OUT, OUT, ROOT, read_csv, read_jsonl

BATCHES = 5
QUOTA = {          # 공고 종류 → (뽑는 공고, 공급, 일정, 기준)
    "청년안심주택": ("01 03 04", 8, 2, 3), "행복주택 SH": ("06 07 08", 8, 2, 3), "행복주택 LH": ("09 10 11 12 13 15 17 18 19", 10, 4, 4),
    "매입임대 SH": ("24 25 31 40 41", 8, 3, 3), "매입임대 LH": ("27 28 29 30 32 34 35 36 38 39", 10, 3, 3), "장기전세·미리내집": ("43 44 45 46", 8, 3, 2), "일반주택형 미리내집": ("48 49 50", 8, 3, 2)}
VALUES = {
    "supply": {"units": "이번에 공급하는 집의 수(호)", "units_incl_waitlist": "예비자까지 합친 모집 수", "units_built": "지은 집의 수(호)", "area_m2": "전용면적(㎡)", "deposit_krw": "보증금 또는 전세금의 합계(원)",
               "down_payment_krw": "계약금(원)", "balance_krw": "잔금(원)", "monthly_rent_krw": "월 임대료(원)"},
    "schedule": {"start": "시작하는 날", "end": "끝나는 날"},
    "criteria": {"value": "기준 값"}}
LABELS = {
    "supply": {"supply_type": "공급 구분", "complex_name": "단지", "district": "자치구", "address": "주소", "unit_no": "동·호", "housing_type": "주택형", "area_raw": "전용면적의 원문", "target_group": "대상",
               "income_group": "소득 구간", "rent_option": "임대조건", "condition_raw": "열 이름의 원문", "note": "비고"},
    "schedule": {"event": "단계", "event_raw": "단계의 원문", "target_group": "대상", "method": "방법", "start_time": "시작 시각", "end_time": "끝 시각"},
    "criteria": {"kind": "종류", "target_group": "대상", "purpose": "쓰임", "rank": "순위", "household_size": "가구원 수", "children": "자녀 수", "dual_income": "맞벌이", "ratio_pct": "소득 비율(%)", "unit": "단위", "condition_raw": "조건의 원문"}}
HIDE = {"area_m2": "area_raw", "value": ""}
MONEY = ("deposit_krw", "down_payment_krw", "balance_krw", "monthly_rent_krw")


def draw(tables, rng, doc_ids, table, many, taken):
    """공고를 섞어 차례로 돌며 하나씩. → [(행, 열)], 행이 없는 공고"""
    by_doc = {d: [r for r in tables[table] if r["doc_id"] == d and r["status"] == "ok"] for d in doc_ids}
    empty = [d for d in doc_ids if not by_doc[d]]
    order, out = [d for d in doc_ids if by_doc[d]], []
    rng.shuffle(order)
    while len(out) < many:
        row = rng.choice(by_doc[order[len(out) % len(order)]])
        columns = [c for c in VALUES[table] if row[c]]
        if not columns:          # 날짜가 정해지지 않은 단계(`개별 안내`)
            continue
        column = rng.choice(columns)
        if (id(row), column) not in taken:
            taken.add((id(row), column))
            out.append((table, row, column))
    return out, empty


def real_day(text):
    try:
        return bool(date.fromisoformat(text if len(text) == 10 else text + "-01"))
    except ValueError:
        return False


def plant(tables, rng, how, used):
    """100개에 없는 행의 값이나 조건 하나를 틀리게 고친다. → (표, 고친 행, 열, 무엇을 고쳤는지)"""
    while True:
        table = {"같은 줄의 다른 열": "supply", "단위 10배": rng.choice(["supply", "criteria"])}.get(how) or rng.choice(["supply", "supply", "schedule", "criteria"])
        doc_id = rng.choice(sorted({r["doc_id"] for r in tables[table]} - HELD_OUT))
        rows = [r for r in tables[table] if r["doc_id"] == doc_id and r["status"] == "ok"]
        row = rng.choice(rows)
        columns = [c for c in VALUES[table] if row[c]]
        if id(row) in used or not columns:
            continue
        column, new = rng.choice(columns), dict(row)
        near = [r for r in rows if r["table_id"] == row["table_id"] and r is not row]
        if how == "숫자 하나":
            spots = [m.start() for m in re.finditer(r"\d", row[column])][1:]
            if table == "schedule":
                spots = spots[-1:]
            if not spots:
                continue
            at = rng.choice(spots)
            new[column] = row[column][:at] + str((int(row[column][at]) + rng.randint(1, 9)) % 10) + row[column][at + 1:]
            if table == "schedule" and not real_day(new[column]):
                continue
        elif how == "같은 줄의 다른 열":
            column = "deposit_krw"
            new[column] = row["balance_krw"] or row["down_payment_krw"]
        elif how == "위아래 줄":
            around = [r for r in near if abs(int(r["table_row"]) - int(row["table_row"])) == 1 and r["rent_option"] == row["rent_option"] and r["income_group"] == row["income_group"]] if table == "supply" else near[:]
            if not around:
                continue
            new[column] = rng.choice(around)[column]
        elif how == "단위 10배":
            column = rng.choice([c for c in MONEY if row[c]] or [""]) if table == "supply" else "value"
            if not column or table == "criteria" and row["unit"] != "원":
                continue
            new[column] = row[column] + "0"
        else:          # 조건 바꾸기: 값은 그대로 두고 조건을 다른 행의 것으로
            names = {"supply": ("income_group", "rent_option"), "schedule": ("event",), "criteria": ("household_size", "dual_income", "ratio_pct")}[table]
            name = rng.choice(names)
            others = [r for r in near if r[name] and row[name] and r[name] != row[name] and r[column] != row[column] and (table != "supply" or r["table_row"] == row["table_row"])]
            if table == "supply" and column not in MONEY or not others:
                continue
            other = rng.choice(others)
            new[name] = other[name]
            for raw in ("condition_raw", "event_raw"):
                if raw in new:
                    new[raw] = other[raw]
            return table, new, column, f"{how}: {name} {row[name]} → {new[name]}", id(row)
        if new[column] and new[column] != row[column]:
            return table, new, column, f"{how}: {row[column]} → {new[column]}", id(row)


NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def sheet_text(path, no):
    """주택목록에서 머리글의 칸(합친 자리 포함)과 그 순번의 줄, 위아래 줄을 주소와 함께. 정규화 코드의 읽는 함수를 쓰지 않는다."""
    with zipfile.ZipFile(path) as book:
        shared = ["".join(t.text or "" for t in i.iter(NS + "t")) for i in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    merged = {m.get("ref").split(":")[0]: m.get("ref") for m in sheet.iter(NS + "mergeCell")}
    lines, target, head = {}, None, True
    for row in sheet.iter(NS + "row"):
        cells = []
        for c in row.iter(NS + "c"):
            v = c.find(NS + "v")
            text = shared[int(v.text)] if v is not None and c.get("t") == "s" else v.text if v is not None else "".join(t.text or "" for t in c.iter(NS + "t"))
            if text and text.strip():
                cells.append((c.get("r"), " ".join(text.split())))
        first = next((t for a, t in cells if re.fullmatch(r"A\d+", a)), "")
        head = head and first != "1"
        lines[int(row.get("r"))] = (head, " | ".join(f"{merged.get(a, a)}={t}" for a, t in cells))
        if not head and first == str(no):
            target = int(row.get("r"))
    return [t for n, (h, t) in sorted(lines.items()) if t and h], [(n, lines[n][1]) for n in (target - 1, target, target + 1) if n in lines and not lines[n][0]]


def page_of(row, column):
    """그 값이 적힌 쪽. 호수와 넓이는 금액과 다른 표에서 옮겼을 수 있다."""
    return int(row.get("area_page" if column == "area_m2" else "units_page" if column.startswith("units") else "page") or row["page"])


def task_text(number, table, row, column, pages):
    hide = {HIDE.get(column), "ratio_pct" if column == "value" and row.get("kind") == "소득 비율" else None}
    text = [f"## {number}번", ""]
    text += [f"- 출처: {row['source_file']}의 순번 {row['source_row']}"] if row.get("source_file") else [f"- 출처: {row['doc_id']}번 공고 {page_of(row, column)}쪽 (그림: {', '.join(pages)})"]
    if not row.get("source_file") and table == "supply" and page_of(row, column) != int(row["page"]):
        text.append(f"- 같은 행의 금액은 {row['page']}쪽에 있다. 볼 값은 {page_of(row, column)}쪽에 있어야 한다")
    for name, label in LABELS[table].items():
        value = row[name]
        if name == "condition_raw":          # 조건 글에 섞인 금액은 가린다
            value = re.sub(r"\d[\d,]*(?:억 ?)?[\d,]*\s*(?:만|천)?\s*원", "○○원", value)
        if value and name not in hide:
            text.append(f"- {label}: {value}")
    value = row[column]
    text.append(f"- **볼 값 — {VALUES[table][column]}{'(' + row['unit'] + ')' if table == 'criteria' else ''}: {int(value):,}**" if re.fullmatch(r"\d{4,}", value) else f"- **볼 값 — {VALUES[table][column]}{'(' + row['unit'] + ')' if table == 'criteria' else ''}: {value}**")
    return "\n".join(text) + "\n"


def main():
    seed, work = int(sys.argv[1]), Path(sys.argv[2])
    tables = {name: read_csv(OUT / f"{name}.csv") for name in VALUES}
    assert not HELD_OUT & {d for docs, *_ in QUOTA.values() for d in docs.split()}
    first_page = {r["table_id"]: int(r["page_start"]) for r in read_csv(OUT / "sources.csv") if r["page_start"]}
    files = {m["doc_id"]: m["file"] for m in read_jsonl(ROOT / "data/metadata.jsonl")}
    rng, items, taken = random.Random(seed), [], set()
    for kind, (docs, *many) in QUOTA.items():
        for table, k in zip(VALUES, many):
            got, empty = draw(tables, rng, docs.split(), table, k, taken)
            items += [(*x, None) for x in got]
            if empty:
                print(kind, table, "행이 없는 공고", empty)
    used = {i for i, _ in taken}
    for how in ("숫자 하나", "같은 줄의 다른 열", "위아래 줄", "조건", "단위 10배") * 2:
        table, row, column, what, home = plant(tables, rng, how, used)
        used.add(home)
        items.append((table, row, column, what))
    items.sort(key=lambda x: x[1]["doc_id"])          # 같은 공고를 한 AI가 보게 모은 뒤 묶음 안에서 섞는다
    key, number, size = [], 0, -(-len(items) // BATCHES)
    for b in range(BATCHES):
        folder, part = work / f"batch{b + 1}", items[b * size:(b + 1) * size]
        folder.mkdir(parents=True)
        rng.shuffle(part)
        text, drawn = [], set()
        for table, row, column, planted in part:
            number += 1
            names = []
            if row.get("source_file"):
                head, near = sheet_text(ROOT / "data/raw/housing_lists" / row["source_file"], row["source_row"])
                body = task_text(number, table, row, column, []) + "\n원본의 머리글 칸(합친 칸은 `A1:C1=` 꼴)\n\n" + "\n".join(f"    {x}" for x in head) + "\n\n원본의 그 순번과 위아래 줄\n\n" + "\n".join(f"    {n}행: {x}" for n, x in near) + "\n"
            else:
                page = page_of(row, column)
                whole = first_page.get(row["table_id"], page) if page == int(row["page"]) else int(row["page"])
                for p in dict.fromkeys((page, whole, page - 1)):
                    if p < 1:
                        continue
                    for half, (a, z) in (("위", (0, 0.54)), ("아래", (0.46, 1))):
                        name = f"{row['doc_id']}_{p:02d}쪽_{half}.png"
                        names.append(name)
                        if name not in drawn:
                            drawn.add(name)
                            sheet = pymupdf.open(ROOT / "data" / files[row["doc_id"]])[p - 1]
                            box = sheet.rect
                            sheet.get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), clip=pymupdf.Rect(0, box.height * a, box.width, box.height * z)).save(folder / name)
                body = task_text(number, table, row, column, names)
            text.append(body)
            key.append({"no": number, "seed": seed, "batch": b + 1, "file": table, "doc_id": row["doc_id"], "page": "" if row.get("source_file") else page_of(row, column), "source_row": row.get("source_row", ""), "table_id": row["table_id"], "table_row": row.get("table_row", ""),
                        "column": column, "value": row[column], "planted": planted, "row": {k: v for k, v in row.items() if v and k not in ("status", "check_reason")}})
        (folder / "tasks.md").write_text("\n".join(text), encoding="utf-8")
    (work / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    count = defaultdict(int)
    for k in key:
        count["섞은 값" if k["planted"] else k["file"]] += 1
    print("씨앗", seed, dict(count))


if __name__ == "__main__":
    main()
