"""여러 쪽에 이어진 표를 잇는다. 규칙과 채점은 experiments/pdf_tables/README.md의 `여러 쪽에 이어진 표`에 있다.

이어진 표로 보는 조건
1. 앞쪽 표 아래와 다음 쪽 표 위에 글이 없다(되풀이되는 머리말·꼬리말은 뺀다)
2. 너비가 같다
3. 세로줄이 같거나 한쪽이 다른 쪽에 들어 있다. 또는 머리글이 되풀이된다
"""

import re

from .tables import squeeze, within

TOLERANCE = 4
NUMBER = re.compile(r"^[\d,.%()+-]+\D{0,2}$")
PAGE_NUMBER = re.compile(r"[-–‐|│]*\d{1,3}[-–‐|│]*")
ITEM = re.compile(r"\s*([•·‧∙◦○●■□▪◈◎※☞☎✓*→➡ㅇㆍ-]|[①-⑳]|\(?\d{1,2}[.)]|[가-하][.)])")


def find_furniture(pages):
    """머리말·꼬리말인지 알려 주는 함수를 돌려준다. 숫자를 뺀 글이 같은 높이에서 세 쪽 이상 되풀이되거나 쪽 번호만 있는 줄이다."""
    seen = {}

    def key(line):
        return re.sub(r"\d", "", squeeze(line["text"]))

    for number, page in pages.items():
        for line in page["lines"]:
            seen.setdefault((key(line), round(line["bbox"][1] / 6)), set()).add(number)

    def is_furniture(line, height):
        top, bottom = line["bbox"][1], line["bbox"][3]
        if not (top < height * 0.12 or bottom > height * 0.9):
            return False
        if PAGE_NUMBER.fullmatch(squeeze(line["text"])) and (
            top < height * 0.09 or bottom > height * 0.9
        ):
            return True  # 조금 아래에 있는 숫자는 절 번호일 수 있다
        return any(len(seen.get((key(line), round(top / 6) + d), ())) >= 3 for d in (-1, 0, 1))

    return is_furniture


class Table:
    """한 쪽 이상에 걸친 표. 칸은 (쪽, 표 번호, 행, 열)로 가리키고, 쪽을 넘어 합친 칸은 alias로 잇는다."""

    def __init__(self, page, index, raw):
        x0 = raw["cols"][0]
        self.edges = [round(x - x0, 1) for x in raw["cols"]]
        self.parts = [(page, raw["bbox"])]
        self.alias, self.outer = {}, None
        self.text = {(page, index, *map(int, k.split(","))): v for k, v in raw["text"].items()}
        self.rows = [(page, [(page, index, *o) for o in row]) for row in raw["own"]]

    @property
    def pages(self):
        return [p for p, _ in self.parts]

    def owner(self, i, j):
        cell = self.rows[i][1][j]
        while cell in self.alias:
            cell = self.alias[cell]
        return cell

    def label(self):
        """바깥 표의 칸 안에 든 표면 그 줄의 이름(바깥 표의 왼쪽 칸)"""
        if not self.outer:
            return ""
        table, cell = self.outer
        while cell in table.alias:
            cell = table.alias[cell]
        return re.sub(r"\s+", " ", table.text.get(cell, "")).strip()

    def at(self, i, j):
        return self.text.get(self.owner(i, j), "")

    def row(self, i):
        return [self.at(i, j) for j in range(len(self.edges) - 1)]

    def grid(self):
        """병합된 칸을 채운 표. 옆으로 합친 긴 글은 한 번만 적는다."""
        out = []
        for i in range(len(self.rows)):
            owners = [self.owner(i, j) for j in range(len(self.edges) - 1)]
            out.append(
                [
                    ""
                    if j and o == owners[j - 1] and len(self.text.get(o, "")) > 30
                    else self.text.get(o, "")
                    for j, o in enumerate(owners)
                ]
            )
        return out

    def filled_ratio(self, j, skip_head, boundary):
        """그 열의 칸 가운데 글이 있는 비율. 머리글과 쪽 경계에 닿은 칸은 뺀다."""
        cells = {self.owner(i, j) for i in range(skip_head, len(self.rows))} - {
            self.owner(boundary, j)
        }
        return sum(bool(self.text.get(c)) for c in cells) / len(cells) if cells else 1

    def real_edges(self, i):
        """그 행에서 실제로 칸이 나뉘는 세로줄. 다른 행의 안쪽 표가 만든 줄은 빠진다."""
        row = self.rows[i][1]
        return (
            [0.0]
            + [self.edges[j] for j in range(1, len(row)) if row[j] != row[j - 1]]
            + [self.edges[-1]]
        )

    def spread(self, edges):
        """세로줄을 edges로 늘린다. 새로 생긴 칸은 원래 칸을 가리킨다."""
        if edges == self.edges:
            return
        source = [
            max(q for q in range(len(self.edges) - 1) if self.edges[q] <= (a + b) / 2)
            for a, b in zip(edges, edges[1:], strict=False)
        ]
        self.rows = [(p, [row[q] for q in source]) for p, row in self.rows]
        self.edges = edges


