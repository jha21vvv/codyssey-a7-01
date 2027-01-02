"""PDF에 있는 글이 블록에 빠짐없이 들었는지 모든 쪽에서 본다.

    python experiments/extraction/check_missing.py [블록 폴더] 번호들...

PDF의 글줄을 낱말로 나눠, 같은 쪽 블록의 글(빈칸 제거)에 들어 있는지 센다. 순서가 뒤섞인 것은 여기서 드러나지 않는다.
"""
import json
import sys
from collections import Counter
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from preprocessing.tables import read_lines, squeeze  # noqa: E402


def page_texts(blocks):
    out = {}
    for b in blocks:
        if b["kind"] == "text":
            out.setdefault(b["page_start"], []).append(b["text"])
            continue
        for row, page in zip(b["table"]["rows"], b["table"]["row_pages"]):
            out.setdefault(page, []).extend(row)
    # 쪽을 넘어 합쳐진 칸은 앞쪽 행에만 글이 있을 수 있어 앞뒤 쪽도 함께 본다
    return {p: "\x00".join(map(squeeze, t)) for p, t in out.items()}


def main():
    folder, ids = Path(sys.argv[1]), sys.argv[2:]
    meta = {m["doc_id"]: m for m in map(json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines())}
    sys.stdout.reconfigure(encoding="utf-8")
    for doc_id in ids:
        blocks = [json.loads(l) for l in open(folder / f"{doc_id}.jsonl", encoding="utf-8")]
        texts, total, missing = page_texts(blocks), 0, []
        for number, page in enumerate(pymupdf.open(ROOT / "data" / meta[doc_id]["file"]), 1):
            near = "\x00".join(texts.get(n, "") for n in (number, number - 1, number + 1))
            for line in read_lines(page):
                whole = squeeze(line["text"])
                words = [whole] if whole in near else line["text"].split()
                for w in map(squeeze, words):
                    total += len(w)
                    if w not in near:
                        missing.append((number, w))
        n = sum(len(w) for _, w in missing)
        print(f"{doc_id} 글자 {total:,} 가운데 못 찾은 것 {n} ({n / total:.2%})", dict(Counter(p for p, _ in missing).most_common(8)))
        for p, w in missing[:40]:
            print("   ", p, w[:60])


if __name__ == "__main__":
    main()
