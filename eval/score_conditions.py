"""뽑은 의도와 조건을 채점한다. API를 부르지 않는다.

    python eval/score_conditions.py experiments/understanding/conditions.jsonl [--set dev new-fix] [--detail]
    python eval/score_conditions.py 새_결과.jsonl --against 앞_결과.jsonl    # 좋아진 문항과 나빠진 문항
    python eval/score_conditions.py --compare 다른_정답.jsonl          # 정답 두 벌이 어디서 다른지 본다

세는 법은 experiments/understanding/rules.md의 3절에 있다. 묶음은 정답 파일과 번호로 정한다:
dev(condition_dev.jsonl), new-fix와 new-check(condition_questions.jsonl의 홀수와 짝수).
"""

import argparse
import json
import statistics
import sys
from itertools import permutations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from notice_rag.understand import normalize, squeeze  # noqa: E402

SETS = ("dev", "new-fix", "new-check")
SOURCES = ("dev_questions.jsonl", "table_questions.jsonl")
SAME_OWNER = {
    "marital": ("본인", "가구"),
    "married_for": ("본인", "가구"),
    "children": ("본인", "가구"),
    "household_size": ("본인", "가구"),
    "child_age": ("본인", "가구", "자녀"),
}
COMPARING = (
    "공고 사이의 비교"  # 의도(compare_notices)가 이미 말해 주므로 물은 항목에서는 따지지 않는다
)
KINDS = ("맞음", "값이 틀림", "놓침", "지어냄")


def read(path):
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def as_list(x):
    return x if isinstance(x, list) else [x]


def load_items():
    """→ [{id, set, question, intent, asked, search, applicant, maybe}]"""
    asked = {q["id"]: q["question"] for name in SOURCES for q in read(ROOT / "eval" / name)}
    items = [
        {**r, "set": "dev", "question": asked[r["id"]]}
        for r in read(ROOT / "eval/condition_dev.jsonl")
    ]
    new = ROOT / "eval/condition_questions.jsonl"
    return items + [
        {**r, "set": "new-fix" if int(r["id"][-2:]) % 2 else "new-check"}
        for r in (read(new) if new.exists() else [])
    ]


def same_value(field, value):
    """견줄 때 쓰는 표기. 단지와 지역은 가운뎃점과 유형 이름을 무시한다."""
    text = squeeze(normalize(field, value) or value).replace("·", "").casefold()
    return text.removesuffix("행복주택") if field == "complex" else text


def owners(field, names):
    """이 값의 임자로 맞는 것 모두"""
    names = set(as_list(names))
    return names | set(SAME_OWNER[field]) if names & set(SAME_OWNER.get(field, ())) else names


def match(gold, maybe, got):
    """gold, maybe: [(임자, 필드, 값)], got: 같은 모양. → [(종류, 정답 또는 None, 나온 것 또는 None)]"""

    def fits(g, p, value=True):
        return (
            g[1] == p[1]
            and p[0] in owners(g[1], g[0])
            and (
                not value or same_value(p[1], p[2]) in {same_value(g[1], v) for v in as_list(g[2])}
            )
        )

    out, left, rest = [], list(got), []
    for g in gold:
        hit = next((p for p in left if fits(g, p)), None)
        if hit:
            left.remove(hit)
            out.append(("맞음", g, hit))
        else:
            rest.append(g)
    left = [p for p in left if not any(fits(m, p) for m in maybe)]
    for g in rest:
        # 임자는 같고 값이 다른 것을 먼저, 없으면 값은 같고 임자가 다른 것을 이 정답의 틀린 값으로 본다
        wrong = next((p for p in left if fits(g, p, value=False)), None) or next(
            (
                p
                for p in left
                if g[1] == p[1]
                and same_value(p[1], p[2]) in {same_value(g[1], v) for v in as_list(g[2])}
            ),
            None,
        )
        if wrong:
            left.remove(wrong)
        out.append(("값이 틀림" if wrong else "놓침", g, wrong))
    return out + [("지어냄", None, p) for p in left]


def grade(item, result):
    """한 문항의 채점 → {marks, intent_ok, asked_ok, whole}. 공고의 번호는 가장 잘 맞는 순서로 바꿔 견준다."""
    maybe = {
        part: [m for m in item["maybe"] if isinstance(m[0], int) == (part == "search")]
        for part in ("search", "applicant")
    }
    person = match(
        item["applicant"],
        maybe["applicant"],
        [(r["whose"], r["field"], r["value"]) for r in result["applicant"]],
    )
    rows = [(r["notice"], r["field"], r["value"]) for r in result["search"]]
    seen = sorted({r[0] for r in rows})
    slots = max(len(seen), len({g[0] for g in item["search"]}))

    def cost(marks):
        return [sum(m[0] == kind for m in marks) for kind in ("지어냄", "값이 틀림", "놓침")]

    # 공고가 다섯을 넘으면 순서를 다 맞춰 보지 않고 나온 차례대로 견준다
    orders = (
        permutations(range(1, slots + 1), len(seen)) if slots <= 5 else [range(1, len(seen) + 1)]
    )
    search = min(
        (
            match(
                item["search"],
                maybe["search"],
                [(dict(zip(seen, order, strict=False))[n], f, v) for n, f, v in rows],
            )
            for order in orders
        ),
        key=lambda marks: (sum(cost(marks)), cost(marks)),
    )
    marks = search + person
    intent_ok, asked_ok = (
        result["intent"] in item["intent"],
        set(item["asked"]) - {COMPARING} <= set(result["asked"]),
    )
    return {
        "marks": marks,
        "intent_ok": intent_ok,
        "asked_ok": asked_ok,
        "whole": intent_ok and asked_ok and all(m[0] == "맞음" for m in marks),
    }


