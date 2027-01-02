"""HWP의 표가 PDF의 몇 쪽에 있는지 찾아 표 목록(tables.jsonl)을 만든다. 규칙은 ../rules.md의 1절.

인자: 작업폴더 [나올 폴더]. 작업폴더에 hwp/{번호}.json(hwp_linear.py의 결과)과 pdf/{번호}.pdf가 있어야 한다.
extra.json이 있으면 PDF에서만 찾은 표(쪽 그림으로 확인한 것)를 함께 넣는다.

쪽 찾기: 두 문서에 한 번씩만 나오는 긴 글 조각을 먼저 맞추고, 그 사이를 점점 짧은 조각으로 맞춘다. 글자마다 PDF의 쪽을 얻는다.
PDF는 쪽마다 표 안의 표를 본문 뒤에 적어 차례가 어긋난다. 그래서 글이 통째로 같은 표를 먼저 맞추고, 남은 글끼리 되풀이해 맞춘다.
"""
import json
import re
import sys
import unicodedata
from bisect import bisect_left
from collections import Counter
from pathlib import Path

import pymupdf

SAME = 0.8


def norm(text):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", unicodedata.normalize("NFKC", text or ""))


SHORTER = {24: 12, 12: 6, 6: 3}


def whole_tables(a, b, spans):
    """글이 통째로 PDF에 있는 표의 짝. 같은 글이 여러 번 나오면 나온 수가 같을 때만 차례대로 짝짓는다."""
    pair, same = [-1] * len(a), {}
    for start, end in spans:
        if end - start >= 12:
            same.setdefault(a[start:end], []).append(start)
    for text, starts in sorted(same.items(), key=lambda x: -len(x[0])):
        places, at = [], b.find(text)
        while at >= 0:
            places.append(at)
            at = b.find(text, at + 1)
        if len(places) == len(starts):
            for i, j in zip(starts, places):
                for d in range(len(text)):
                    pair[i + d] = j + d
    return pair


def align_all(a, b, spans, rounds=6):
    """통째로 같은 표를 먼저 맞추고 남은 글끼리 되풀이해 맞춘다. 되풀이할 때는 우연히 맞지 않게 여섯 글자 이상만 본다."""
    pair = whole_tables(a, b, spans)
    for n in range(rounds + 1):
        left = [i for i, j in enumerate(pair) if j < 0]
        taken = set(pair)
        right = [j for j in range(len(b)) if j not in taken]
        more = align("".join(a[i] for i in left), "".join(b[j] for j in right), 3 if n == 0 else 6)
        if not any(j >= 0 for j in more):
            break
        for i, j in zip(left, more):
            if j >= 0:
                pair[i] = right[j]
    return pair


def align(a, b, shortest):
    """a의 글자마다 짝이 되는 b의 자리(없으면 -1)"""
    pair = [-1] * len(a)

    def once(text, lo, hi, k):
        seen = {}
        for i in range(lo, hi - k + 1):
            piece = text[i:i + k]
            seen[piece] = -1 if piece in seen else i
        return seen

    stack = [(0, len(a), 0, len(b), 24)]
    while stack:
        alo, ahi, blo, bhi, k = stack.pop()
        while alo < ahi and blo < bhi and a[alo] == b[blo]:
            pair[alo] = blo
            alo, blo = alo + 1, blo + 1
        while alo < ahi and blo < bhi and a[ahi - 1] == b[bhi - 1]:
            ahi, bhi = ahi - 1, bhi - 1
            pair[ahi] = bhi
        if alo >= ahi or blo >= bhi:
            continue
        right = once(b, blo, bhi, k)
        hits = [(i, right[p]) for p, i in once(a, alo, ahi, k).items() if i >= 0 and right.get(p, -1) >= 0]
        hits.sort()
        # 차례가 어긋나지 않는 가장 긴 짝(최장 증가 부분열)
        tails, at, back = [], [], [-1] * len(hits)
        for n, (_, j) in enumerate(hits):
            pos = bisect_left(tails, j)
            back[n] = at[pos - 1] if pos else -1
            tails[pos:pos + 1], at[pos:pos + 1] = [j], [n]
        chain, n = [], at[-1] if at else -1
        while n >= 0:
            chain.append(hits[n])
            n = back[n]
        chain.reverse()
        if not chain:
            if k > shortest:
                stack.append((alo, ahi, blo, bhi, SHORTER[k]))
            continue
        i0, j0 = alo, blo
        for i, j in chain:
            if i < i0 or j < j0:              # 앞 짝과 겹친 자리는 이미 맞췄다
                if i - i0 != j - j0:
                    continue
            if i > i0 or j > j0:
                stack.append((i0, max(i, i0), j0, max(j, j0), k if k == shortest else SHORTER[k]))
            for d in range(k):
                pair[i + d] = j + d
            i0, j0 = i + k, j + k
        if (i0, j0) != (alo, blo):
            stack.append((i0, ahi, j0, bhi, k if k == shortest else SHORTER[k]))
    return pair


