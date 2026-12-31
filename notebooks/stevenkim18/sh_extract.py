"""표 추출과 자동 검사. 공고 50개 모두에 쓴다(#20).

1. 쪽에서 가로선과 세로선만 뽑는다. 점선은 잇고, 삽화와 로고의 짧은 선은 버린다.
2. 표 좌우에 테두리가 없으면 양 끝 칸이 빠지므로, 가로선의 양 끝을 세로로 이어 넣는다.
3. 맞닿은 선끼리 묶은 뒤 묶음마다 pdfplumber가 칸을 찾고, 칸의 글은 PyMuPDF의 글자 좌표로 채운다.
   pdfplumber의 글은 `가 구원수는`처럼 띄어쓰기가 깨지는 곳이 있다.
4. 표가 아닌 제목 막대와 밑줄 친 본문을 뺀다(#23). 뺀 글은 page_body.py가 본문으로 모은다.
5. 잘못 붙거나 떨어진 표를 고친다(#24). restructure에 경우마다 적었다.
6. 칸 안에 다른 표가 있으면 안쪽 표의 글을 바깥 칸에서 빼고 그 자리에 `[표 2]`라고 적는다.
   번호는 쪽마다 위에서부터 1로 시작한다(Table.number).
7. 같은 선으로 PyMuPDF도 칸을 찾게 해서 두 결과가 다른 칸을 의심 목록에 올린다.

실행: uv run python notebooks/stevenkim18/sh_extract.py [공고 번호 ...]
"""

import io
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

import pdfplumber
import pymupdf

ROOT = Path(__file__).resolve().parents[2]
DOC_IDS = ["45", "01", "02", "03", "04", "05", "46", "47", "48", "49"]
HWP_DOC_IDS = ["41", "31", "33", "40"]
HWP_CONTROL_DOC_IDS = ["25", "23", "24", "50"]

# 제출 양식 쪽 (PDF 기준, 1부터). range의 끝 쪽은 포함하지 않는다.
# 48·49·33번은 양식 뒤에 주택목록이 이어지므로 양식만 뺀다. LH 매입임대는 마지막 쪽까지 양식이다.
FORM_PAGES = {
    "48": range(38, 50), "49": range(40, 52), "33": range(30, 42),
    "20": range(20, 27), "21": range(20, 27), "22": range(20, 27), "26": range(20, 27),
    "27": range(20, 26), "28": range(20, 26), "30": range(20, 26), "32": range(20, 26),
    "35": range(20, 26), "36": range(20, 26), "29": range(21, 27), "34": range(21, 27),
    "37": range(18, 20), "38": range(17, 19), "39": range(17, 19),
}  # fmt: skip

TOL = 4  # 같은 위치로 볼 좌표 차이 (pt)
MIN_LINE = 8  # 표의 선으로 볼 최소 길이 (pt). 글 한 줄 높이보다 짧다.
SAME_END = 1.5  # 가로선의 끝이 같다고 볼 차이 (pt). 안쪽 표는 3pt쯤 들어가 있다(48번 9쪽).
LARGER = 1.02  # 바깥 칸은 안쪽 표보다 이만큼 넓어야 한다. 겹쳐 그린 같은 네모를 뺀다.
PAGE_EDGE = 100  # 표가 다음 쪽으로 이어지는지 볼 쪽 위아래 범위 (pt)
# 일부 한글 문서는 띄어쓰기를 \x01로, 줄표를 화면에 안 나오는 문자(\xad)로 저장한다.
# 버리면 단어가 붙고(25번 3쪽) 빼기 기호가 사라진다(50번 12쪽).
REPLACE = {"\x01": " ", "\xad": "-"}
# 안쪽 표가 바깥 칸의 모서리에 3pt 안으로 붙어 있으면, 도구가 두 선을 합쳐 바깥 칸이 사라진다
# (09번 30쪽). 글이 많이 빠진 쪽만 선을 좁게 합쳐 다시 찾는다. 모든 쪽에 쓰면 이중선으로 그린
# 표가 달라진다.
NARROW = {"snap_tolerance": 1, "intersection_tolerance": 1.5}
MANY_MISSING = 100  # 다시 찾을 만큼 많이 빠졌다고 볼 글자 수
# 안쪽 표의 마지막 행과 바깥 테두리가 3pt 간격이면, 도구가 합친 가로선이 세로선 끝에서 3.1pt
# 떨어져 그 행의 열이 모두 한 칸이 된다(42번 25쪽). 그런 쪽만 만나는 범위를 넓혀 다시 찾는다.
WIDE = {"intersection_tolerance": 4}
MAX_COLUMNS = 40  # 칸이 이보다 많은 행은 가는 네모로 그린 제목 배경이다(50번 4쪽).
TITLE_HEIGHT = 45  # 제목 막대로 볼 최대 높이 (pt)
TITLE_NUMBER = re.compile(r"\d{1,2}|별[표첨] ?\d{1,2}")  # 제목 막대의 번호 칸
TITLE_TEXT = re.compile(r"\d{1,2}-\d{1,2}\. ?\S.*")  # 번호 칸이 비어 있고 제목에 번호가 있는 막대
TIGHT = 1.2  # 행 높이가 글자 높이의 이 배수 이하면 칸이 아니라 밑줄 사이다
HEADER_GAP = 12  # 머리글 행과 아래 표가 떨어져 있어도 한 표로 볼 최대 간격 (pt). 실제는 9pt다
Box = tuple[float, float, float, float]


