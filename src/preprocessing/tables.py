"""PDF 한 쪽에서 표와 글줄을 읽는다.

표는 Camelot(lattice)으로 읽고, Camelot이 못 찾은 표만 PyMuPDF로 채운다(D-004의 제안).
읽은 표는 도구와 상관없이 같은 모양의 dict로 둔다.

    bbox  [x0, y0, x1, y1]            쪽의 왼쪽 위가 원점
    cols  세로줄의 x 자리 (칸 수 + 1개)
    rows  행마다 [위, 아래] y 자리
    own   칸마다 그 칸이 속한 병합 칸의 번호 [행, 열]
    text  {"행,열": 병합 칸의 글}
"""

import logging
import re
import unicodedata
import warnings

import pymupdf

CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u200b\ufeff\ue000-\uf8ff]")


def clean(text):
    """보이지 않는 제어 문자와 글꼴 전용 기호를 지운다. 줄바꿈은 둔다."""
    return CONTROL.sub("", unicodedata.normalize("NFC", text or "").replace("\xa0", " "))


def squeeze(text):
    return re.sub(r"\s", "", text or "")


def read_lines(page):
    """글줄: 자리, 글자 크기, 굵기, 글. 줄 끝의 빈칸은 낱말이 끊겼는지 알려 주므로 남긴다."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = clean("".join(s["text"] for s in line["spans"])).replace("\n", " ")
            if not text.strip() or abs(line["dir"][1]) > 0.1:
                continue
            main = max(line["spans"], key=lambda s: len(s["text"].strip()))
            lines.append(
                {
                    "bbox": [round(v, 1) for v in line["bbox"]],
                    "size": round(main["size"], 1),
                    "bold": bool(main["flags"] & 16) or "Bold" in main["font"],
                    "text": text,
                }
            )
    return lines


def _camelot_tables(path, number, height):
    import camelot

    found = []
    for table in camelot.read_pdf(path, pages=str(number), flavor="lattice", split_text=True):
        cells = table.cells
        n_rows, n_cols = len(cells), len(cells[0])
        own = [[(i, j) for j in range(n_cols)] for i in range(n_rows)]
        for i in range(n_rows):
            for j in range(n_cols):  # 두 칸 사이에 줄이 없으면 같은 병합 칸이다
                if j and not cells[i][j].left and not cells[i][j - 1].right:
                    own[i][j] = own[i][j - 1]
                elif i and not cells[i][j].top and not cells[i - 1][j].bottom:
                    own[i][j] = own[i - 1][j]
        parts = {}
        for i in range(n_rows):
            for j in range(n_cols):
                text = clean(cells[i][j].text).strip()
                if text:
                    parts.setdefault(own[i][j], []).append(text)
        x0, y0, x1, y1 = table._bbox
        found.append(
            {
                "bbox": [x0, height - y1, x1, height - y0],
                "cols": [c[0] for c in table.cols] + [table.cols[-1][1]],
                "rows": [[height - r[0], height - r[1]] for r in table.rows],
                "own": [[list(o) for o in row] for row in own],
                "text": {f"{i},{j}": "\n".join(dict.fromkeys(v)) for (i, j), v in parts.items()},
            }
        )
    return found


def _pymupdf_tables(page):
    found = []
    for table in page.find_tables().tables:
        boxes, texts = [r.cells for r in table.rows], table.extract()
        n_rows, n_cols = len(boxes), len(boxes[0])
        real = [(i, j, c) for i, r in enumerate(boxes) for j, c in enumerate(r) if c]
        xs = [min((c[0] for _, j, c in real if j == q), default=None) for q in range(n_cols)]
        ys = [min((c[1] for i, _, c in real if i == q), default=None) for q in range(n_rows)]
        if not real or None in ys:
            continue
        for q in range(n_cols):  # 제 칸이 하나도 없는 열은 앞 열과 같은 자리로 본다
            xs[q] = xs[q] if xs[q] is not None else xs[q - 1]
        own = []
        for i in range(n_rows):
            row = []
            for j in range(n_cols):
                o = [i, j]
                if not boxes[i][j]:  # 병합된 칸에 덮인 자리
                    o = next(
                        (
                            [a, b]
                            for a, b, c in real
                            if c[0] - 1 <= xs[j] < c[2] - 1 and c[1] - 1 <= ys[i] < c[3] - 1
                        ),
                        o,
                    )
                row.append(o)
            own.append(row)
        bottom = max(c[3] for *_, c in real)
        found.append(
            {
                "bbox": list(table.bbox),
                "cols": xs + [max(c[2] for *_, c in real)],
                "rows": [[y, e] for y, e in zip(ys, ys[1:] + [bottom], strict=False)],
                "own": own,
                "text": {
                    f"{i},{j}": clean(texts[i][j]).strip()
                    for i, j, _ in real
                    if clean(texts[i][j]).strip()
                },
            }
        )
    return found


def _center_in(line, x0, y0, x1, y1):
    x, y = (line["bbox"][0] + line["bbox"][2]) / 2, (line["bbox"][1] + line["bbox"][3]) / 2
    return x0 <= x < x1 and y0 <= y < y1


def _lines_text(lines):
    return "\n".join(
        l["text"].strip()
        for l in sorted(lines, key=lambda l: ((l["bbox"][1] + l["bbox"][3]) / 2, l["bbox"][0]))
    )


def _overlap(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return max(w, 0) * max(h, 0) / max((a[2] - a[0]) * (a[3] - a[1]), 1)


def _worth_adding(table):
    return len(table["own"]) > 1 and len(table["own"][0]) > 1 and len(table["text"]) >= 4


def _covers(table, x, y0, y1):
    """세로선이 이미 읽은 표에 들었는지. 그 자리의 행이 모두 한 칸짜리 글상자이면 표로 읽힌 것이 아니다."""
    b = table["bbox"]
    if not (b[0] - 3 <= x <= b[2] + 3 and b[1] - 3 <= (y0 + y1) / 2 <= b[3] + 3):
        return False
    beside = [
        own
        for own, (top, bottom) in zip(table["own"], table["rows"], strict=False)
        if y0 < (top + bottom) / 2 < y1
    ]
    return (
        x < b[0] + 5
        or x > b[2] - 5
        or not beside
        or any(o != own[0] for own in beside for o in own)
    )


def _open_sided_tables(page, tables):
    """바깥 세로선이 없는 표 가운데 두 도구가 모두 놓친 것. 표에 들지 않은 세로선마다 만나는 가로선을 모아 칸을 만든다."""
    vertical, level = [], []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                x0, x1 = sorted((item[1].x, item[2].x))
                y0, y1 = sorted((item[1].y, item[2].y))
            elif item[0] == "re":
                x0, y0, x1, y1 = item[1]
            else:
                continue
            if x1 - x0 < 1.5 and y1 - y0 > 10:
                vertical.append((x0, y0, y1))
            elif y1 - y0 < 1.5 and x1 - x0 > 20:
                level.append((x0, x1, y0))
    lines = []  # 줄마다 끊어 그은 세로선을 잇는다
    for x, y0, y1 in sorted(vertical, key=lambda v: (round(v[0]), v[1])):
        if lines and abs(lines[-1][0] - x) < 1.5 and y0 <= lines[-1][2] + 3:
            lines[-1][2] = max(lines[-1][2], y1)
        else:
            lines.append([x, y0, y1])
    found, texts = [], read_lines(page)
    for x, y0, y1 in lines:
        if y1 - y0 < 25 or any(_covers(t, x, y0, y1) for t in tables + found):
            continue
        # 끊어 그은 가로선도 있어 왼쪽 조각과 오른쪽 조각을 함께 본다
        near = [(a, b, y) for a, b, y in level if y0 - 3 <= y <= y1 + 3 and a < x + 3 and b > x - 3]
        left, right = min((a for a, *_ in near), default=x), max((b for _, b, _ in near), default=x)
        ys = _merged(y for *_, y in near)
        if len(ys) < 3 or x - left < 15 or right - x < 15:
            continue
        cuts = [
            l
            for l in lines
            if left + 5 < l[0] < right - 5 and l[1] < ys[-1] - 3 and l[2] > ys[0] + 3
        ]
        xs = _merged([left, right] + [c[0] for c in cuts])
        if len(xs) > 15:  # 줄무늬 그림
            continue
        own, text = [], {}
        for i, (top, bottom) in enumerate(zip(ys, ys[1:], strict=False)):
            own.append([])
            for j, (a, b) in enumerate(zip(xs, xs[1:], strict=False)):
                middle_x, middle_y = (a + b) / 2, (top + bottom) / 2
                if i and not any(abs(y - top) < 3 and p <= middle_x <= q for p, q, y in level):
                    own[i].append(own[i - 1][j])
                elif j and not any(abs(c[0] - a) < 3 and c[1] <= middle_y <= c[2] for c in cuts):
                    own[i].append(own[i][j - 1])
                else:
                    own[i].append([i, j])
                inside = [l for l in texts if _center_in(l, a, top, b, bottom)]
                if inside:
                    text.setdefault("%d,%d" % tuple(own[i][j]), []).extend(inside)
        table = {
            "bbox": [left, ys[0], right, ys[-1]],
            "cols": xs,
            "rows": [list(p) for p in zip(ys, ys[1:], strict=False)],
            "own": own,
            "text": {k: _lines_text(v) for k, v in text.items()},
        }
        if _worth_adding(table):
            found.append(table)
    return found


def _merged(values, gap=3):
    """가까이 붙은 자리를 하나로"""
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > gap:
            out.append(v)
    return out


def read_page(path, number):
    """한 쪽의 표와 글줄. Camelot은 줄이 만나는 점이 4개 이하인 표를 버리므로 빈 자리만 PyMuPDF로 채운다."""
    warnings.filterwarnings("ignore")
    logging.disable(logging.WARNING)
    page = pymupdf.open(path)[number - 1]
    tables = _camelot_tables(path, number, page.rect.height)
    tables += [
        t
        for t in _pymupdf_tables(page)
        if _worth_adding(t)
        and all(
            _overlap(t["bbox"], c["bbox"]) < 0.2 and _overlap(c["bbox"], t["bbox"]) < 0.2
            for c in tables
        )
    ]
    tables += _open_sided_tables(page, tables)
    for t in tables:
        t["bbox"] = [round(v, 1) for v in t["bbox"]]
        t["cols"] = [round(v, 1) for v in t["cols"]]
        t["rows"] = [[round(v, 1) for v in r] for r in t["rows"]]
    tables.sort(key=lambda t: (t["bbox"][1], t["bbox"][0]))
    area = sum((b[2] - b[0]) * (b[3] - b[1]) for b in (i["bbox"] for i in page.get_image_info()))
    return {
        "width": page.rect.width,
        "height": page.rect.height,
        "tables": tables,
        "lines": read_lines(page),
        "image_ratio": round(area / (page.rect.width * page.rect.height), 2),
    }


# ---- 글상자를 글과 표로 나누기 ----


def _part(table, start, stop, margins=()):
    """start~stop 행만 떼어 새 표로 만든다. 나뉘지 않는 세로줄과 빈 여백 열은 뺀다. 열이 하나뿐이면 표가 아니다.

    margins는 여백일 수 있는 열이다. 다른 열은 비어 있어도 둔다. 앞쪽 표의 이름이 이어지는 빈 칸일 수 있다.
    """
    own = [[tuple(o) for o in row] for row in table["own"][start:stop]]
    text = {o: table["text"].get("%d,%d" % o, "") for row in own for o in row}
    width = range(len(own[0]))
    keep = [j for j in width if not j or any(r[j] != r[j - 1] for r in own)]
    # 앞 열과 합쳐져 있을 뿐인 글은 그 열의 글로 치지 않는다
    filled = [
        j
        for j in keep
        if j not in margins or any(text[r[j]] and (not j or r[j] != r[j - 1]) for r in own)
    ]
    if len(filled) < 2:
        return None
    last = max(j for j in width if any(r[j] == r[filled[-1]] for r in own))
    first, new_own = {}, []
    for i, row in enumerate(own):
        new_own.append([list(first.setdefault(row[j], (i, k))) for k, j in enumerate(filled)])
    rows = table["rows"][start:stop]
    cols = [table["cols"][j] for j in filled] + [table["cols"][last + 1]]
    return {
        "bbox": [cols[0], rows[0][0], cols[-1], rows[-1][1]],
        "cols": cols,
        "rows": rows,
        "own": new_own,
        "text": {"%d,%d" % first[o]: s for o, s in text.items() if s and o in first},
    }


def _open_cells(table, long_cells, full, lines):
    """옆선이 없는 안쪽 표의 이름 칸과 여백은 바깥 글과 사이에 줄이 없어 한 칸으로 읽힌다.

    행마다 따로 떼어, 그 자리에 놓인 글줄만 담는다. 고친 표와 그런 칸이 있던 열을 돌려준다.
    """
    own, text, opened = [list(map(list, row)) for row in table["own"]], dict(table["text"]), set()
    for i, row in enumerate(table["own"]):
        if full[i]:
            continue
        j = 0
        while j < len(row):
            if tuple(row[j]) not in long_cells:
                j += 1
                continue
            end = j
            while end < len(row) and row[end] == row[j]:
                own[i][end] = [i, j]
                end += 1
            inside = [
                l["text"].strip()
                for l in lines
                if _center_in(
                    l,
                    table["cols"][j],
                    table["rows"][i][0],
                    table["cols"][end],
                    table["rows"][i][1],
                )
            ]
            if inside:
                text[f"{i},{j}"] = "\n".join(inside)
            opened.update(range(j, end))
            j = end
    return {**table, "own": own, "text": text}, opened


def split_boxes(tables, lines):
    """글상자 안에 글과 표가 번갈아 든 것을 표만 남기고 나눈다. 빠진 자리의 글은 글줄에서 다시 읽는다."""
    out = []
    for t in tables:
        n = len(t["own"])
        full = [all(o == r[0] for o in r) for r in t["own"]]
        # 한 칸이 행 전체를 차지하고 글이 길면 표의 행이 아니라 글상자의 글이다
        flags = [
            full[i] and len(squeeze(t["text"].get("%d,%d" % tuple(t["own"][i][0]), ""))) > 40
            for i in range(n)
        ]
        if all(full):  # 칸이 하나뿐인 글상자
            continue
        t, margins = _open_cells(
            t, {tuple(t["own"][i][0]) for i in range(n) if flags[i]}, full, lines
        )
        if not any(flags):
            out.append(t)
            continue

        def cell(i, j):
            return t["text"].get("%d,%d" % tuple(t["own"][i][j]), "")

        if (
            not margins
            and len(t["cols"]) > 3
            and all(not cell(i, 0) and not cell(i, -1) for i in range(n) if not full[i])
        ):
            margins = {0, len(t["cols"]) - 2}
        if margins:  # 상자 안의 글은 짧아도 표의 행이 아니다
            borders = full
        else:  # 보통 표: 맨 앞과 맨 뒤의 긴 글만 떼어 낸다
            body = [i for i in range(n) if not flags[i]]
            borders = [i < body[0] or i > body[-1] for i in range(n)]
        start = None
        for i in range(n + 1):
            if i < n and not borders[i]:
                start = i if start is None else start
            elif start is not None:
                part = _part(t, start, i, margins)
                out += (
                    split_boxes([part], lines) if part else []
                )  # 상자 안에 또 상자가 있을 수 있다
                start = None
    return [t for t in out if t and t["text"]]


def within(a, b):
    """네모 a가 b 안에 들고 뚜렷이 작은지"""

    def area(r):
        return (r[2] - r[0]) * (r[3] - r[1])

    return (
        a[0] >= b[0] - 2
        and a[1] >= b[1] - 2
        and a[2] <= b[2] + 2
        and a[3] <= b[3] + 2
        and area(a) < area(b) * 0.95
    )


def _spots(own):
    places = {}
    for i, row in enumerate(own):
        for j, o in enumerate(row):
            places.setdefault(o, []).append((i, j))
    return places


def _swallow(own, cols, rows, box):
    """따로 읽은 안쪽 표가 놓인 자리를, 그 표를 둘러싼 칸 하나로 되돌린다. 둘러싼 칸을 돌려준다."""
    inside = [
        (i, j)
        for i, (y0, y1) in enumerate(rows)
        for j in range(len(cols) - 1)
        if box[0] < (cols[j] + cols[j + 1]) / 2 < box[2] and box[1] < (y0 + y1) / 2 < box[3]
    ]
    touched, places = {own[i][j] for i, j in inside}, _spots(own)
    around = [o for o in touched if any(s not in inside for s in places[o])]
    if len(around) != 1:
        return None
    for i, j in inside:
        own[i][j] = around[0]
    return around[0]


def _lift_run(table, own, cell, rows, left, right, lines):
    """둘러싼 칸 cell의 안쪽 줄 rows를 새 표로 만든다. 표로 볼 만큼 칸이 없으면 None."""
    cols, y0, y1 = table["cols"], table["rows"][rows[0]][0], table["rows"][rows[-1]][1]
    used = [
        j
        for j in range(left, right + 1)
        if any(own[i][j] != cell for i in rows)
        or any(_center_in(l, cols[j], y0, cols[j + 1], y1) for l in lines)
    ]
    new_own, text = [], {}
    for i in rows:
        row = []
        for k, j in enumerate(used):
            if own[i][j] != cell:
                key = own[i][j]
                text["%d,%d" % key] = table["text"].get("%d,%d" % key, "")
            elif k and own[i][used[k - 1]] == cell:
                key = row[-1]
            else:  # 옆선이 없어 바깥 칸과 한 칸으로 읽힌 자리. 그 줄에 놓인 글만 담는다
                key = (i, j)
                end = next((q for q in used[k:] if own[i][q] != cell), right + 1)
                text["%d,%d" % key] = _lines_text(
                    l
                    for l in lines
                    if _center_in(l, cols[j], table["rows"][i][0], cols[end], table["rows"][i][1])
                )
            row.append(key)
        new_own.append(row)
    if len(rows) < 2 or len(used) < 2 or sum(bool(s) for s in text.values()) < 4:
        return None
    edges = [cols[j] for j in used] + [cols[used[-1] + 1]]
    return {
        "bbox": [edges[0], y0, edges[-1], y1],
        "cols": edges,
        "rows": [table["rows"][i] for i in rows],
        "own": [list(map(list, row)) for row in new_own],
        "text": {k: s for k, s in text.items() if s},
    }


def lift_inner(tables, lines):
    """칸 안에 또 표가 든 것을 꺼내 따로 둔다.

    안쪽 표를 둘러싼 칸의 글은 그대로 채우면 안쪽 표의 줄마다 되풀이된다. 꺼낸 표에는 바깥 표의 자리(outer)와 이름 칸(label)을 적는다.
    """
    out = []
    for t in tables:
        own = [list(map(tuple, row)) for row in t["own"]]
        around = {}  # 둘러싼 칸 → 안쪽 표들
        for other in tables:
            if other is not t and within(other["bbox"], t["bbox"]):
                cell = _swallow(own, t["cols"], t["rows"], other["bbox"])
                if cell:
                    around.setdefault(cell, []).append(other)
        for cell, spots in _spots(own).items():
            top, bottom = min(i for i, _ in spots), max(i for i, _ in spots)
            left, right = min(j for _, j in spots), max(j for _, j in spots)
            run = []
            for i in range(top, bottom + 2):
                if i <= bottom and any(o != cell for o in own[i][left : right + 1]):
                    run.append(i)
                elif run:
                    inner = _lift_run(t, own, cell, run, left, right, lines)
                    row = [q for q in run if own[q][left] != cell or own[q][right] != cell]
                    if (
                        not inner and not row and right - left > 1
                    ):  # 칸 안의 강조 상자. 둘러싼 칸의 글로 합친다
                        around.setdefault(cell, [])
                    if inner:
                        twin = next(
                            (
                                o
                                for o in tables
                                if o is not t and _overlap(o["bbox"], inner["bbox"]) > 0.6
                            ),
                            None,
                        )
                        around.setdefault(cell, []).append(twin or inner)
                        out += [] if twin else [inner]  # 따로 읽은 것이 있으면 그것을 쓴다
                    if cell in around:
                        for q in run:
                            own[q][left : right + 1] = [cell] * (right - left + 1)
                    run = []
        if not around:
            out.append(t)
            continue
        text, places = dict(t["text"]), _spots(own)
        for cell, inner in around.items():
            spots = places[cell]
            region = (
                t["cols"][min(j for _, j in spots)],
                t["rows"][min(i for i, _ in spots)][0],
                t["cols"][max(j for _, j in spots) + 1],
                t["rows"][max(i for i, _ in spots)][1],
            )
            text["%d,%d" % cell] = _lines_text(
                l
                for l in lines
                if _center_in(l, *region) and not any(_center_in(l, *b["bbox"]) for b in inner)
            )
            row = own[min(i for i, _ in spots)]
            for b in inner:
                b["outer"], b["label"] = t["bbox"], list(row[max(row.index(cell) - 1, 0)])
        keep = [i for i in range(len(own)) if not i or own[i] != own[i - 1]]
        rows = [
            [t["rows"][i][0], t["rows"][(keep + [len(own)])[k + 1] - 1][1]]
            for k, i in enumerate(keep)
        ]
        if any(text.get("%d,%d" % o) for row in own for o in row):
            out.append(
                {
                    **t,
                    "rows": rows,
                    "own": [list(map(list, own[i])) for i in keep],
                    "text": {k: s for k, s in text.items() if s},
                }
            )
    return out


def merge_side_by_side(tables):
    """옆으로 나란히 놓인 한 열짜리 상자들(모집 일정 그림)을 표 하나로 모은다."""
    groups, rest = [], []
    for t in tables:
        if len(t["cols"]) == 2 and len(t["rows"]) >= 2:
            for g in groups:
                if (
                    abs(g[0]["bbox"][1] - t["bbox"][1]) < 4
                    and abs(g[0]["bbox"][3] - t["bbox"][3]) < 4
                    and len(g[0]["rows"]) == len(t["rows"])
                ):
                    g.append(t)
                    break
            else:
                groups.append([t])
        else:
            rest.append(t)
    for g in groups:
        if len(g) < 3:
            rest += g
            continue
        g.sort(key=lambda t: t["bbox"][0])
        rows = g[0]["rows"]
        rest.append(
            {
                "bbox": [g[0]["bbox"][0], rows[0][0], g[-1]["bbox"][2], rows[-1][1]],
                "cols": [t["cols"][0] for t in g] + [g[-1]["cols"][1]],
                "rows": rows,
                "own": [
                    [[t["own"][i][0][0], j] for j, t in enumerate(g)] for i in range(len(rows))
                ],
                "text": {
                    f"{k.split(',')[0]},{j}": v
                    for j, t in enumerate(g)
                    for k, v in t["text"].items()
                },
            }
        )
    return sorted(rest, key=lambda t: (t["bbox"][1], t["bbox"][0]))


def diagram_tables(lines):
    """선 없이 그림으로 그린 일정표(공고마다 앞쪽에 있는 `모집공고 > 접수 > 발표`)를 두 줄짜리 표로 만든다.

    셋 넘는 글이 옆으로 나란한 줄이 두 번 이상 나오는 곳을 찾아, 가로 자리로 열을 나누고 가장 큰 세로 틈으로 제목과 값을 나눈다.
    """
    lines = sorted(lines, key=lambda l: l["bbox"][1])
    zones = []
    for l in lines:
        if l["bbox"][2] - l["bbox"][0] > 110:  # 넓은 글줄은 그림 안의 글이 아니다
            zones.append([])
        elif (
            zones
            and zones[-1]
            and l["bbox"][1] - max(q["bbox"][3] for q in zones[-1]) < 3 * l["size"]
            and 0.8 < l["size"] / zones[-1][-1]["size"] < 1.25
        ):
            zones[-1].append(l)
        else:
            zones.append([l])
    out = []
    for zone in zones:
        columns = []
        for l in sorted(zone, key=lambda l: l["bbox"][0]):
            if columns and l["bbox"][0] < columns[-1][1] - 1:
                columns[-1][2].append(l)
                columns[-1][1] = max(columns[-1][1], l["bbox"][2])
            else:
                columns.append([l["bbox"][0], l["bbox"][2], [l]])
        if len(columns) < 4 or min(len(c[2]) for c in columns) < 2:
            continue
        spans = sorted((l["bbox"][1], l["bbox"][3]) for l in zone)
        gaps, bottom = [], spans[0][1]
        for top, end in spans[1:]:
            gaps.append((top - bottom, bottom, top))
            bottom = max(bottom, end)
        gap, above, below = max(gaps)
        middle = (above + below) / 2
        parts = [
            [
                [
                    l
                    for l in sorted(c[2], key=lambda l: l["bbox"][1])
                    if (l["bbox"][1] < middle) == upper
                ]
                for c in columns
            ]
            for upper in (True, False)
        ]
        if gap < 0.8 * zone[0]["size"] or not all(all(row) for row in parts):
            continue
        y0, y1 = min(l["bbox"][1] for l in zone), max(l["bbox"][3] for l in zone)
        out.append(
            {
                "bbox": [columns[0][0], y0, columns[-1][1], y1],
                "cols": [c[0] for c in columns] + [columns[-1][1]],
                "rows": [[y0, middle], [middle, y1]],
                "own": [[[i, j] for j in range(len(columns))] for i in range(2)],
                "text": {
                    f"{i},{j}": "\n".join(l["text"].strip() for l in cell)
                    for i, row in enumerate(parts)
                    for j, cell in enumerate(row)
                },
            }
        )
    return out
