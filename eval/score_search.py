"""검색 점수를 낸다: 벡터만, BM25만, 합친 것을 같은 문항에서 나란히 잰다.

    python eval/score_search.py eval/dev_questions.jsonl [--strategy S0] [--detail]

확인한 문항(checked_by)만 잰다. 하나도 없으면 점수 대신 그 사실을 알리고 1로 끝난다. AI만 확인한 문항은 사람이 확인한 것과 나눠 보인다(D-024).
- 근거가 맞는 청크: doc_id가 같고, 청크의 쪽에 그 쪽이 있고, 청크의 글에 인용문이 온전히 든 것. 청크 번호를 쓰지 않아 청킹을 바꿔도 잴 수 있다.
- 모두: 문항의 근거가 빠짐없이 상위 k개에 듦. 하나라도: 하나 이상 듦.
- MRR@10: 근거가 처음 나온 순위의 역수를 평균한 것. 상위 10개에 없으면 0으로 친다.
- 좁힘: 문항의 근거가 있는 공고에서만 찾음. 공고를 맞게 골랐다고 치고 재는 것이다. 전체: 색인에 있는 모든 공고에서 찾음.
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from checked import checked_kind, checked_line  # noqa: E402  이 폴더의 것

from notice_rag.search import METHODS, Searcher  # noqa: E402
from preprocessing.chunking import DEFAULT_STRATEGY  # noqa: E402

NAMES = {"vector": "벡터만", "bm25": "BM25만", "hybrid": "합친 것"}
SCOPES = ("좁힘", "전체")
CUTS, TOP = (5, 10), 10


def norm(text):
    """빈칸, 보이지 않는 문자, Markdown 표의 선을 뺀다. 인용문은 PDF에서 옮긴 것이라 표의 선이 없다."""
    text = re.sub(r"^\|(---\|)+$", "", text, flags=re.M)
    return re.sub(r"[\s\x00-\x1f\xad\u200b-\u200d|]", "", text)


def holds(chunk, evidence):
    return (
        chunk["doc_id"] == evidence["doc_id"]
        and evidence["page"] in chunk["pages"]
        and norm(evidence["quote"]) in norm(chunk["text_raw"])
    )


def select(items, indexed):
    """→ (잴 문항, {뺀 까닭: [문항 번호]})"""
    usable, left_out = [], {}
    for item in items:
        if not (item["checked_by"] or "").strip():
            why = "사람이 확인하지 않음"
        elif not item["evidence"]:
            why = "근거가 적혀 있지 않음"
        elif any("file" in e for e in item["evidence"]):
            why = "근거가 첨부 주택목록에 있음(공고문 검색으로 재지 않음)"
        elif not {e["doc_id"] for e in item["evidence"]} <= set(indexed):
            why = "근거의 공고가 색인에 없음"
        else:
            usable.append(item)
            continue
        left_out.setdefault(why, []).append(item["id"])
    return usable, left_out


def measure(items, search):
    """→ {(범위, 방법): {문항 번호: [근거마다 처음 나온 순위. 상위 10개에 없으면 None]}}"""
    ranks = {(scope, method): {} for scope in SCOPES for method in METHODS}
    for item in items:
        doc_ids = sorted({e["doc_id"] for e in item["evidence"]})
        for scope, method in ranks:
            found = [
                c
                for _, c in search(
                    item["question"], TOP, doc_ids if scope == "좁힘" else None, method
                )
            ]
            ranks[scope, method][item["id"]] = [
                next((n for n, c in enumerate(found, 1) if holds(c, e)), None)
                for e in item["evidence"]
            ]
    return ranks


def all_within(ranks, k):
    return all(r is not None and r <= k for r in ranks)


def any_within(ranks, k):
    return any(r is not None and r <= k for r in ranks)


def reciprocal(ranks):
    return max((1 / r for r in ranks if r is not None), default=0.0)


def share(hits):
    """비율은 문항 수와 함께 적는다."""
    hits = list(hits)
    return f"{sum(hits)}/{len(hits)} ({sum(hits) / len(hits):.0%})"


def report(items, ranks):
    lines = []
    for scope in SCOPES:
        lines += [
            f"\n## {scope}\n",
            "| 방법 | 모두 상위 5 | 모두 상위 10 | 하나라도 상위 5 | 하나라도 상위 10 | MRR@10 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for method in METHODS:
            rows = ranks[scope, method].values()
            cells = [
                share(within(r, k) for r in rows)
                for within in (all_within, any_within)
                for k in CUTS
            ]
            lines.append(
                f"| {NAMES[method]} | {' | '.join(cells)} | {sum(map(reciprocal, rows)) / len(rows):.3f} |"
            )
        lines += [
            "\n묶음별 `모두 상위 5`\n",
            "| 묶음 | " + " | ".join(NAMES[m] for m in METHODS) + " |",
            "|---|" + "---:|" * len(METHODS),
        ]
        for group in sorted({i["group"] for i in items}):
            ids = [i["id"] for i in items if i["group"] == group]
            lines.append(
                f"| {group} | "
                + " | ".join(share(all_within(ranks[scope, m][i], 5) for i in ids) for m in METHODS)
                + " |"
            )
        for kind in ("사람", "AI만") if any(checked_kind(i) == "AI만" for i in items) else ():
            if ids := [i["id"] for i in items if checked_kind(i) == kind]:
                name = "사람이 확인한 문항" if kind == "사람" else "AI만 확인한 문항(사람 확인 전)"
                lines.append(
                    f"| {name} | "
                    + " | ".join(
                        share(all_within(ranks[scope, m][i], 5) for i in ids) for m in METHODS
                    )
                    + " |"
                )
        lines.append("")
        for other in ("vector", "bm25"):
            pairs = [
                (
                    all_within(ranks[scope, other][i["id"]], 5),
                    all_within(ranks[scope, "hybrid"][i["id"]], 5),
                )
                for i in items
            ]
            lines.append(
                f"- `모두 상위 5`에서 합친 것이 {NAMES[other]}보다 좋아진 문항 {pairs.count((False, True))}, 나빠진 문항 {pairs.count((True, False))}"
            )
    return "\n".join(lines)


def detail(items, ranks):
    """문항마다 근거의 순위. 놓친 까닭을 볼 때 쓴다."""
    lines = [
        "\n## 문항마다 근거가 처음 나온 순위 (-는 상위 10개에 없음)\n",
        "| 문항 | 범위 | " + " | ".join(NAMES[m] for m in METHODS) + " |",
        "|---|---|" + "---|" * len(METHODS),
    ]
    for item in items:
        for scope in SCOPES:
            cells = [", ".join(str(r or "-") for r in ranks[scope, m][item["id"]]) for m in METHODS]
            lines.append(f"| {item['id']} | {scope} | {' | '.join(cells)} |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("questions", type=Path)
    parser.add_argument("--strategy", default=DEFAULT_STRATEGY)
    parser.add_argument("--detail", action="store_true", help="문항마다 근거의 순위도 적는다")
    args = parser.parse_args(argv)
    items = [
        json.loads(line)
        for line in args.questions.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    searcher = Searcher.load(args.strategy)
    chunks = searcher.bm25.chunks
    indexed = sorted({c["doc_id"] for c in chunks})
    usable, left_out = select(items, indexed)
    print(
        f"문항 {len(items)}개 가운데 {len(usable)}개를 잰다. 청크 {args.strategy} {len(chunks)}개, 공고 {len(indexed)}개({', '.join(indexed)})"
    )
    print(f"- {checked_line(usable)}")
    for why, ids in left_out.items():
        print(f"- 뺀 문항 {len(ids)}개, {why}: {', '.join(ids)}")
    if not usable:
        print("점수를 내지 않았다. 잴 수 있는 문항이 0개다.")
        return 1
    # 청크에 온전히 들지 않은 근거는 어떤 검색으로도 찾을 수 없다. 추출이나 청킹의 문제이므로 따로 알린다
    for item in usable:
        for e in item["evidence"]:
            if not any(holds(c, e) for c in chunks):
                print(
                    f"- 어느 청크에도 온전히 없는 근거: {item['id']} {e['doc_id']}번 {e['page']}쪽 {e['quote'][:40]}"
                )
    ranks = measure(usable, searcher.search)
    print(report(usable, ranks))
    if args.detail:
        print(detail(usable, ranks))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