@dataclass
class Table:
    page: int
    bbox: Box
    rows: list[list[str | None]]  # 병합된 칸은 첫 칸에만 글이 있고 나머지는 None
    cells: list[tuple[Box, str]]  # 칸의 좌표와 글
    number: int = 0  # 쪽 안에서의 표 번호. 위에서부터 1, 2, 3
    inner: dict[Box, list["Table"]] = field(default_factory=dict)  # 칸의 좌표와 그 안의 표


@dataclass
class Issue:
    page: int
    kind: str  # 누락, 합쳐진 행, 합쳐진 열, 밀린 경계, 잘린 단어, 도구 불일치
    text: str


def pdf_path(doc_id: str) -> Path:
    for line in (ROOT / "data" / "metadata.jsonl").read_text(encoding="utf-8").splitlines():
        meta = json.loads(line)
        if meta["doc_id"] == doc_id:
            return ROOT / "data" / meta["file"]
    raise KeyError(doc_id)


def open_upright(doc_id: str) -> tuple[pymupdf.Document, pdfplumber.PDF]:
    """옆으로 돌아간 쪽(48·49번 주택목록)을 바로 세워 연다. 원본 파일은 바꾸지 않는다."""
    doc = pymupdf.open(pdf_path(doc_id))
    if not any(page.rotation for page in doc):
        return doc, pdfplumber.open(pdf_path(doc_id))
    for page in doc:
        page.remove_rotation()
    data = doc.tobytes()
    return pymupdf.open(stream=data, filetype="pdf"), pdfplumber.open(io.BytesIO(data))


def squash(text: str | None) -> str:
    """비교용. 공백과 제어문자를 빼고, 도구마다 다르게 읽는 가운뎃점을 맞춘다."""
    return "".join(c for c in text or "" if c.isprintable() and c != " ").replace("・", "·")


def inside(x: float, y: float, box: Box) -> bool:
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def straight_edges(page, use_curves: bool = True) -> tuple[list[dict], list[dict]]:
    """표를 이루는 가로선과 세로선.

    거의 같은 위치의 조각만 이어 점선을 살린 뒤, 삽화와 글자 장식의 짧은 선을 버린다.
    곡선은 방향이 없어 pdfplumber가 오류를 내므로 뺀다.
    use_curves가 거짓이면 곡선 도형의 곧은 변도 뺀다. 한글 문서는 제목 배경의 그라데이션을
    쪽 밖까지 뻗은 네모 수백 개로 그려서, 그 변이 표의 선과 섞인다(41번 3쪽).
    """
    edges = [
        e
        for e in page.edges
        if e["orientation"] and (use_curves or e["object_type"] != "curve_edge")
    ]
    merged = pdfplumber.table.merge_edges(edges, 0.1, 0.1, 3, 3)
    horizontal = [e for e in merged if e["orientation"] == "h" and e["x1"] - e["x0"] >= MIN_LINE]
    vertical = [e for e in merged if e["orientation"] == "v" and e["bottom"] - e["top"] >= MIN_LINE]
    return sorted(horizontal, key=lambda e: e["top"]), vertical


def text_lines(page) -> list[tuple[Box, list[tuple[float, float, float, str]]]]:
    """쪽의 줄마다 좌표와 글자(가운데 x, 가운데 y, 높이, 글자)를 PDF에 적힌 순서로 모은다."""
    out = []
    for block in page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_WORDS)["blocks"]:
        for line in block.get("lines", []):
            chars = [
                ((x0 + x1) / 2, (y0 + y1) / 2, y1 - y0, REPLACE.get(c["c"], c["c"]))
                for span in line["spans"]
                for c in span["chars"]
                for x0, y0, x1, y1 in [c["bbox"]]
            ]
            out.append((line["bbox"], chars))
    return out


