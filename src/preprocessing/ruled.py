"""LH 공고의 표를 PDF에 그어진 선으로 고쳐 읽는다 (HWP 비교에서 만들고 50개 추출에서 옮김, D-017).

Camelot과 PyMuPDF가 놓친 표와 칸을 잘못 나눈 표를 고치는 데 쓴다.
1. 읽기(ruled_tables): 서로 닿는 선을 한 덩어리로 모은다. 칸 안에 든 표는 바깥 표의 선과 떨어져 있어 따로 나온다.
2. 고르기(lh_tables): 도구로 읽은 표와 선으로 읽은 표의 칸이 다르면 선을 따른다.

읽은 표는 `tables.py`와 같은 모양의 dict다. LH 공고로만 맞춘 규칙이라 SH·GH 공고에는 쓰지 않는다.
"""

import pymupdf

from .joining import Table, _union, find_furniture, holds
from .tables import (
    _center_in,
    _lines_text,
    _merged,
    _overlap,
    clean,
    lift_inner,
    split_boxes,
    squeeze,
    within,
)


def rulings(page):
    """세로선 [x, 위, 아래]와 가로선 [y, 왼쪽, 오른쪽]. 끊어 그은 선은 잇는다."""
    vertical, level = [], []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                (x0, x1), (y0, y1) = sorted((item[1].x, item[2].x)), sorted((item[1].y, item[2].y))
            elif item[0] == "re":
                x0, y0, x1, y1 = item[1]
            else:
                continue
            # 점선은 길이가 1도 안 되는 조각으로 그려져 있어 짧은 것도 방향만 보고 모은다
            if x1 - x0 < 1.5 and y1 - y0 > x1 - x0:
                vertical.append(((x0 + x1) / 2, y0, y1))
            elif y1 - y0 < 1.5 and x1 - x0 > y1 - y0:
                level.append(((y0 + y1) / 2, x0, x1))
    return _connect(vertical), _connect(level)


def _connect(lines):
    out = []
    for at, start, stop in sorted(lines, key=lambda l: (round(l[0]), l[1])):
        near = next(
            (
                l
                for l in reversed(out[-6:])
                if abs(l[0] - at) < 1.5 and start <= l[2] + 1.5 and stop >= l[1] - 1.5
            ),
            None,
        )
        if near:
            near[1], near[2] = min(near[1], start), max(near[2], stop)
        else:
            out.append([at, start, stop])
    return [l for l in out if l[2] - l[1] > 8]


def read_pieces(page):
    """글자마다 자리를 둔 글줄. 한 글줄이 두 칸에 걸쳐 있으면 글자로 나누려고 쓴다."""
    out = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][1]) <= 0.1:
                out.append([(c["c"], c["bbox"]) for s in line["spans"] for c in s["chars"]])
    return out


def _cell_text(pieces, x0, y0, x1, y1):
    inside = []
    for piece in pieces:
        chars = [
            (c, b)
            for c, b in piece
            if x0 <= (b[0] + b[2]) / 2 < x1 and y0 <= (b[1] + b[3]) / 2 < y1
        ]
        text = clean("".join(c for c, _ in chars)).replace("\n", " ").strip()
        if text:
            inside.append(
                {
                    "text": text,
                    "bbox": [
                        chars[0][1][0],
                        min(b[1] for _, b in chars),
                        chars[-1][1][2],
                        max(b[3] for _, b in chars),
                    ],
                }
            )
    return _lines_text(inside)


def _bundles(vertical, level):
    """서로 닿는 선끼리 모은다."""
    root = list(range(len(vertical) + len(level)))

    def find(i):
        while root[i] != i:
            i = root[i]
        return i

    for i, (x, y0, y1) in enumerate(vertical):
        for k, (y, x0, x1) in enumerate(level, len(vertical)):
            if (
                x0 - 0.8 <= x <= x1 + 0.8 and y0 - 0.8 <= y <= y1 + 0.8
            ):  # 바깥 상자의 선은 1쯤 떨어져 있기도 하다
                root[find(i)] = find(k)
    bundles = {}
    for i in range(len(root)):
        bundles.setdefault(find(i), ([], []))[i >= len(vertical)].append((vertical + level)[i])
    return bundles.values()


