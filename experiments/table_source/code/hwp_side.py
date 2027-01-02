"""나: LH의 표를 HWP·HWPX에서 읽고 쪽은 같은 글을 PDF에서 찾아 붙인다.

    python experiments/table_source/code/hwp_side.py <작업폴더> <PDF가 든 폴더> <블록을 둘 폴더> 09 10 …

작업폴더에 hwp_cells/{번호}.json(`hwp_cells.py`의 결과)이 있어야 한다.
글은 가(`pdf_side.py`)가 만든 것을 그대로 쓴다. 가가 표를 뺀 자리에 HWP의 표를 넣고, HWP에 없는 표는 가의 것을 둔다.
머리글 수, 값 나누기, Markdown도 가와 같은 함수로 만든다. 공고마다 센 수를 화면에 적는다.
"""
import json
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import pymupdf

import pdf_side
from list_tables import align_all, norm
from preprocessing import extract
from preprocessing.joining import Table
from page_parts import mark_line, squeeze

table_items, finish = extract._table_items, extract._finish
LONG = 100          # 이보다 긴 칸만 어디서 쪽이 바뀌는지 적는다. 짧은 칸은 글자가 많은 쪽 하나로 적는다
FEW = 6             # 한 쪽에 이만큼은 맞아야 그 쪽에 놓인 글로 본다


def match(data, path):
    """HWP의 (표, 칸)마다 [글자, PDF의 쪽, 낱말의 네모]. 짝이 없는 글자는 쪽이 None이다. 문단 사이에는 줄바꿈을 둔다."""
    a, owner, cells = "", [], {}
    for text, table, cell in data["pieces"]:
        if table is not None:
            chars = cells.setdefault((table, cell), [])
            chars += [["\n", None, None]] if chars else []
        for c in text:
            here = [c, None, None]
            if table is not None:
                chars.append(here)
            for n in norm(c):
                a += n
                owner.append((table, here))
    spans, start = [], 0
    for i in range(1, len(owner) + 1):
        if i == len(owner) or owner[i][0] != owner[start][0]:
            spans += [(start, i)] if owner[start][0] is not None else []
            start = i
    b, places = "", []
    for number, page in enumerate(pymupdf.open(path), 1):
        for word in page.get_text("words"):
            text = norm(word[4])
            b += text
            places += [(number, word[:4])] * len(text)
    for (_, here), j in zip(owner, align_all(a, b, spans)):
        if j >= 0:
            here[1:] = places[j]
    return cells


def _region(regions, page, box):
    """낱말이 든 가의 표 번호. 안쪽 표가 있으면 안쪽 표다."""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    inside = [((b[2] - b[0]) * (b[3] - b[1]), n) for n, p, b in regions if p == page and b[0] - 2 <= x <= b[2] + 2 and b[1] - 2 <= y <= b[3] + 2]
    return min(inside)[1] if inside else None


def _text(chars):
    return "".join(c for c, *_ in chars).strip()


def by_page(chars):
    """긴 칸의 글을 쪽마다 나눈다. {쪽: 글자}. 우연히 다른 쪽에 맞은 짧은 글은 세지 않고, 쪽 사이의 기호는 줄이나 낱말의 경계에서 나눈다."""
    count = Counter(c[1] for c in chars if c[1])
    if not count or len(chars) <= LONG:
        return {}
    best = max(count, key=count.get)
    last = first = best
    while count[first - 1] >= FEW:
        first -= 1
    while count[last + 1] >= FEW:
        last += 1
    found, start = {}, 0
    for page in range(first, last):
        # 앞에 남는 다음 쪽 글자와 뒤로 넘어가는 이 쪽 글자가 가장 적은 자리
        wrong = best_wrong = sum(1 for c in chars[start:] if c[1] and c[1] <= page)
        cut = start
        for i in range(start, len(chars)):
            if chars[i][1]:
                wrong += -1 if chars[i][1] <= page else 1
                if wrong < best_wrong:
                    best_wrong, cut = wrong, i + 1
        tail = next((i for i in range(cut, len(chars)) if chars[i][1]), len(chars))
        gap = "".join(c[0] for c in chars[cut:tail])
        for mark in "\n ":
            if mark in gap:
                cut += gap.rindex(mark)
                break
        found[page], start = chars[start:cut], cut
    return {**found, last: chars[start:]}