def _heads(row):
    out = []
    for text in map(squeeze, row):
        if text and (not out or out[-1] != text):
            out.append(text)
    return out


def _repeated_head(a, b):
    """b의 첫머리에 a의 머리글이 몇 행 되풀이되는지"""
    k = 0
    while (
        k < min(len(a.rows), len(b.rows), 4)
        and len(_heads(a.row(k))) > 1
        and _heads(a.row(k)) == _heads(b.row(k))
    ):
        k += 1
    return k


def _union(a, b):
    """한쪽의 세로줄이 다른 쪽에 모두 들어 있으면 더 촘촘한 쪽을 돌려준다."""
    if abs(a[-1] - b[-1]) > TOLERANCE * 2:
        return None
    short, long = sorted((a, b), key=len)
    inside = all(any(abs(x - y) <= TOLERANCE for y in long) for x in short[1:-1])
    return long if len(short) > 2 and inside else None


def try_join(a, b, by_item=False):
    """b가 a에 이어진 표면 a에 붙이고 True를 돌려준다.

    by_item(LH 공고, D-017): 앞쪽 마지막 줄과 다음 쪽 첫 줄이 저마다 항목으로 시작하면 한 줄이 나뉜 것이 아니라 다른 줄로 본다.
    """
    k = _repeated_head(a, b)
    edges = _union(a.edges, b.edges)
    if edges is None:
        same_width = abs(a.edges[-1] - b.edges[-1]) <= TOLERANCE * 2
        if (
            len(b.rows) == k
            or not same_width
            or not (k or _union(a.real_edges(-1), b.real_edges(0)))
        ):
            return False
        edges = sorted(
            {*a.edges, *(x for x in b.edges if all(abs(x - y) > TOLERANCE for y in a.edges))}
        )
    a.spread(edges)
    b.spread(edges)
    if len(b.rows) == k:
        return False
    n = len(edges) - 1
    filled = [min(a.filled_ratio(j, 1, -1), b.filled_ratio(j, k, k)) for j in range(n)]
    last = len(a.rows) - 1
    a.alias.update(b.alias)
    a.text.update(b.text)
    a.rows += b.rows[k:]
    a.parts += b.parts
    upper = [a.at(last, j) for j in range(n)]
    lower = [a.at(last + 1, j) for j in range(n)]
    lead = next((j for j in range(n) if lower[j]), n)
    # 다음 쪽 첫 행의 빈 칸은 앞쪽 마지막 칸이 이어진 것이다.
    # 왼쪽 이름 칸은 늘, 다른 칸은 평소에 글이 차 있는 열일 때만 그렇게 본다.
    same = [j for j in range(n) if not lower[j] and upper[j] and (j < lead or filled[j] >= 0.8)]
    same += [
        j
        for j in range(n)
        if lower[j] and not upper[j] and (j == 0 or not any(upper[:j]) or filled[j] >= 0.8)
    ]
    # 이름 칸의 글이 두 쪽으로 쪼개진 경우: 괄호가 닫히지 않았거나, 그 오른쪽 칸이 이어진 칸이다.
    if lead < n and upper[lead] and not NUMBER.match(squeeze(lower[lead])):
        open_bracket = upper[lead].count("(") > upper[lead].count(")")
        if open_bracket or any(j > lead and not lower[j] for j in same):
            same.append(lead)
    if (
        by_item
        and not any(s.count("(") > s.count(")") for s in upper)
        and len({s for s in lower if s}) > 1
        and any(ITEM.match(x) and ITEM.match(y) for x, y in zip(upper, lower, strict=False))
    ):
        # 이름은 저마다 다른 이름이고, 한 줄짜리 빈칸은 앞쪽 값이 이어진 것이 아니다
        below = {a.owner(last + 2, j) for j in range(n)} if last + 2 < len(a.rows) else set()
        same = [
            j
            for j in same
            if not (
                upper[j]
                and lower[j]
                or j > lead
                and not lower[j]
                and a.owner(last + 1, j) not in below
            )
        ]
    for j in same:
        top, bottom = a.owner(last, j), a.owner(last + 1, j)
        if top != bottom:
            a.text[top] = "\n".join(x for x in (a.text.get(top, ""), a.text.get(bottom, "")) if x)
            a.alias[bottom] = top
    if by_item:
        _join_split_names(a, last)
    return True


