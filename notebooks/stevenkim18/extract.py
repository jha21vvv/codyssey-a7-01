"""공고문 표 추출 비교와 자동 검사 (#12~#17).

모든 도구의 결과를 Table 하나로 맞춰, 같은 기준으로 누락을 셉니다.
"""

import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pdfplumber
import pymupdf

ROOT = Path(__file__).resolve().parents[2]

# 제출 양식이 시작되는 쪽 (PDF 기준, 1부터). 이 쪽부터 끝까지는 확인하지 않는다.
FORM_START = {
    "20": 20, "21": 20, "22": 20, "26": 20, "27": 20, "28": 20, "29": 21, "30": 20,
    "32": 20, "34": 21, "35": 20, "36": 20, "37": 18, "38": 17, "39": 17,
}  # fmt: skip

# 점선은 0.5pt 안팎의 조각으로 그려져 있다. 기본값 1이면 점선 행 경계가 사라져
# 위아래 값이 한 칸에 합쳐지므로(27번 4쪽) 조각까지 남긴 뒤 이어 붙인다.
KEEP_DASHES = {"edge_min_length_prefilter": 0.1}

TOL = 4  # 같은 위치로 볼 좌표 차이 (pt)


@dataclass
class Table:
    doc_id: str
    page: int
    tool: str
    bbox: tuple[float, float, float, float]
    # 병합된 칸은 첫 칸에만 글이 있고 나머지는 None이다.
    rows: list[list[str | None]]
    # 칸의 좌표. 선으로 칸을 찾는 도구만 채운다.
    cells: list[tuple[float, float, float, float]] = field(default_factory=list)


def pdf_path(doc_id: str) -> Path:
    for line in (ROOT / "data" / "metadata.jsonl").read_text(encoding="utf-8").splitlines():
        meta = json.loads(line)
        if meta["doc_id"] == doc_id:
            return ROOT / "data" / meta["file"]
    raise KeyError(doc_id)


def target_pages(doc_id: str) -> range:
    return range(1, FORM_START[doc_id])


def side_borders(page) -> list[dict]:
    """좌우 테두리가 없는 표에 넣을 세로선을 만든다.

    양 끝이 같은 가로선 두 개 사이를 안쪽 세로선이 잇고 있으면 같은 표의 행으로 보고,
    가로선의 양 끝을 세로로 잇는다. 안쪽 세로선이 없으면 서로 다른 표이므로 잇지 않는다.
    """
    edges = pdfplumber.table.merge_edges(page.edges, 3, 3, 3, 3)
    horizontal = sorted((e for e in edges if e["orientation"] == "h"), key=lambda e: e["top"])
    vertical = [e for e in edges if e["orientation"] == "v"]
    lines = []
    for i, upper in enumerate(horizontal):
        left, right = upper["x0"], upper["x1"]
        lower = next(
            (
                e
                for e in horizontal[i + 1 :]
                if abs(e["x0"] - left) < TOL
                and abs(e["x1"] - right) < TOL
                and e["top"] - upper["top"] > TOL
            ),
            None,
        )
        if lower is None:
            continue
        top, bottom = upper["top"], lower["top"]
        if any(
            left + TOL < v["x0"] < right - TOL
            and v["top"] < top + TOL
            and v["bottom"] > bottom - TOL
            for v in vertical
        ):
            for x in (left, right):
                lines.append(
                    {"object_type": "line", "x0": x, "x1": x, "top": top, "bottom": bottom,
                     "width": 0, "height": bottom - top, "orientation": "v"}
                )  # fmt: skip
    return lines


def with_pdfplumber(doc_id: str, pages, tuned: bool) -> list[Table]:
    tool = "pdfplumber 보정" if tuned else "pdfplumber 기본"
    out = []
    with pdfplumber.open(pdf_path(doc_id)) as pdf:
        for number in pages:
            page = pdf.pages[number - 1]
            settings = (
                {**KEEP_DASHES, "explicit_vertical_lines": side_borders(page)} if tuned else {}
            )
            for t in page.find_tables(settings):
                out.append(Table(doc_id, number, tool, t.bbox, t.extract(), t.cells))
    return out


def with_pymupdf(doc_id: str, pages, tuned: bool) -> list[Table]:
    tool = "PyMuPDF 보정" if tuned else "PyMuPDF 기본"
    out = []
    with pymupdf.open(pdf_path(doc_id)) as doc, pdfplumber.open(pdf_path(doc_id)) as pdf:
        for number in pages:
            lines = side_borders(pdf.pages[number - 1]) if tuned else []
            add = [((e["x0"], e["top"]), (e["x1"], e["bottom"])) for e in lines]
            for t in (
                doc[number - 1].find_tables(add_lines=add or None, use_layout=not tuned).tables
            ):
                cells = [tuple(c) for c in t.cells if c]
                out.append(Table(doc_id, number, tool, tuple(t.bbox), t.extract(), cells))
    return out


def with_docling(doc_id: str, pages) -> list[Table]:
    # 불러오는 데 오래 걸려서 쓸 때만 import한다.
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
    options.table_structure_options.mode = TableFormerMode.ACCURATE
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )
    result = converter.convert(pdf_path(doc_id), page_range=(min(pages), max(pages)))
    out = []
    for t in result.document.tables:
        number = t.prov[0].page_no
        height = result.document.pages[number].size.height
        box = t.prov[0].bbox.to_top_left_origin(height)
        rows = [[None] * t.data.num_cols for _ in range(t.data.num_rows)]
        for c in t.data.table_cells:
            rows[c.start_row_offset_idx][c.start_col_offset_idx] = c.text
        out.append(Table(doc_id, number, "Docling", (box.l, box.t, box.r, box.b), rows))
    return out


def chars(text: str) -> Counter:
    return Counter("".join(text.split()))


def missing_chars(page, table_bbox, rows) -> tuple[int, int]:
    """표 영역의 글자 중 칸에 들어가지 못한 글자 수와 전체 글자 수."""
    x0, top, x1, bottom = table_bbox
    box = (max(x0 - 1, 0), max(top - 1, 0), min(x1 + 1, page.width), min(bottom + 1, page.height))
    expected = chars(page.crop(box).extract_text() or "")
    got = chars("".join(cell or "" for row in rows for cell in row))
    return sum((expected - got).values()), sum(expected.values())


def crossed_cells(page, table: Table) -> list[str]:
    """가로선이 칸 안을 끝에서 끝까지 지나는데도 나뉘지 않은 칸의 글.

    두 행의 값이 한 칸에 합쳐진 오류는 빠진 글자가 없어 missing_chars로 찾지 못한다.
    """
    edges = pdfplumber.table.merge_edges(page.edges, 3, 3, 3, 3)
    found = []
    for x0, top, x1, bottom in table.cells:
        if any(
            e["orientation"] == "h"
            and top + TOL < e["top"] < bottom - TOL
            and e["x0"] < x0 + TOL
            and e["x1"] > x1 - TOL
            for e in edges
        ):
            text = page.crop((x0, top, x1, bottom), strict=False).extract_text()
            if text.strip():
                found.append(text)
    return found


def save(tables: list[Table], path: Path) -> None:
    path.write_text(
        "".join(json.dumps(asdict(t), ensure_ascii=False) + "\n" for t in tables),
        encoding="utf-8",
    )