def ruled_tables(page):
    vertical, level = rulings(page)
    if len(vertical) + len(level) > 600:  # 그림
        return []
    pieces, out = read_pieces(page), []
    for down, across in _bundles(vertical, level):
        if not down or len(across) < 2:
            continue
        xs = _merged([l[0] for l in down] + [min(l[1] for l in across), max(l[2] for l in across)])
        ys = _merged([l[0] for l in across] + [min(l[1] for l in down), max(l[2] for l in down)])
        if len(xs) < 3 or len(ys) < 2 or len(xs) > 40:
            continue
        own = _owners(xs, ys, down, across)
        if own is None:
            continue
        # 밑줄처럼 칸을 나누지 않는 선이 만든 행과 열은 뺀다
        down_to = [i for i in range(len(own)) if not i or own[i] != own[i - 1]]
        along = [j for j in range(len(own[0])) if not j or any(row[j] != row[j - 1] for row in own)]
        xs, ys = [xs[j] for j in along] + xs[-1:], [ys[i] for i in down_to] + ys[-1:]
        first = {}
        own = [
            [first.setdefault(own[i][j], (a, b)) for b, j in enumerate(along)]
            for a, i in enumerate(down_to)
        ]
        if len(xs) < 3:
            continue
        text = {}
        for i, j in {o for row in own for o in row}:
            spots = [(a, b) for a, row in enumerate(own) for b, o in enumerate(row) if o == (i, j)]
            text[f"{i},{j}"] = _cell_text(
                pieces,
                xs[j],
                ys[i],
                xs[max(b for _, b in spots) + 1],
                ys[max(a for a, _ in spots) + 1],
            )
        out.append(
            {
                "bbox": [xs[0], ys[0], xs[-1], ys[-1]],
                "cols": xs,
                "rows": [list(p) for p in zip(ys, ys[1:], strict=False)],
                "own": [[list(o) for o in row] for row in own],
                "text": {k: v for k, v in text.items() if v},
            }
        )
    return out


def _owners(xs, ys, down, across):
    """칸의 한 변을 다 덮는 선이 없으면 옆 칸과 합친다. 합친 모양이 네모가 아니면 표로 보지 않는다."""
    n_rows, n_cols = len(ys) - 1, len(xs) - 1
    own = {(i, j): (i, j) for i in range(n_rows) for j in range(n_cols)}

    def find(o):
        while own[o] != o:
            o = own[o]
        return o

    for i in range(n_rows):
        for j in range(n_cols):
            if j and not any(
                abs(l[0] - xs[j]) < 4 and l[1] <= ys[i] + 5 and l[2] >= ys[i + 1] - 5 for l in down
            ):
                a, b = sorted((find((i, j)), find((i, j - 1))))
                own[b] = a
            if i and not any(
                abs(l[0] - ys[i]) < 4 and l[1] <= xs[j] + 5 and l[2] >= xs[j + 1] - 5
                for l in across
            ):
                a, b = sorted((find((i, j)), find((i - 1, j))))
                own[b] = a
    groups = {}
    for spot in own:
        groups.setdefault(find(spot), []).append(spot)
    for spots in groups.values():
        rows, cols = {i for i, _ in spots}, {j for _, j in spots}
        if len(spots) != len(rows) * len(cols):
            return None
    return [[find((i, j)) for j in range(n_cols)] for i in range(n_rows)]


def read_ruled(path):
    """{쪽: 선으로 읽은 표}"""
    return {n: ruled_tables(page) for n, page in enumerate(pymupdf.open(path), 1)}


# ---- 도구로 읽은 표와 견줘 고르기 ----


def _twins(a, b):
    return _overlap(a["bbox"], b["bbox"]) > 0.6 and _overlap(b["bbox"], a["bbox"]) > 0.6


def _boxes(table):
    """글이 든 칸 → 네모"""
    spots = {}
    for i, row in enumerate(table["own"]):
        for j, o in enumerate(row):
            spots.setdefault("%d,%d" % tuple(o), []).append((i, j))
    return {
        o: (
            table["cols"][min(j for _, j in s)],
            table["rows"][min(i for i, _ in s)][0],
            table["cols"][max(j for _, j in s) + 1],
            table["rows"][max(i for i, _ in s)][1],
        )
        for o, s in spots.items()
        if table["text"].get(o)
    }


def _same_cells(a, b):
    a, b = _boxes(a).values(), _boxes(b).values()
    return len(a) == len(b) and all(
        any(all(abs(p - q) < 6 for p, q in zip(x, y, strict=False)) for y in b) for x in a
    )


def _part_of(a, b):
    """표 a가 b 안에 있고, a의 글이 모두 b에도 한 칸씩 있는지"""
    return within(a["bbox"], b["bbox"]) and set(map(squeeze, a["text"].values())) <= set(
        map(squeeze, b["text"].values())
    )


def _cuts_text(table, lines):
    """글상자의 글을 표로 잘못 읽었는지. 글줄의 절반 넘게가 두 칸에 걸쳐 있으면 그렇게 본다."""
    boxes, inside = _boxes(table).values(), [l["bbox"] for l in lines if holds(table["bbox"], l)]
    cut = [
        b
        for b in inside
        if not any(
            x0 - 8 <= b[0] and b[2] <= x1 + 8
            for x0, y0, x1, y1 in boxes
            if y0 <= (b[1] + b[3]) / 2 <= y1
        )
    ]
    return len(cut) > len(inside) / 2


