"""매입임대의 첨부 주택목록(LH xlsx 15개, SH pdf 7개)이 받은 그대로인지, 주택 수가 공고의 모집 호수와 같은지 확인한다. SH의 값은 check_sh_lists.py가 대조한다.

    PYTHONPATH=src python experiments/extraction/check_attachments.py

목록은 data/housing_lists.jsonl에 있다. 떼어 둔 공고도 수만 세고 내용은 화면에 내지 않는다.
"""
import hashlib
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from preprocessing.housing_pdf import read_pdf

ROOT = Path(__file__).resolve().parents[2]
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read_rows(path):
    """첫 시트의 줄을 {열 글자: 글}로 읽는다. 빈 칸과 빈 줄은 뺀다."""
    with zipfile.ZipFile(path) as book:
        shared = ["".join(t.text or "" for t in item.iter(NS + "t")) for item in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows = []
    for row in sheet.iter(NS + "row"):
        cells = {}
        for cell in row.iter(NS + "c"):
            value = cell.find(NS + "v")
            text = "".join(t.text or "" for t in cell.iter(NS + "t")) if value is None else shared[int(value.text)] if cell.get("t") == "s" else value.text
            if text and text.strip():
                cells[re.sub(r"\d", "", cell.get("r"))] = " ".join(text.split())
        if cells:
            rows.append(cells)
    return rows


def main():
    units = {m["doc_id"]: m["units"] for m in map(json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines())}
    wrong = total = 0
    for item in map(json.loads, (ROOT / "data/housing_lists.jsonl").read_text(encoding="utf-8").splitlines()):
        path = ROOT / "data" / item["file"]
        same = hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
        if path.suffix == ".pdf":  # 연번이 이어지지 않으면 read_pdf가 멈춘다
            numbers = [int(row[0].lstrip("A")) for _, row in read_pdf(path)[1]]
        else:
            numbers = [int(row["A"]) for row in read_rows(path) if row.get("A", "").isdigit()]
        # 33번은 공급예정(참고용) 목록이라 모집 수(입주대기자 300명)와 같지 않다. 팀이 적어 둔 수와 견준다
        told = units[item["doc_id"]] if item["is_final"] else item["listed_units"]
        good = same and numbers == list(range(1, told + 1))
        wrong, total = wrong + (not good), total + len(numbers)
        print(item["doc_id"], "받은 그대로" if same else "파일이 다름", f"주택 {len(numbers)} / {'공고' if item['is_final'] else '목록의 기록'} {told}", "" if good else "<- 확인")
    print(f"주택 {total}호, 맞지 않는 공고 {wrong}개")
    return wrong


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
