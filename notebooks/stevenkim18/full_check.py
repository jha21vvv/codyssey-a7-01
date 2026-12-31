"""공고 50개 전체 점검 (#20). sh_extract.py의 자동 검사와 다른 방법으로 표를 한 번 더 확인한다.

1. 표 밖 금액: 어느 칸에도 들어가지 못한 금액. 표의 선을 쓰지 않으므로 통째로 놓친 표도 찾는다.
2. 나란한 숫자: 한 칸의 같은 줄에 떨어져 있는 숫자. 원본에 선이 없어 합쳐진 열을 찾는다.
3. 합계 어긋남: 대부분의 행에서 `계약금 + 잔금 = 계`처럼 맞는 열을 찾고, 맞지 않는 행을 모은다.
   숫자가 다른 행이나 열에 들어가면 걸린다. 원본의 오타도 걸리므로 눈으로 확인한다.
4. 글 불일치: pdfplumber로 같은 칸을 다시 읽었을 때 글자가 다른 칸.
5. 세로선 없는 행: 표와 폭이 같은 가로선으로 닫혔지만 세로선이 없어 표에서 빠진 글.
   표 아래 주석도 똑같이 생겨서 대부분은 오류가 아니다. 실제로 빠진 행은 05번 37, 38쪽이다.
"""

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from sh_extract import (
    FORM_PAGES,
    HWP_DOC_IDS,
    REPLACE,
    ROOT,
    TOL,
    Issue,
    Table,
    cell_text,
    in_inner,
    inside,
    open_upright,
    run,
    squash,
    straight_edges,
    text_lines,
    touches,
)

MONEY = re.compile(r"\d{1,3}(?:,\d{3})+")
NUMBER = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")
MIN_ROWS = 4  # 합계 관계로 인정할 최소 행 수
MOST = 0.7  # 이 비율 넘게 맞아야 합계 관계로 본다
ROW_GAP = 120  # 표 바로 아래의 행으로 볼 최대 높이 (pt)


@dataclass
class Result:
    doc_id: str
    pages: int  # 제출 양식을 뺀 쪽 수
    tables: list[Table]
    issues: list[Issue]  # sh_extract.py의 자동 검사
    extra: list[Issue] = field(default_factory=list)  # 이 파일의 검사
    sums: int = 0  # 합계가 맞은 행 수
    no_text: list[int] = field(default_factory=list)  # 글자가 거의 없는 쪽


def doc_ids() -> list[str]:
    lines = (ROOT / "data" / "metadata.jsonl").read_text(encoding="utf-8").splitlines()
    return sorted(json.loads(line)["doc_id"] for line in lines)


def words(lines) -> list[tuple[float, float, float, float, str]]:
    """(시작 x, 끝 x, 가운데 y, 높이, 글). 끝 x는 마지막 글자의 가운데다."""
    out = []
    for _, chars in lines:
        word = None
        for x, y, height, char in chars:
            if char.isspace():
                word = None
            elif word is None:
                word = [x, x, y, height, char]
                out.append(word)
            else:
                word[1] = x
                word[4] += char
    return [tuple(w) for w in out]


def money_outside(page_words, tables: list[Table]) -> list[str]:
    cells = [box for t in tables for box, _ in t.cells]
    return [
        text
        for x0, x1, y, _, text in page_words
        if MONEY.search(text) and not any(inside((x0 + x1) / 2, y, c) for c in cells)
    ]


def side_by_side(page_words, tables: list[Table]) -> list[str]:
    numbers = [w for w in page_words if NUMBER.fullmatch(w[4])]
    out = []
    for t in tables:
        for box, text in t.cells:
            inner = t.inner.get(box, [])  # 안쪽 표의 숫자는 안쪽 표에서 따로 검사한다
            own = sorted(
                w
                for w in numbers
                for x in [(w[0] + w[1]) / 2]
                if inside(x, w[2], box) and not in_inner(x, w[2], inner)
            )
            if any(
                abs(a[2] - b[2]) < a[3] / 2 and b[0] - a[1] > 2.5 * a[3]
                for a, b in zip(own, own[1:], strict=False)
            ):
                out.append(text)
    return out