def grams(text):
    return {text[i:i + 3] for i in range(len(text) - 2)}


def pages_of(doc_id, work):
    """표마다 (줄 → 쪽 → 글자 수), 맞춘 비율, (쪽 → 표의 글이 놓인 네모)"""
    data = json.loads((work / "hwp" / f"{doc_id}.json").read_text(encoding="utf-8"))
    a, owner = "", []
    for text, table, row in data["pieces"]:
        text = norm(text)
        a += text
        owner += [(table, row)] * len(text)
    spans, start = [], 0                                  # 안쪽에 다른 표가 없이 한 표의 글이 이어진 곳
    for i in range(1, len(owner) + 1):
        if i == len(owner) or owner[i][0] != owner[start][0]:
            if owner[start][0] is not None:
                spans.append((start, i))
            start = i
    b, page_at, word_at = "", [], []
    for number, page in enumerate(pymupdf.open(work / "pdf" / f"{doc_id}.pdf"), 1):
        for word in page.get_text("words"):
            text = norm(word[4])
            b += text
            page_at += [number] * len(text)
            word_at += [word[:4]] * len(text)
    pair = align_all(a, b, spans)
    rows = [{} for _ in data["tables"]]
    boxes = [{} for _ in data["tables"]]
    total, hit = Counter(), Counter()
    for i, (table, row) in enumerate(owner):
        chain = table
        while chain is not None:                          # 안쪽 표의 글은 바깥 표의 글이기도 하다
            total[chain] += 1
            if pair[i] >= 0:
                hit[chain] += 1
                number = page_at[pair[i]]
                rows[chain].setdefault(row if chain == table else None, Counter())[number] += 1
                x0, y0, x1, y1 = word_at[pair[i]]
                old = boxes[chain].get(number, (x0, y0, x1, y1))
                boxes[chain][number] = (min(old[0], x0), min(old[1], y0), max(old[2], x1), max(old[3], y1))
            chain = data["tables"][chain]["parent"]
    return data["tables"], rows, [hit[n] / total[n] if total[n] else 0 for n in range(len(rows))], sum(p >= 0 for p in pair) / len(a), boxes


def on_pages(by_row):
    """표가 놓인 쪽. 그 쪽에서 맞춘 글자가 표의 2% 이상이거나 20자 이상이어야 한다(우연히 맞은 짧은 글을 뺀다)."""
    count = sum(by_row.values(), Counter())
    keep = sorted(p for p, n in count.items() if n >= 20 or n >= max(4, 0.02 * sum(count.values()))) or sorted(count)[:1]
    # 떨어진 쪽은 잘못 맞은 것이다. 글자가 가장 많은 쪽에서 이어진 쪽만 남긴다
    best = max(keep, key=lambda p: count[p], default=None)
    run = [best] if best else []
    while run and run[0] - 1 in keep:
        run.insert(0, run[0] - 1)
    while run and run[-1] + 1 in keep:
        run.append(run[-1] + 1)
    return run


