"""공고 PDF → blocks.jsonl.

    python -m preprocessing.extract 08 13 25 27 45

한 줄이 블록 하나다. 블록은 문단이거나 표이고, 문서 순서로 놓인다.
지울 내용도 버리지 않고 keep=false와 까닭을 적는다. 표는 행마다 실제 쪽 번호(row_pages)를 둔다.
"""

import argparse
import hashlib
import json
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf

from .joining import find_furniture, holds, join_pages
from .ruled import lh_tables, read_ruled
from .sections import FORM_TITLE, LineJoiner, mark_headings, read_toc, to_paragraphs
from .tables import diagram_tables, lift_inner, merge_side_by_side, read_page, split_boxes, squeeze

ROOT = Path(__file__).resolve().parents[2]
CACHE = Path.home() / ".cache" / "notice_rag" / "pages"
SIGNATURE = re.compile(r"\(인\)|\(서명|귀하|서명또는|날인")
USEFUL_IN_FORM = re.compile(r"(제출|구비)\s*서류|유의\s*사항|작성\s*(방법|요령)")
SIGNED = re.compile(r"\s*\(\s*[+-]\s*\)[^\n]*\n\s*\(\s*[+-]\s*\)")


def _read(job):
    return read_page(*job)


def read_pages(path, workers=1, cache=CACHE):
    """모든 쪽을 읽는다. 느린 일이라 PDF와 읽는 코드가 그대로면 전에 읽은 것을 쓴다."""
    code = (
        Path(__file__)
        .with_name("tables.py")
        .read_text(encoding="utf-8")
        .split("# ---- 글상자를")[0]
    )
    key = hashlib.sha256(Path(path).read_bytes() + code.encode()).hexdigest()[:20]
    saved = Path(cache) / f"{key}.json"
    if saved.exists():
        return {int(k): v for k, v in json.loads(saved.read_text(encoding="utf-8")).items()}
    jobs = [(str(path), n) for n in range(1, len(pymupdf.open(path)) + 1)]
    if workers > 1:
        with ProcessPoolExecutor(workers) as pool:
            results = list(pool.map(_read, jobs, chunksize=3))
    else:
        results = list(map(_read, jobs))
    pages = {n: r for (_, n), r in zip(jobs, results, strict=False)}
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    return pages


def whole_page_drops(pages, is_furniture):
    """통째로 뺄 쪽과 까닭: 목차, 표지, 빈 쪽. 목차에 적힌 제목도 함께 돌려준다."""
    drops, toc = {}, []
    for number, page in pages.items():
        lines = [l for l in page["lines"] if not is_furniture(l, page["height"])]
        n_chars = len(squeeze("".join(l["text"] for l in lines)))
        found = read_toc(page["lines"])
        if found:
            toc += found
            drops[number] = "목차"
        elif n_chars < 10:
            drops[number] = "빈 쪽"
        elif (
            n_chars < 330
            and max(l["size"] for l in lines) >= 16
            and number in (1, 2, len(pages))
            and not any(FORM_TITLE.search(l["text"].strip()) for l in lines)
        ):
            drops[number] = "표지"
    return drops, toc


def head_rows(table):
    """머리글이 몇 행인지. 첫 행의 칸이 아래로 합쳐져 있으면 그 끝까지가 머리글이다. 긴 글이 든 칸은 머리글이 아니라 여러 행에 걸친 설명이다."""
    k = 1
    first = {
        table.owner(0, j) for j in range(len(table.edges) - 1) if len(squeeze(table.at(0, j))) <= 60
    }
    while (
        k < min(len(table.rows) - 1, 4)
        and any(table.owner(k, j) in first for j in range(len(table.edges) - 1))
        and not all(table.owner(k, j) in first for j in range(len(table.edges) - 1))
    ):
        k += 1
    return k


