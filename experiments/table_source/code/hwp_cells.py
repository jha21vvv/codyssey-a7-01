"""HWP·HWPX의 글을 문서 차례대로, 어느 표의 어느 칸인지와 함께 적는다. 나(`hwp_side.py`)의 재료다.

인자: 작업폴더 파서폴더. 작업폴더에 hwp.json({번호: [형식, 파일]})이 있어야 한다. HWP 파서(imdae 패키지)는 이 저장소에 없다.
파서는 고치지 않는다. 파서가 버리는 칸의 높이만 옆에서 함께 읽어, 눈에 보이지 않는 줄을 뺄 때 쓴다.
나오는 것: hwp_cells/{번호}.json = {"tables": [{"parent": [표, 칸] 또는 null, "owners": 줄마다 칸 번호}], "pieces": [[글, 표, 칸]]}
"""
import json
import struct
import sys
from pathlib import Path

HELD_OUT = {"02", "05", "14", "16", "20", "21", "22", "23", "26", "33", "37", "42", "47"}
THIN = 100                # 이보다 낮은 줄(1pt)에는 글이 들어갈 수 없다


def with_heights(reader, heights_of):
    """파서의 표 읽기가 낸 칸에 높이를 붙인다."""
    read = reader.table

    def table(self, node):
        items = read(self, node)
        if items and hasattr(items[-1], "cells"):
            for cell, height in zip(items[-1].cells, heights_of(node), strict=True):
                cell.height = height
        return items
    reader.table = table


def drop_thin_rows(table, cell_text):
    """높이가 0에 가까운 줄을 뺀다. 줄 번호와 눈에 보이는 줄이 어긋난 표에 있다. 그 줄에만 있는 글은 버리지 않는다."""
    height = [0] * max(c.row + c.row_span for c in table.cells)
    for c in sorted(table.cells, key=lambda c: (c.row + c.row_span, c.row_span)):
        last = c.row + c.row_span - 1
        height[last] = max(height[last], c.height - sum(height[c.row:last]))
    for row in reversed([r for r, h in enumerate(height) if h < THIN]):
        below = {(c.col, cell_text(c.items)) for c in table.cells if c.row == row + 1}
        if all(c.row_span > 1 or (c.col, cell_text(c.items)) in below for c in table.cells if c.row <= row < c.row + c.row_span):
            for c in table.cells:
                if c.row > row:
                    c.row -= 1
                elif row < c.row + c.row_span:
                    c.row_span -= 1
            table.cells = [c for c in table.cells if c.row_span]


def main(work, source):
    sys.path.insert(0, source)
    import imdae
    from imdae.parse import hwp, hwpx
    from imdae.parse.tables import build_grid, cell_text

    def hwp_heights(node):
        split = next((i for i, child in enumerate(node.children) if child.tag == hwp.TABLE), len(node.children))
        return [struct.unpack_from("<I", c.data, 20)[0] for c in node.children[split + 1:] if c.tag == hwp.LIST_HEADER and len(c.data) >= 16]

    def hwpx_heights(node):
        cells = [cell for row in node if hwpx._name(row) == "tr" for cell in row if hwpx._name(cell) == "tc"]
        return [int(next(part.get("height") for part in cell if hwpx._name(part) == "cellSz")) for cell in cells]

    def walk(items, tables, pieces, at=(None, None)):
        for item in items:
            if not hasattr(item, "cells"):
                pieces.append([item.text, *at])
            elif len(item.cells) == 1:                    # 한 칸짜리 상자의 글은 상자를 둘러싼 칸의 글이다
                walk(item.cells[0].items, tables, pieces, at)
            elif item.cells:
                number = len(tables)
                drop_thin_rows(item, cell_text)
                tables.append({"parent": None if at[0] is None else list(at), "owners": build_grid(item).owners})
                for index, cell in sorted(enumerate(item.cells), key=lambda c: (c[1].row, c[1].col)):
                    walk(cell.items, tables, pieces, (number, index))

    print(imdae.__file__)
    with_heights(hwp._Reader, hwp_heights)
    with_heights(hwpx._Reader, hwpx_heights)
    (work / "hwp_cells").mkdir(exist_ok=True)
    for doc_id, (kind, file) in sorted(json.loads((work / "hwp.json").read_text(encoding="utf-8")).items()):
        if doc_id in HELD_OUT:
            raise SystemExit(f"최종 평가용으로 떼어 둔 공고: {doc_id}")
        tables, pieces = [], []
        walk((hwp.read_hwp if kind == "hwp" else hwpx.read_hwpx)(Path(file)), tables, pieces)
        (work / "hwp_cells" / f"{doc_id}.json").write_text(json.dumps({"tables": tables, "pieces": pieces}, ensure_ascii=False), encoding="utf-8")
        print(doc_id, kind, "표", len(tables), "글 조각", len(pieces))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(Path(sys.argv[1]), sys.argv[2])
