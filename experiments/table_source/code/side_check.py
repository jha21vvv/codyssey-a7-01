"""가와 나의 블록을 견준다: 글이 같은지, 표마다 쪽이 있고 맞는지, 표의 자리가 같은지, 사라진 글자가 있는지.

    python experiments/table_source/code/side_check.py <가의 블록 폴더> <나의 블록 폴더> <PDF가 든 폴더>

글이 다르거나, 쪽이 없는 줄이 있거나, 청킹이 읽지 못하면 실패로 끝난다. 나머지는 수만 적는다.
표가 어느 쪽에서 더 맞는지는 여기서 말하지 않는다(그것은 `fix_score.py`가 쪽 그림에서 읽은 정답으로 잰다).
"""
import json
import sys
from collections import Counter
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from fix_score import norm  # noqa: E402
from list_tables import grams  # noqa: E402
from preprocessing.chunking import CELL  # noqa: E402
from page_parts import fixed_chunks, line_parts, pages_of, row_line, squeeze  # noqa: E402


def text_blocks(blocks):
    """글 블록에서 번호만 뺀 것. 표가 늘고 줄면 번호는 달라진다."""
    return [{k: v for k, v in b.items() if k != "block_id"} for b in blocks if b["kind"] == "text"]


def table_places(blocks):
    """표의 글 → 바로 앞 글 블록이 몇 번째인지. 같은 표가 여럿이면 차례대로."""
    places, seen = {}, 0
    for b in blocks:
        if b["kind"] == "text":
            seen += 1
        else:
            places.setdefault(norm("".join(dict.fromkeys(c for row in b["table"]["rows"] for c in row))), []).append(seen)
    return places


def rows_of(blocks):
    """남긴 표의 줄. 칸의 되풀이와 빈칸은 뺀다. 신청하는 사람이 채우는 서식은 세지 않는다."""
    return Counter(tuple(dict.fromkeys(filter(None, map(norm, row)))) for b in blocks if b["kind"] == "table" and b["keep"] for row in b["table"]["rows"])


def missing(blocks, pages):
    """PDF의 글자 가운데 그 쪽의 블록에 없는 것의 수. 여러 쪽에 걸친 블록은 걸친 쪽마다 센다."""
    count = 0
    for number, text in enumerate(pages, 1):
        have = Counter(norm("".join(b["text"] for b in blocks if b["page_start"] <= number <= b["page_end"])))
        count += sum((Counter(text) - have).values())
    return count


def off_page(blocks, pages):
    """표의 글 가운데 적힌 쪽이 틀린 것. (다른 쪽에만 있는 세 글자 조각, 모든 조각). 윗줄에서 되풀이된 칸은 세지 않는다.

    여러 쪽에 걸친 줄은 `걸친 쪽 어디엔가 있으면 맞음`이 아니라, 나뉜 글마다 제 쪽에 있는지 본다.
    """
    pages = [grams(text) for text in pages]
    everywhere, wrong, total = set().union(*pages), 0, 0
    for b in blocks:
        if b["kind"] == "table" and b["keep"]:
            above = [None] * len(b["table"]["rows"][0])
            for i, (row, page) in enumerate(zip(b["table"]["rows"], b["table"]["row_pages"])):
                old = {squeeze(c) for c, o in zip(row, above) if c == o}
                parts = [([c for c, o in zip(row, above) if c != o], page)] if not isinstance(page, list) else \
                    [([c for c in CELL.split(part) if squeeze(c) not in old], p) for part, p in line_parts(row_line(b, i), page)]
                for found, number in parts:
                    pieces = set().union(*(grams(norm(c)) for c in found))
                    total, wrong = total + len(pieces), wrong + len((pieces & everywhere) - pages[number - 1])
                above = row
    return wrong, total


def compare(one, two):
    """글이 다른지, 쪽이 없는 줄, 자리가 다른 표"""
    bad_pages = [b["block_id"] for b in two if b["kind"] == "table" and not all(p and b["page_start"] <= p <= b["page_end"] for row in b["table"]["row_pages"] for p in pages_of(row))]
    first, second = table_places(one), table_places(two)
    moved = sum(first[t] != second[t] for t in first.keys() & second.keys())
    return text_blocks(one) == text_blocks(two), bad_pages, moved


def main(first, second, source):
    sys.stdout.reconfigure(encoding="utf-8")
    failed, total, wrong = [], Counter(), Counter()
    print("| 공고 | 글 블록 | 글이 같음 | 표 가 / 나 | 쪽이 없는 표 | 자리가 다른 표 | 같은 줄 | 가에만 / 나에만 있는 줄 | PDF에서 빠진 글자 가 / 나 | 쪽이 틀린 표 글 가 / 나 |")
    print("|---|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    for file in sorted(first.glob("*.jsonl")):
        one, two = ([json.loads(line) for line in open(folder / file.name, encoding="utf-8")] for folder in (first, second))
        same, bad, moved = compare(one, two)
        chunks = [fixed_chunks(blocks) for blocks in (one, two)]
        if not same or bad or not all(chunks):
            failed.append(file.stem)
        a, b = rows_of(one), rows_of(two)
        pages = [norm(page.get_text()) for page in pymupdf.open(next(source.rglob(f"{file.stem}_*.pdf")))]
        lost, off = zip(*((missing(blocks, pages), off_page(blocks, pages)) for blocks in (one, two)))
        n = [sum(x["kind"] == "table" for x in blocks) for blocks in (one, two)]
        row = {"글": len(text_blocks(one)), "가": n[0], "나": n[1], "쪽": len(bad), "자리": moved, "같은": sum((a & b).values()), "가에만": sum((a - b).values()), "나에만": sum((b - a).values()), "빠짐가": lost[0], "빠짐나": lost[1]}
        wrong.update(dict(zip("abcd", (*off[0], *off[1]))))
        total.update(row)
        print("| {} | {글} | {} | {가} / {나} | {쪽} | {자리} | {같은} | {가에만} / {나에만} | {빠짐가} / {빠짐나} | {:.1%} / {:.1%} |".format(file.stem, "예" if same else "**아니요**", *(a / b for a, b in off), **row))
    print("| 합계 | {글} | {} | {가} / {나} | {쪽} | {자리} | {같은} | {가에만} / {나에만} | {빠짐가} / {빠짐나} | {:.1%} / {:.1%} |".format("**아니요**" if failed else "예", wrong["a"] / wrong["b"], wrong["c"] / wrong["d"], **total))
    if failed:
        raise SystemExit(f"확인하지 못한 공고: {failed}")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]))