def choose_tables(read, ruled, lines):
    """한 쪽의 표를 고른다. 선으로 읽은 표 가운데 표인지 알 수 없는 작은 것은 따로 돌려준다."""
    chosen, weak = [], []
    # 표 위아래에 붙은 긴 글은 글로 돌려보낸다
    for r in [
        part
        for r in ruled
        for part in [p for p in split_boxes([r], lines) if len(p["own"]) > 1] or [r]
    ]:
        twin = next((t for t in read if _twins(t, r)), None)
        if twin and _same_cells(twin, r):
            chosen.append(twin)
        elif any(_part_of(r, t) for t in read):  # 이미 읽은 표의 한 부분
            continue
        elif len(r["own"]) > 1 and len(r["text"]) > 2:
            chosen.append(r)
        elif twin:
            chosen.append(twin)
        elif set(r["text"]) - {"0,0"}:  # 이름 칸에만 글이 있으면 이어진 줄인지 알 수 없다
            weak.append(r)
    # 선으로 읽은 표의 일부를 잘못 떼어 낸 것과 글줄을 가르는 것은 버리고, 선이 없는 표는 남긴다
    chosen += [
        t
        for t in read
        if not any(t is c or _overlap(t["bbox"], c["bbox"]) > 0.6 for c in chosen)
        and not _cuts_text(t, lines)
    ]
    return [{k: v for k, v in t.items() if k not in ("outer", "label")} for t in chosen], weak


def nest(tables, lines):
    """칸 안에 든 표를 꺼내고 바깥 표의 이름 칸을 적는다. `lift_inner`는 안쪽 선이 바깥 칸까지 나눈 것만 알아보므로 나머지를 여기서 한다."""
    tables = lift_inner(sorted(tables, key=_place), lines)
    for t in tables:
        holders = [o for o in tables if o is not t and within(t["bbox"], o["bbox"])]
        if not holders or t.get("outer"):
            continue
        outer = min(
            holders, key=lambda o: (o["bbox"][2] - o["bbox"][0]) * (o["bbox"][3] - o["bbox"][1])
        )
        x, y = (t["bbox"][0] + t["bbox"][2]) / 2, (t["bbox"][1] + t["bbox"][3]) / 2
        for key, box in _boxes(outer).items():
            if box[0] <= x < box[2] and box[1] <= y < box[3]:
                row = next(row for row in outer["own"] if list(map(int, key.split(","))) in row)
                t["outer"], t["label"] = (
                    outer["bbox"],
                    row[max(row.index(list(map(int, key.split(",")))) - 1, 0)],
                )
                inner = [
                    q["bbox"] for q in tables if q is not outer and within(q["bbox"], outer["bbox"])
                ]
                outer["text"][key] = _lines_text(
                    l
                    for l in lines
                    if _center_in(l, *box) and not any(_center_in(l, *b) for b in inner)
                )
    return tables


def _place(table):
    return table["bbox"][1], table["bbox"][0]


def _at_edge(table, page, is_furniture, last):
    """표의 아래(last)나 위에 다른 글이 없는지"""
    outside = [
        l
        for l in page["lines"]
        if not is_furniture(l, page["height"]) and not holds(table["bbox"], l)
    ]
    return not any(
        l["bbox"][1] >= table["bbox"][3] - 3 if last else l["bbox"][3] <= table["bbox"][1] + 3
        for l in outside
    )


def _continues(upper, lower):
    a, b = Table(1, 0, upper), Table(2, 0, lower)
    return abs(a.edges[-1] - b.edges[-1]) <= 8 and bool(
        _union(a.edges, b.edges) or _union(a.real_edges(-1), b.real_edges(0))
    )


def add_pieces(tables, weak, pages):
    """쪽을 넘는 표의 조각은 한 줄뿐이거나 글이 적어도 표로 본다. 바로 앞이나 다음 쪽의 표와 세로줄이 같을 때만이다."""
    is_furniture = find_furniture(pages)
    numbers = sorted(pages)
    for step in (1, -1):
        for n in numbers[::step]:
            for w in weak.get(n, []):
                near = tables.get(n - step)
                if not near or w in tables[n] or not _at_edge(w, pages[n], is_furniture, step < 0):
                    continue
                other = max(near, key=lambda t: t["bbox"][3]) if step > 0 else min(near, key=_place)
                if _at_edge(other, pages[n - step], is_furniture, step > 0) and _continues(
                    *(other, w)[::step]
                ):
                    tables[n] = [t for t in tables[n] if _overlap(t["bbox"], w["bbox"]) < 0.6] + [w]


def lh_tables(pages, read, ruled):
    """{쪽: 표}. read는 도구로 읽어 다듬은 표, ruled는 선으로 읽은 표"""
    tables, weak = {}, {}
    for n, page in pages.items():
        tables[n], weak[n] = choose_tables(read[n], ruled[n], page["lines"])
    add_pieces(tables, weak, pages)
    return {n: nest(found, pages[n]["lines"]) for n, found in tables.items()}
