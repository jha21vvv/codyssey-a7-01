"""공고 하나의 표와 본문 추출 결과를 쪽마다 검사하고, 원본과 나란히 보는 HTML을 만든다 (#21, #22).

검사는 full_check.py의 것을 그대로 쓴다. 이 파일은 걸린 글이 원본의 어디에 있는지 찾아 보여 준다.
"정상"은 자동 검사에 걸린 것이 없다는 뜻이며, 원본과 같다고 보장하지는 않는다.

실행: uv run python notebooks/stevenkim18/page_check.py 38
"""

import base64
import sys
from collections import Counter
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

import pymupdf
from full_check import Result, check_sums, doc_ids, full_check
from page_body import Body, compare_text, page_content
from sh_extract import FORM_PAGES, Box, Issue, Table, inside, open_upright, squash, text_lines

OUTPUT = Path(__file__).resolve().parent / "check_output"
GROUPS = ("확인 필요", "참고", "정상", "표 없음")
OUTSIDE = {"누락", "표 밖 금액", "세로선 없는 행"}  # 칸 밖에 있는 글을 찾는 검사
MIN_LOOSE = 10  # 글자가 빠진 글로 찾을 최소 길이. 짧으면 엉뚱한 줄과 맞는다
RED, ORANGE, BLUE = (1, 0, 0), (1, 0.55, 0), (0.1, 0.4, 0.9)

# 두 칸의 글이 바짝 붙어 있거나 본문에 금액이 있으면 걸려서 대부분 정상이다. 이것만 걸린 쪽은
# `참고`로 나눈다. 드물게 진짜 오류도 있어 버리지는 않는다.
MOSTLY_FINE = {"잘린 단어", "표 밖 금액", "표 위아래 글"}

MEANING = {
    "누락": "표 영역에 있는데 어느 칸에도 들어가지 못한 글. 본문에는 있음",
    "표 위아래 글": "표의 위나 아래에 있어 본문으로 넣은 글. 드물게 표에서 빠진 행일 수 있음",
    "합쳐진 행": "원본에 가로선이 있는데 나뉘지 않은 칸",
    "합쳐진 열": "원본에 세로선이 있는데 나뉘지 않은 칸",
    "밀린 경계": "칸의 좌우 경계가 원본의 선과 다름",
    "잘린 단어": "한 단어가 두 칸으로 나뉨 (| 가 나뉜 자리)",
    "도구 불일치": "두 도구가 찾은 칸이 서로 다름",
    "표 밖 금액": "표에 들어가지 않은 금액. 본문에 적힌 금액이면 정상",
    "나란한 숫자": "한 칸에 숫자가 떨어져 있음. 열이 합쳐졌을 수 있음",
    "합계 어긋남": "행의 합계가 맞지 않음. 원본의 오타일 수도 있음",
    "글 불일치": "두 도구가 읽은 글자가 다름",
    "본문 누락": "PDF에는 있는데 본문과 표 어디에도 없는 글자",
    "글자 중복": "본문과 표에 두 번 이상 들어간 글자. 겹쳐 잡힌 표가 있으면 생김",
    "세로선 없는 행": "표 바로 아래에 있지만 표에 없는 글. 주석이면 정상",
}


def checked_pages(result: Result) -> list[int]:
    """제출 양식을 뺀 쪽 번호. 양식이 중간에 있는 공고도 있어 개수를 채울 때까지 센다."""
    pages, number = [], 1
    while len(pages) < result.pages:
        if number not in FORM_PAGES.get(result.doc_id, ()):
            pages.append(number)
        number += 1
    return pages


@dataclass
class Found:
    """걸린 글 하나와 원본에서의 위치. 위치를 못 찾으면 boxes가 비어 있다."""

    issue: Issue
    boxes: list[Box] = field(default_factory=list)
    places: list[str] = field(default_factory=list)


@dataclass
class PageReport:
    number: int
    group: str
    tables: list[Table]  # 번호 순서
    found: list[Found]
    image: bytes
    content: list[Body | Table]  # 본문과 표를 읽는 순서로. 표 안의 표는 뺀다


def positions(table: Table) -> list[tuple[int, int, Box, str]]:
    """칸마다 (행, 열, 좌표, 글). 병합되어 비어 있는 자리는 cells에 없으므로 건너뛴다."""
    cells = iter(table.cells)
    return [
        (r, c, *next(cells))
        for r, row in enumerate(table.rows, 1)
        for c, text in enumerate(row, 1)
        if text is not None
    ]