def make_table(number, rows, cells, home, where):
    """HWP의 표 하나를 가와 같은 Table로 만든다. 줄마다 그 줄에만 있는 칸의 글자가 가장 많이 놓인 쪽을 붙인다.

    긴 칸이 여러 쪽에 걸쳐도 줄을 나누지 않는다(D-015). 그 줄의 쪽은 시작하는 쪽이고, 걸친 쪽은 table.spans에 {줄: (걸친 쪽, 칸의 쪽, 긴 칸의 쪽마다 글자 수)}로 둔다.
    """
    chars = {o: cells.get(o, []) for row in rows for o in row}
    text = {o: _text(c) for o, c in chars.items()}
    # 긴 칸 하나를 함께 쓰는 이웃한 줄의 글이 모두 같으면 한 줄이다(쪽마다 이름을 다시 적은 표)
    same = lambda a, b: any(len(chars[o]) > LONG for o in set(a) & set(b)) and [norm(text[o]) for o in a] == [norm(text[o]) for o in b]
    rows = [row for i, row in enumerate(rows) if not (i and same(row, rows[i - 1]))]
    times = Counter(o for row in rows for o in set(row))
    pages, spans = [], {}
    for i, row in enumerate(rows):
        for wanted in ({o for o in row if times[o] == 1}, set(row)):
            count = Counter(c[1] for o in wanted for c in chars[o] if c[1])
            if count:
                break
        parts = {o: by_page(chars[o]) for o in set(row) if times[o] == 1}
        parts = {o: part for o, part in parts.items() if part}
        covered = sorted({page for part in parts.values() for page in part})
        if len(covered) < 2:
            pages.append(count.most_common(1)[0][0] if count else pages[-1] if pages else None)
            continue
        pages.append(covered[0])
        most = {o: Counter(c[1] for c in chars[o] if c[1]).most_common(1) for o in row}
        spans[i] = (covered, {squeeze(text[o]): m[0][0] for o, m in most.items() if m},
                    {squeeze(text[o]): [(len(squeeze(_text(part[page]))), page) for page in sorted(part)] for o, part in parts.items()})
    pages = [p or next(q for q in pages if q) for p in pages]
    first = {}
    own = [[list(first.setdefault(o, (i, j))) for j, o in enumerate(row)] for i, row in enumerate(rows)]
    placed = [c[2] for o, part in chars.items() for c, n in zip(part, where.get(o, [])) if c[1] == pages[0] and n == home]
    box = [min((b[0] for b in placed), default=0), min((b[1] for b in placed), default=0) - 2, 0, 0]
    table = Table(pages[0], 1000 + number, {"cols": list(range(len(rows[0]) + 1)), "bbox": box, "own": own,
                                            "text": {"%d,%d" % spot: text[o] for o, spot in first.items() if text.get(o)}})
    table.parts = [(p, box) for p in sorted({*pages, *(p for covered, *_ in spans.values() for p in covered)})]
    table.rows = [(p, row) for p, (_, row) in zip(pages, table.rows)]
    table.keys = {o: (pages[0], 1000 + number, *spot) for o, spot in first.items()}
    table.spans = spans
    return table


def hwp_items(table):
    """HWP의 표 → 항목. 여러 쪽에 걸친 줄에는 어디서부터 몇 쪽인지 적는다."""
    pages, table.rows = [p for p, _ in table.rows], [(i, row) for i, (_, row) in enumerate(table.rows)]          # 줄이 나뉘어도 어느 줄인지 알게
    items = table_items([table], keep_names=True)[0]
    for item in items:
        made = item["table"]
        lines = item["text"].split("\n")[-len(made["rows"]) + made["n_head"]:]
        numbers, made["row_pages"] = made["row_pages"], [pages[i] for i in made["row_pages"]]
        for at, i in enumerate(numbers[made["n_head"]:]):
            if i in table.spans:
                covered, page_of, parts_of = table.spans[i]
                marks = mark_line(lines[at], page_of, parts_of, covered)
                made["row_pages"][made["n_head"] + at] = marks if len(marks) > 1 else marks[0][1]
    return items


def join_tables(rows, data, cells):
    """쪽마다 따로 만든 표를 잇는다. {뒤의 표: 앞의 표}를 돌려주고 rows를 고친다.

    사이에 글이 없고, 다음 쪽에서 시작하고, 첫 줄(머리글)이 같을 때만 잇는다. 되풀이된 머리글은 빼고, 뒤의 표 맨 앞의 빈 이름은 앞의 표 마지막 줄에서 채운다.
    """
    joined, last = {}, None
    text = lambda o: norm(_text(cells.get(o, [])))
    where = {n: [c[1] for row in grid for o in row for c in cells.get(o, []) if c[1]] for n, grid in rows.items()}
    first_piece = {}
    for k, (_, table, _) in enumerate(data["pieces"]):
        first_piece.setdefault(table, k)
    outside = [k for k, (piece, table, _) in enumerate(data["pieces"]) if table is None and norm(piece)]
    for n in sorted(rows):
        if data["tables"][n]["parent"]:
            continue
        a, last = last, n
        if a is None or not where[a] or not where[n] or any(first_piece.get(a, 0) < k < first_piece.get(n, 0) for k in outside):
            continue
        root = joined.get(a, a)
        upper, lower = rows[root], rows[n]
        same = 0
        while same < min(len(upper), len(lower)) and [text(o) for o in upper[same]] == [text(o) for o in lower[same]] and len({text(o) for o in lower[same]} - {""}) > 1:
            same += 1
        if not same or same == len(lower) or min(where[n]) != max(where[a]) + 1:
            continue
        names = upper[-1]
        for row in lower[same:]:
            if text(row[0]):
                break
            for j, o in enumerate(row):
                if text(o):
                    break
                row[j] = names[j]
        upper += lower[same:]
        joined[n] = root
    return joined