def split_stacked(grid, pages, n_head, keep_names=False):
    """한 칸에 여러 주택형과 값이 줄로 쌓인 행을 줄마다 나눈다. 숫자만 줄로 쌓인 칸이 셋 이상이고 줄 수가 같을 때만 그렇게 본다.

    keep_names(LH 공고, D-017): 줄바꿈이 줄마다 다른 값이라는 뜻이 아닌 칸은 나누지 않는다. 글로만 된 이름(`주거급여/수급자`)과, 전환 보증금 `(+)…/(-)…`부터 오른쪽의 칸이다.
    """
    out, out_pages = grid[:n_head], pages[:n_head]
    for row, page in zip(grid[n_head:], pages[n_head:], strict=False):
        lines = [[s.strip() for s in cell.split("\n") if s.strip()] for cell in row]
        if keep_names:
            stop = next((j for j, cell in enumerate(row) if SIGNED.match(cell)), len(row))
            lines = [
                c if j < stop and all(re.search(r"\d", s) for s in c) else [" ".join(c)]
                for j, c in enumerate(lines)
            ]
        numeric = [len(c) > 1 and all(re.fullmatch(r"[\d,.]+", s) for s in c) for c in lines]
        counts = Counter(len(c) for c, is_number in zip(lines, numeric, strict=False) if is_number)
        k, times = counts.most_common(1)[0] if counts else (1, 0)
        k = k if times >= 3 else 1
        # 숫자 칸과 그 왼쪽의 이름 칸만 나눈다. 오른쪽의 글은 줄 수가 우연히 같을 수 있다
        stacked = [
            k > 1 and len(c) == k and (numeric[j] or j < numeric.index(True))
            for j, c in enumerate(lines)
        ]
        for i in range(k):
            out.append(
                [c[i] if s else cell for s, c, cell in zip(stacked, lines, row, strict=False)]
            )
            out_pages.append(page)
    return out, out_pages


def to_markdown(grid, n_head):
    """표를 Markdown으로 적는다. 머리글이 여러 행이면 위에서 아래로 한 줄에 모은다."""

    def cell(s):
        return re.sub(r"\s+", " ", s).replace("|", "\\|").strip()

    head = [
        " ".join(dict.fromkeys(filter(None, (cell(grid[i][j]) for i in range(n_head)))))
        for j in range(len(grid[0]))
    ]
    rows = [head] + [[cell(c) for c in row] for row in grid[n_head:]]
    lines = ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join([lines[0], "|" + "---|" * len(head)] + lines[1:])


def _table_items(tables, keep_names=False):
    """표를 블록으로 만들고, 한 줄짜리 띠(번호와 절 제목이 든 칸)는 글로 돌려보낸다."""
    items, regions = [], {}
    for t in tables:
        grid = t.grid()
        if len(grid) == 1 and sum(bool(squeeze(c)) for c in grid[0]) <= 2:
            continue
        for page, bbox in t.parts:
            regions.setdefault(page, []).append(bbox)
        n = head_rows(t)
        # 줄마다 앞 열과 합쳐져 있거나 비어 있기만 한 열은 뺀다
        columns = range(len(grid[0]))
        used = [
            j
            for j in columns
            if any(
                grid[i][j] and (not j or t.owner(i, j) != t.owner(i, j - 1))
                for i in range(len(grid))
            )
        ]
        grid, pages = split_stacked(
            [[row[j] for j in used] for row in grid], [p for p, _ in t.rows], n, keep_names
        )
        items.append(
            {
                "page": t.pages[0],
                "y": t.parts[0][1][1],
                "x": t.parts[0][1][0],
                "kind": "table",
                "page_end": t.pages[-1],
                "text": (f"[{t.label()}]\n" if t.label() else "") + to_markdown(grid, n),
                "table": {"n_head": n, "rows": grid, "row_pages": pages},
            }
        )
    return items, regions


def page_tables(page):
    """읽은 표를 다듬는다: 나란한 상자를 모으고, 글상자를 나누고, 칸 안의 표를 꺼내고, 그림으로 그린 일정표를 더한다."""
    tables = lift_inner(
        split_boxes(merge_side_by_side(page["tables"]), page["lines"]), page["lines"]
    )
    tables += diagram_tables(
        [l for l in page["lines"] if not any(holds(t["bbox"], l) for t in tables)]
    )
    return sorted(tables, key=lambda t: (t["bbox"][1], t["bbox"][0]))


