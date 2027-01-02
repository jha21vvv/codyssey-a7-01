"""여러 쪽에 걸친 표의 줄: 어디서부터 몇 쪽인지 적고, 청크가 실제로 걸친 쪽만 받게 한다 (D-015).

`row_pages`의 값은 쪽 하나(정수)이거나, 줄이 여러 쪽에 걸치면 [[Markdown 줄 안의 자리, 쪽], …]이다.
`preprocessing.chunking`은 이미 끝낸 실험의 코드라 고치지 않고 여기서 감싼다. 감싸지 않고 쓰면 오류로 멈춘다(쪽을 틀리게 적지 않는다).
가의 블록은 줄마다 쪽이 하나라 감싸도 청크가 같다. 그래서 가와 나 모두 여기의 fixed_chunks를 쓴다.
"""
import re
from unittest.mock import patch

from preprocessing import chunking

plain_lines, plain_chunks = chunking.block_lines, chunking.fixed_chunks


def pages_of(page):
    """줄에 적힌 쪽 모두"""
    return [page] if not isinstance(page, list) else sorted({p for _, p in page})


def line_parts(line, page):
    """Markdown의 한 줄 → (글, 쪽)들. 모두 이으면 line과 같다."""
    if not isinstance(page, list):
        return [(line, page)]
    ends = [start for start, _ in page[1:]] + [len(line)]
    return [(line[start:end], p) for (start, p), end in zip(page, ends)]


def row_line(block, i):
    """표의 i번째 줄(머리글 아래)을 적은 Markdown 줄. 글의 머리글은 늘 한 줄로 모여 있어 줄 번호가 다르다."""
    return block["text"].split("\n")[chunking.head_lines(block) + i - block["table"]["n_head"]]


def mark_line(line, page_of, parts_of, pages):
    """줄의 칸마다 쪽을 찾아 [[자리, 쪽], …]으로 적는다.

    page_of: {칸의 글: 쪽}, parts_of: {칸의 글: [(글자 수, 쪽), …]}. 글은 빈칸을 뺀 것이고 글자도 빈칸을 빼고 센다.
    쪽을 모르거나 이 줄이 걸친 쪽(pages)에 없으면 줄이 시작하는 쪽으로 적는다(위에서 되풀이한 이름이 그렇다).
    """
    marks = [[0, None]]
    for start, _, text in chunking.cells(line, chunking.Line(0, len(line), None, None, "row")):
        key = squeeze(text)
        first = line.index(text, start) if text else start
        places = [first + m.start() for m in re.finditer(r"\\\||\S", text)]          # `\|`는 원문의 글자 하나다
        found, at = parts_of.get(key), 0
        if not found:
            page = page_of.get(key)
            found = [(len(places), page if page in pages else pages[0])] if places else []
        for count, page in found:
            if marks[-1][1] != page:
                marks.append([places[at] if at else start, page])
            at += count
    marks = marks[1:]
    marks[0][0] = 0
    return marks


def squeeze(text):
    return re.sub(r"\s", "", text.replace("\\|", "|"))


def block_lines(block):
    """`chunking.block_lines`와 같다. 다만 여러 쪽에 걸친 줄은 쪽마다 나눠 돌려준다."""
    if block["kind"] == "text":
        return plain_lines(block)
    table, n_head = block["table"], chunking.head_lines(block)
    lines = plain_lines({**block, "table": {**table, "row_pages": [pages_of(p)[0] for p in table["row_pages"]]}})
    body = table["row_pages"][table["n_head"]:]
    return lines[:n_head] + [part for (line, _), page in zip(lines[n_head:], body, strict=True) for part in line_parts(line, page)]


def fixed_chunks(blocks, **options):
    with patch.object(chunking, "block_lines", block_lines):
        return plain_chunks(blocks, **options)
