"""한 공고에 같은 값이 두 표에 있을 때, CSV에 실은 표와 싣지 않은 표를 견준다. 떼어 둔 공고 13개는 보지 않는다.

    PYTHONPATH=src python experiments/normalization/check_pairs.py

공급의 기본 금액과 호수는 normalize.py의 검사가 이미 견주므로, 여기서는 나머지를 본다: 요약 일정표, 요약 자격 기준, 금액의 범위(48번)와 평균(49번), 전환 예시(50번).
"""
import re
from collections import Counter, defaultdict

from preprocessing.criteria import criteria_rows
from preprocessing.normalize import HELD_OUT, ROOT, read_jsonl, read_notice
from preprocessing.supply import BASE, MEAN

numbers = lambda text: [int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", text)]
tier = lambda r: (re.search(r"(80|130)%", r["income_group"]) or [r["income_group"]])[0]


def schedules(n):
    for r in n["schedule_checks"]:
        if r["start"]:
            mine = [(x["start"], x["end"]) for x in n["schedule"] if x["event"] == r["event"] and x["start"]]
            whole = (min(a for a, _ in mine), max(b for _, b in mine)) if mine else ()
            same = (r["start"], r["end"]) in [*mine, whole] or any(a <= r["start"] and r["end"] <= b for a, b in mine) or {r["start"], r["end"]} <= {x for pair in mine for x in pair}
            yield "일정", same, f"{r['table_id']} {r['event']} {r['start']}~{r['end']} ↔ {mine}"


def criteria(n):
    rows, _, checks, _ = criteria_rows(n["blocks"], n["meta"]["doc_id"], "")
    have = defaultdict(set)
    for r in rows:
        have[r["kind"], r["household_size"], r["ratio_pct"]].add(r["value"])
        have[r["kind"], "", ""].add(r["value"])
    for r in checks:
        yield "기준", r["value"] in have[r["kind"], r["household_size"], r["ratio_pct"]], f"{r['table_id']} {r['kind']} {r['household_size']} {r['ratio_pct']}% {r['value']}"


def amounts(n):
    for role, rows in n["checks"]:
        for r in rows if role in ("범위", "되풀이", "예시") else ():
            told = f"{r['table_id']} {r['housing_type'] or r['complex_name']} {tier(r)} {r['rent_option']} {r['deposit_raw']} {r['rent_raw']}"
            if role == "예시":
                if not r["rent_option"].startswith("일부"):          # 가운데 단계의 금액은 예시에만 있다
                    yield role, any((x["deposit_krw"], x["monthly_rent_krw"]) == (r["deposit_krw"], r["monthly_rent_krw"]) for x in n["supply"]), told
                continue
            option = BASE if r["rent_option"] == MEAN else r["rent_option"]
            mine = [x for x in n["supply"] if x["level"] == "주택별" and (x["housing_type"], x["rent_option"], tier(x)) == (r["housing_type"], option, tier(r)) and x["deposit_krw"]]
            deposits, rents = [x["deposit_krw"] for x in mine], [x["monthly_rent_krw"] for x in mine]
            if not mine:
                yield role, False, told + " ↔ 짝 없음"
            elif role == "범위":
                unit = 10_000 if "만원" in r["deposit_raw"] else 1
                a, b = numbers(r["deposit_raw"]), numbers(r["rent_raw"])
                got = min(deposits) // unit, max(deposits) // unit, min(rents), max(rents)
                yield role, (a[0], a[-1], b[0], b[-1]) == got, f"{told} ↔ {got}"
            else:
                got = sum(deposits) / len(mine), sum(rents) / len(mine)
                yield role, abs(got[0] - r["deposit_krw"]) < 1000 and abs(got[1] - r["monthly_rent_krw"]) < 100, f"{told} ↔ {got}"


if __name__ == "__main__":
    count = Counter()
    for meta in read_jsonl(ROOT / "data/metadata.jsonl"):
        if meta["doc_id"] not in HELD_OUT:
            n = read_notice(meta)
            for kind, same, told in [*schedules(n), *criteria(n), *amounts(n)]:
                count[kind, "같음" if same else "다름"] += 1
                if not same:
                    print("다름", kind, told)
    print(dict(count))
