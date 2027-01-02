"""SH 매입임대 주택목록(pdf) 7개를 옮긴 값이 원문과 같은지 확인한다 (D-040).

    PYTHONPATH=src python experiments/extraction/check_sh_lists.py [공고 번호 …]

1. 모든 칸을 pdfplumber(글을 뽑는 방법이 PyMuPDF와 다르다)로 다시 읽어 견준다.
2. supply.csv의 금액이 머리글을 눈으로 보고 정한 열(PLACES)의 글과 같은지, 빠진 집이 없는지 본다.
3. 공고문의 (주소, 주택형)마다의 공급 호수와, 31·41번의 평균 보증금·임대료를 목록에서 센 것과 견준다.
"""
import csv
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pdfplumber

from preprocessing.housing_list import list_path, list_record
from preprocessing.housing_pdf import read_pdf

ROOT = Path(__file__).resolve().parents[2]
# 첫 쪽의 머리글 그림을 보고 적은 금액 열의 자리: (보증금의 열, 임대료의 열, 순위나 소득의 첫 글자들, 대상)
YOUTH = [(11, 12, "1순위", "청년"), (13, 14, "1순위", "대학생"), (15, 16, "2~3순위", "청년"), (17, 18, "2~3순위", "대학생")]
PLACES = {
    "23": YOUTH, "24": YOUTH, "25": YOUTH,
    "31": [(12, 13, "월평균소득 50%", "신혼"), (14, 15, "월평균소득 70%", "신혼")],
    "33": [(7, 8, "소득50%", "신혼"), (9, 10, "소득70%", "신혼")],
    "40": [(11, 12, "1순위", "대학생"), (14, 15, "2순위", "대학생"), (17, 18, "3순위", "청년")],
    "41": [(12, 13, "월평균소득 80%", "신혼"), (14, 15, "월평균소득 130%", "신혼")],
}
SETTINGS = {"vertical_strategy": "lines", "horizontal_strategy": "lines", "intersection_tolerance": 5}


def squeeze(text):
    return re.sub(r"\s", "", text or "")


def digits(text):
    return re.sub(r"\D", "", text)


def read_again(path):
    """pdfplumber의 표 찾기 → {순번: [칸]}. 합친 머리글 때문에 생긴 빈 열(None)은 뺀다."""
    out = {}
    with pdfplumber.open(path) as book:
        for page in book.pages:
            for table in page.extract_tables(SETTINGS):
                for row in table:
                    cells = [squeeze(c) for c in row if c is not None]
                    if cells and re.fullmatch(r"A?\d+", cells[0]):
                        out[int(cells[0].lstrip("A"))] = cells
    return out


def lot(text):
    """주소에서 지번만. 공고문은 `성내동 404-10`, 목록은 `(성내동 404-10)`으로 적는다."""
    found = re.findall(r"([가-힣]+동\d*가?)\s*(\d+(?:-\d+)?)(?![\d-]|\s*[길로동층호])", text)
    return squeeze("".join(found[-1])) if found else squeeze(text)


def kind(text):
    """`29A (여성)`, `-` → 29A, 빈 글. 목록은 성별을 따로 적는다."""
    return re.sub(r"\((?:남|여)성\)|^-", "", squeeze(text))


def check(doc_id):
    path, lines = list_path(doc_id), []
    _, homes = read_pdf(path)
    again = read_again(path)
    cells = wrong = 0
    for _, row in homes:
        other = again.get(int(row[0].lstrip("A")), [])
        cells += len(row)
        if len(row) != len(other):
            wrong += len(row)
            lines.append(f"  {row[0]}번: 칸의 수 {len(row)} / {len(other)}")
            continue
        for mine, theirs in zip(row, other):
            if squeeze(mine) != theirs:
                wrong += 1
                lines.append(f"  {row[0]}번: `{mine}` / `{theirs}`")
    with open(ROOT / "data/processed/tables/supply.csv", encoding="utf-8-sig", newline="") as f:
        supply = [r for r in csv.DictReader(f) if r["doc_id"] == doc_id]
    rows = [r for r in supply if r["source_file"] == path.name]
    of = {int(r[0].lstrip("A")): (page, r) for page, r in homes}
    lost = []
    for r in rows:
        page, cells_ = of[int(r["source_row"])]
        who = "청년" if r["target_group"] == "이공계 인재" else r["target_group"]
        place = [(a, b) for a, b, rank, w in PLACES[doc_id] if r["income_group"].startswith(rank) and who.startswith(w)]
        if len(place) != 1 or (r["deposit_krw"], r["monthly_rent_krw"]) != tuple(digits(cells_[c - 1]) for c in place[0]) or int(r["source_page"]) != page:
            lost.append(r)
    wanted = sum(bool(digits(r[a - 1])) for _, r in homes for a, *_ in PLACES[doc_id])
    have = {int(r["source_row"]) for r in rows}
    head = f"{doc_id}: {len(homes)}호 / 기록 {list_record(doc_id)['listed_units']}호, 칸 {cells:,}개 가운데 다른 것 {wrong}, 표의 줄 {len(rows):,} / 금액이 적힌 칸 짝 {wanted:,}(다른 줄 {len(lost)}, 빠진 집 {len(of.keys() - have)})"
    told, seen = defaultdict(list), defaultdict(list)
    for r in supply:
        if r["level"] == "주택형별":
            told[lot(r["address"]), kind(r["housing_type"])].append(r)
    for r in rows:
        seen[lot(r["address"]), kind(r["housing_type"])].append(r)
    if told:
        same = mean = means = 0
        for key in told.keys() | seen.keys():
            want = sum({r["units_group"]: int(r["units"]) for r in told.get(key, [])}.values())
            got = len({r["units_group"] for r in seen.get(key, [])})
            same += want == got
            if want != got:
                lines.append(f"  {key}: 공고문 {want}호 / 목록 {got}호")
            groups = {r["units_group"] for r in told.get(key, [])}
            for r in told.get(key, []):
                if r["rent_option"] == "평균" and len(groups) == 1 and want == got:
                    some = [x for x in seen[key] if x["income_group"] == r["income_group"]]
                    means += 1
                    near = bool(some) and all(
                        abs(sum(int(x[k]) for x in some) / len(some) - int(r[k])) < gap
                        for k, gap in (("deposit_krw", 1000), ("monthly_rent_krw", 100)))
                    mean += near
                    if not near:
                        lines.append(f"  {key} {r['income_group']}: 평균이 다름")
        head += f"; 공고문과 호수가 같은 (주소, 주택형) {same}/{len(told.keys() | seen.keys())}" + (f", 평균 금액이 같은 것 {mean}/{means}" if means else "")
    return [head, *lines], wrong + len(lost) + len(of.keys() - have) + abs(wanted - len(rows))


def main():
    records = map(json.loads, (ROOT / "data/housing_lists.jsonl").read_text(encoding="utf-8").splitlines())
    ids = sys.argv[1:] or [r["doc_id"] for r in records if r["file"].endswith(".pdf")]
    bad = 0
    with ProcessPoolExecutor(4) as pool:
        for lines, wrong in pool.map(check, ids):
            bad += wrong
            print("\n".join(lines), flush=True)
    return bad


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(1 if main() else 0)