def in_inner(x: float, y: float, inner: list[Table]) -> bool:
    """안쪽 표의 칸에 들어간 글자인지. 안쪽 표에도 없는 글자는 바깥 칸에 남겨 잃어버리지 않는다."""
    return any(inside(x, y, box) for table in inner for box, _ in table.cells)


def cell_text(lines, box: Box, inner: list[Table] = ()) -> str:
    """가운데가 칸 안에 있는 글자를 단어로 묶고, 위에서 아래로, 왼쪽에서 오른쪽으로 잇는다.

    표 추출 기능의 글은 InDesign 들여쓰기 문자(\\x07) 때문에 `가 구원수는`처럼 깨진다.
    단어 단위로 나누면 좁은 표에서 옆 칸 글자가 붙어 오므로(46번 8쪽) 글자로 나눈다.
    안쪽 표(inner)의 글은 빼고, 표가 시작하는 높이에 번호를 넣는다.
    """
    # (가운데 y, 높이, 시작 x, 글). 번호는 높이를 0으로 두어 옆의 글과 같은 줄로 묶이지 않게 한다.
    words = [[t.bbox[1], 0, t.bbox[0], f"[표 {t.number}]"] for t in inner]
    for (lx0, ly0, lx1, ly1), chars in lines:
        if lx1 < box[0] or lx0 > box[2] or ly1 < box[1] or ly0 > box[3]:
            continue
        joined = False
        for x, y, height, char in chars:
            if char.isspace() or not inside(x, y, box) or in_inner(x, y, inner):
                joined = False
            elif char.isprintable():
                if joined:
                    words[-1][3] += char
                else:
                    words.append([y, height, x, char])
                joined = True
    rows: list[list] = []
    for word in sorted(words):
        # 줄의 첫 단어와 높이가 절반 넘게 겹치면 같은 줄로 본다.
        if rows and word[0] - rows[-1][0][0] < rows[-1][0][1] / 2:
            rows[-1].append(word)
        else:
            rows.append([word])
    return "\n".join(" ".join(w[3] for w in sorted(row, key=lambda w: w[2])) for row in rows)


def row_bands(horizontal: list[dict]) -> list[Box]:
    """양 끝이 같은 위아래 가로선 사이의 영역."""
    bands = []
    for i, upper in enumerate(horizontal):
        for lower in horizontal[i + 1 :]:
            if (
                abs(lower["x0"] - upper["x0"]) < TOL
                and abs(lower["x1"] - upper["x1"]) < TOL
                and lower["top"] - upper["top"] > TOL
            ):
                bands.append((upper["x0"], upper["top"], upper["x1"], lower["top"]))
                break
    return bands


def make_line(x0: float, top: float, x1: float, bottom: float) -> dict:
    return {
        "object_type": "line", "x0": x0, "x1": x1, "top": top, "bottom": bottom,
        "width": x1 - x0, "height": bottom - top, "orientation": "h" if top == bottom else "v",
    }  # fmt: skip


def page_break_lines(horizontal: list[dict], vertical: list[dict], height: float) -> list[dict]:
    """다음 쪽으로 이어져 위나 아래가 열린 표를 닫는 가로선을 만든다(01번 49~50쪽).

    세로선의 끝에 가로선이 없으면, 그 세로선과 만나는 가장 가까운 가로선을 옮겨 온다.
    """
    lines = []
    for v in vertical:
        crossing = [h for h in horizontal if h["x1"] - h["x0"] > 100 and touches(h, v)]
        for y in (v["top"], v["bottom"]):
            if not crossing or PAGE_EDGE < y < height - PAGE_EDGE:
                continue
            near = min(crossing, key=lambda h: abs(h["top"] - y))
            closed = [h for h in horizontal + lines if touches(h, v) and abs(h["top"] - y) < TOL]
            # 왼쪽 칸만 닫혀 있는 표도 있어(01번 61쪽) 양쪽을 따로 본다.
            left = near["x0"] > v["x0"] - TOL or any(h["x0"] < v["x0"] - TOL for h in closed)
            right = near["x1"] < v["x0"] + TOL or any(h["x1"] > v["x0"] + TOL for h in closed)
            if not (left and right):
                lines.append(make_line(near["x0"], y, near["x1"], y))
    return lines


