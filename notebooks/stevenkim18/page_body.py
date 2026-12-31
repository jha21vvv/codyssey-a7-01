"""표의 칸에 들어가지 않은 글을 본문으로 모으고, 표와 함께 읽는 순서로 놓는다 (#22).

1. sh_extract.py가 찾은 칸에 들어가지 않은 글자를 단어로 묶는다. 칸에 있는지는 표를 채울 때와
   같은 기준(글자의 가운데)으로 정하므로, 글자가 빠지거나 표와 본문에 두 번 나오지 않는다.
2. 단어와 표를 높이가 겹치는 것끼리 띠로 묶어 위에서 아래로 읽는다. 표는 쪼개지 않는다.
3. 띠 안에 세로로 빈 틈이 있으면 나눠 왼쪽부터 읽는다. 표 옆의 글이 여기에 해당한다.
4. 선 없이 그린 절차 그림은 줄 순서로 읽으면 단계와 날짜가 섞인다(45번 6쪽). 같은 자리의 틈이
   여러 띠에 걸쳐 있고 열이 3개 이상이면 열마다 위에서 아래로 읽는다.

실행: uv run python notebooks/stevenkim18/page_body.py 38 [쪽 ...]
"""

import sys
from collections import Counter
from dataclasses import dataclass

from sh_extract import Box, Table, inside, open_upright, run, squash, text_lines

GAP = 1.0  # 열 사이의 틈으로 볼 최소 너비 (글자 높이의 배수). 양쪽 맞춤한 글의 띄어쓰기보다 넓다
MIN_COLUMNS = 3  # 열마다 읽을 최소 열 수. 2열은 "이름표 + 설명"이 많아 줄마다 읽는다(49번 5쪽)
BAND_GAP = 45  # 절차 그림 하나로 볼 위아래 띠의 최대 간격 (pt)
LINE_GAP = 12  # 절차 그림의 첫 줄이나 마지막 줄로 볼 최대 간격 (pt)
ARROWS = set("▶➤➔➜⇒⇨")  # 단계 사이의 화살표. →는 "청약 → 공고문"처럼 문장에 쓰여 넣지 않는다


@dataclass
class Item:
    """단어 하나 또는 표 하나. 표는 text가 비어 있다."""

    box: Box
    text: str = ""
    height: float = 0
    table: Table | None = None


@dataclass
class Body:
    """이어서 읽는 본문 한 덩어리. 줄은 원본의 줄바꿈을 따른다."""

    bbox: Box
    text: str


def body_words(lines, tables: list[Table]) -> list[Item]:
    """어느 칸에도 들어가지 않은 글자를 단어로 묶는다. 거르는 글자는 cell_text와 같다."""
    cells = [box for t in tables for box, _ in t.cells]
    words = []
    for _, chars in lines:
        word = None
        for x, y, height, char in chars:
            if char.isspace() or any(inside(x, y, c) for c in cells):
                word = None
            elif char.isprintable():
                # 글자 높이에는 줄 간격이 섞여 있어, 위아래 줄이 겹치지 않게 가운데만 쓴다.
                box = (x - height * 0.35, y - height * 0.3, x + height * 0.35, y + height * 0.3)
                if word is None:
                    word = Item(box, char, height)
                    words.append(word)
                else:
                    word.box = union([word.box, box])
                    word.text += char
    return words


def union(boxes: list[Box]) -> Box:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def split(items: list[Item], axis: int, gap: float = 0) -> list[list[Item]]:
    """축(0은 가로, 1은 세로)에서 gap보다 넓게 비어 있는 자리마다 나눈다."""
    groups, end = [], 0.0
    for item in sorted(items, key=lambda i: i.box[axis]):
        if groups and item.box[axis] - end <= gap:
            groups[-1].append(item)
            end = max(end, item.box[axis + 2])
        else:
            groups.append([item])
            end = item.box[axis + 2]
    return groups


