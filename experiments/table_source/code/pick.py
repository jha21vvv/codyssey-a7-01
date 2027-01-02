"""HWP 비교의 문항을 낼 표와 물을 칸을 뽑는다. 규칙은 ../rules.md에 있다.

python experiments/table_source/code/pick.py tables   # tables.jsonl, skips.json → picked.json
python experiments/table_source/code/pick.py cells    # cells.json(그림을 보고 적은 답이 될 칸) → 표마다 물을 칸
"""
import json
import random
import sys
from collections import Counter
from pathlib import Path

SEED = 20261231
HARD, CROSSING, PLAIN, PER_NOTICE = 40, 20, 10, 5
HERE = Path(__file__).resolve().parents[1]


def draw(tables, skips=None):
    """표 목록에서 문항을 낼 표를 뽑는다. skips는 {표 번호: {"scope": "table"이나 "group", ...}}이다."""
    skips = skips or {}
    group_of = {t["id"]: t["group"] for t in tables}
    dropped = {group_of[i] for i, s in skips.items() if s["scope"] == "group"}
    used, per_notice, picked = set(), Counter(), []

    def take(kind, quota):
        members = {}
        for t in tables:
            if t["kind"] == kind and t["id"] not in skips and t["group"] not in dropped:
                members.setdefault(t["group"], []).append(t)
        # 건너뛴 표가 있어도 차례가 바뀌지 않게, 빼기 전의 묶음을 모두 섞는다
        order = sorted({t["group"] for t in tables if t["kind"] == kind})
        random.Random(f"{SEED}:{kind}").shuffle(order)
        count = 0
        for group in order:
            if count == quota:
                break
            free = [t for t in members.get(group, []) if per_notice[t["doc_id"]] < PER_NOTICE]
            if group in used or not free:
                continue
            chosen = min(free, key=lambda t: (per_notice[t["doc_id"]], random.Random(f"{SEED}:{t['id']}").random()))
            used.add(group)
            per_notice[chosen["doc_id"]] += 1
            picked.append(chosen)
            count += 1
        return count

    crossing = take("crossing", CROSSING)
    take("nested", HARD - crossing)
    take("plain", PLAIN)
    return picked


def fill(tables, skips, picked):
    """어려운 표가 40개에 못 미칠 때, 건너뛴 표 가운데 spare로 표시한 것에서 모자란 만큼 뽑는다. 차례와 상한은 draw와 같다."""
    spare = {t["group"]: [] for t in tables if skips.get(t["id"], {}).get("spare")}
    for t in tables:
        if t["group"] in spare and skips.get(t["id"], {}).get("spare"):
            spare[t["group"]].append(t)
    order = sorted({t["group"] for t in tables if t["kind"] == "nested"})
    random.Random(f"{SEED}:nested").shuffle(order)
    per_notice, added = Counter(t["doc_id"] for t in picked), []
    short = HARD - sum(t["kind"] != "plain" for t in picked)
    for group in (g for g in order if g in spare):
        free = [t for t in spare[group] if per_notice[t["doc_id"]] < PER_NOTICE]
        if len(added) == short or not free:
            continue
        added.append(min(free, key=lambda t: (per_notice[t["doc_id"]], random.Random(f"{SEED}:{t['id']}").random())))
        per_notice[added[-1]["doc_id"]] += 1
    return added


def choose_cell(table_id, counts):
    """줄마다 답이 될 칸의 수 → (몇째 줄, 그 줄의 몇째 칸). 1부터 센다."""
    if not counts or min(counts) < 1:
        raise ValueError("답이 될 칸이 있는 줄만 센다")
    rng = random.Random(f"{SEED}:{table_id}:cell")
    row, cell = rng.random(), rng.random()
    r = int(row * len(counts))
    return r + 1, int(cell * counts[r]) + 1


def main(what):
    sys.stdout.reconfigure(encoding="utf-8")
    read = lambda name: json.loads((HERE / name).read_text(encoding="utf-8")) if (HERE / name).exists() else {}
    if what == "tables":
        tables = [json.loads(line) for line in (HERE / "tables.jsonl").read_text(encoding="utf-8").splitlines()]
        skips = read("skips.json")
        picked = draw(tables, skips)
        spare = fill(tables, skips, picked)
        (HERE / "picked.json").write_text(json.dumps({"picked": [t["id"] for t in picked], "spare": [t["id"] for t in spare]}, indent=1) + "\n", encoding="utf-8")
        for n, t in enumerate(picked, 1):
            print(n, t["id"], t["kind"], t["group"], t["pages"])
        print("모자라서 더한 것", [(t["id"], t["group"], t["pages"]) for t in spare])
        picked += spare
        print(dict(Counter(t["kind"] for t in picked)), "공고마다", dict(sorted(Counter(t["doc_id"] for t in picked).items())))
    else:
        for table_id, rows in read("cells.json").items():
            row, cell = choose_cell(table_id, [len(cells) for _, cells in rows])
            print(table_id, f"| {rows[row - 1][0]} | {rows[row - 1][1][cell - 1]} | 줄 {row}/{len(rows)}, 칸 {cell}/{len(rows[row - 1][1])}")


if __name__ == "__main__":
    main(sys.argv[1])
