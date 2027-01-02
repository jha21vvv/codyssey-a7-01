"""HWP·HWPX를 읽어 글 조각을 문서 차례대로 적고, 조각마다 어느 표의 어느 칸인지 남긴다.

인자: 작업폴더 파서폴더. 작업폴더에 hwp.json({번호: [형식, 파일]})이 있어야 한다. HWP 파서(imdae 패키지)는 이 저장소에 없다.
나오는 것: hwp/{번호}.json = {"tables": [{"parent", "place", "rows"}], "pieces": [[글, 표 번호 또는 null, 줄]]}
place: top(그냥 표) / box(한 칸짜리 글상자 안) / cell(다른 표의 칸 안)
"""
import json
import sys
from pathlib import Path

work, source = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, source)
import imdae  # noqa: E402
from imdae.parse.hwp import read_hwp  # noqa: E402
from imdae.parse.hwpx import read_hwpx  # noqa: E402
from imdae.parse.raw import RawTable  # noqa: E402
from imdae.parse.tables import build_grid  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
HELD_OUT = {"02", "05", "14", "16", "20", "21", "22", "23", "26", "33", "37", "42", "47"}


def walk(items, tables, pieces, parent=None, place="top", row=None):
    for item in items:
        if not isinstance(item, RawTable):
            if item.text:
                pieces.append([item.text, parent, row])
        elif len(item.cells) == 1:                        # 한 칸짜리 상자는 표로 세지 않는다
            walk(item.cells[0].items, tables, pieces, parent, "cell" if place == "cell" else "box", row)
        elif item.cells:
            number = len(tables)
            tables.append({"parent": parent, "place": place, "rows": build_grid(item).rows})
            for cell in sorted(item.cells, key=lambda c: (c.row, c.col)):
                walk(cell.items, tables, pieces, number, "cell", cell.row)


print(imdae.__file__)
(work / "hwp").mkdir(exist_ok=True)
for doc_id, (kind, file) in sorted(json.loads((work / "hwp.json").read_text(encoding="utf-8")).items()):
    if doc_id in HELD_OUT:
        raise SystemExit(f"최종 평가용으로 떼어 둔 공고: {doc_id}")
    tables, pieces = [], []
    walk((read_hwp if kind == "hwp" else read_hwpx)(Path(file)), tables, pieces)
    (work / "hwp" / f"{doc_id}.json").write_text(json.dumps({"tables": tables, "pieces": pieces}, ensure_ascii=False), encoding="utf-8")
    print(doc_id, kind, "표", len(tables), "글 조각", len(pieces))
