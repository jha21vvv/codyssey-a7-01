"""정답(fix_truth.jsonl)이 표본·칸 고르기와 맞는지, 적은 글이 PDF의 그 쪽에 있는지 본다. 이름과 열 이름은 표가 놓인 쪽 어디에 있어도 된다.

python fix_check.py   (PyMuPDF가 필요하다)
"""
import json
import sys

import pymupdf

from fix_sample import FOLDER, pick_cells, read
from fix_score import norm, read_lines

ROOT = FOLDER.parents[1]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    meta = {m["doc_id"]: m["file"] for m in read_lines(ROOT / "data" / "metadata.jsonl")}
    sample, cells, truth = {t["id"]: t for t in read("fix_sample.json")}, read("fix_cells.json"), read_lines(FOLDER / "fix_truth.jsonl")
    problems, pages = [], {}
    for table_id in sample:
        want = ["%d-%d" % c for c in pick_cells(table_id, cells[table_id])]
        if sorted(want) != sorted(x["cell"] for x in truth if x["table"] == table_id):
            problems.append(f"{table_id}: 고른 칸 {want}와 정답의 칸이 다름")
    for x in truth:
        doc_id = x["table"][:2]
        if doc_id not in pages:
            raw = ["".join(w[4] for w in p.get_text("words")) for p in pymupdf.open(ROOT / "data" / meta[doc_id])]
            pages[doc_id] = [norm(t) + "\n" + t for t in raw]          # 기호뿐인 값은 원문에서 찾는다
        text = pages[doc_id]
        spread = sample[x["table"]]["pages"]
        for field, where in (("value", [p for p in spread if p >= x["page"]]), ("names", spread), ("cols", spread)):
            wants = [x["value"]] if field == "value" else x[field]
            for part in (p for w in wants for p in (w if isinstance(w, list) else [w])):
                if norm(part) and not any(norm(part) in text[p - 1] for p in where):
                    problems.append(f"{x['table']} {x['cell']} {field}: 글에 없음 {part}")
    print(f"정답 {len(truth)}개", "문제 없음" if not problems else "\n".join(problems))


if __name__ == "__main__":
    main()