def build_blocks(doc_id, pages, ruled=None):
    """read_pages의 결과 → 블록 목록. ruled(read_ruled의 결과)를 주면 표를 LH 공고의 방법으로 읽는다."""
    lh = ruled is not None
    is_furniture = find_furniture(pages)
    drops, toc = whole_page_drops(pages, is_furniture)
    found = {n: page_tables(p) for n, p in pages.items()}
    found = lh_tables(pages, found, ruled) if lh else found
    split = {n: {**p, "tables": found[n]} for n, p in pages.items()}
    attach = LineJoiner([l for p in pages.values() for l in p["lines"]], pages[1]["width"] - 80)
    tables, _ = join_pages(split, by_item=lh)
    items, regions = _table_items(tables, keep_names=lh)
    furniture = []
    for number, page in split.items():
        edge = [
            l
            for l in page["lines"]
            if is_furniture(l, page["height"])
            and not any(holds(b, l) for b in regions.get(number, []))
        ]
        if edge:
            furniture.append(
                {
                    "page": number,
                    "y": -1,
                    "x": 0,
                    "kind": "text",
                    "text": " ".join(l["text"].strip() for l in edge),
                    "drop": "머리글·쪽 번호",
                }
            )
        free = [
            l
            for l in page["lines"]
            if l not in edge and not any(holds(b, l) for b in regions.get(number, []))
        ]
        # 표의 위와 아래에 놓인 글이 한 문단으로 붙지 않게 표를 경계로 나눠 묶는다
        cuts = sorted(b[1] for b in regions.get(number, []))
        groups = {}
        for l in free:
            groups.setdefault(sum(c <= (l["bbox"][1] + l["bbox"][3]) / 2 for c in cuts), []).append(
                l
            )
        for g in groups.values():
            items += [{**p, "kind": "text"} for p in to_paragraphs(g, number, attach)]
    items.sort(key=lambda i: (i["page"], i["y"], i["x"]))
    kept = [i for i in items if i["page"] not in drops]
    mark_headings([i for i in kept if i["kind"] == "text"], toc)
    path = []
    for i in kept:  # 표는 바로 앞 문단의 절에 든다
        path = i.setdefault("section_path", path)
    _mark_forms(kept, pages)
    items = sorted(items + furniture, key=lambda i: (i["page"], i["y"], i["x"]))
    return _finish(doc_id, items, drops)


def _mark_forms(items, pages):
    """신청자가 채워 내는 빈 서식(동의서·확인서 등)을 표시한다. 제목이 서식 이름이고 그 절에 서명란이 있어야 한다."""
    groups = {}
    for i in items:
        groups.setdefault(i["section_path"][0] if i["section_path"] else "", []).append(i)
    for title, group in groups.items():
        if not FORM_TITLE.search(title):
            continue
        numbers = {i["page"] for i in group}
        text = squeeze("".join(l["text"] for n in numbers for l in pages[n]["lines"]))
        if SIGNATURE.search(text):
            useful = False  # 서식 안의 제출 서류 안내와 유의사항은 답이 될 수 있어 남긴다
            for i in group:
                if i["kind"] == "text":
                    if USEFUL_IN_FORM.search(i["text"]) and len(squeeze(i["text"])) <= 40:
                        useful = True
                    elif re.search(
                        r"신청인|월\s*일$|귀하$|㎜|^\s*\[|^\s*[1-9]\.\s*(?=[^가-힣]*[가-힣 ]{2,12}$)",
                        i["text"],
                    ):
                        useful = False
                if not useful:
                    i["drop"] = "빈 서식"


def _finish(doc_id, items, drops):
    blocks, group, last, counter = [], 0, None, {}
    for i in items:
        page = i["page"]
        reason = i.get("drop") or drops.get(page)
        path = i.get("section_path", [])
        if not reason and path != last:
            group, last = group + 1, path
        counter[page] = counter.get(page, 0) + 1
        blocks.append(
            {
                "block_id": f"{doc_id}-p{page:03d}-{counter[page]:02d}",
                "doc_id": doc_id,
                "page_start": page,
                "page_end": i.get("page_end", page),
                "kind": i["kind"],
                "heading": bool(i.get("heading")),
                "section_path": path,
                "text": i["text"],
                "table": i.get("table"),
                "keep": not reason,
                "drop_reason": reason,
                "chunk_group": None if reason else f"{doc_id}-g{group:03d}",
            }
        )
    return blocks


def extract_notice(doc_id, path, agency, workers=1):
    """공고 PDF 하나 → 블록 목록. 선으로 고쳐 읽는 방법은 LH 공고에만 쓴다. SH 공고에서는 맞던 값을 잃었다(D-017)."""
    return build_blocks(
        doc_id, read_pages(path, workers), read_ruled(path) if agency == "LH" else None
    )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("doc_ids", nargs="+")
    parser.add_argument("--out", default=str(ROOT / "data" / "processed" / "blocks"))
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        m["doc_id"]: m
        for m in map(
            json.loads, (ROOT / "data" / "metadata.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    for doc_id in args.doc_ids:
        blocks = extract_notice(
            doc_id, ROOT / "data" / meta[doc_id]["file"], meta[doc_id]["agency"], args.workers
        )
        with open(out / f"{doc_id}.jsonl", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(b, ensure_ascii=False) + "\n" for b in blocks)
        kept = [b for b in blocks if b["keep"]]
        print(
            doc_id,
            f"블록 {len(blocks)} 남김 {len(kept)} 표 {sum(b['kind'] == 'table' for b in kept)} 절 {len({b['chunk_group'] for b in kept})}",
            flush=True,
        )


if __name__ == "__main__":
    main()
