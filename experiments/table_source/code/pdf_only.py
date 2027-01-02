"""PDF 도구(PyMuPDF, Camelot)가 찾은 표 가운데 글의 70% 이상이 그 쪽의 HWP 표에 없는 것을 찾는다. 규칙은 ../rules.md의 1절.

인자: 작업폴더. list_tables.py를 먼저 돌리고, cam_{번호}.json(camelot_all.py의 결과)을 둔다. 나온 것은 쪽 그림으로 보고 진짜 표만 extra.json에 넣는다.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from list_tables import grams, norm, on_pages, pages_of  # noqa: E402


def check(work, doc_id):
    """(본 표의 수, HWP 표에 없는 표)"""
    count, found = 0, []
    tables, rows, *_ = pages_of(doc_id, work)
    on = {}
    for t, by_row in zip(tables, rows):
        for p in on_pages(by_row):
            on.setdefault(p, set()).update(grams(norm("".join(c or "" for r in t["rows"] for c in r))), *(grams(norm(c)) for r in t["rows"] for c in r))
    camelot = json.loads((work / f"cam_{doc_id}.json").read_text(encoding="utf-8"))
    for number, page in enumerate(pymupdf.open(work / "pdf" / f"{doc_id}.pdf"), 1):
        for tool, grids in (("pymupdf", [t.extract() for t in page.find_tables().tables]), ("camelot", camelot.get(str(number), []))):
            for grid in grids:
                text = norm("".join(c or "" for r in grid for c in r))
                if len(grid) < 2 or max(map(len, grid)) < 2 or len(text) < 3:
                    continue
                count += 1
                mine = set().union(*(grams(norm(c)) for r in grid for c in r)) or grams(text)
                missing = len(mine - on.get(number, set())) / len(mine)
                if missing >= 0.7:
                    found.append((doc_id, number, tool, len(grid), max(map(len, grid)), round(missing, 2), text[:70]))
    return count, found


def main(work):
    sys.stdout.reconfigure(encoding="utf-8")
    ids = sorted(f.stem for f in (work / "hwp").glob("*.json"))
    with ProcessPoolExecutor(8) as pool:
        results = list(pool.map(check, [work] * len(ids), ids))
    found = [f for _, more in results for f in more]
    print("PDF 도구가 찾은 표", sum(n for n, _ in results), "| HWP 표에 없는 것", len(found))
    for f in found:
        print(*f)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
