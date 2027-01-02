"""뽑은 블록의 자동 검사. 규칙은 check_rules.md의 1절.

    python experiments/extraction/check_blocks.py data/processed/blocks 01 02 …      # 번호가 없으면 모두

떼어 둔 공고는 수만 적는다. 나머지는 살필 것의 쪽과 글을 --show로 볼 수 있다.
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(Path(__file__).parent)]
from check_missing import page_texts  # noqa: E402
from preprocessing.extract import extract_notice, read_pages  # noqa: E402
from preprocessing.tables import read_lines, squeeze  # noqa: E402

FINAL = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
HELD_OUT = {*FINAL["final"].values(), *FINAL["held_out_with_them"]}
BIG = re.compile(r"\d[\d,.]*\d")
COLUMNS = ("쪽", "블록", "표", "빈 쪽", "못 찾은 글자", "못 찾은 큰 수", "모양이 틀린 표", "잃은 큰 수", "글이 몰려 빠진 쪽")
MANY = 30          # 한 쪽에서 이만큼 빠지면 살핀다


def big_numbers(text):
    return [n for n in BIG.findall(text) if len(re.sub(r"\D", "", n)) >= 4]


def table_numbers(blocks):
    return Counter(n for b in blocks if b["kind"] == "table" for row in b["table"]["rows"] for cell in set(row) for n in big_numbers(cell))


def broken(block, n_pages):
    """줄마다 칸 수가 다르거나 쪽 번호가 이상한 표인지"""
    table = block["table"]
    pages = table["row_pages"]
    return len({len(r) for r in table["rows"]}) != 1 or len(pages) != len(table["rows"]) or pages != sorted(pages) \
        or pages[0] != block["page_start"] or not 1 <= pages[-1] <= n_pages


def crowded(blocks, found):
    """{쪽: 빠진 글자 수} 가운데 MANY 이상. 표를 이을 때 뺀, 앞쪽과 같은 머리글은 빠진 것으로 세지 않는다."""
    heads, count = {}, Counter()
    for b in blocks:
        if b["kind"] == "table":
            text = "\x00".join(squeeze(c) for row in b["table"]["rows"][:b["table"]["n_head"]] for c in row)
            for page in range(b["page_start"] + 1, b["page_end"] + 1):
                heads[page] = heads.get(page, "") + "\x00" + text
    for page, kind, word in found:
        if kind == "글자" and word not in heads.get(page, ""):
            count[page] += len(word)
    return {page: n for page, n in sorted(count.items()) if n >= MANY}


def check(blocks, path, agency):
    """(센 수, 살필 것의 목록)"""
    texts, found = page_texts(blocks), []
    total = missing = empty = numbers = 0
    document = pymupdf.open(path)
    for number, page in enumerate(document, 1):
        near = "\x00".join(texts.get(n, "") for n in (number, number - 1, number + 1))
        lines = read_lines(page)
        if len(squeeze("".join(l["text"] for l in lines))) >= 80 and not any(b["page_start"] <= number <= b["page_end"] for b in blocks):
            empty += 1
            found.append((number, "빈 쪽", ""))
        for line in lines:
            whole = squeeze(line["text"])
            for w in [whole] if whole in near else map(squeeze, line["text"].split()):
                total += len(w)
                if w not in near:
                    missing += len(w)
                    found.append((number, "글자", w))
            for n in big_numbers(line["text"]):
                if n not in near:
                    numbers += 1
                    found.append((number, "큰 수", n))
    tables = [b for b in blocks if b["kind"] == "table"]
    bad = [b for b in tables if broken(b, len(document))]
    found += [(b["page_start"], "모양", b["block_id"]) for b in bad]
    lost = 0
    if agency == "LH":
        gone = set(table_numbers(extract_notice(blocks[0]["doc_id"], path, "선을 쓰지 않음"))) - set(table_numbers(blocks))
        lost = len(gone)
        found += [(0, "잃은 큰 수", n) for n in sorted(gone)]
    return (len(document), len(blocks), sum(b["keep"] for b in tables), empty, missing / total, numbers, len(bad), lost, crowded(blocks, found)), found


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("doc_ids", nargs="*")
    parser.add_argument("--show", type=int, default=0, help="살필 것을 공고마다 몇 개까지 보일지. 떼어 둔 공고는 보이지 않는다")
    args = parser.parse_args()
    meta = {m["doc_id"]: m for m in map(json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines())}
    print("| 공고 | " + " | ".join(COLUMNS) + " |\n|---|" + "---:|" * len(COLUMNS))
    for doc_id in args.doc_ids or sorted(meta):
        path = ROOT / "data" / meta[doc_id]["file"]
        blocks = [json.loads(line) for line in (args.folder / f"{doc_id}.jsonl").read_text(encoding="utf-8").splitlines()]
        row, found = check(blocks, path, meta[doc_id]["agency"])
        name = doc_id + (" (떼어 둠)" if doc_id in HELD_OUT else "")
        print(f"| {name} | " + " | ".join(f"{v:.2%}" if isinstance(v, float) else ", ".join(f"{p}쪽 {n}자" for p, n in v.items()) if isinstance(v, dict) else str(v) for v in row) + " |", flush=True)
        if doc_id not in HELD_OUT:
            for page, kind, text in [f for f in found if f[1] != "글자" or f[0] in row[8]][:args.show]:
                print("   ", page, kind, text[:60])


if __name__ == "__main__":
    main()
