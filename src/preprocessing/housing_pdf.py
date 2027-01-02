"""SH 매입임대의 첨부 주택목록(pdf) → 열의 이름과 집마다의 칸 (D-040).

표의 칸이 모두 선으로 나뉘어 있어 선의 자리로 칸을 정하고, 낱말을 가운데 점이 든 칸에 넣는다. 표를 짐작하는 라이브러리를 쓰지 않는다.
모든 칸을 pdfplumber로 다시 읽어 견주는 것은 experiments/extraction/check_sh_lists.py다.
"""

import re
from functools import lru_cache

import pymupdf

from .ruled import rulings

NUMBER = re.compile(r"A?\d+")  # 연번. 33번의 목록은 `A1`로 적는다


def walls_at(lines, at):
    """그 자리를 지나는 선들"""
    return sorted(x for x, start, stop in lines if start - 1 <= at <= stop + 1)


def text_in(words, left, top, right, bottom):
    """가운데 점이 칸 안에 든 낱말을 위에서 아래, 왼쪽에서 오른쪽으로 잇는다. 한글과 영문은 글자의 높이가 조금 달라, 가운데가 글자 높이의 반보다 가까우면 같은 줄로 본다."""
    lines = []
    for w in words:  # 위에서 아래로 정렬돼 있다
        middle = (w[1] + w[3]) / 2
        if left < (w[0] + w[2]) / 2 < right and top < middle < bottom:
            if lines and middle - lines[-1][0] < (w[3] - w[1]) / 2:
                lines[-1][1].append(w)
            else:
                lines.append((middle, [w]))
    return " ".join(w[4] for _, line in lines for w in sorted(line))


def read_page(page):
    """한 쪽 → (열마다 머리글의 칸들, 집의 줄들). 첫 칸이 연번인 줄만 집이고, 머리글이 없는 쪽은 앞의 것이 빈 목록이다."""
    vertical, level = rulings(page)
    words = sorted(page.get_text("words"), key=lambda w: w[1] + w[3])
    edges = sorted(y for y, x0, x1 in level if x1 - x0 > page.rect.width * 0.6)
    rows, first = [], None
    for top, bottom in zip(edges, edges[1:], strict=False):
        walls = walls_at(vertical, (top + bottom) / 2)
        cells = [
            text_in(words, left, top, right, bottom)
            for left, right in zip(walls, walls[1:], strict=False)
        ]
        if cells and NUMBER.fullmatch(cells[0]):
            rows.append(cells)
            first = first or (top, walls)
    if not first:  # 안내문만 있는 쪽
        return [], []
    heads = []
    start, walls = first
    for left, right in zip(walls, walls[1:], strict=False):  # 열마다 위로 올라가며 칸을 읽는다
        middle, parts = (left + right) / 2, []
        lines = [y for y in walls_at(level, middle) if y < start + 1]
        for top, bottom in zip(lines, lines[1:], strict=False):
            sides = walls_at(vertical, (top + bottom) / 2)
            x0 = max((x for x in sides if x < middle), default=None)
            x1 = min((x for x in sides if x > middle), default=None)
            whole = (x0, x1) == (sides[0], sides[-1]) if sides else True  # 표 전체를 덮는 제목
            if not whole and None not in (x0, x1):
                parts.append(text_in(words, x0, top, x1, bottom))
        heads.append([p for p in parts if p])
    return heads, rows


@lru_cache(maxsize=8)
def read_pdf(path):
    """→ (열마다의 이름, [(쪽, [칸])]). 칸의 수가 머리글과 다르거나 연번이 이어지지 않으면 멈춘다."""
    with pymupdf.open(path) as book:
        pages = [(n, *read_page(page)) for n, page in enumerate(book, 1)]
    names = [">".join(dict.fromkeys(parts)) for parts in pages[0][1]]
    homes = [(n, row) for n, _, rows in pages for row in rows]
    wrong = [(n, row[0]) for n, row in homes if len(row) != len(names)]
    numbers = [int(row[0].lstrip("A")) for _, row in homes]
    if wrong or numbers != list(range(1, len(numbers) + 1)):
        raise ValueError(f"{path.name}: 칸의 수가 다른 줄 {wrong[:3]}, 연번 {len(numbers)}개")
    return names, homes
