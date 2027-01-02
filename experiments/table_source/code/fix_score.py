"""표본의 값을 블록 파일의 표에서 찾아 채점한다. 가와 나에 같은 코드를 쓴다. 규칙은 ../fix_rules.md의 4절.

python fix_score.py <블록 폴더> <이름> fix|check [--detail]
채점할 때마다 fix_log.jsonl에 한 줄을 더한다. 확인 표본(check)은 다 고치기 전에 --detail로 보지 않는다.
"""
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FOLDER.parents[1] / "src"))
from page_parts import pages_of  # noqa: E402

LEVELS = ("없음", "찾음", "이어짐", "깨끗함")
KINDS = {"crossing": "쪽을 넘는 표", "nested": "표 안의 표", "plain": "평범한 표"}


def norm(text):
    """글자와 숫자만. 기호뿐인 칸(★★, -)은 빈칸만 뺀다. 동그라미 표시는 O로 보고, ① 같은 번호는 글꼴에 따라 빠지기도 해서 뺀다."""
    text = unicodedata.normalize("NFKC", re.sub(r"[①-⑳]", "", re.sub("[○◯〇]", "O", text or "")))
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text) or re.sub(r"\s", "", text)


def same(want, cell):
    """칸의 글이 정답과 같은지. 긴 글의 정답은 [처음, 끝]이다."""
    cell = norm(cell)
    if isinstance(want, list):
        return cell.startswith(norm(want[0])) and cell.endswith(norm(want[1]))
    return cell == norm(want)


def holds(name, cell):
    """칸에 이름이 들어 있는지. 긴 이름은 [처음, 끝]이다. 숫자가 잘려 맞는 것(1인과 11인)은 뺀다."""
    if isinstance(name, list):
        return all(holds(part, cell) for part in name)
    name = norm(name)
    before, after = r"(?<!\d)" if name[:1].isdigit() else "", r"(?!\d)" if name[-1:].isdigit() else ""
    return re.search(before + re.escape(name) + after, norm(cell)) is not None


def above(rows, i, j):
    """같은 열의 위쪽 칸들. 옆으로 합친 긴 글은 첫 열에만 적히므로, 빈칸이면 왼쪽에서 가장 가까운 글을 본다."""
    return [next((rows[q][z] for z in range(j, -1, -1) if rows[q][z]), "") for q in range(i)]


def level(rows, i, j, item):
    """rows[i][j]가 정답의 값일 때의 점수(1~3)"""
    others, heads = [c for z, c in enumerate(rows[i]) if z != j and c], above(rows, i, j)
    if not all(any(holds(name, c) for c in others) for name in item["names"]) or not all(any(holds(name, c) for c in heads) for name in item["cols"]):
        return 1
    return 3 if all(any(same(name, c) for c in others) for name in item["names"]) else 2


def score(blocks, item):
    """(점수, 쪽이 맞는지). 가장 잘 맞은 칸으로 한다. 여러 쪽에 걸친 줄은 그 가운데 정답의 쪽이 있으면 맞다."""
    best = (0, False)
    for b in blocks:
        if b["kind"] != "table" or not b["page_start"] <= item["page"] <= b["page_end"]:
            continue
        rows, pages = b["table"]["rows"], b["table"]["row_pages"]
        for i, row in enumerate(rows):
            for j, cell in enumerate(row):
                if cell and same(item["value"], cell):
                    got = level(rows, i, j, item)
                    best = max(best, (got, got >= 2 and item["page"] in pages_of(pages[i])))
    return best


def read_lines(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def main(folder, name, which, detail=False):
    sys.stdout.reconfigure(encoding="utf-8")
    sample = {t["id"]: t for t in json.loads((FOLDER / "fix_sample.json").read_text(encoding="utf-8")) if t["set"] == which}
    items = [x for x in read_lines(FOLDER / "fix_truth.jsonl") if x["table"] in sample]
    blocks, total = {}, {}
    for x in items:
        doc_id = x["table"][:2]
        blocks.setdefault(doc_id, None)
        blocks[doc_id] = blocks[doc_id] or read_lines(Path(folder) / f"{doc_id}.jsonl")
        got, page = score(blocks[doc_id], x)
        for key in (sample[x["table"]]["kind"], "all"):
            total.setdefault(key, Counter()).update({"n": 1, "찾음": got >= 1, "이어짐": got >= 2, "깨끗함": got >= 3, "쪽": page})
        if detail and (got < 3 or not page):
            print(f"  {LEVELS[got]} {'쪽 틀림 ' if got >= 2 and not page else ''}{x['table']} {x['page']}쪽 {x['value']} | {x['names']} | {x['cols']}")
    for key, label in (*KINDS.items(), ("all", "합계")):
        t = total[key]
        print(f"{label}: {t['n']}개 가운데 찾음 {t['찾음']} 이어짐 {t['이어짐']} 깨끗함 {t['깨끗함']} 쪽 {t['쪽']}")
    with open(FOLDER / "fix_log.jsonl", "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"time": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "name": name, "set": which, **{k: dict(v) for k, v in total.items()}}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:4], detail="--detail" in sys.argv)