def edges(page, box):
    """표의 위와 아래에 남은 글자 수(쪽 번호와 되풀이된 머리글은 조금 남는다)"""
    words = page.get_text("words")
    above = sum(len(norm(w[4])) for w in words if w[3] <= box[1] + 1)
    below = sum(len(norm(w[4])) for w in words if w[1] >= box[3] - 1)
    return above, below


def group(tables):
    """세 글자 조각의 80% 이상이 겹치는 표를 이어 묶는다. 묶음의 이름은 처음 나온 표의 번호다."""
    parent = list(range(len(tables)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    pieces = [grams(t["text"]) for t in tables]
    for i in range(len(tables)):
        for j in range(i):
            if len(pieces[i] & pieces[j]) >= SAME * len(pieces[i] | pieces[j]):
                x, y = sorted((root(i), root(j)))
                parent[y] = x
    return ["g" + tables[root(i)]["id"] for i in range(len(tables))]


def main(work, out):
    sys.stdout.reconfigure(encoding="utf-8")
    listed = []
    for file in sorted((work / "hwp").glob("*.json")):
        doc_id = file.stem
        tables, rows, found, whole, boxes = pages_of(doc_id, work)
        kept = 0
        for n, (t, by_row, ratio, box) in enumerate(zip(tables, rows, found, boxes), 1):
            text = norm("".join(cell or "" for row in t["rows"] for cell in row))
            if len(t["rows"]) < 2 or max(map(len, t["rows"])) < 2 or not text:
                continue
            pages = on_pages(by_row)
            kind = "crossing" if len(pages) > 1 else "plain" if t["place"] == "top" else "nested"
            listed.append({"id": f"{doc_id}-{n:02d}", "doc_id": doc_id, "pages": pages, "kind": kind, "place": t["place"], "rows": len(t["rows"]), "cols": max(map(len, t["rows"])),
                           "matched": round(ratio, 2), "source": "hwp", "text": text, "boxes": {p: [round(v, 1) for v in box[p]] for p in pages}})
            kept += 1
        print(doc_id, "표", kept, f"글자 {whole:.0%}를 맞춤")
    for t in listed:                                      # 쪽을 넘는 표는 앞쪽의 맨 아래에서 끝나고 다음 쪽의 맨 위에서 시작해야 한다
        if t["kind"] == "crossing":
            pdf = pymupdf.open(work / "pdf" / f"{t['doc_id']}.pdf")
            seams = [(edges(pdf[p - 1], t["boxes"][p])[1], edges(pdf[q - 1], t["boxes"][q])[0]) for p, q in zip(t["pages"], t["pages"][1:])]
            if any(below > 8 or above > 40 for below, above in seams):
                print("확인할 것", t["id"], t["pages"], "앞쪽 아래, 다음 쪽 위에 남은 글자", seams)
    if (work / "extra.json").exists():
        listed += json.loads((work / "extra.json").read_text(encoding="utf-8"))
    listed.sort(key=lambda t: t["id"])
    for t, name in zip(listed, group(listed)):
        t["group"] = name
    (work / "tables_text.json").write_text(json.dumps(listed, ensure_ascii=False), encoding="utf-8")
    keys = ["id", "doc_id", "pages", "kind", "group", "place", "rows", "cols", "source"]
    (out / "tables.jsonl").write_text("".join(json.dumps({k: t[k] for k in keys}, ensure_ascii=False) + "\n" for t in listed), encoding="utf-8")
    for kind in ("crossing", "nested", "plain"):
        mine = [t for t in listed if t["kind"] == kind]
        print(kind, "표", len(mine), "묶음", len({t["group"] for t in mine}))
    print("모두", len(listed), "묶음", len({t["group"] for t in listed}), "| 글자를 절반도 못 맞춘 표", [t["id"] for t in listed if t["matched"] < 0.5])


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2] if len(sys.argv) > 2 else sys.argv[1]))