def side_borders(horizontal: list[dict], vertical: list[dict]) -> list[dict]:
    """왼쪽 끝이 같은 위아래 가로선은 왼쪽을, 오른쪽 끝이 같으면 오른쪽을 세로로 잇는다.

    같은 끝을 가진 가로선과 만나는 세로선이 위아래를 지날 때만 표의 행으로 본다. 그 세로선은
    표 안의 작은 표 바깥에 있을 수도 있다(49번 13쪽).
    """
    lines = []
    for side in ("x0", "x1"):
        for i, upper in enumerate(horizontal):
            top, x = upper["top"], upper[side]
            same_end = [h for h in horizontal if abs(h[side] - x) < SAME_END]
            inner = [
                v
                for v in vertical
                if abs(v["x0"] - x) > TOL and any(touches(h, v) for h in same_end)
            ]
            for lower in horizontal[i + 1 :]:
                bottom = lower["top"]
                if bottom - top <= TOL:
                    continue
                if lower["x0"] < x - TOL and lower["x1"] > x + TOL:
                    break  # 이 자리를 가로지르는 선이 있으면 표의 끝이 아니다 (05번 66쪽)
                if abs(lower[side] - x) >= SAME_END:
                    continue
                if any(v["top"] < top + TOL and v["bottom"] > bottom - TOL for v in inner):
                    lines.append(make_line(x, top, x, bottom))
                break
    return lines


def line_groups(
    horizontal: list[dict], vertical: list[dict], height: float
) -> list[tuple[list, list]]:
    """좌우 테두리를 더한 뒤, 맞닿은 가로선과 세로선끼리 묶는다. 묶음 하나가 표 하나다.

    도구는 쪽 전체에서 x좌표가 가까운 세로선을 하나로 합친다. 한꺼번에 넘기면 쪽 아래
    삽화의 선이 표의 세로선을 끌고 가 칸 경계가 밀린다(03번 7쪽, 05번 9쪽).
    """
    # 세로선과 닿지 않는 가로선은 본문 밑줄이다. 남겨 두면 표의 오른쪽 끝으로 오해한다(48번 30쪽).
    horizontal = [h for h in horizontal if any(touches(h, v) for v in vertical)]
    rest_h = sorted(
        horizontal + page_break_lines(horizontal, vertical, height), key=lambda e: e["top"]
    )
    rest_v = vertical + side_borders(rest_h, vertical)
    groups = []
    while rest_h:
        group_h, group_v, queue = [], [], [rest_h.pop()]
        while queue:
            line = queue.pop()
            is_h = line["orientation"] == "h"
            (group_h if is_h else group_v).append(line)
            others = rest_v if is_h else rest_h
            near = [o for o in others if (touches(line, o) if is_h else touches(o, line))]
            for o in near:
                others.remove(o)
            queue += near
        if len(group_h) >= 2 and len(group_v) >= 2:
            groups.append((group_h, group_v))
    return groups


def touches(h: dict, v: dict) -> bool:
    return h["x0"] - TOL < v["x0"] < h["x1"] + TOL and v["top"] - TOL < h["top"] < v["bottom"] + TOL


def make_table(number: int, bbox: Box, boxes: list[list[Box | None]], lines) -> Table:
    rows = [[cell_text(lines, box) if box else None for box in row] for row in boxes]
    cells = [
        (tuple(box), text)
        for row, texts in zip(boxes, rows, strict=True)
        for box, text in zip(row, texts, strict=True)
        if box
    ]
    return Table(number, tuple(bbox), rows, cells)


def pdfplumber_tables(page, number: int, groups, lines, settings=None) -> list[Table]:
    found = [
        make_table(number, t.bbox, [row.cells for row in t.rows], lines)
        for horizontal, vertical in groups
        for t in page.find_tables(
            {
                "vertical_strategy": "explicit",
                "horizontal_strategy": "explicit",
                "explicit_vertical_lines": vertical,
                "explicit_horizontal_lines": horizontal,
                **(settings or {}),
            }
        )
    ]
    # 삽화의 네모와, 가는 네모로 그린 제목 배경을 뺀다.
    return [t for t in found if any(x for _, x in t.cells) and len(t.rows[0]) <= MAX_COLUMNS]


def pymupdf_tables(page, number: int, groups, lines) -> list[Table]:
    out = []
    for horizontal, vertical in groups:
        given = [((e["x0"], e["top"]), (e["x1"], e["bottom"])) for e in horizontal + vertical]
        # paths=[]는 쪽에 그려진 선을 쓰지 않고 넘긴 선만 쓰게 한다.
        for t in page.find_tables(paths=[], add_lines=given, use_layout=False).tables:
            out.append(make_table(number, t.bbox, [row.cells for row in t.rows], lines))
    return out


