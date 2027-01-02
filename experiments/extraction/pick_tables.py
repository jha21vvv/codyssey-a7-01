"""대조할 표를 뽑고, 대조하는 AI에게 줄 쪽 그림과 표를 작업폴더에 만든다. 규칙은 check_rules.md의 2절.

    python experiments/extraction/pick_tables.py data/processed/blocks 작업폴더        # 첫 대조
    python experiments/extraction/pick_tables.py data/processed/blocks 작업폴더 2      # 둘째 대조. 같은 표에 섞는 표와 차례만 다르다
    python experiments/extraction/pick_tables.py data/processed/blocks 작업폴더 held-out  # 떼어 둔 13개. 최종 평가가 끝난 뒤에만(떼어 둔 공고의 표 대조, 규칙은 4절)

작업폴더/tasks/{차례}에 table.md와 쪽 그림이 생긴다. 어느 것이 섞은 표인지는 작업폴더/key.json에만 있다.
"""
import json
import random
import re
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
FINAL = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
HELD_OUT = {*FINAL["final"].values(), *FINAL["held_out_with_them"]}
SEED, PER_NOTICE, MOST = 20270111, 2, 30
PLANTS = ("같은 줄의 두 값", "아래 줄의 값", "줄 빼기", "숫자 하나") * 2


def rows_to_check(table, rng):
    """본문에서 볼 줄의 번호. 많으면 쪽마다 첫 줄과 끝 줄, 나머지는 난수로 채운다."""
    body = list(range(table["n_head"], len(table["rows"])))
    if len(body) <= MOST:
        return body
    pages = table["row_pages"]
    edges = {i for i in body if i in (body[0], body[-1]) or pages[i] != pages[i - 1] or pages[i] != pages[i + 1]}
    rest = [i for i in body if i not in edges]
    return sorted(edges | set(rng.sample(rest, max(MOST - len(edges), 0))))


def plant(rows, how, rng):
    """본문 줄(목록)을 한 군데 틀리게 고친다. 고칠 곳이 없으면 None, 있으면 무엇을 고쳤는지."""
    spots = [(i, j) for i, row in enumerate(rows) for j in range(1, len(row)) if row[j].strip() and row[j] != row[j - 1]]
    rng.shuffle(spots)
    for i, j in spots:
        if how == "줄 빼기":
            if len(rows) > 3 and rows.count(rows[i]) == 1:
                return f"줄을 뺌: {rows.pop(i)}"
        elif how == "숫자 하나":
            digits = [m.start() for m in re.finditer(r"\d", rows[i][j])]
            if digits:
                at, old = rng.choice(digits), rows[i][j]
                rows[i][j] = old[:at] + str((int(old[at]) + rng.randint(1, 9)) % 10) + old[at + 1:]
                return f"숫자를 바꿈: {old} → {rows[i][j]}"
        else:
            others = [(i, k) for k in range(1, len(rows[i])) if k != j] if how == "같은 줄의 두 값" else [(i + 1, j)] if i + 1 < len(rows) else []
            for a, b in others:
                one, two = rows[i][j], rows[a][b]
                if two.strip() and one != two and rows[i].count(one) == rows[a].count(two) == 1:
                    rows[i][j], rows[a][b] = two, one
                    return f"{how}과 바꿈: {one} ↔ {two}"
    return None


def write_task(folder, block, chosen, planted, document):
    table = block["table"]
    folder.mkdir(parents=True)
    line = lambda cells: " | ".join(re.sub(r"\s+", " ", c).strip() or "(빈칸)" for c in cells)
    body = len(chosen) if planted else len(table["rows"]) - table["n_head"]      # 줄을 뺀 표도 `모두`라고 적어야 빠진 줄을 찾을 수 있다
    label = re.match(r"\[(.+)\]\n", block["text"])
    text = [f"쪽: {sorted({p for p in table['row_pages']})}", f"바깥 칸의 이름: {label[1] if label else '없음'}",
            "본문 줄: " + (f"{body}줄 모두" if len(chosen) == body else f"{body}줄 가운데 {len(chosen)}줄만 골라 적음"), "", "머리글"]
    text += [line(r) for r in table["rows"][:table["n_head"]]] + ["", "본문 ([줄 번호 · 쪽] 칸 | 칸 | …)"]
    text += [f"[{n} · {page}쪽] {line(cells)}" for n, (page, cells) in enumerate(chosen, 1)]
    (folder / "table.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    for page in sorted({p for p, _ in chosen} | set(table["row_pages"][:table["n_head"]])):
        document[page - 1].get_pixmap(matrix=pymupdf.Matrix(1.7, 1.7)).save(folder / f"p{page:02d}.png")


def main():
    source, work = Path(sys.argv[1]), Path(sys.argv[2])
    meta = {m["doc_id"]: m for m in map(json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines())}
    held_out = sys.argv[3:] == ["held-out"]
    doc_ids, tasks, spare = [d for d in sorted(meta) if (d in HELD_OUT) == held_out], [], []
    for doc_id in doc_ids:
        blocks = map(json.loads, (source / f"{doc_id}.jsonl").read_text(encoding="utf-8").splitlines())
        tables = {b["block_id"]: b for b in blocks if b["kind"] == "table" and b["keep"]}
        rng = random.Random(f"{SEED}-{doc_id}")
        picked = rng.sample(sorted(tables), PER_NOTICE)
        for block_id in picked:
            table = tables[block_id]["table"]
            tasks.append((tables[block_id], [(table["row_pages"][i], table["rows"][i]) for i in rows_to_check(table, rng)], None))
        spare.append([tables[i] for i in sorted(tables) if i not in picked and len(tables[i]["table"]["rows"]) - tables[i]["table"]["n_head"] <= MOST])
    rng = random.Random(f"{SEED}-{sys.argv[3]}" if len(sys.argv) > 3 else SEED)
    homes = rng.sample(range(len(spare)), len(spare))
    for how in PLANTS:
        while True:
            block = rng.choice(spare[homes.pop()])
            table = block["table"]
            rows = [list(r) for r in table["rows"][table["n_head"]:]]
            marked = [[*r, str(p)] for r, p in zip(rows, table["row_pages"][table["n_head"]:])]      # 줄을 빼도 쪽이 따라가게
            what = plant([r for r in marked], how, rng) if how == "줄 빼기" else plant(rows, how, rng)
            if what:
                break
        if how == "줄 빼기":
            gone = next(i for i, r in enumerate(marked) if f"줄을 뺌: {r}" == what)
            chosen = [(int(r[-1]), r[:-1]) for i, r in enumerate(marked) if i != gone]
        else:
            chosen = list(zip(table["row_pages"][table["n_head"]:], rows))
        tasks.append((block, chosen, what))
    rng.shuffle(tasks)
    key = []
    for number, (block, chosen, what) in enumerate(tasks, 1):
        write_task(work / "tasks" / f"{number:02d}", block, chosen, what, pymupdf.open(ROOT / "data" / meta[block["doc_id"]]["file"]))
        key.append({"task": number, "block_id": block["block_id"], "pages": sorted(set(block["table"]["row_pages"])), "rows": len(chosen), "planted": what})
    (work / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print("표", sum(not k["planted"] for k in key), "섞은 표", sum(bool(k["planted"]) for k in key))


if __name__ == "__main__":
    main()