def match(part: str, kept: list[tuple]) -> list[tuple]:
    """줄에서 part에 해당하는 글자들. 긴 글은 한두 글자가 빠져도 순서가 맞으면 찾는다."""
    start = "".join(char for _, char in kept).find(part)
    if start >= 0:
        return [c for c, _ in kept[start : start + len(part)]]
    hit = []
    for c, char in kept:
        if len(hit) < len(part) and char == part[len(hit)]:
            hit.append(c)
    return hit if len(hit) == len(part) >= MIN_LOOSE else []


def find_text(text: str, lines, accept) -> list[Box]:
    """글이 있는 자리를 모두 찾는다. accept가 거짓인 글자는 없는 것으로 본다."""
    boxes = []
    for part in filter(None, map(squash, text.splitlines())):
        for _, chars in lines:
            # squash와 같은 기준으로 글자를 걸러야 글자 순번이 맞는다.
            kept = [(c, squash(c[3])) for c in chars if squash(c[3]) and accept(c[0], c[1])]
            hit = match(part, kept)
            if hit:
                half = hit[0][2] / 2
                xs, ys = [c[0] for c in hit], [c[1] for c in hit]
                boxes.append((min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half))
    return boxes


def place_of(box: Box, tables: list[Table]) -> str:
    """칸 밖에 있는 글의 위치를 가장 가까운 표를 기준으로 적는다."""
    if not tables:
        return "본문 (이 쪽에는 표가 없음)"
    y = (box[1] + box[3]) / 2
    gaps = [max(t.bbox[1] - y, y - t.bbox[3], 0) for t in tables]
    index = gaps.index(min(gaps))
    table = tables[index]
    if gaps[index]:
        return f"표 {index + 1} {'위' if y < table.bbox[1] else '아래'}"
    rows = [r for r, _, b, _ in positions(table) if b[1] <= y < b[3]]
    # 여러 행에 걸친 칸도 있으므로 가장 아래에서 시작하는 행을 고른다.
    return f"표 {index + 1}의 {max(rows)}행 옆" if rows else f"표 {index + 1} 안쪽"


def locate(issue: Issue, tables: list[Table], lines) -> Found:
    """걸린 글이 몇 번째 표의 몇 행 몇 열인지 찾는다. 같은 글이 여러 곳에 있으면 모두 적는다."""
    cells = [(i, r, c, b, t) for i, x in enumerate(tables, 1) for r, c, b, t in positions(x)]
    out = Found(issue)

    def owner(x: float, y: float) -> tuple | None:
        return next((cell for cell in cells if inside(x, y, cell[3])), None)

    if issue.kind in OUTSIDE:
        out.boxes = find_text(issue.text, lines, lambda x, y: owner(x, y) is None)
        out.places = [place_of(box, tables) for box in out.boxes]
    elif issue.kind == "잘린 단어":
        for box in find_text(issue.text.replace("|", ""), lines, lambda x, y: True):
            y = (box[1] + box[3]) / 2
            touched = [c for c in cells if c[3][1] <= y < c[3][3]]
            touched = [c for c in touched if c[3][0] < box[2] and c[3][2] > box[0]]
            if touched:
                out.boxes.append(box)
                columns = ", ".join(dict.fromkeys(f"{c[2]}열" for c in touched))
                out.places.append(f"표 {touched[0][0]}의 {touched[0][1]}행 {columns}")
    elif issue.kind == "합계 어긋남":
        row = int(issue.text.split("행")[0])
        for i, table in enumerate(tables, 1):
            if issue.text in check_sums(table)[1]:
                out.boxes += [b for r, _, b, _ in positions(table) if r == row]
                out.places.append(f"표 {i}의 {row}행")
    else:
        same = [cell for cell in cells if cell[4] == issue.text]
        out.boxes = [cell[3] for cell in same]
        out.places = [f"표 {i}의 {r}행 {c}열" for i, r, c, _, _ in same]
    out.places = list(dict.fromkeys(out.places))
    return out


def soften(found: Found) -> Found:
    """표의 위나 아래에만 있는 `누락`은 이름을 바꾼다. 폭이 같은 두 표 사이의 본문이 대부분이다.

    표의 옆이나 안쪽에 있으면 열이 빠진 것일 수 있어 `누락`으로 남긴다.
    """
    if (
        found.issue.kind == "누락"
        and found.places
        and all(p.endswith((" 위", " 아래")) for p in found.places)
    ):
        found.issue = Issue(found.issue.page, "표 위아래 글", found.issue.text)
    return found