def table_bands(horizontal: list[dict], vertical: list[dict]) -> list[Box]:
    """안쪽 세로선이 높이의 절반 이상을 지나는 영역. 세로선이 없는 본문은 뺀다."""
    return [
        (x0, top, x1, bottom)
        for x0, top, x1, bottom in row_bands(horizontal)
        if any(
            x0 + TOL < v["x0"] < x1 - TOL
            and min(v["bottom"], bottom) - max(v["top"], top) > (bottom - top) / 2
            for v in vertical
        )
    ]


def find_missing(lines, bands: list[Box], tables: list[Table]) -> list[str]:
    """표 영역에 있는데 어느 칸에도 들어가지 못한 글자를 줄마다 모은다.

    도구가 찾은 표가 아니라 가로선으로 영역을 잡아야 통째로 빠진 양 끝 칸도 찾을 수 있다.
    """
    cells = [box for t in tables for box, _ in t.cells]
    regions = bands + [t.bbox for t in tables]
    out = []
    for _, chars in lines:
        lost = [
            char
            for x, y, _, char in chars
            if any(inside(x, y, r) for r in regions) and not any(inside(x, y, c) for c in cells)
        ]
        if squash("".join(lost)):
            out.append("".join(lost).strip())
    return out


def find_tables(
    page, number: int, groups, lines, bands: list[Box], horizontal: list[dict], vertical: list[dict]
) -> list[Table]:
    """표를 찾고, 글이 많이 빠졌거나 열이 합쳐졌으면 설정을 바꿔 다시 찾는다. 나아질 때만 바꾼다."""

    def count_missing(tables: list[Table]) -> int:
        return sum(len(squash(text)) for text in find_missing(lines, bands, tables))

    found = pdfplumber_tables(page, number, groups, lines)
    missing = count_missing(found)
    if missing >= MANY_MISSING:
        retried = pdfplumber_tables(page, number, groups, lines, NARROW)
        if count_missing(retried) <= missing / 2:
            return retried
    merged = len(find_merged_columns(vertical, found))
    if merged:
        retried = pdfplumber_tables(page, number, groups, lines, WIDE)
        if (
            len(find_merged_columns(vertical, retried)) < merged
            and count_missing(retried) <= missing
            and len(find_merged_rows(horizontal, retried))
            <= len(find_merged_rows(horizontal, found))
        ):
            return retried
    return found


def is_title_bar(table: Table) -> bool:
    """`2 | 입주자 선정기준`처럼 번호와 한 줄짜리 제목만 있는 막대인지."""
    if table.bbox[3] - table.bbox[1] > TITLE_HEIGHT:
        return False
    texts = [text for _, text in table.cells if text]
    if len(texts) == 1:
        return bool(TITLE_TEXT.fullmatch(texts[0]))
    return len(texts) == 2 and bool(TITLE_NUMBER.fullmatch(texts[0])) and "\n" not in texts[1]