def stolen(item, marks):
    """가족의 값을 본인 것으로 적은 것. 본인이 정답에 없는데 본인이라고 한 것만 센다."""
    return [
        m
        for m in marks
        if m[0] == "값이 틀림"
        and m[2]
        and m[2][0] == "본인"
        and "본인" not in owners(m[1][1], m[1][0])
    ]


def compare(items, other, sets):
    """정답 두 벌을 견줘 다른 곳을 보인다. 둘째 벌을 뽑은 결과처럼 다뤄 채점한다."""

    def first(x):
        return as_list(x)[0]

    differ, rows = 0, [r for r in read(other) if items[r["id"]]["set"] in sets]
    for r in rows:
        item = items[r["id"]]
        as_result = {
            "intent": first(r["intent"]),
            "asked": r["asked"],
            "search": [{"notice": n, "field": f, "value": first(v)} for n, f, v in r["search"]],
            "applicant": [
                {"whose": first(w), "field": f, "value": first(v)} for w, f, v in r["applicant"]
            ],
        }
        g = grade(item, as_result)
        if (
            not g["whole"]
            or not set(r["intent"]) & set(item["intent"])
            or (set(r["asked"]) ^ set(item["asked"])) - {COMPARING}
        ):
            differ += 1
            print(
                f"{r['id']} 의도 {item['intent']}/{r['intent']} · 항목 {item['asked']}/{r['asked']} · "
                + str([m for m in g["marks"] if m[0] != "맞음"])
            )
    print(f"다른 문항 {differ}/{len(rows)}")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("results", type=Path, nargs="?")
    parser.add_argument(
        "--set",
        nargs="+",
        choices=SETS,
        default=["dev", "new-fix"],
        help="new-check는 마지막에 한 번만 준다",
    )
    parser.add_argument(
        "--detail", action="store_true", help="온전히 맞지 않은 문항을 하나씩 보인다"
    )
    parser.add_argument(
        "--against", type=Path, help="앞선 결과와 견줘 좋아진 문항과 나빠진 문항을 보인다"
    )
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    items = {i["id"]: i for i in load_items()}
    if args.compare:
        return compare(items, args.compare, args.set)
    if not args.results:
        parser.error("results나 --compare가 필요하다")
    rows = [r for r in read(args.results) if items[r["id"]]["set"] in args.set]
    groups = [s for s in args.set if any(items[r["id"]]["set"] == s for r in rows)]
    graded = [
        (items[r["id"]], r, grade(items[r["id"]], r), grade(items[r["id"]], r["first"]))
        for r in rows
    ]

    if args.detail:
        for item, r, g, _ in graded:
            if not g["whole"]:
                print(
                    f"\n### {item['id']} {item['question']}\n의도 {r['intent']}{'' if g['intent_ok'] else ' (정답 ' + '/'.join(item['intent']) + ')'}"
                    f" · 물은 항목 {r['asked']}{'' if g['asked_ok'] else ' (정답 ' + str(item['asked']) + ')'}"
                )
                for kind, gold, got in g["marks"]:
                    if kind != "맞음":
                        print(f"- {kind}: 정답 {gold} / 나온 것 {got}")
                for d in r["dropped"]:
                    print(f"- 버림: {d['why']}")
        print()

    if args.against:
        before = {r["id"]: grade(items[r["id"]], r)["whole"] for r in read(args.against)}
        for name, was in (("좋아짐", False), ("나빠짐", True)):
            moved = [
                i["id"]
                for i, _, g, _ in graded
                if before.get(i["id"]) is was and g["whole"] is not was
            ]
            print(f"{name} {len(moved)}: {', '.join(moved)}")
        print()

    print("| 재는 것 | " + " | ".join(groups) + " |\n|---|" + "---:|" * len(groups))

    def line(name, cell):
        return print(
            f"| {name} | "
            + " | ".join(str(cell([x for x in graded if x[0]["set"] == s])) for s in groups)
            + " |"
        )

    def share(flags):
        return (lambda f: f"{sum(f)}/{len(f)}")(list(flags))

    line("온전히 맞은 문항", lambda some: share(g["whole"] for *_, g, _ in some))
    line("의도가 맞음", lambda some: share(g["intent_ok"] for *_, g, _ in some))
    line("물은 항목이 다 있음", lambda some: share(g["asked_ok"] for *_, g, _ in some))
    for kind in KINDS:
        line(
            f"조건: {kind}", lambda some: sum(m[0] == kind for *_, g, _ in some for m in g["marks"])
        )
    line(
        "가족의 값을 본인 것으로 적음",
        lambda some: sum(len(stolen(i, g["marks"])) for i, _, g, _ in some),
    )
    line(
        "거르기 전의 지어냄 / 값이 틀림",
        lambda some: " / ".join(
            str(sum(m[0] == kind for *_, f in some for m in f["marks"]))
            for kind in ("지어냄", "값이 틀림")
        ),
    )
    line("다시 시킨 문항", lambda some: sum(r["retried"] for _, r, *_ in some))
    line("끝내 버린 값", lambda some: sum(len(r["dropped"]) for _, r, *_ in some))
    line(
        "응답 시간 중앙값 / 최대(초)",
        lambda some: (
            f"{statistics.median(r['seconds'] for _, r, *_ in some):.1f} / {max(r['seconds'] for _, r, *_ in some):.1f}"
        ),
    )
    line(
        "토큰(입력 / 출력)",
        lambda some: (
            f"{sum(r['input_tokens'] for _, r, *_ in some):,} / {sum(r['output_tokens'] for _, r, *_ in some):,}"
        ),
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