def draw(page: pymupdf.Page, content: list, tables: list[Table], found: list[Found]) -> bytes:
    """본문은 파란 네모, 칸은 빨간 네모, 걸린 곳은 주황색으로 칠한다. 원본 파일은 바꾸지 않는다."""
    for block in content:
        if isinstance(block, Body):
            page.draw_rect(pymupdf.Rect(block.bbox) + (-2, -3, 2, 3), color=BLUE, width=0.6)
    for item in found:
        for box in item.boxes:
            page.draw_rect(pymupdf.Rect(box), color=ORANGE, fill=ORANGE, fill_opacity=0.3)
    for i, table in enumerate(tables, 1):
        for box, _ in table.cells:
            page.draw_rect(pymupdf.Rect(box) + (1, 1, -1, -1), color=RED, width=0.8)
        x, y = table.bbox[:2]
        page.draw_rect(pymupdf.Rect(x - 13, y, x - 1, y + 12), color=RED, fill=RED)
        page.insert_text((x - 12 + 2 * (i < 10), y + 9), str(i), fontsize=8, color=(1, 1, 1))
    return page.get_pixmap(dpi=110).tobytes("jpeg", jpg_quality=80)


def group_of(tables: list[Table], issues: list[Issue]) -> str:
    kinds = {i.kind for i in issues}
    if kinds - MOSTLY_FINE:
        return "확인 필요"
    if kinds:
        return "참고"
    return "정상" if tables else "표 없음"


def page_reports(result: Result) -> list[PageReport]:
    reports = []
    doc, pdf = open_upright(result.doc_id)
    with doc, pdf:
        for number in checked_pages(result):
            tables = [t for t in result.tables if t.page == number]
            issues = [i for i in result.issues + result.extra if i.page == number]
            lines = text_lines(doc[number - 1])
            content = page_content(lines, tables)
            found = [soften(locate(issue, tables, lines)) for issue in issues]
            for kind, text in zip(
                ("본문 누락", "글자 중복"), compare_text(lines, tables, content), strict=True
            ):
                if text:
                    found.append(Found(Issue(number, kind, text), places=["쪽 전체"]))
            image = draw(doc[number - 1], content, tables, found)
            group = group_of(tables, [f.issue for f in found])
            reports.append(PageReport(number, group, tables, found, image, content))
    return reports


STYLE = """
:root { color-scheme: light dark; --line: #8886; --soft: #8882; --mark: #ff8c0055; }
body { font: 15px/1.6 system-ui, "Malgun Gothic", sans-serif; margin: 0 auto; padding: 20px;
  max-width: 1500px; word-break: keep-all; }
h1 { font-size: 22px; } h2 { font-size: 18px; margin-top: 36px; }
h3 { font-size: 15px; margin: 20px 0 6px; }
nav a { display: inline-block; padding: 0 8px; margin: 2px; border: 1px solid var(--line);
  border-radius: 6px; text-decoration: none; }
details { border: 1px solid var(--line); border-radius: 8px; margin: 10px 0; }
summary { cursor: pointer; padding: 10px 14px; }
.pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 20px;
  padding: 0 14px 14px; align-items: start; }
.pair img { width: 100%; position: sticky; top: 10px; }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; font-size: 13px; }
td, th { border: 1px solid var(--line); padding: 3px 7px; vertical-align: top; text-align: left;
  white-space: pre-wrap; }
th { background: var(--soft); font-weight: normal; }
.merged { background: var(--soft); } .hit { background: var(--mark); }
.body { white-space: pre-wrap; margin: 10px 0;
  padding-left: 10px; border-left: 3px solid #1a66e688; }
.muted { opacity: .7; } li { margin-bottom: 6px; } ul { padding-left: 20px; }
@media (max-width: 900px) { .pair { grid-template-columns: 1fr; } .pair img { position: static; } }
"""
SCRIPT = """
function openTarget() {
  const target = document.getElementById(location.hash.slice(1));
  if (target) { target.open = true; target.scrollIntoView(); }
}
addEventListener("hashchange", openTarget);
openTarget();
"""


def cell_html(text: str, inner: list[Table], marked: set[Box]) -> str:
    """칸의 글. 안쪽 표가 있으면 `[표 2]` 자리에 그 표를 그대로 넣는다."""
    html = escape(text)
    for table in inner:
        html = html.replace(f"[표 {table.number}]", table_html(table, marked), 1)
    return html


def table_html(table: Table, marked: set[Box]) -> str:
    cells = iter(table.cells)
    rows = []
    for r, row in enumerate(table.rows, 1):
        html = f"<th>{r}</th>"
        for text in row:
            if text is None:
                html += '<td class="merged"></td>'
                continue
            box, _ = next(cells)
            content = cell_html(text, table.inner.get(box, []), marked)
            html += f"<td{' class=hit' if box in marked else ''}>{content}</td>"
        rows.append(f"<tr>{html}</tr>")
    columns = "".join(f"<th>{c}</th>" for c in range(1, len(table.rows[0]) + 1))
    size = f"{len(table.rows)}행 {len(table.rows[0])}열"
    return (
        f"<h3>표 {table.number} <span class=muted>{size}</span></h3>"
        f"<div class=scroll><table><tr><th></th>{columns}</tr>{''.join(rows)}</table></div>"
    )


