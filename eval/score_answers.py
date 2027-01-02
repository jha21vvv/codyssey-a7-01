"""받아 둔 답을 채점한다. API를 부르지 않는다.

    python eval/score_answers.py eval/dev_questions.jsonl experiments/answering/answers_S0.jsonl --strategy S0 [--judged 판정.jsonl] [--show 전체]

**맞음의 기준 (답을 보기 전에 정함)**
- must_include의 값과 말이 뜻으로 모두 들어 있고, 틀린 말이 없으면 맞음. 값의 표기는 달라도 된다. 하나라도 빠지면 틀림이다.
- A 조건이 다 있음: 위와 같다. 되물으면 틀림이다.
- B 선택 조건이 비어 있음: must_include의 경우를 모두 나눠 답해야 맞음. 되묻기만 하면 틀림이다.
- C 필수가 빠짐: missing의 조건을 모두 되물어야 맞음. 한쪽을 골라 답하면 틀림이다.
- D 공고에 답이 없음: 공고에 없다고 말하고 must_include를 담아야 맞음.
- 정답에 없는 말을 덧붙였으면 공고 원문을 보고, 원문과 다르면 틀림이다.

틀린 문항에는 원인을 하나 적는다. 앞에서부터 처음 걸리는 것이다.
- 추출: 근거의 값이나 줄 이름이 뽑은 글에 없거나 틀리게 있음
- 청킹: 근거가 든 청크를 넘겨도 열 이름이나 제목이 떨어져 나가 무슨 값인지 알 수 없음
- 검색: 근거가 든 청크가 있는데 상위 5개에 다 들지 않았음
- 조건 이해: 근거가 다 있는데 공고, 계층 같은 조건을 잘못 알거나 되물을 것을 되묻지 않음
- 답 쓰기: 근거와 조건이 맞는데 값, 계산, 빠뜨림이 틀림
답을 본 뒤 원인에만 둘을 더했다. 맞음의 기준은 바꾸지 않았다.
- 빠진 것이 공고나 단지라서 되묻는 데 근거가 필요 없는 문항은 검색을 건너뛰고 조건 이해로 본다
- 문항: 정답의 근거로 적어 둔 것만으로는 답할 수 없음(정답근거 범위에서만)

자동으로 재는 것: 상태(A·B answered, C need_info, D not_found), must_include의 금액·날짜·비율이 답에 있는지, 근거에 없는 값,
출처(쓴 근거의 공고가 모두 맞고 쪽이 정답 근거와 하나라도 겹침. A·B·D에서 근거를 댄 답만), 응답 시간(검색 + 답 쓰기).
맞음과 원인은 판정 파일에서 읽는다: {"id", "scope", "correct", "cause", "why", "by"}
정답을 AI만 확인한 문항(사람 확인 전)은 사람이 확인한 문항과 나눠 보인다(D-024).
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from checked import checked_kind, checked_line  # noqa: E402
from score_search import share  # noqa: E402

from notice_rag.answering import check  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from notice_rag.values import unsupported  # noqa: E402
from preprocessing.chunking import DEFAULT_STRATEGY  # noqa: E402

STATUS = {"A": "answered", "B": "answered", "C": "need_info", "D": "not_found"}
CAUSES = ("추출", "청킹", "검색", "조건 이해", "답 쓰기", "문항")


def read(path):
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def measure(item, row, chunks):
    """한 답에서 코드로 재는 것"""
    found = [(s, chunks[i]) for i, s in row["chunks"]]
    used = [found[n - 1][1] for n in row["used"] if 1 <= n <= len(found)]
    right_docs = {e["doc_id"] for e in item["evidence"]}
    right_pages = {
        (e["doc_id"], e.get("page")) for e in item["evidence"]
    }  # 주택목록에서 온 근거에는 쪽이 없다
    return {
        "status_ok": row["status"] == STATUS[item["group"]],
        "lost": unsupported("\n".join(item["must_include"]), [row["answer"]]),
        "source_ok": None
        if item["group"] == "C" or not used
        else all(c["doc_id"] in right_docs for c in used)
        and any((c["doc_id"], p) in right_pages for c in used for p in c["pages"]),
        "seconds": row["search_seconds"] + row["seconds"],
        **check(item["question"], found, row),
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("questions", type=Path)
    parser.add_argument("answers", type=Path)
    parser.add_argument("--judged", type=Path)
    parser.add_argument(
        "--strategy", default=DEFAULT_STRATEGY, help="답을 받을 때 쓴 청크와 같아야 한다"
    )
    parser.add_argument("--show", help="이 범위의 답을 하나씩 보인다")
    args = parser.parse_args()
    items = {i["id"]: i for i in read(args.questions)}
    chunks = {c["chunk_id"]: c for c in MemoryIndex.load(args.strategy).chunks}
    rows = read(args.answers)
    judged = {(j["scope"], j["id"]): j for j in read(args.judged)} if args.judged else {}
    marks = {(r["scope"], r["id"]): measure(items[r["id"]], r, chunks) for r in rows}
    scopes = list(dict.fromkeys(r["scope"] for r in rows))

    if args.show:
        for r in (r for r in rows if r["scope"] == args.show):
            i, m = items[r["id"]], marks[r["scope"], r["id"]]
            print(
                f"\n### {i['id']} ({i['group']}) {i['question']}\n답({r['status']}): {r['answer']}\n정답: {i['answer']}\n꼭: {i['must_include']}"
            )
            print(
                f"빠진 값 {m['lost']} · 근거에 없는 값 {m['not_in_found']} · 쓴 근거 {[r['chunks'][n - 1][0] for n in r['used'] if 1 <= n <= len(r['chunks'])]} · 출처 {m['source_ok']}"
            )
        return

    print(checked_line({r["id"]: items[r["id"]] for r in rows}.values()) + "\n")
    print("| 재는 것 | " + " | ".join(scopes) + " |\n|---|" + "---:|" * len(scopes))

    def line(name, cell):
        return print(
            f"| {name} | "
            + " | ".join(
                cell([(items[r["id"]], r, marks[s, r["id"]]) for r in rows if r["scope"] == s])
                for s in scopes
            )
            + " |"
        )

    if judged:

        def right(s, i):
            return judged[s, i["id"]]["correct"]

        line("**맞음**", lambda some: share(right(r["scope"], i) for i, r, _ in some))
        for g in "ABCD":
            line(
                f"맞음 {g}",
                lambda some: share(right(r["scope"], i) for i, r, _ in some if i["group"] == g),
            )
        if any(checked_kind(items[r["id"]]) == "AI만" for r in rows):
            for kind, name in (
                ("사람", "맞음: 사람이 확인한 문항"),
                ("AI만", "맞음: AI만 확인한 문항(사람 확인 전)"),
            ):
                if all(
                    any(checked_kind(items[r["id"]]) == kind for r in rows if r["scope"] == s)
                    for s in scopes
                ):
                    line(
                        name,
                        lambda some: share(
                            right(r["scope"], i) for i, r, _ in some if checked_kind(i) == kind
                        ),
                    )
    line("상태가 맞음", lambda some: share(m["status_ok"] for *_, m in some))
    line(
        "출처가 맞음(근거를 댄 답에서)",
        lambda some: share(m["source_ok"] for *_, m in some if m["source_ok"] is not None),
    )
    line(
        "찾은 근거에 없는 값을 말한 답",
        lambda some: str(sum(bool(m["not_in_found"]) for *_, m in some)),
    )
    line(
        "쓴 근거에 없는 값을 말한 답",
        lambda some: str(sum(bool(m["not_in_used"]) for *_, m in some)),
    )
    line(
        "응답 시간 중앙값(초)",
        lambda some: f"{statistics.median(m['seconds'] for *_, m in some):.1f}",
    )
    line("응답 시간 최대(초)", lambda some: f"{max(m['seconds'] for *_, m in some):.1f}")
    line(
        "토큰 입력 / 출력",
        lambda some: (
            f"{sum(r['input_tokens'] for _, r, _ in some):,} / {sum(r['output_tokens'] for _, r, _ in some):,}"
        ),
    )
    if judged:
        print("\n| 틀린 원인 | " + " | ".join(scopes) + " |\n|---|" + "---:|" * len(scopes))
        for cause in CAUSES:
            line(
                cause,
                lambda some: str(
                    sum(judged[r["scope"], i["id"]].get("cause") == cause for i, r, _ in some)
                ),
            )
        print(
            "\n| 문항 | 묶음 | "
            + " | ".join(scopes)
            + " | 전체에서 틀린 원인 |\n|---|---|"
            + "---|" * len(scopes)
            + "---|"
        )
        for i in items.values():
            ours = [judged.get((s, i["id"])) for s in scopes]
            if all(ours):
                why = "" if ours[0]["correct"] else f"**{ours[0]['cause']}** {ours[0]['why']}"
                print(
                    f"| {i['id']} | {i['group']} | "
                    + " | ".join("맞음" if j["correct"] else "틀림" for j in ours)
                    + f" | {why} |"
                )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