def columns(items: list[Item]) -> list[list[Item]]:
    """세로로 빈 틈마다 나눈다. 단계 사이의 화살표는 틈을 메우므로 빼고 나눈 뒤 제자리에 넣는다."""
    arrows = [i for i in items if i.text in ARROWS]
    rest = [i for i in items if i.text not in ARROWS]
    heights = sorted(i.height for i in rest if not i.table)
    groups = split(rest, 0, GAP * heights[len(heights) // 2] if heights else 0)
    spans = [union([i.box for i in group]) for group in groups]
    between = []
    for arrow in arrows:
        x = (arrow.box[0] + arrow.box[2]) / 2
        owner = next((g for g, s in zip(groups, spans, strict=True) if s[0] <= x < s[2]), None)
        (between if owner is None else owner).append(arrow)
    groups += split(between, 0)
    return sorted(groups, key=lambda group: min(i.box[0] + i.box[2] for i in group))


def gap_between(upper: list[Item], lower: list[Item]) -> float:
    return min(i.box[1] for i in lower) - max(i.box[3] for i in upper)


def joins(line: list[Item], diagram: list[Item], gap: float) -> bool:
    """그림 바로 위나 아래의 띠가 그림의 한 열에 들어가는지. 틈을 가로지르면 그림 밖의 글이다."""
    return (
        gap <= LINE_GAP
        and not any(item.table for item in line)
        and len(columns(diagram + line)) == len(columns(diagram))
    )


def diagram_end(bands: list[list[Item]], start: int) -> int:
    """start에서 시작하는 절차 그림의 끝(포함하지 않음). 그림이 아니면 start를 돌려준다.

    열이 적은 띠도 틈을 가로지르지 않으면 그림에 넣는다. 제목이 한 줄 더 긴 열이 있으면 첫 띠에는
    그 열만 있고(45번 6쪽 "서류심사"), 끝도 마찬가지다(42번 1쪽).
    """
    if any(item.table for item in bands[start]):
        return start
    if len(columns(bands[start])) < MIN_COLUMNS:
        end = diagram_end(bands, start + 1) if start + 1 < len(bands) else 0
        if end <= start + 1:
            return start
        diagram = [item for band in bands[start + 1 : end] for item in band]
        return end if joins(bands[start], diagram, gap_between(bands[start], diagram)) else start
    end, items = start, []
    for i in range(start, len(bands)):
        band = bands[i]
        if any(item.table for item in band):
            break
        if items and gap_between(items, band) > BAND_GAP:
            break
        items = items + band
        if len(columns(items)) < MIN_COLUMNS:
            break
        if len(columns(band)) >= MIN_COLUMNS:
            end = i + 1
    if end - start < 2:
        return start
    diagram = [item for band in bands[start:end] for item in band]
    while end < len(bands) and joins(bands[end], diagram, gap_between(diagram, bands[end])):
        diagram += bands[end]
        end += 1
    return end


def rows_of(words: list[Item]) -> list[list[Item]]:
    """cell_text와 같은 기준으로, 높이가 절반 넘게 겹치는 단어를 한 줄로 묶는다."""
    rows: list[list[Item]] = []
    for word in sorted(words, key=lambda w: w.box[1] + w.box[3]):
        middle = (word.box[1] + word.box[3]) / 2
        first = rows[-1][0] if rows else None
        if first and middle - (first.box[1] + first.box[3]) / 2 < first.height / 2:
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(row, key=lambda w: w.box[0]) for row in rows]


def body(rows: list[list[Item]]) -> Body:
    text = "\n".join(" ".join(w.text for w in row) for row in rows)
    return Body(union([w.box for row in rows for w in row]), text)


def read(items: list[Item]) -> list[Body | Table]:
    """단어와 표를 읽는 순서로 놓는다. 띠로 나누고, 나뉘지 않으면 열로 나누기를 되풀이한다."""
    out: list[Body | Table] = []
    rows: list[list[Item]] = []  # 아직 내보내지 않은 본문 줄

    def flush() -> None:
        if rows:
            out.append(body(rows))
            rows.clear()

    bands = split(items, 1)
    i = 0
    while i < len(bands):
        band, end = bands[i], diagram_end(bands, i)
        if end > i:
            flush()
            for column in columns([item for b in bands[i:end] for item in b]):
                out += read(column)
            i = end
            continue
        i += 1
        found = [item for item in band if item.table]
        if not found and len(rows_of(band)) == 1:
            rows += rows_of(band)
            continue
        flush()
        parts = columns(band)
        if len(parts) > 1:
            for part in parts:
                out += read(part)
        elif found:
            # 표와 글이 겹쳐 나눌 수 없는 곳. 시작하는 높이 순서로 놓는다.
            words = [item for item in band if not item.table]
            blocks = [(item.box[1], item.table) for item in found]
            blocks += [(row[0].box[1], body([row])) for row in rows_of(words)]
            out += [block for _, block in sorted(blocks, key=lambda b: b[0])]
        else:
            rows += rows_of(band)
    flush()
    return out


def page_content(lines, tables: list[Table]) -> list[Body | Table]:
    """한 쪽의 본문과 표를 읽는 순서로. 표 안의 표는 바깥 칸에 `[표 2]`로 있으므로 뺀다."""
    inner = {t.number for table in tables for found in table.inner.values() for t in found}
    items = [Item(t.bbox, table=t) for t in tables if t.number not in inner]
    return read(items + body_words(lines, tables))


def compare_text(lines, tables: list[Table], content: list[Body | Table]) -> tuple[str, str]:
    """PDF에서 읽은 글자와 본문 + 표의 글자를 견주어 (빠진 글자, 중복된 글자)를 돌려준다."""
    source = Counter(squash("".join(c[3] for _, chars in lines for c in chars)))
    result = Counter(squash("".join(b.text for b in content if isinstance(b, Body))))
    for table in tables:
        for box, text in table.cells:
            for inner in table.inner.get(box, []):
                text = text.replace(f"[표 {inner.number}]", "", 1)
            result.update(squash(text))
    return "".join((source - result).elements()), "".join((result - source).elements())


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("공고 번호를 넣어 주세요. 예: page_body.py 38 1 2")
    doc_id, wanted = sys.argv[1].zfill(2), {int(n) for n in sys.argv[2:]}
    tables, _ = run(doc_id)
    doc, pdf = open_upright(doc_id)
    with doc, pdf:
        for number, page in enumerate(doc, 1):
            if wanted and number not in wanted:
                continue
            print(f"\n===== {doc_id}번 {number}쪽 =====")
            for block in page_content(text_lines(page), [t for t in tables if t.page == number]):
                if isinstance(block, Body):
                    print(block.text + "\n")
                else:
                    print(f"[표 {block.number}: {len(block.rows)}행 {len(block.rows[0])}열]\n")


if __name__ == "__main__":
    main()