def place_tables(items, own_tables, data, cells, report):
    """가의 표 항목을 HWP의 표로 바꾼 항목 목록"""
    regions = [(n, p, b) for n, (table, _) in enumerate(own_tables) for p, b in table.parts]
    page_text = {}
    for i in items:
        if i["kind"] == "text":
            page_text[i["page"]] = page_text.get(i["page"], "") + norm(i["text"])
    where = {o: [_region(regions, p, b) if p else None for _, p, b in chars] for o, chars in cells.items()}
    rows, homes = {}, {}
    for number, t in enumerate(data["tables"]):
        grid = [[(number, o if o >= 0 else f"{i},{j}") for j, o in enumerate(row)] for i, row in enumerate(t["owners"])]
        if grid and not any(c[1] for o in {o for row in grid for o in row} for c in cells.get(o, [])):
            report["쪽을 못 찾은 표"] += 1
            continue
        times = Counter(o for row in grid for o in set(row))

        def left_as_text(row):
            """가에서 글로 남은 줄인가. 넣으면 같은 글이 표와 글에 두 번 나온다."""
            mine = [o for o in dict.fromkeys(row) if times[o] == 1 and cells.get(o)]
            spots = [(c[1], n) for o in mine for c, n in zip(cells[o], where[o]) if c[1]]
            text = "".join(page_text.get(p, "") for p in sorted({p for p, _ in spots}))
            return bool(spots) and sum(n is None for _, n in spots) > len(spots) / 2 and all(norm(_text(cells[o])) in text for o in mine)
        kept = [row for row in grid if not left_as_text(row)]
        if len({tuple(norm(_text(cells.get(o, []))) for o in row) for row in kept}) < min(2, len(grid)):          # 제목 줄만 남아도 표가 아니다
            report["가에서 글로 남은 표"] += 1
            continue
        report["가에서 글로 남아 뺀 줄"] += len(grid) - len(kept)
        if kept:
            rows[number] = kept
            homes[number] = Counter(n for o in {o for row in kept for o in row} for n in where.get(o, []) if n is not None)
    joined = join_tables(rows, data, cells)
    report["앞의 표에 이은 표"] += len(joined)
    made, new, replaced = {}, [], set()
    for number in rows:
        best = homes[number].most_common(1)[0][0] if homes[number] else None
        if number in joined:
            replaced.add(best)
            continue
        table = made[number] = make_table(number, rows[number], cells, best, where)
        parent = data["tables"][number]["parent"]
        if parent and parent[0] in rows:                  # 안쪽 표에는 가처럼 바깥 칸의 이름을 붙인다
            outer = made[joined.get(parent[0], parent[0])]
            row = next((row for row in rows[parent[0]] if tuple(parent) in row), [])
            at = row.index(tuple(parent)) if row else 0
            if at and row[at - 1] in outer.keys:
                table.outer = outer, outer.keys[row[at - 1]]
        drop = {"drop": own_tables[best][1]["drop"]} if best is not None and "drop" in own_tables[best][1] else {}
        found = hwp_items(table)                          # 제목 줄만 남으면 표가 아니다. 그때는 가의 표를 둔다
        replaced |= {best} if found else set()
        new += [{**item, **drop} for item in found]
    replaced -= {None}
    report["넣은 HWP의 표"] += len(new)
    report["그대로 둔 가의 표"] += len(own_tables) - len(replaced)
    dropped = [own_tables[n][1] for n in replaced]
    items = sorted([i for i in items if not any(i is r for r in dropped)] + new, key=lambda i: (i["page"], i["y"], i["x"]))
    path = []
    for i in items:                       # 표는 바로 앞 문단의 절에 든다
        path = i.get("section_path", path) if i["kind"] == "text" else path
        if i["kind"] == "table":
            i["section_path"] = path
    return items


def build(doc_id, path, data):
    own_tables, report, cells = [], Counter(), match(data, path)

    def keep_tables(tables, keep_names):
        found = [(t, table_items([t], keep_names)) for t in tables]
        own_tables.extend((t, items[0]) for t, (items, _) in found if items)
        regions = {}
        for t, _ in own_tables:
            for page, box in t.parts:
                regions.setdefault(page, []).append(box)
        return [item for _, item in own_tables], regions

    def put_tables(doc_id, items, drops):
        with patch.object(extract, "_table_items", table_items):
            return finish(doc_id, place_tables(items, own_tables, data, cells, report), drops)
    with patch.object(extract, "_table_items", keep_tables), patch.object(extract, "_finish", put_tables):
        return pdf_side.build(doc_id, path), report


def main():
    work, source, out = map(Path, sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    for doc_id in sys.argv[4:]:
        data = json.loads((work / "hwp_cells" / f"{doc_id}.json").read_text(encoding="utf-8"))
        blocks, report = build(doc_id, next(source.rglob(f"{doc_id}_*.pdf")), data)
        with open(out / f"{doc_id}.jsonl", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(b, ensure_ascii=False) + "\n" for b in blocks)
        print(doc_id, len(blocks), dict(report), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
