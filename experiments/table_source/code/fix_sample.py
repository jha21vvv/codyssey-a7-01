"""가와 나를 함께 잴 표본을 난수로 뽑는다. 규칙은 ../fix_rules.md의 2절과 3절.

python fix_sample.py tables   표 뽑기 → fix_sample.json
python fix_sample.py cells    표마다 값이 될 칸 셋 고르기 (fix_cells.json의 수를 쓴다)
"""
import json
import random
import sys
from collections import Counter
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1]
SEED = 20270105
WANT = {"crossing": 8, "nested": 10, "plain": 6}          # 한 벌에 들어갈 표
SETS = ("fix", "check")                                   # 고치는 표본, 확인 표본
PER_NOTICE, PER_TABLE = 5, 3


def read(name, default=None):
    file = FOLDER / name
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else default


def pick_tables(tables, skips):
    """종류마다 묶음의 차례를 섞고 묶음에서 표 하나씩. 두 벌에 번갈아 넣는다. 건너뛴 표의 묶음은 통째로 쓰지 않는다(같은 서식이 공고마다 되풀이된다)."""
    rng, used, count, out = random.Random(SEED), {t["group"] for t in tables if t["id"] in skips}, Counter(), []
    for kind, n in WANT.items():
        by_group = {}
        for t in tables:
            if t["kind"] == kind:
                by_group.setdefault(t["group"], []).append(t)
        order = sorted(by_group)
        rng.shuffle(order)
        choice = {g: rng.sample(by_group[g], len(by_group[g])) for g in order}      # 건너뛰어도 뒤의 차례가 바뀌지 않게 먼저 섞어 둔다
        taken = 0
        for g in order:
            t = next((t for t in choice[g] if count[t["doc_id"]] < PER_NOTICE), None)
            if g in used or t is None or taken == n * len(SETS):
                continue
            used.add(g)
            count[t["doc_id"]] += 1
            out.append({"id": t["id"], "set": SETS[taken % len(SETS)], "kind": kind, "pages": t["pages"]})
            taken += 1
        if taken < n * len(SETS):
            raise SystemExit(f"{kind}: {taken}개뿐이라 모자람")
    return out


def pick_cells(table_id, per_row):
    """줄마다의 칸 수 → 고른 [줄, 그 줄의 몇 번째 칸] (1부터)"""
    cells = [(i, k) for i, n in enumerate(per_row, 1) for k in range(1, n + 1)]
    return sorted(random.Random(f"{SEED}-{table_id}").sample(cells, min(PER_TABLE, len(cells))))


def main(what):
    sys.stdout.reconfigure(encoding="utf-8")
    if what == "tables":
        tables = [json.loads(line) for line in (FOLDER / "tables.jsonl").read_text(encoding="utf-8").splitlines()]
        found = pick_tables(tables, read("fix_skips.json", {}))
        (FOLDER / "fix_sample.json").write_text("[\n" + ",\n".join(json.dumps(t, ensure_ascii=False) for t in found) + "\n]\n", encoding="utf-8")
        for t in found:
            print(*t.values())
    else:
        for table_id, per_row in read("fix_cells.json").items():
            print(table_id, sum(per_row), *("%d-%d" % c for c in pick_cells(table_id, per_row)))


if __name__ == "__main__":
    main(sys.argv[1])
