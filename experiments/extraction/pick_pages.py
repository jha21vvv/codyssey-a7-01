"""표로 읽지 못한 표(`놓친 표`)를 찾을 쪽과 그 쪽의 블록 목록을 만든다. 규칙은 check_rules.md의 2절.

    python experiments/extraction/pick_pages.py data/processed/blocks experiments/extraction/table_checks_1.jsonl 작업폴더

쪽은 대조한 표가 놓인 쪽이다. 쪽 여섯 곳의 목록에서는 표를 하나씩 일부러 뺀다. 어느 것인지는 작업폴더/key.json에만 있다.
"""
import json
import random
import re
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
SEED, HIDDEN, LONG = 20270111, 6, 160


def describe(block, page):
    """블록 한 줄. 표는 이 쪽에 놓인 줄만 적는다."""
    if block["kind"] != "table":
        text = re.sub(r"\s+", " ", block["text"])
        return f"- 글: {text[:LONG]}{'…' if len(text) > LONG else ''}"
    table = block["table"]
    rows = [r for i, r in enumerate(table["rows"]) if i < table["n_head"] or table["row_pages"][i] == page]
    lines = [" | ".join(re.sub(r"\s+", " ", c)[:40] for c in r) for r in rows]
    more = [f"    … 모두 {len(lines)}줄"] if len(lines) > 5 else []
    return "\n".join([f"- **표** ({len(rows)}줄 {len(rows[0])}열)" + ("" if block["keep"] else " · 본문에서 뺀 것"), *("    " + line for line in lines[:4] + lines[-1:] * (len(lines) > 4)), *more])


def main():
    source, checks, work = map(Path, sys.argv[1:])
    meta = {m["doc_id"]: m for m in map(json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines())}
    checked = [c for c in map(json.loads, checks.read_text(encoding="utf-8").splitlines()) if not c["planted"]]
    pages = sorted({(c["block_id"][:2], p) for c in checked for p in c["pages"]})
    blocks = {d: [json.loads(line) for line in (source / f"{d}.jsonl").read_text(encoding="utf-8").splitlines()] for d in {d for d, _ in pages}}
    here = {(d, p): [b for b in blocks[d] if b["page_start"] <= p <= b["page_end"]] for d, p in pages}
    rng = random.Random(f"{SEED}-pages")
    # 표가 둘 이상이고 한 쪽에만 있는 표를 골라 뺀다. 그 글이 목록에 남지 않게 한다
    can_hide = [k for k in pages if sum(b["kind"] == "table" for b in here[k]) > 1 and any(b["kind"] == "table" and b["page_start"] == b["page_end"] and b["keep"] for b in here[k])]
    hidden = {k: rng.choice([b for b in here[k] if b["kind"] == "table" and b["page_start"] == b["page_end"] and b["keep"]])["block_id"] for k in rng.sample(can_hide, HIDDEN)}
    order, key = rng.sample(pages, len(pages)), []
    for number, (doc_id, page) in enumerate(order, 1):
        folder = work / "pages" / f"{number:02d}"
        folder.mkdir(parents=True)
        pymupdf.open(ROOT / "data" / meta[doc_id]["file"])[page - 1].get_pixmap(matrix=pymupdf.Matrix(1.7, 1.7)).save(folder / "page.png")
        rows = [describe(b, page) for b in here[doc_id, page] if b["block_id"] != hidden.get((doc_id, page))]
        (folder / "blocks.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
        key.append({"task": number, "doc_id": doc_id, "page": page, "hidden": hidden.get((doc_id, page))})
    (work / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print("쪽", len(order), "표를 뺀 쪽", len(hidden))


if __name__ == "__main__":
    main()
