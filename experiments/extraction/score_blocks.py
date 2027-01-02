"""최종 블록이 표의 정답 175개를 제 이름과 열 이름에 붙여 담았는지 채점한다.

    python experiments/extraction/score_blocks.py data/processed/blocks

정답과 채점 함수는 표 도구를 견줄 때 쓴 것을 그대로 쓴다(experiments/pdf_tables/code의 checks.py, checks_joined.py, score_lib.py).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pdf_tables" / "code"))
import checks  # noqa: E402
import checks_joined  # noqa: E402
from score_lib import check, n  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    folder, tables = Path(sys.argv[1]), {}
    for doc_id in sorted(checks_joined.JOIN):
        blocks = map(json.loads, open(folder / f"{doc_id}.jsonl", encoding="utf-8"))
        tables[doc_id] = [b["table"] for b in blocks if b["kind"] == "table" and b["keep"]]
    for name, answers in (("한 쪽에 있는 값", checks.load()), ("이어진 쪽의 값", checks_joined.load())):
        right = 0
        for answer in answers:
            page = int(answer[0][3:])
            best = 0
            for t in tables[answer[0][:2]]:
                rows = [i for i, p in enumerate(t["row_pages"]) if p == page]
                if rows:
                    best = max(best, check([[list(map(n, r)) for r in t["rows"]]], answer, False, rows=rows))
            right += best == 2
            if best < 2:
                print("  틀림", ["값 없음", "다른 이름에 붙음"][best], answer)
        print(f"{name} {right}/{len(answers)}")
    hit = missed = wrong = 0
    for doc_id, answer in checks_joined.JOIN.items():
        joined = {p for t in tables[doc_id] for p in t["row_pages"] if p + 1 in t["row_pages"]} - set(checks_joined.BOX.get(doc_id, []))
        hit, missed, wrong = hit + len(joined & set(answer)), missed + len(set(answer) - joined), wrong + len(joined - set(answer))
        if joined ^ set(answer):
            print("  이음", doc_id, "놓침", sorted(set(answer) - joined), "잘못", sorted(joined - set(answer)))
    print(f"쪽을 넘어 이은 곳 {hit}/{hit + missed}, 잘못 이은 곳 {wrong}")


if __name__ == "__main__":
    main()