def number(text: str | None) -> float | None:
    text = squash(text)
    return float(text.replace(",", "")) if NUMBER.fullmatch(text) else None


def check_sums(table: Table) -> tuple[int, list[str]]:
    """이웃한 열 2~4개의 합이 다른 열과 같은 관계를 찾아, 맞은 행 수와 어긋난 행을 돌려준다."""
    grid = [[number(c) for c in row] for row in table.rows]
    width = len(grid[0])
    good, bad = set(), {}
    for size in (2, 3, 4):
        for start in range(width - size + 1):
            parts = range(start, start + size)
            for total in set(range(width)) - set(parts):
                rows = [
                    (i, sum(row[c] for c in parts), row[total])
                    for i, row in enumerate(grid)
                    if row[total] and all(row[c] for c in parts)
                ]
                right = {i for i, a, b in rows if abs(a - b) < 0.015}
                if len(right) >= MIN_ROWS and len(right) / len(rows) > MOST:
                    good |= right
                    for i, a, b in rows:
                        if i not in right:
                            bad[i] = f"{i + 1}행: 계산 {a:,.10g} / 표기 {b:,.10g}"
    return len(good), [bad[i] for i in sorted(bad)]


def differently_read(plumber_page, tables: list[Table]) -> list[str]:
    chars = [
        ((c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2, REPLACE.get(c["text"], c["text"]))
        for c in plumber_page.dedupe_chars().chars
    ]
    out = []
    for t in tables:
        for box, text in t.cells:
            inner = t.inner.get(box, [])
            again = "".join(
                c for x, y, c in chars if inside(x, y, box) and not in_inner(x, y, inner)
            )
            # 안쪽 표의 번호는 원본에 없는 글이라 넣은 개수만큼 빼고 비교한다.
            for table in inner:
                text = text.replace(f"[표 {table.number}]", "", 1)
            if Counter(squash(again)) != Counter(squash(text)):
                out.append(dict(t.cells)[box])
    return out


def rows_without_sides(horizontal, vertical, lines, tables: list[Table]) -> list[str]:
    out = []
    for t in tables:
        x0, _, x1, bottom = t.bbox
        closing = next(
            (
                h["top"]
                for h in horizontal  # 위에서 아래 순서다
                if abs(h["x0"] - x0) < TOL
                and abs(h["x1"] - x1) < TOL
                and bottom + TOL < h["top"] < bottom + ROW_GAP
            ),
            None,
        )
        if closing is None or any(
            u.bbox[1] < closing - TOL and u.bbox[3] > bottom + TOL for u in tables if u is not t
        ):
            continue
        line = {"x0": x0, "x1": x1, "top": closing}
        text = cell_text(lines, (x0, bottom, x1, closing))
        if text and not any(touches(line, v) for v in vertical):
            out.append(text)
    return out


def full_check(doc_id: str) -> Result:
    tables, issues = run(doc_id)
    result = Result(doc_id, 0, tables, issues)
    doc, pdf = open_upright(doc_id)
    with doc, pdf:
        for n in range(1, len(doc) + 1):
            if n in FORM_PAGES.get(doc_id, ()):
                continue
            result.pages += 1
            found = [t for t in tables if t.page == n]
            lines = text_lines(doc[n - 1])
            page_words = words(lines)
            horizontal, vertical = straight_edges(pdf.pages[n - 1], doc_id not in HWP_DOC_IDS)
            if len(page_words) < 15:
                result.no_text.append(n)
            checks = {
                "표 밖 금액": money_outside(page_words, found),
                "나란한 숫자": side_by_side(page_words, found),
                "합계 어긋남": [],
                "글 불일치": differently_read(pdf.pages[n - 1], found),
                "세로선 없는 행": rows_without_sides(horizontal, vertical, lines, found),
            }
            for t in found:
                good, bad = check_sums(t)
                result.sums += good
                checks["합계 어긋남"] += bad
            result.extra += [Issue(n, kind, text) for kind, v in checks.items() for text in v]
            pdf.pages[n - 1].close()
    return result
