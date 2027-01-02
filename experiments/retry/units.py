"""표의 숫자를 열의 단위로 읽는 것(src/notice_rag/values.py의 with_units)을 S3 청크 전체로 확인한다. LLM을 부르지 않는다.

    git show 6d55fc4:src/notice_rag/values.py > 나갈_폴더/old_values.py          # 고치기 전의 검사
    python experiments/retry/units.py 나갈_폴더/old_values.py

보는 것 둘:
1. 칸에 붙인 단위가 원문 블록의 온전한 표에서 읽은 단위와 같은지. 청크의 표는 줄이 잘려 있다.
2. 청크 하나를 근거로 줄 때, 단위를 아는 칸의 값을 바르게 적으면 지나가고 천 배 틀리게 적으면 막히는지.
"""
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
from notice_rag import values as new  # noqa: E402
from preprocessing.chunking import load_blocks, passage  # noqa: E402

CHUNKS = REPO / "data/processed/chunks/S3"
WAYS = (("천원", 10**3, "천원", "원"), ("원", 1, "원", "천원"), ("만원", 10**4, "만원", "천원"))          # 열의 단위, 바른 꼴, 틀린 꼴


def load(path):
    spec = importlib.util.spec_from_file_location("old_values", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def whole_rows(block):
    """원문의 표 → [(숫자, 단위)]. 줄이 잘리지 않아 열을 그대로 맞춘다"""
    units, out, lines = None, [], block["text"].split("\n")
    for n, line in enumerate(lines):
        if new.RULE.fullmatch(line.strip()):
            units = [new.unit_in(name) for name in new.row_cells(lines[n - 1])]
        elif units:
            cells = new.row_cells(line)
            out += [(number, unit or new.unit_in(*cells)) for cell, unit in zip(cells, units, strict=True) for number in new.BARE.findall(cell)]
    return out


def count(job):
    doc_id, before = job
    old, c, wrong = load(before), Counter(), []
    rows = {b["block_id"]: whole_rows(b) for b in load_blocks(doc_id) if b["kind"] == "table"}
    for line in open(CHUNKS / f"{doc_id}.jsonl", encoding="utf-8"):
        chunk = json.loads(line)
        text, true, known = passage(chunk), defaultdict(set), set()
        for number, unit in (pair for i in chunk["block_ids"] for pair in rows.get(i, ())):
            true[number].add(unit)
        for piece, unit in new.with_units(text):
            for number in new.BARE.findall(piece):
                if number not in true:
                    c["대조", "원문의 표에 없는 수(표 밖의 글, 잘린 수)"] += 1
                elif unit is None:
                    c["대조", "단위를 모른다고 둔 것: " + ("원문에도 없음" if true[number] == {None} else "원문에는 있음")] += 1
                else:
                    c["대조", "같음" if unit in true[number] else "다름"] += 1
                    wrong += [] if unit in true[number] else [f"{chunk['chunk_id']} {number}"]
                known |= {(number, unit)} if unit else set()
        for name, unit, right, off in WAYS:
            if numbers := sorted(n for n, u in known if u == unit):
                c[name, "수"] += len(numbers)
                for side, module in (("전", old), ("뒤", new)):
                    c[name, f"{side}: 바른 값을 막음"] += len(module.missing_items("\n".join(n + right for n in numbers), [text]))
                    c[name, f"{side}: 천 배(만원 열은 열 배) 틀린 값이 지나감"] += len(numbers) - len(module.missing_items("\n".join(n + off for n in numbers), [text]))
    return c, wrong


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with Pool(4) as pool:
        found = pool.map(count, [(p.stem, sys.argv[1]) for p in sorted(CHUNKS.glob("*.jsonl"))], chunksize=1)
    total = sum((c for c, _ in found), Counter())
    for key in dict.fromkeys(k for c, _ in found for k in c):
        print(*key, total[key], sep=" | ")
    print("다른 것:", *[w for _, some in found for w in some])