def is_underline(table: Table, lines) -> bool:
    """밑줄을 가로선으로 잘못 본 표인지. 진짜 표는 글이 좌우 경계를 넘지 않고 행에 여백이 있다."""
    heights = []
    for _, chars in lines:
        shown = [c for c in chars if not c[3].isspace() and c[3].isprintable()]
        within = [inside(x, y, table.bbox) for x, y, _, _ in shown]
        heights += [c[2] for c, is_in in zip(shown, within, strict=True) if is_in]
        for i in range(1, len(shown)):
            (x0, y0, height, _), (x1, y1, _, _) = shown[i - 1], shown[i]
            # 띄어쓰기 하나를 사이에 둔 이웃 글자가 경계의 안과 밖에 나뉘어 있다.
            if within[i - 1] != within[i] and abs(y1 - y0) < 2 and abs(x1 - x0) < 1.6 * height:
                return True
    if not heights or (len(table.rows) > 1 and len(table.rows[0]) > 1):
        return False
    limit = TIGHT * sorted(heights)[len(heights) // 2]
    return any(text and box[3] - box[1] <= limit for box, text in table.cells)


def without_tables(edges: list[dict], removed: list[Table]) -> list[dict]:
    """표에서 뺀 것의 선을 지운다. 남기면 아래 표와의 사이를 표 영역으로 본다(40번 21쪽)."""
    return [
        e
        for e in edges
        if not any(
            t.bbox[0] - TOL < e["x0"]
            and e["x1"] < t.bbox[2] + TOL
            and t.bbox[1] - TOL < e["top"]
            and e["bottom"] < t.bbox[3] + TOL
            for t in removed
        )
    ]


def contains(outer: Box, box: Box) -> bool:
    """box가 outer 안에 있는지. 선 굵기만큼(1pt)만 봐준다."""
    return (
        outer[0] - 1 <= box[0]
        and outer[1] - 1 <= box[1]
        and box[2] <= outer[2] + 1
        and box[3] <= outer[3] + 1
        and area(outer) > area(box) * LARGER
    )


def middle_inside(box: Box, outer: Box) -> bool:
    return inside((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, outer)


def table_from(page: int, boxes: list[Box], lines) -> Table:
    """칸의 좌표만으로 표를 다시 만든다. 왼쪽 끝이 같으면 같은 열, 위쪽 끝이 같으면 같은 행이다."""

    def starts(axis: int) -> list[float]:
        out: list[float] = []
        for value in sorted(box[axis] for box in boxes):
            if not out or value - out[-1] > TOL:
                out.append(value)
        return out

    xs, ys = starts(0), starts(1)
    grid: list[list[Box | None]] = [[None] * len(xs) for _ in ys]
    for box in boxes:
        row = max(i for i, y in enumerate(ys) if y <= box[1])
        grid[row][max(i for i, x in enumerate(xs) if x <= box[0])] = box
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return make_table(page, (min(x0), min(y0), max(x1), max(y1)), grid, lines)


def separate_nested(table: Table, lines) -> list[Table]:
    """한 표의 칸 안에 같은 표의 다른 칸들이 있으면 안쪽 표로 떼어 낸다(42번 9쪽).

    안쪽 칸이 하나뿐이면 테두리를 두 겹으로 그린 상자이므로 안쪽 칸만 버린다(05번 51쪽).
    안쪽 칸에 글이 없으면 겹쳐 그린 테두리의 틈이므로 건드리지 않는다.
    """
    boxes = [box for box, _ in table.cells]
    if not any(text and any(contains(o, box) for o in boxes) for box, text in table.cells):
        return [table]
    groups: dict[Box | None, list[Box]] = {}
    for box in boxes:
        around = [other for other in boxes if contains(other, box)]
        groups.setdefault(min(around, key=area) if around else None, []).append(box)
    return [
        table_from(table.page, group, lines)
        for outer, group in groups.items()
        if outer is None or len(group) > 1
    ]


def split_by_outer(table: Table, tables: list[Table], lines) -> list[Table]:
    """바깥 표의 위아래 두 칸에 걸쳐 하나로 합쳐진 안쪽 표를 칸마다 나눈다(44번 31쪽)."""
    boxes = [box for box, _ in table.cells]
    for outer in tables:
        if outer is table or any(contains(box, table.bbox) for box, _ in outer.cells):
            continue
        parts = [[b for b in boxes if middle_inside(b, cell)] for cell, _ in outer.cells]
        parts = [part for part in parts if part]
        if len(parts) > 1 and sum(map(len, parts)) == len(boxes):
            return [table_from(table.page, part, lines) for part in parts]
    return [table]


def split_at_heading(table: Table, lines) -> list[Table]:
    """가운데에 `■ 입주순위` 같은 제목 행이 있으면 위아래 두 표로 나눈다(40번 2쪽)."""
    boxes = [box for box, _ in table.cells]
    for box, text in table.cells:
        wide = box[2] - box[0] > (table.bbox[2] - table.bbox[0]) * 0.9
        above = [b for b in boxes if b[3] <= box[1] + TOL]
        below = [b for b in boxes if b[1] >= box[3] - TOL]
        if (
            wide
            and text.startswith("■")
            and "\n" not in text
            and above
            and below
            and len(above) + len(below) + 1 == len(boxes)
        ):
            return [table_from(table.page, part, lines) for part in (above, below)]
    return [table]


def join_headers(tables: list[Table], lines) -> list[Table]:
    """바로 아래에 폭이 같은 표가 있는 1행 표는 떨어진 머리글이므로 붙인다(12번 22쪽)."""
    out = sorted(tables, key=lambda t: t.bbox[1])
    for header in list(out):
        if len(header.rows) > 1 or not all(text for _, text in header.cells):
            continue
        for body in out:
            if (
                0 <= body.bbox[1] - header.bbox[3] < HEADER_GAP
                and abs(body.bbox[0] - header.bbox[0]) < TOL
                and abs(body.bbox[2] - header.bbox[2]) < TOL
            ):
                boxes = [box for t in (header, body) for box, _ in t.cells]
                out[out.index(body)] = table_from(header.page, boxes, lines)
                out.remove(header)
                break
    return out


def restructure(tables: list[Table], lines) -> list[Table]:
    """잘못 붙거나 떨어진 표를 고친다. 해당하지 않는 표는 그대로 돌려준다."""
    tables = [part for t in tables for part in separate_nested(t, lines)]
    tables = [part for t in tables for part in split_by_outer(t, tables, lines)]
    tables = [part for t in tables for part in split_at_heading(t, lines)]
    return join_headers(tables, lines)


def area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def link_inner_tables(tables: list[Table], lines) -> list[Table]:
    """한 쪽의 표에 번호를 매기고, 다른 표의 칸 안에 있는 표를 그 칸과 잇는다.

    그대로 두면 바깥 칸에 안쪽 표의 글이 줄 순서로 뒤섞여 들어간다(45번 18쪽).
    여러 겹이면 가장 작은 칸, 곧 바로 바깥 칸에만 잇는다.
    """
    ordered = sorted(tables, key=lambda t: (round(t.bbox[1]), t.bbox[0], -area(t.bbox)))
    linked = [replace(t, number=i, inner={}) for i, t in enumerate(ordered, 1)]
    for table in linked:
        x0, top, x1, bottom = table.bbox
        around = [
            (area(box), outer.number, box)
            for outer in linked
            if outer is not table
            for box, _ in outer.cells
            if box[0] - TOL <= x0
            and box[1] - TOL <= top
            and x1 <= box[2] + TOL
            and bottom <= box[3] + TOL
            and area(box) > area(table.bbox) * LARGER
        ]
        if around:
            _, number, box = min(around)
            linked[number - 1].inner.setdefault(box, []).append(table)
    for table in linked:
        if table.inner:
            texts = [
                cell_text(lines, box, table.inner[box]) if box in table.inner else text
                for box, text in table.cells
            ]
            table.cells = [(box, new) for (box, _), new in zip(table.cells, texts, strict=True)]
            rest = iter(texts)
            table.rows = [[None if c is None else next(rest) for c in row] for row in table.rows]
    return linked


def find_merged_rows(horizontal: list[dict], tables: list[Table]) -> list[str]:
    """가로선이 칸을 끝에서 끝까지 지나는데도 나뉘지 않은 칸."""
    return [
        text
        for t in tables
        for (x0, top, x1, bottom), text in t.cells
        if text.strip()
        and any(
            top + TOL < e["top"] < bottom - TOL and e["x0"] < x0 + TOL and e["x1"] > x1 - TOL
            for e in horizontal
        )
    ]


def find_merged_columns(vertical: list[dict], tables: list[Table]) -> list[str]:
    """세로선이 칸을 위에서 아래까지 지나는데도 나뉘지 않은 칸.

    글은 칸 안에 있어 누락으로 잡히지 않는다. 열이 하나인 표는 밑줄 친 본문이라 뺀다(40번 23쪽).
    """
    return [
        text
        for t in tables
        if len(t.rows[0]) > 1
        for (x0, top, x1, bottom), text in t.cells
        if text.strip()
        and any(
            x0 + TOL < e["x0"] < x1 - TOL and e["top"] < top + TOL and e["bottom"] > bottom - TOL
            for e in vertical
        )
    ]


def find_shifted(groups, tables: list[Table]) -> list[str]:
    """칸의 좌우 경계에 원본의 세로선이 없는 칸. 선이 합쳐지며 경계가 밀리면 걸린다."""
    drawn = [v for _, vertical in groups for v in vertical]
    return [
        text
        for t in tables
        for (x0, top, x1, bottom), text in t.cells
        if text
        and not all(
            any(abs(v["x0"] - x) < 1.5 and v["top"] < bottom and v["bottom"] > top for v in drawn)
            for x in (x0, x1)
        )
    ]


def find_cut_words(lines, tables: list[Table]) -> list[str]:
    """한 단어의 글자가 같은 표의 서로 다른 칸에 들어간 경우.

    원본에서 두 칸의 글이 바짝 붙어 한 단어로 읽힌 경우도 걸리므로 눈으로 확인한다.
    """
    out = []
    for t in tables:
        for (x0, y0, x1, y1), chars in lines:
            if x1 < t.bbox[0] or x0 > t.bbox[2] or y1 < t.bbox[1] or y0 > t.bbox[3]:
                continue
            word, last = "", None
            for x, y, _, char in [*chars, (0, 0, 0, " ")]:
                if char.isspace():
                    if "|" in word:
                        out.append(word)
                    word, last = "", None
                    continue
                cell = next((i for i, (box, _) in enumerate(t.cells) if inside(x, y, box)), None)
                word += ("|" if word and cell != last else "") + char
                last = cell
    return out


def find_disagreement(tables: list[Table], others: list[Table]) -> list[str]:
    """PyMuPDF에는 같은 자리, 같은 글의 칸이 없는 경우."""
    other_cells = [c for t in others for c in t.cells]
    return [
        text
        for t in tables
        if len(t.rows) > 1 and len(t.rows[0]) > 1  # 글상자는 비교하지 않는다
        for box, text in t.cells
        if text.strip()
        and not any(
            all(abs(a - b) < TOL for a, b in zip(box, other, strict=True))
            and sorted(squash(text)) == sorted(squash(other_text))
            for other, other_text in other_cells
        )
    ]


def run(doc_id: str) -> tuple[list[Table], list[Issue]]:
    tables, issues = [], []
    doc, pdf = open_upright(doc_id)
    with doc, pdf:
        for number in range(1, len(doc) + 1):
            if number in FORM_PAGES.get(doc_id, ()):
                continue
            plumber_page = pdf.pages[number - 1]
            horizontal, vertical = straight_edges(plumber_page, doc_id not in HWP_DOC_IDS)
            lines = text_lines(doc[number - 1])
            groups = line_groups(horizontal, vertical, plumber_page.height)
            bands = table_bands(horizontal, vertical)
            found = find_tables(plumber_page, number, groups, lines, bands, horizontal, vertical)
            removed = [t for t in found if is_title_bar(t) or is_underline(t, lines)]
            if removed:
                found = [t for t in found if t not in removed]
                horizontal = without_tables(horizontal, removed)
                vertical = without_tables(vertical, removed)
                bands = table_bands(horizontal, vertical)
            found = restructure(found, lines)
            others = pymupdf_tables(doc[number - 1], number, groups, lines)
            checks = {
                "누락": find_missing(lines, bands, found),
                "합쳐진 행": find_merged_rows(horizontal, found),
                "합쳐진 열": find_merged_columns(vertical, found),
                "밀린 경계": find_shifted(groups, found),
                "잘린 단어": find_cut_words(lines, found),
                "도구 불일치": find_disagreement(found, others),
            }
            linked = link_inner_tables(found, lines)
            # 검사는 잇기 전의 글로 하고(두 도구를 같은 조건으로 비교), 걸린 글은 바뀐 글로 적는다.
            after = {box: text for t in linked for box, text in t.cells}
            renamed = {text: after[box] for t in found for box, text in t.cells}
            issues += [
                Issue(number, kind, renamed.get(text, text))
                for kind, v in checks.items()
                for text in v
            ]
            tables += linked
            plumber_page.close()  # 쪽마다 쌓이는 캐시를 비운다
    return tables, issues


def draw_cells(doc_id: str, tables: list[Table], number: int) -> bytes:
    """원본 쪽 위에 추출한 칸을 빨간 네모로 겹쳐 그린 PNG. 원본 파일은 바꾸지 않는다."""
    doc, pdf = open_upright(doc_id)
    with doc, pdf:
        page = doc[number - 1]
        for table in tables:
            if table.page == number:
                for box, _ in table.cells:
                    page.draw_rect(pymupdf.Rect(box) + (1, 1, -1, -1), color=(1, 0, 0), width=0.8)
        return page.get_pixmap(dpi=100).tobytes("png")


def summary(doc_id: str, tables: list[Table], issues: list[Issue]) -> str:
    pages = sorted({t.page for t in tables})
    lines = [f"## {doc_id}번: 표 {len(tables)}개 ({len(pages)}쪽), 의심 {len(issues)}건"]
    for page, kind in sorted({(i.page, i.kind) for i in issues}):
        texts = [i.text for i in issues if (i.page, i.kind) == (page, kind)]
        sample = " / ".join(" ".join(t.split())[:20] for t in texts[:4])
        lines.append(f"  {page}쪽 {kind} {len(texts)}: {sample}")
    return "\n".join(lines)


if __name__ == "__main__":
    doc_ids = sys.argv[1:] or DOC_IDS
    with ProcessPoolExecutor(max_workers=4) as pool:
        for doc_id, result in zip(doc_ids, pool.map(run, doc_ids), strict=True):
            print(summary(doc_id, *result), flush=True)
