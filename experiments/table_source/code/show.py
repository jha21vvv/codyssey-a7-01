"""표가 놓인 쪽을 그림으로 만들고 표마다 자리와 번호를 그린다. 종류를 눈으로 확인하는 데 쓴다.

인자: 작업폴더 나올폴더 번호:쪽[:dpi] …   (빨강 crossing, 파랑 nested, 초록 plain)
"""
import json
import sys
from pathlib import Path

import pymupdf

COLOR = {"crossing": (0.85, 0.1, 0.1), "nested": (0.1, 0.2, 0.9), "plain": (0.05, 0.55, 0.15)}


def draw(work, doc_id, number, tables, dpi=80):
    page = pymupdf.open(work / "pdf" / f"{doc_id}.pdf")[number - 1]
    for t in tables:
        if t["doc_id"] == doc_id and str(number) in t.get("boxes", {}):
            box = pymupdf.Rect(t["boxes"][str(number)]) + (-3, -3, 3, 3)
            page.draw_rect(box, color=COLOR[t["kind"]], width=1.6)
            page.draw_rect(pymupdf.Rect(box.x0, box.y0 - 9, box.x0 + 32, box.y0), color=COLOR[t["kind"]], fill=COLOR[t["kind"]])
            page.insert_text((box.x0 + 2, box.y0 - 1.5), t["id"], fontsize=8, color=(1, 1, 1))
    return page.get_pixmap(dpi=dpi)


if __name__ == "__main__":
    work, out = Path(sys.argv[1]), Path(sys.argv[2])
    tables = json.loads((work / "tables_text.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    for spec in sys.argv[3:]:
        doc_id, number, *dpi = spec.split(":")
        draw(work, doc_id, int(number), tables, int(dpi[0]) if dpi else 80).save(out / f"{doc_id}_{int(number):02d}.png")
