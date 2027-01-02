"""청크가 정한 대로인지, 쪽이 맞는지, 근거 인용문이 잘리지 않았는지 본다.

    python experiments/chunking/check_chunks.py data/processed/chunks/S0          # 공고 번호를 적지 않으면 폴더의 모든 공고
    python experiments/chunking/check_chunks.py data/processed/chunks/S0 08 13 25 27 45 --tokenizer tokenizer.json

S0은 길이와 겹침까지 정해진 값과 견준다. 다른 방법은 남긴 글이 빠짐없이 순서대로 들었는지, 앞에 붙인 글이 그 블록의 것인지를 본다.
쪽은 청크를 만든 코드의 계산을 쓰지 않고 PDF의 글과 바로 견준다. 토큰은 tokenizers가 깔린 환경에서만 센다.
평가용으로 떼어 둔 공고(eval/final_notices.json)는 수만 보이고 낱말은 보이지 않는다.
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from preprocessing.chunking import OVERLAP, SIZE, STRATEGIES, block_lines, head_lines, load_blocks, passage  # noqa: E402


def load(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def norm(text):
    """빈칸, 보이지 않는 문자, Markdown 표의 선을 뺀다. 인용문은 PDF에서 옮긴 것이라 표의 선이 없다."""
    text = re.sub(r"^\|(---\|)+$", "", text, flags=re.M)
    return re.sub(r"[\s\x00-\x1f\xad\u200b-\u200d|]", "", text)


def check_text(chunks, blocks):
    """글이 빠지지 않았는지, 길이와 겹침, 블록 번호. 어긋난 것의 목록을 돌려준다."""
    kept = [b for b in blocks if b["keep"]]
    texts = [c["text_raw"] for c in chunks]
    problems = []
    if texts[0] + "".join(t[OVERLAP:] for t in texts[1:]) != "\n".join(b["text"] for b in kept):
        problems.append("이으면 남긴 블록의 글과 다름")
    if any(len(t) != SIZE for t in texts[:-1]) or not OVERLAP < len(texts[-1]) <= SIZE:
        problems.append("길이가 다름")
    if any(a[-OVERLAP:] != b[:OVERLAP] for a, b in zip(texts, texts[1:])):
        problems.append("겹침이 다름")
    if len({c["chunk_id"] for c in chunks}) != len(chunks):
        problems.append("청크 번호가 겹침")
    # 블록이 놓인 자리를 따로 셈해, 그 자리와 겹치는 청크에 번호가 있는지 본다
    at, expected = 0, [[] for _ in chunks]
    for b in kept:
        for n, c in enumerate(expected):
            start = n * (SIZE - OVERLAP)
            part = b["text"][max(0, start - at):max(0, start + SIZE - at)]
            if re.search(r"[^\s|-]", part):
                c.append(b["block_id"])
        at += len(b["text"]) + 1
    problems += [f"{c['chunk_id']} 블록 번호가 다름" for c, ids in zip(chunks, expected) if c["block_ids"] != ids]
    problems += [f"{i} 어느 청크에도 없음" for i in {b["block_id"] for b in kept} - {i for c in chunks for i in c["block_ids"]}]
    return problems


def plain(text):
    """글이 빠졌는지 볼 때 쓴다. 표의 선은 잘린 자리에 따라 모양이 달라 줄표까지 뺀다."""
    return re.sub(r"[\s|-]", "", text)


def check_cover(chunks, blocks, plan):
    """S1부터의 방법. 청크를 차례로 놓으면 남긴 글이 끊긴 곳 없이 덮이는지, 블록 번호와 앞에 붙인 글이 맞는지."""
    kept = {b["block_id"]: b for b in blocks if b["keep"]}
    source, at, problems = plain("\n".join(b["text"] for b in kept.values())), 0, []
    for c in chunks:
        text = plain(c["text_raw"])
        start = source.rfind(text, 0, at + len(text))          # 앞 청크가 끝난 곳이나 그 앞에서 시작해야 한다
        if start < 0:
            problems.append(f"{c['chunk_id']} 앞 청크와 이어지지 않거나 원문과 다름")
        at = max(at, start + len(text))
        ids = [i for i in c["block_ids"] if i in kept]
        parts = [plain(kept[i]["text"]) for i in ids]
        if len(ids) != len(c["block_ids"]) or text not in "".join(parts) or any(text in "".join(p) for p in (parts[1:], parts[:-1])):
            problems.append(f"{c['chunk_id']} 블록 번호가 다름")
        groups = {kept[i]["chunk_group"] for i in ids if not kept[i]["heading"]}
        if plan.sections and len(groups) > 1:
            problems.append(f"{c['chunk_id']} 절이 섞임")
        if plan.table and sum(kept[i]["kind"] == "table" for i in ids) and any(not kept[i]["heading"] for i in ids if kept[i]["kind"] == "text"):
            problems.append(f"{c['chunk_id']} 표와 글이 섞임")
        if plan.title and not c["context"].startswith(" > ".join(c["section_path"])):
            problems.append(f"{c['chunk_id']} 절 제목이 다름")
        if plan.table and c["kind"] != "text":
            table = next(kept[i] for i in ids if kept[i]["kind"] == "table")
            head = "\n".join(table["text"].split("\n")[:head_lines(table)])
            if not (head in c["context"]) ^ (head in c["text_raw"]):
                problems.append(f"{c['chunk_id']} 표의 열 이름이 없거나 두 번 있음")
        if plan.title and not plan.table:
            first, raw = kept[ids[0]], c["text_raw"].lstrip("\n")
            head = "\n".join(first["text"].split("\n")[:head_lines(first)]) if first["kind"] == "table" else ""
            if head and not first["text"].startswith(raw[:len(head)]) and head not in c["context"]:
                problems.append(f"{c['chunk_id']} 잘린 표의 열 이름이 없음")
        if "context" in c and plan.table != "rows" and not plain(c["text_for_index"]).endswith(plain(passage(c) if plan.table else " > ".join(c["section_path"]) + c["text_raw"])):
            problems.append(f"{c['chunk_id']} 색인에 넣는 글이 다름")
        if plan.table == "rows" and any(plain(v) not in plain(c["text_for_index"]) for line in c["text_raw"].split("\n")[-1:] for v in re.split(r"(?<!\\)\|", line)):
            problems.append(f"{c['chunk_id']} 색인에 빠진 값이 있음")
    if at != len(source):
        problems.append("끝까지 덮이지 않음")
    if len({c["chunk_id"] for c in chunks}) != len(chunks):
        problems.append("청크 번호가 겹침")
    return problems


def check_pages(chunks, pdf):
    """청크의 낱말이 적힌 쪽에 있는지 PDF에서 찾는다. → (낱말 수, PDF에 없는 낱말, 다른 쪽에만 있는 낱말, 없어도 되는 쪽)"""
    total, unknown, elsewhere, spare = 0, [], [], []
    for c in chunks:
        words = [w for w in map(norm, re.split(r"[\s|]+", c["text_raw"])) if re.search(r"\w", w)]
        total += len(words)
        for w in words:
            if not any(w in pdf[p] for p in c["pages"]):
                found = [p for p in pdf if w in pdf[p]]
                (elsewhere if found else unknown).append((c["chunk_id"], c["pages"], w, found[:4]))
        for p in c["pages"]:
            others = [pdf[q] for q in c["pages"] if q != p]
            if not any(w in pdf[p] and not any(w in o for o in others) for w in words):
                spare.append((c["chunk_id"], c["pages"], p))
    return total, unknown, elsewhere, spare


def has_column_names(text, head, line, q):
    """인용문이 든 칸들의 열 이름이 청크에 온전히 있는지. 머리글은 앞쪽이 잘리고 뒤쪽 열만 남을 수 있다."""
    split = lambda s: re.split(r"(?<!\\)\|", s)[1:-1]
    left = 0
    if head in text:
        left = len(split(head))
    else:
        cut = next((i for i in range(len(head)) if text.startswith(head[i:] + "\n")), None)
        left = head[cut:].count("|") - 1 if cut is not None else 0
    cells = split(line)
    first = max((j for j in range(len(cells)) if q in norm("".join(cells[j:]))), default=0)          # 인용문이 시작하는 칸
    return first >= len(cells) - left


def check_quote(quote, page, chunks, blocks):
    """→ (판정, 표의 행에 있으면 {행이 온전함, 그 값의 열 이름이 함께 있음})"""
    q = norm(quote)
    hits = [c for c in chunks if page in c["pages"] and q in norm(c["text_raw"])]
    kept = [b for b in blocks if b["keep"]]
    if not hits and any(q in norm(c["text_raw"]) for c in chunks):
        return "청크의 쪽이 다름", None
    if not hits:
        whole = norm("".join(line + "\n" for b in kept for line, p in block_lines(b) if p == page))
        return ("잘려 나뉨" if q in whole else "블록에서 이어지지 않음"), None
    rows = [(line.strip(), next(l for l, _ in block_lines(b) if l.startswith("|")).strip())
            for b in kept if b["kind"] == "table" for line, p in block_lines(b) if p == page and q in norm(line)]
    if rows:
        return "온전함", {"행": any(line in c["text_raw"] for c in hits for line, _ in rows),
                       "열 이름": any(line in c["text_raw"] and has_column_names(text, head, line, q)
                                      for c in hits for text in (c["text_raw"], passage(c)) for line, head in rows)}
    return "온전함", None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("doc_ids", nargs="*")
    parser.add_argument("--tokenizer", help="multilingual-e5-small의 tokenizer.json")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    meta = {m["doc_id"]: m for m in load(ROOT / "data/metadata.jsonl")}
    final = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
    held = {*final["final"].values(), *final["held_out_with_them"]}
    args.doc_ids = args.doc_ids or sorted(p.stem for p in args.folder.glob("*.jsonl"))
    chunks = {d: load(args.folder / f"{d}.jsonl") for d in args.doc_ids}
    blocks = {d: load_blocks(d) for d in args.doc_ids}          # 색인에서 빼기로 한 블록은 청크에도 없다
    failed, strategy = False, args.folder.name
    for d in args.doc_ids:
        problems = check_text(chunks[d], blocks[d]) if strategy == "S0" else check_cover(chunks[d], blocks[d], STRATEGIES[strategy])
        failed |= bool(problems)
        print(f"{d} 청크 {len(chunks[d])}", dict(sorted(Counter(c["kind"] for c in chunks[d]).items())),
              "글·길이·겹침·블록 번호:" if strategy == "S0" else "글·블록 번호·앞에 붙인 글:", problems or "맞음")
        pdf = {n: norm(page.get_text()) for n, page in enumerate(pymupdf.open(ROOT / "data" / meta[d]["file"]), 1)}
        total, unknown, elsewhere, spare = check_pages(chunks[d], pdf)
        print(f"   쪽: 낱말 {total:,} 가운데 다른 쪽에만 있음 {len(elsewhere)}, PDF에서 못 찾음 {len(unknown)}, 없어도 되는 쪽 {len(spare)}")
        if d in held:
            continue
        for (w, pages), n in Counter((w, str(found)) for _, _, w, found in elsewhere).most_common():
            print(f"      다른 쪽에만 있음: {w[:30]} {pages}쪽 × {n}")
        for s in spare:
            print("      없어도 되는 쪽:", *s)

    print("\n근거 인용문 (청크에 들었는지만 본다. 점수가 아니다)")
    results, in_table, questions, named = Counter(), Counter(), {}, {}
    for item in load(ROOT / "eval/dev_questions.jsonl"):
        for e in item["evidence"]:
            verdict, row = check_quote(e["quote"], e["page"], chunks[e["doc_id"]], blocks[e["doc_id"]])
            results[verdict] += 1
            questions.setdefault(item["id"], []).append(verdict)
            if row:
                in_table["표의 행"] += 1
                in_table.update(k for k, v in row.items() if v)
                named.setdefault(item["id"], []).append(row["열 이름"])
            missing = [k for k, v in (row or {}).items() if not v]
            if verdict != "온전함" or missing:
                print("  ", item["id"], e["doc_id"], e["page"], verdict, "행이 잘림:" if "행" in missing else "열 이름 없음:" if missing else "", e["quote"])
    print("인용문", sum(results.values()), dict(results), f"| 인용문이 모두 온전한 문항 {sum(set(v) == {'온전함'} for v in questions.values())}/{len(questions)}")
    print(f"표의 행에 있는 인용문 {in_table['표의 행']}: 행 전체가 같은 청크에 {in_table['행']}, 그 값의 열 이름까지 같은 청크에 {in_table['열 이름']}")
    print(f"표의 인용문이 있는 문항 {len(named)}: 모두 행과 열 이름까지 든 문항 {sum(map(all, named.values()))}")

    if args.tokenizer:
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_file(args.tokenizer)
        tokenizer.no_truncation()
        tokenizer.no_padding()
        counts = sorted((len(tokenizer.encode("passage: " + " ".join(c["text_for_index"].split())).ids), c["chunk_id"], c["kind"]) for d in args.doc_ids for c in chunks[d])
        n = [k for k, _, _ in counts]
        print(f"\n토큰(passage: 포함) 중앙값 {n[len(n) // 2]}, 95% {n[int(len(n) * .95)]}, 최대 {n[-1]}, 450 넘음 {sum(k > 450 for k in n)}, 512 넘음 {sum(k > 512 for k in n)}")
        print("   가장 긴 것", counts[-5:])
    return failed


if __name__ == "__main__":
    sys.exit(main())