def issues_html(found: list[Found]) -> str:
    html = ""
    for kind in dict.fromkeys(f.issue.kind for f in found):
        items = [f for f in found if f.issue.kind == kind]
        html += f"<h3>{kind} {len(items)}건</h3><div class=muted>{MEANING[kind]}</div><ul>"
        for item in items:
            place = ", ".join(item.places) or "위치를 찾지 못함"
            html += f"<li><b>{place}</b><br>{escape(item.issue.text)}</li>"
        html += "</ul>"
    return html


def counts(report: PageReport) -> str:
    kinds = Counter(f.issue.kind for f in report.found)
    return ", ".join(f"{kind} {n}건" for kind, n in kinds.items())


def page_html(report: PageReport) -> str:
    marked = {box for f in report.found for box in f.boxes}
    inner = [x.number for t in report.tables for found in t.inner.values() for x in found]
    content = "".join(
        f"<div class=body>{escape(block.text)}</div>"
        if isinstance(block, Body)
        else table_html(block, marked)
        for block in report.content
    )
    image = base64.b64encode(report.image).decode("ascii")
    title = f"<b>{report.number}쪽</b> 표 {len(report.tables)}개"
    if inner:
        title += f" (표 안의 표 {len(inner)}개)"
    if report.found:
        title += f" · {counts(report)}"
    return (
        f'<details id="p{report.number}"{" open" if report.group == GROUPS[0] else ""}>'
        f"<summary>{title}</summary><div class=pair>"
        f'<img alt="{report.number}쪽 원본" src="data:image/jpeg;base64,{image}">'
        f"<div>{issues_html(report.found)}{content or '<p>추출한 글과 표가 없습니다.</p>'}</div>"
        "</div></details>"
    )


def build_html(result: Result, reports: list[PageReport]) -> str:
    nav = body = ""
    for group in GROUPS:
        pages = [r for r in reports if r.group == group]
        links = "".join(f'<a href="#p{r.number}">{r.number}</a>' for r in pages) or "없음"
        nav += f"<p><b>{group}</b> {len(pages)}쪽<br>{links}</p>"
        if pages:
            body += f"<h2>{group}</h2>{''.join(map(page_html, pages))}"
    title = f"{result.doc_id}번 본문과 표 추출 확인"
    return (
        f'<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><title>{title}</title>'
        f"<style>{STYLE}</style><h1>{title}</h1>"
        f"<p>{result.pages}쪽 검사, 표 {len(result.tables)}개 (제출 양식 제외)</p>"
        "<p>그림의 <b>파란 네모</b>는 본문, <b>빨간 네모</b>는 표의 칸, <b>주황색</b>은 "
        "검사에 걸린 곳, 빨간 숫자는 표 번호입니다. 표의 회색 칸은 병합되어 비어 있는 자리입니다. "
        "표 안의 표는 바깥 칸 안에 그대로 보여 줍니다. "
        "오른쪽은 본문(파란 줄)과 표를 읽는 순서로 놓은 것입니다. "
        "'정상'은 자동 검사에 걸린 것이 없다는 뜻입니다.</p>"
        f"<nav>{nav}</nav>{body}<script>{SCRIPT}</script></html>"
    )


def summary(result: Result, reports: list[PageReport]) -> str:
    lines = [
        f"{result.doc_id}번: {result.pages}쪽 검사, 표 {len(result.tables)}개 (제출 양식 제외)",
        "",
    ]
    for group in reversed(GROUPS):
        pages = [str(r.number) for r in reports if r.group == group]
        lines.append(f"{group}: {len(pages)}쪽" + (f" ({', '.join(pages)})" if pages else ""))
    lines += [f"  {r.number}쪽: {counts(r)}" for r in reports if r.group == GROUPS[0]]
    return "\n".join(lines)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("공고 번호를 하나 넣어 주세요. 예: page_check.py 38")
    doc_id = sys.argv[1].zfill(2)
    if doc_id not in doc_ids():
        sys.exit(f"{doc_id}번 공고가 없습니다. 01~50 중에서 골라 주세요.")
    result = full_check(doc_id)
    reports = page_reports(result)
    OUTPUT.mkdir(exist_ok=True)
    (OUTPUT / ".gitignore").write_text("*\n", encoding="utf-8")  # 결과를 Git에 올리지 않는다
    path = OUTPUT / f"{doc_id}.html"
    path.write_text(build_html(result, reports), encoding="utf-8")
    print(summary(result, reports))
    print(f"\n브라우저로 열기: {path.as_uri()}")


if __name__ == "__main__":
    main()