def _join_split_names(a, last):
    """이름이 `재산`과 `소득`으로 두 쪽에 나뉜 것을 잇는다. 같은 열의 다른 이름이 둘 넘게 그 끝말로 끝나는데 앞쪽 이름에만 없을 때다."""
    for j in range(len(a.edges) - 1):
        top, bottom = a.owner(last, j), a.owner(last + 1, j)
        name, end = (re.sub(r"\s", "", a.text.get(c, "")) for c in (top, bottom))
        others = {re.sub(r"\s", "", a.at(i, j)) for i in range(len(a.rows))} - {name, end}
        if (
            top != bottom
            and name
            and 1 < len(end) < 7
            and not name.endswith(end)
            and sum(o.endswith(end) for o in others) > 1
        ):
            a.text[top] += "\n" + a.text[bottom]
            a.alias[bottom] = top


def holds(bbox, line):
    """글줄의 가운데가 네모 안에 있는지"""
    x, y = (line["bbox"][0] + line["bbox"][2]) / 2, (line["bbox"][1] + line["bbox"][3]) / 2
    return bbox[0] - 2 <= x <= bbox[2] + 2 and bbox[1] - 2 <= y <= bbox[3] + 2


def join_pages(pages, by_item=False):
    """{쪽: read_page의 결과(글상자를 나눈 것)} → (이은 표 목록, 이어졌다고 본 앞쪽 번호). by_item은 try_join에 넘긴다."""
    is_furniture = find_furniture(pages)
    out, joined, open_table = [], [], None
    for number in sorted(pages):
        page = pages[number]
        tables = page["tables"]
        inner = [
            t for t in tables if any(o is not t and within(t["bbox"], o["bbox"]) for o in tables)
        ]
        tables = [t for t in tables if t not in inner]  # 칸 안에 든 표는 따로 둔다
        free = [
            l
            for l in page["lines"]
            if not is_furniture(l, page["height"]) and not any(holds(t["bbox"], l) for t in tables)
        ]
        current = [Table(number, i, t) for i, t in enumerate(tables)]
        for i in range(
            len(current) - 2, -1, -1
        ):  # 머리글 한 줄만 따로 떨어진 표는 바로 아래 표에 붙인다
            gap = (tables[i]["bbox"][3], tables[i + 1]["bbox"][1])
            if (
                len(current[i].rows) == 1
                and gap[1] - gap[0] < 20
                and not any(gap[0] < l["bbox"][3] and l["bbox"][1] < gap[1] for l in free)
                and sum(map(bool, current[i].row(0))) > 2
                and try_join(current[i], current[i + 1], by_item)
            ):
                current[i + 1] = current[i]
        above = tables and any(l["bbox"][3] <= tables[0]["bbox"][1] + 3 for l in free)
        if (
            tables
            and open_table is not None
            and not above
            and try_join(open_table, current[0], by_item)
        ):
            joined.append(number - 1)
            current = [open_table if t is current[0] else t for t in current]
        out += [t for t in dict.fromkeys(current) if t is not open_table]
        for i, raw in enumerate(inner):
            out.append(Table(number, len(tables) + i, raw))
            k = next((k for k, t in enumerate(tables) if t["bbox"] == raw.get("outer")), None)
            if k is not None:
                out[-1].outer = current[k], (number, k, *raw["label"])
        below = tables and any(l["bbox"][1] >= tables[-1]["bbox"][3] - 3 for l in free)
        open_table = current[-1] if tables and not below else None
    return out, joined
